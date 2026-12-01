import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SPEEDS, type Speed } from "@/replay/clock";

import { ReplayControls, type ReplayControlsProps } from "./ReplayControls";

// Stage 3 replay window and shut-in (demo bundle values).
const T_START_MS = Date.parse("2022-04-21T11:48:22Z");
const T_END_MS = Date.parse("2022-04-24T14:51:25Z");
const SHUT_IN_MS = Date.parse("2022-04-21T16:16:17Z");

function renderControls(overrides: Partial<ReplayControlsProps> = {}) {
  const props: ReplayControlsProps = {
    playing: false,
    speed: 60,
    onToggle: vi.fn(),
    onSpeedChange: vi.fn(),
    tMs: SHUT_IN_MS - 15 * 60_000,
    tStartMs: T_START_MS,
    tEndMs: T_END_MS,
    shutInMs: SHUT_IN_MS,
    ...overrides,
  };
  render(<ReplayControls {...props} />);
  return props;
}

describe("ReplayControls", () => {
  it("toggles play/pause through onToggle and labels the current action", () => {
    const props = renderControls({ playing: false });
    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(props.onToggle).toHaveBeenCalledTimes(1);

    renderControls({ playing: true });
    expect(screen.getByRole("button", { name: "Pause" })).toBeInTheDocument();
  });

  it("offers Restart at the end of the window", () => {
    renderControls({ tMs: T_END_MS });
    expect(screen.getByRole("button", { name: "Restart" })).toBeEnabled();
  });

  it("shows every speed with aria-pressed and reports the chosen one", () => {
    const props = renderControls({ speed: 60 });
    const group = screen.getByRole("group", { name: "Replay speed" });
    const buttons = within(group).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual(SPEEDS.map((s) => `${s}\u00d7`));
    for (const button of buttons) {
      const pressed = button.textContent === "60\u00d7";
      expect(button).toHaveAttribute("aria-pressed", String(pressed));
    }

    fireEvent.click(within(group).getByRole("button", { name: "300\u00d7" }));
    expect(props.onSpeedChange).toHaveBeenCalledWith(300 satisfies Speed);
  });

  it("shows the UTC replay time and the offset before shut-in", () => {
    renderControls({ tMs: SHUT_IN_MS - 15 * 60_000 });
    const time = screen.getByText("16:01:17");
    expect(time.tagName).toBe("TIME");
    expect(time).toHaveAttribute("datetime", "2022-04-21T16:01:17.000Z");
    expect(screen.getByText("T\u221200:15:00")).toBeInTheDocument();
    expect(screen.getByText("before shut-in")).toBeInTheDocument();
  });

  it("shows the offset after shut-in, with hours past 24", () => {
    renderControls({ tMs: SHUT_IN_MS + (70 * 3600 + 23 * 60 + 45) * 1000 });
    expect(screen.getByText("T+70:23:45")).toBeInTheDocument();
    expect(screen.getByText("after shut-in")).toBeInTheDocument();
  });
});
