import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { MediumMessage as MediumMessageData } from "../api/types";
import { MediumMessage, formatCitedValue } from "./MediumMessage";

const CRITICAL: MediumMessageData = {
  t_utc: "2022-04-21T18:16:36Z",
  severity: "critical",
  text: [
    "What: Traffic light → RED.",
    "Why: Mw 1.26 in the trailing window (get_replay_state @ 18:16:36 UTC).",
    "Action: Hold the shut-in and follow the response plan.",
  ].join("\n"),
  citations: [
    { tool: "get_replay_state", t_utc: "2022-04-21T18:16:36Z", values: { window_mw_max: 1.26, red_mw: 1 } },
    { tool: "assess_slip", t_utc: "2022-04-21T18:16:36.250000+00:00", values: { ts_max: 0.82346, p_bh_psi: 6817.4 } },
  ],
  source: "fallback",
};

describe("MediumMessage", () => {
  it("shows the severity as an icon plus a text label, and the UTC time", () => {
    render(<MediumMessage message={CRITICAL} />);

    const article = screen.getByRole("article", { name: "CRITICAL message from The Medium at 18:16:36 UTC" });
    expect(article).toHaveAttribute("data-severity", "critical");
    expect(article.className).toContain("border-tl-red");
    expect(within(article).getByText("CRITICAL")).toBeInTheDocument();
    expect(article.querySelector('[data-icon="octagon"]')).not.toBeNull();
    const time = within(article).getByText("18:16:36 UTC", { selector: "time" });
    expect(time).toHaveAttribute("dateTime", CRITICAL.t_utc);
  });

  it("labels warning and info messages in text too", () => {
    const { rerender } = render(<MediumMessage message={{ ...CRITICAL, severity: "warning" }} />);
    expect(screen.getByText("WARNING")).toBeInTheDocument();
    rerender(<MediumMessage message={{ ...CRITICAL, severity: "info" }} />);
    expect(screen.getByText("INFO")).toBeInTheDocument();
  });

  it("keeps the What / Why / Action lines and the text unchanged", () => {
    render(<MediumMessage message={CRITICAL} />);
    const text = document.querySelector('[data-role="message-text"]');
    expect(text?.textContent).toBe(CRITICAL.text);
    expect(text?.className).toContain("whitespace-pre-line");
    expect(screen.getByText("Why:")).toHaveClass("font-semibold");
    expect(within(text as HTMLElement).getByText("1.26")).toHaveClass("num");
  });

  it("shows a rule-based badge for the fallback, with its reason", () => {
    render(<MediumMessage message={CRITICAL} fallbackReason="llm_timeout" />);
    const badge = screen.getByRole("button", { name: "Source: rule-based fallback" });
    expect(badge).toHaveTextContent("rule-based");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Reason: llm timeout");
  });

  it("shows an LLM badge when the header says llm", () => {
    render(<MediumMessage message={CRITICAL} source="llm" />);
    expect(screen.getByRole("button", { name: "Source: LLM" })).toHaveTextContent("LLM");
    expect(screen.getByRole("article")).toHaveAttribute("data-source", "llm");
  });

  it("shows one chip per cited tool that expands to the tool's values", () => {
    render(<MediumMessage message={CRITICAL} />);
    const chips = within(screen.getByRole("list", { name: "Cited tools" })).getAllByRole("button");
    expect(chips).toHaveLength(2);
    expect(chips[0]).toHaveTextContent("get_replay_state @ 18:16:36 UTC");
    expect(chips[1]).toHaveTextContent("assess_slip");

    const slip = chips[1]!;
    expect(slip).toHaveAttribute("aria-expanded", "false");
    const panel = document.getElementById(slip.getAttribute("aria-controls") ?? "");
    expect(panel).not.toBeVisible();

    fireEvent.click(slip);
    expect(slip).toHaveAttribute("aria-expanded", "true");
    const values = screen.getByRole("region", { name: "Values from assess_slip" });
    expect(values).toBeVisible();
    expect(within(values).getByText("ts_max")).toBeInTheDocument();
    expect(within(values).getByText("0.8235")).toHaveClass("num");
    expect(within(values).getByText("6,817.4")).toHaveClass("num");

    fireEvent.click(slip);
    expect(slip).toHaveAttribute("aria-expanded", "false");
    expect(panel).not.toBeVisible();
  });

  it("says so when no tool was cited", () => {
    render(<MediumMessage message={{ ...CRITICAL, citations: [] }} />);
    expect(screen.getByText("No tool cited.")).toBeInTheDocument();
  });

  it("formats cited values as returned, without -0", () => {
    expect(formatCitedValue(1.26)).toBe("1.26");
    expect(formatCitedValue(-0.00001)).toBe("0");
    expect(formatCitedValue(Number.NaN)).toBe("—");
  });
});
