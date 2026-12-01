import { act, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MetricCard } from "./MetricCard";

describe("MetricCard", () => {
  it("shows the label, a monospace value and a muted unit", () => {
    render(<MetricCard label="Treating pressure" value={6817.4} unit="psi" />);

    const card = screen.getByRole("group", { name: "Treating pressure" });
    const value = within(card).getByText("6,817");
    expect(value).toHaveClass("num");
    expect(within(card).getByText("psi")).toHaveClass("text-text-muted");
    expect(card).toHaveAttribute("data-missing", "false");
  });

  it("uses the requested decimals for the value and the signed delta", () => {
    render(<MetricCard label="Slurry rate" value={35.66} unit="bpm" decimals={1} delta={-2.04} />);

    const card = screen.getByRole("group", { name: "Slurry rate" });
    expect(within(card).getByText("35.7")).toBeInTheDocument();
    expect(card).toHaveTextContent("change -2.0 bpm");
  });

  it("shows a positive delta with a plus sign", () => {
    render(<MetricCard label="Volume" value={4261} unit="bbl" delta={120} />);
    expect(screen.getByRole("group", { name: "Volume" })).toHaveTextContent("+120 bbl");
  });

  it("shows '—' and 'no telemetry' for a null pressure, with no unit and no delta", () => {
    render(<MetricCard label="Treating pressure" value={null} unit="psi" delta={15} />);

    const card = screen.getByRole("group", { name: "Treating pressure" });
    expect(card).toHaveAttribute("data-missing", "true");
    expect(within(card).getByText("—")).toBeInTheDocument();
    expect(within(card).getByText("no telemetry")).toBeInTheDocument();
    expect(within(card).queryByText("psi")).toBeNull();
    expect(card).not.toHaveTextContent("change");
    expect(card).not.toHaveTextContent(/\d/);
  });

  it("accepts a custom missing label", () => {
    render(<MetricCard label="Max magnitude" value={null} unit="Mw" missingLabel="no events" />);
    expect(screen.getByText("no events")).toBeInTheDocument();
  });

  it("writes a unit-first value when asked (Mw 1.26)", () => {
    render(<MetricCard label="Max magnitude" value={1.26} unit="Mw" decimals={2} unitPlacement="before" />);
    const card = screen.getByRole("group", { name: "Max magnitude" });
    const unit = within(card).getByText("Mw");
    const value = within(card).getByText("1.26");
    expect(unit.compareDocumentPosition(value) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("exposes the source as an accessible tooltip", () => {
    render(
      <MetricCard label="Treating pressure" value={6817} unit="psi" source="GDR 1379 · get_replay_state" />,
    );

    const trigger = screen.getByRole("button", { name: "Source of Treating pressure" });
    const tooltip = screen.getByRole("tooltip");
    expect(trigger).toHaveAttribute("aria-describedby", tooltip.id);
    expect(tooltip).toHaveTextContent("Source: GDR 1379 · get_replay_state");

    act(() => trigger.focus());
    expect(tooltip).toHaveAttribute("data-open", "true");
  });

  it("renders no source button when there is no source", () => {
    render(<MetricCard label="Treating pressure" value={6817} unit="psi" />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});
