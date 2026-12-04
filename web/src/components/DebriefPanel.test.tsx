import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ReportResponse, TimelineEntry } from "../api/types";
import type { DebriefClient } from "../debrief/useDebrief";
import { DebriefPanel, reportFileName } from "./DebriefPanel";

const TIMELINE: TimelineEntry[] = [
  { t_utc: "2022-04-21T13:41:54Z", kind: "breakdown", label: "Breakdown 6,660 psi @ 4.8 bpm" },
  { t_utc: "2022-04-21T16:16:17Z", kind: "shut_in", label: "Shut-in (pumps stopped)" },
  {
    t_utc: "2022-04-21T18:16:36Z",
    kind: "tl_change",
    label: "Traffic light green \u2192 yellow (training thresholds)",
  },
];

function report(overrides: Partial<ReportResponse> = {}): ReportResponse {
  return {
    stage: 3,
    t_utc: "2022-04-24T14:51:25Z",
    markdown: [
      "# Post-job report: Stage 3",
      "",
      "## Summary",
      "",
      "- Seismicity in the window: 24,644 events (get_seismicity).",
      "",
    ].join("\n"),
    citations: [{ tool: "get_seismicity", t_utc: "2022-04-24T14:51:25Z", values: { count: 24644 } }],
    result: {
      report_drafted: true,
      report_format_valid: true,
      every_number_cites_tool: true,
      satisfied: true,
    },
    format_problems: [],
    uncited_numbers: [],
    unavailable_tools: [],
    ...overrides,
  };
}

function client(r: ReportResponse = report()): DebriefClient & {
  getDebriefTimeline: ReturnType<typeof vi.fn>;
  postMediumReport: ReturnType<typeof vi.fn>;
} {
  return {
    getDebriefTimeline: vi.fn().mockResolvedValue(TIMELINE),
    postMediumReport: vi.fn().mockResolvedValue(r),
  } as never;
}

describe("DebriefPanel", () => {
  it("lists the timeline from the API in order", async () => {
    const c = client();
    render(<DebriefPanel stage={3} client={c} />);
    const list = await screen.findByRole("list", { name: "Key moments" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent("Breakdown 6,660 psi @ 4.8 bpm");
    expect(items[1]).toHaveTextContent("Shut-in");
    expect(c.getDebriefTimeline).toHaveBeenCalledWith(3, expect.anything());
    expect(c.postMediumReport).not.toHaveBeenCalled(); // never started automatically
  });

  it("drafts the report on request and shows the three checks with text labels", async () => {
    const c = client();
    render(<DebriefPanel stage={3} client={c} />);
    fireEvent.click(await screen.findByRole("button", { name: "Draft report" }));
    const checks = await screen.findByRole("list", { name: "Report checks" });
    expect(within(checks).getByText("Drafted")).toBeInTheDocument();
    expect(within(checks).getByText("Format valid")).toBeInTheDocument();
    expect(within(checks).getByText("Every number cites a tool")).toBeInTheDocument();
    expect(within(checks).getAllByText("passed")).toHaveLength(3);
    expect(screen.getByText(/Report checks passed/)).toBeInTheDocument();
    expect(screen.getByRole("article")).toHaveTextContent("24,644 events");
    expect(screen.getByRole("button", { name: "Download Markdown" })).toBeInTheDocument();
    expect(c.postMediumReport).toHaveBeenCalledWith(3, expect.anything());
  });

  it("labels a report that is not satisfied and lists its problems", async () => {
    const bad = report({
      result: {
        report_drafted: true,
        report_format_valid: false,
        every_number_cites_tool: false,
        satisfied: false,
      },
      format_problems: ["missing section 'Timeline'"],
      uncited_numbers: ["987"],
    });
    render(<DebriefPanel stage={3} client={client(bad)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Draft report" }));
    expect(await screen.findByText(/Report checks not satisfied/)).toBeInTheDocument();
    expect(screen.getByText("missing section 'Timeline'")).toBeInTheDocument();
    expect(screen.getByText("987")).toBeInTheDocument();
    expect(screen.getAllByText("failed")).toHaveLength(2);
  });

  it("shows a failed timeline request with Retry", async () => {
    const c = client();
    c.getDebriefTimeline.mockRejectedValueOnce(new Error("backend asleep"));
    render(<DebriefPanel stage={3} client={c} />);
    expect(await screen.findByText(/Timeline unavailable/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByRole("list", { name: "Key moments" })).toBeInTheDocument());
  });

  it("names the download after the stage", () => {
    expect(reportFileName(3)).toBe("shut-in-stage-3-report.md");
  });
});
