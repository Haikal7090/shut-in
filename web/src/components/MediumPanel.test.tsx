import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { MediumFeedEntry } from "../medium/useMediumFeed";
import { MEDIUM_FOOTNOTE, MediumPanel, UNREACHABLE_TEXT } from "./MediumPanel";

function entry(id: number, text: string, kind: MediumFeedEntry["kind"] = "alert"): MediumFeedEntry {
  return {
    id,
    kind,
    message: {
      t_utc: `2022-04-21T18:${String(10 + id).padStart(2, "0")}:00Z`,
      severity: kind === "alert" ? "critical" : "info",
      text,
      citations: [],
      source: "fallback",
    },
    source: "fallback",
    fallbackReason: null,
    trigger:
      kind === "alert"
        ? { stage: 3, kind: "tl_change", t_utc: "2022-04-21T18:10:00Z", detail: { to_level: "red" } }
        : null,
    question: kind === "answer" ? "Why red?" : null,
  };
}

describe("MediumPanel", () => {
  it("shows the latest message on top, earlier ones below, the footnote and a live announcement", () => {
    const messages = [entry(2, "What: newest", "answer"), entry(1, "What: older")];
    render(<MediumPanel messages={messages} onAsk={() => {}} />);

    const latest = document.querySelector('[data-role="latest"]') as HTMLElement;
    expect(within(latest).getByText("newest")).toBeInTheDocument();
    expect(within(latest).getByText("Answer")).toBeInTheDocument();
    const earlier = screen.getByRole("list", { name: "Earlier messages from The Medium" });
    expect(within(earlier).getByText("older")).toBeInTheDocument();
    expect(within(earlier).getByText("Traffic-light alert")).toBeInTheDocument();
    expect(screen.getByText(MEDIUM_FOOTNOTE)).toBeInTheDocument();

    const announcer = document.querySelector('[data-role="medium-announcer"]');
    expect(announcer).toHaveAttribute("aria-live", "polite");
    expect(announcer).toHaveTextContent("Answer from The Medium, INFO, 18:12:00 UTC: What: newest");
  });

  it("submits the trimmed question on Enter and disables the form while asking", () => {
    const onAsk = vi.fn();
    const { rerender } = render(<MediumPanel messages={[]} onAsk={onAsk} />);
    const input = screen.getByLabelText("Ask The Medium", { selector: "textarea" });
    expect(input).toHaveAttribute("maxLength", "2000");

    fireEvent.change(input, { target: { value: "  Is Fault-1 close to slipping?  " } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onAsk).toHaveBeenCalledWith("Is Fault-1 close to slipping?");

    rerender(<MediumPanel messages={[]} onAsk={onAsk} asking />);
    expect(input).toBeDisabled();
    expect(screen.getByRole("button", { name: "Asking…" })).toBeDisabled();

    rerender(<MediumPanel messages={[]} onAsk={onAsk} askError="The Medium did not answer (no reply in time)." />);
    expect(screen.getByRole("alert")).toHaveTextContent("The Medium did not answer");
    expect(input).toHaveValue("  Is Fault-1 close to slipping?  "); // kept after a failure
  });

  it("says the replay continues when The Medium is unreachable", () => {
    render(
      <MediumPanel
        messages={[]}
        onAsk={() => {}}
        status={{ unreachable: true, error: new Error("network"), pendingAlerts: 0 }}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(UNREACHABLE_TEXT);
  });
});
