import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { TrafficLightLevel, TrafficLightState } from "../api/types";
import { LOW_CONFIDENCE_FLAG, TRAINING_THRESHOLDS_LABEL, TrafficLight } from "./TrafficLight";

// Deliberately non-default thresholds: the component must show the values it is given.
function makeState(overrides: Partial<TrafficLightState> = {}): TrafficLightState {
  return {
    level: "yellow",
    thresholds: { yellow_mw: 0.45, red_mw: 0.95, window_minutes: 20, include_low_confidence: true },
    triggering_event_utc: "2022-04-21T18:16:36Z",
    triggering_tier: "verified",
    window_mw_max: 0.72,
    ...overrides,
  };
}

function setReducedMotion(matches: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (query: string) =>
      ({
        matches,
        media: query,
        onchange: null,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => true,
      }) as unknown as MediaQueryList,
  });
}

afterEach(() => {
  Reflect.deleteProperty(window, "matchMedia");
});

function thresholdsTrigger() {
  return screen.getByRole("button", { name: new RegExp(TRAINING_THRESHOLDS_LABEL) });
}

describe("TrafficLight", () => {
  it.each<[TrafficLightLevel, string, string]>([
    ["green", "GREEN", "circle"],
    ["yellow", "YELLOW", "triangle"],
    ["red", "RED", "octagon"],
  ])("shows %s as colour + its own icon shape + text", (level, text, icon) => {
    const { container } = render(<TrafficLight state={makeState({ level })} />);

    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent(`Traffic light: ${text}`);
    expect(within(status).getByText(text)).toHaveClass(`text-tl-${level}`);
    expect(container.querySelector(`svg[data-icon="${icon}"]`)).not.toBeNull();
    expect(container.firstElementChild).toHaveAttribute("data-level", level);
  });

  it("always shows the training-thresholds label, with a tooltip of the thresholds from the state", () => {
    render(<TrafficLight state={makeState()} source="get_replay_state" />);

    const trigger = thresholdsTrigger();
    expect(trigger).toBeVisible();
    const tooltip = screen.getByRole("tooltip");
    expect(trigger).toHaveAttribute("aria-describedby", tooltip.id);
    expect(tooltip).toHaveTextContent(/not regulatory/i);
    expect(tooltip).toHaveTextContent("Mw < 0.45");
    expect(tooltip).toHaveTextContent("Mw ≥ 0.45");
    expect(tooltip).toHaveTextContent("Mw ≥ 0.95");
    expect(tooltip).toHaveTextContent("trailing 20 min");
    expect(tooltip).toHaveTextContent("counted (flagged)");
    expect(tooltip).toHaveTextContent("Mw 0.72");
    expect(tooltip).toHaveTextContent("18:16:36 UTC, verified");
    expect(tooltip).toHaveTextContent("Source: get_replay_state");
  });

  it("opens the tooltip on focus and hover, and closes it on Escape", () => {
    render(<TrafficLight state={makeState()} />);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveAttribute("data-open", "false");

    act(() => thresholdsTrigger().focus());
    expect(tooltip).toHaveAttribute("data-open", "true");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(tooltip).toHaveAttribute("data-open", "false");

    act(() => thresholdsTrigger().blur());
    fireEvent.mouseEnter(thresholdsTrigger());
    expect(tooltip).toHaveAttribute("data-open", "true");
  });

  it("flags a low-confidence triggering event in text, inside the live region", () => {
    render(<TrafficLight state={makeState({ level: "red", triggering_tier: "low_confidence" })} />);

    expect(screen.getByRole("status")).toHaveTextContent(LOW_CONFIDENCE_FLAG);
    expect(screen.getByRole("tooltip")).toHaveTextContent("low-confidence (location and Mw approximate)");
  });

  it("shows no low-confidence flag for a verified trigger", () => {
    render(<TrafficLight state={makeState({ triggering_tier: "verified" })} />);
    expect(screen.queryByText(LOW_CONFIDENCE_FLAG)).toBeNull();
  });

  it("shows a neutral no-data state, still labelled as training thresholds", () => {
    const { container } = render(<TrafficLight state={null} />);

    expect(screen.getByRole("status")).toHaveTextContent("Traffic light: NO DATA");
    expect(container.querySelector('svg[data-icon="none"]')).not.toBeNull();
    expect(thresholdsTrigger()).toBeVisible();
    expect(screen.getByRole("tooltip")).toHaveTextContent(/No traffic-light state yet/);
  });

  it("glows on red only when motion is allowed", () => {
    setReducedMotion(false);
    const { container, unmount } = render(<TrafficLight state={makeState({ level: "red" })} />);
    expect(container.firstElementChild).toHaveAttribute("data-glow", "on");
    expect(container.querySelector(".animate-pulse")).not.toBeNull();
    unmount();

    setReducedMotion(true);
    const reduced = render(<TrafficLight state={makeState({ level: "red" })} />);
    expect(reduced.container.firstElementChild).toHaveAttribute("data-glow", "off");
    expect(reduced.container.querySelector(".animate-pulse")).toBeNull();
  });

  it("keeps the label and the level in compact mode", () => {
    render(<TrafficLight state={makeState({ level: "green" })} compact />);
    expect(screen.getByRole("status")).toHaveTextContent("GREEN");
    expect(thresholdsTrigger()).toBeVisible();
    // The visible window summary is panel-only (the tooltip keeps the window maximum).
    expect(screen.queryByText(/\(trailing/)).toBeNull();
  });
});
