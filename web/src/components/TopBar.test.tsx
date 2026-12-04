import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { TopBar, type EnabledMode, type ModeIds } from "./TopBar";

const MODE_IDS: Record<EnabledMode, ModeIds> = {
  live: { tabId: "tab-live", panelId: "panel-live" },
  forecast: { tabId: "tab-forecast", panelId: "panel-forecast" },
  debrief: { tabId: "tab-debrief", panelId: "panel-debrief" },
};

/** The top bar with its mode held in state, as the app shell holds it. */
function Harness({ onModeChange }: { onModeChange: (mode: EnabledMode) => void }) {
  const [mode, setMode] = useState<EnabledMode>("live");
  return (
    <TopBar
      stages={null}
      stage={3}
      onStageChange={() => {}}
      tMs={null}
      trafficLight={null}
      onOpenProvenance={() => {}}
      mode={mode}
      onModeChange={(next) => {
        onModeChange(next);
        setMode(next);
      }}
      modeIds={MODE_IDS}
    />
  );
}

function setup() {
  const onModeChange = vi.fn();
  render(<Harness onModeChange={onModeChange} />);
  const tabs = within(screen.getByRole("tablist", { name: "Mode" }));
  return {
    onModeChange,
    live: tabs.getByRole("tab", { name: "LIVE" }),
    forecast: tabs.getByRole("tab", { name: "FORECAST" }),
    debrief: tabs.getByRole("tab", { name: "DEBRIEF" }),
  };
}

describe("TopBar mode tabs", () => {
  it("makes LIVE, FORECAST and DEBRIEF selectable tabs", () => {
    const { live, forecast, debrief, onModeChange } = setup();

    expect(live).toHaveAttribute("aria-selected", "true");
    expect(live).toHaveAttribute("id", "tab-live");
    expect(live).toHaveAttribute("aria-controls", "panel-live");
    expect(live).toHaveAttribute("tabindex", "0");

    expect(forecast).toHaveAttribute("aria-selected", "false");
    expect(forecast).toHaveAttribute("id", "tab-forecast");
    expect(forecast).toHaveAttribute("aria-controls", "panel-forecast");
    expect(forecast).not.toHaveAttribute("aria-disabled");
    expect(forecast).toHaveAttribute("tabindex", "-1");

    expect(debrief).not.toHaveAttribute("aria-disabled");
    expect(debrief).toHaveAttribute("aria-selected", "false");
    expect(debrief).toHaveAttribute("id", "tab-debrief");
    expect(debrief).toHaveAttribute("aria-controls", "panel-debrief");
    expect(debrief).toHaveAttribute("tabindex", "-1");

    fireEvent.click(forecast);
    expect(onModeChange).toHaveBeenLastCalledWith("forecast");
    expect(forecast).toHaveAttribute("aria-selected", "true");
    expect(forecast).toHaveAttribute("tabindex", "0");
    expect(live).toHaveAttribute("tabindex", "-1");

    fireEvent.click(debrief);
    expect(onModeChange).toHaveBeenLastCalledWith("debrief");
    expect(debrief).toHaveAttribute("aria-selected", "true");
    expect(forecast).toHaveAttribute("aria-selected", "false");
  });

  it("moves and selects with the arrow keys, Home and End", () => {
    const { live, forecast, debrief, onModeChange } = setup();
    live.focus();

    fireEvent.keyDown(live, { key: "ArrowRight" });
    expect(forecast).toHaveFocus();
    expect(forecast).toHaveAttribute("aria-selected", "true");
    expect(onModeChange).toHaveBeenLastCalledWith("forecast");

    onModeChange.mockClear();
    fireEvent.keyDown(forecast, { key: "ArrowRight" });
    expect(debrief).toHaveFocus();
    expect(onModeChange).toHaveBeenLastCalledWith("debrief");
    expect(debrief).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(debrief, { key: "ArrowRight" });
    expect(live).toHaveFocus();
    expect(live).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(live, { key: "ArrowLeft" });
    expect(debrief).toHaveFocus();
    expect(debrief).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(debrief, { key: "Home" });
    expect(live).toHaveFocus();
    expect(live).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(live, { key: "End" });
    expect(debrief).toHaveFocus();
    fireEvent.keyDown(debrief, { key: "ArrowLeft" });
    expect(forecast).toHaveFocus();
    expect(forecast).toHaveAttribute("aria-selected", "true");
  });
});
