import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { KeyMoment } from "@/api/types";

import { Scrubber, type ScrubberProps } from "./Scrubber";

// Stage 3 replay window and key moments as the demo bundle serves them.
const T_START_MS = Date.parse("2022-04-21T11:48:22Z");
const T_END_MS = Date.parse("2022-04-24T14:51:25Z");
const SHUT_IN_MS = Date.parse("2022-04-21T16:16:17Z");
const TELEMETRY_END_MS = Date.parse("2022-04-21T16:45:00Z");
const HOUR_MS = 3_600_000;

const KEY_MOMENTS: KeyMoment[] = [
  { kind: "breakdown", t_utc: "2022-04-21T13:41:54Z", label: "Breakdown 6,660 psi @ 4.8 bpm" },
  {
    kind: "max_pressure",
    t_utc: "2022-04-21T13:58:40Z",
    label: "Max treating pressure 7,229 psi @ 15.3 bpm",
  },
  { kind: "shut_in", t_utc: "2022-04-21T16:16:17Z", label: "Shut-in (pumps stopped)" },
  {
    kind: "tl_change",
    t_utc: "2022-04-21T18:16:36.363152Z",
    label: "Traffic light green \u2192 red (training thresholds)",
  },
  {
    kind: "largest_event",
    t_utc: "2022-04-21T18:16:36.790790Z",
    label: "Largest event Mw 1.26 (low confidence)",
  },
];

function renderScrubber(overrides: Partial<ScrubberProps> = {}) {
  const props: ScrubberProps = {
    tMs: SHUT_IN_MS - 15 * 60_000,
    tStartMs: T_START_MS,
    tEndMs: T_END_MS,
    onSeek: vi.fn(),
    keyMoments: KEY_MOMENTS,
    telemetryEndMs: TELEMETRY_END_MS,
    ...overrides,
  };
  render(<Scrubber {...props} />);
  return { props, slider: screen.getByRole("slider", { name: "Replay time" }) };
}

describe("Scrubber", () => {
  it("calls onSeek with epoch ms on every slider input and reads the UTC time", () => {
    const { props, slider } = renderScrubber();
    expect(slider).toHaveAttribute("aria-valuetext", "2022-04-21 16:01:17 UTC");

    const target = SHUT_IN_MS + HOUR_MS;
    fireEvent.change(slider, { target: { value: String(target) } });
    expect(props.onSeek).toHaveBeenLastCalledWith(target);
  });

  it("steps with the keyboard: arrows 1 min, PageUp/PageDown 10 min, Home/End to the ends", () => {
    const tMs = SHUT_IN_MS - 15 * 60_000;
    const { props, slider } = renderScrubber({ tMs, focusRange: null });
    fireEvent.keyDown(slider, { key: "ArrowRight" });
    expect(props.onSeek).toHaveBeenLastCalledWith(tMs + 60_000);
    fireEvent.keyDown(slider, { key: "ArrowLeft" });
    expect(props.onSeek).toHaveBeenLastCalledWith(tMs - 60_000);
    fireEvent.keyDown(slider, { key: "PageDown" });
    expect(props.onSeek).toHaveBeenLastCalledWith(tMs - 600_000);
    fireEvent.keyDown(slider, { key: "PageUp" });
    expect(props.onSeek).toHaveBeenLastCalledWith(tMs + 600_000);
    fireEvent.keyDown(slider, { key: "Home" });
    expect(props.onSeek).toHaveBeenLastCalledWith(T_START_MS);
    fireEvent.keyDown(slider, { key: "End" });
    expect(props.onSeek).toHaveBeenLastCalledWith(T_END_MS);
  });

  it("opens on the job window (job moments ± 6 h) and can switch to the full window", () => {
    const { slider } = renderScrubber();
    const group = screen.getByRole("group", { name: "Timeline window" });
    const job = within(group).getByRole("button", { name: "Job \u00b16 h" });
    const full = within(group).getByRole("button", { name: "Full" });
    expect(job).toHaveAttribute("aria-pressed", "true");
    // Breakdown − 6 h is before the window start, so the job window starts with the window.
    expect(slider).toHaveAttribute("min", String(T_START_MS));
    expect(slider).toHaveAttribute("max", String(SHUT_IN_MS + 6 * HOUR_MS));

    fireEvent.click(full);
    expect(full).toHaveAttribute("aria-pressed", "true");
    expect(slider).toHaveAttribute("max", String(T_END_MS));
  });

  it("draws one marker per key moment with a distinct shape, and a click seeks to it", () => {
    const { props } = renderScrubber();
    const kinds = ["breakdown", "max_pressure", "shut_in", "tl_change", "largest_event"];
    const markers = kinds.map((kind) => {
      const marker = screen
        .getAllByRole("button")
        .find((b) => b.getAttribute("data-kind") === kind);
      expect(marker, kind).toBeDefined();
      return marker as HTMLElement;
    });
    const shapes = markers.map((m) => m.querySelector("svg path, svg rect")?.outerHTML);
    expect(new Set(shapes).size).toBe(kinds.length);

    const shutIn = screen.getByRole("button", { name: "Shut-in at 2022-04-21 16:16:17 UTC" });
    expect(shutIn).toHaveAccessibleDescription(/Shut-in \(pumps stopped\)/);
    fireEvent.click(shutIn);
    expect(props.onSeek).toHaveBeenLastCalledWith(SHUT_IN_MS);
  });

  it("seeks the Stage 3 largest-event marker to the next whole ms after its µs origin", () => {
    const { props } = renderScrubber();
    fireEvent.click(screen.getByRole("button", { name: /^Largest event at/ }));
    // `.790` is before the `.790790` origin on the backend; `.791` is the first ms at or after it.
    expect(props.onSeek).toHaveBeenLastCalledWith(Date.parse("2022-04-21T18:16:36.791Z"));
  });

  it.each([
    ["2022-04-21T18:16:36.790Z", "2022-04-21T18:16:36.790Z"],
    ["2022-04-21T18:16:36.790000Z", "2022-04-21T18:16:36.790Z"],
    ["2022-04-21T18:16:36.999500Z", "2022-04-21T18:16:37.000Z"],
  ])("a marker at %s seeks to %s and is labelled with its own time", (tUtc, seekIso) => {
    const { props } = renderScrubber({
      keyMoments: [{ kind: "largest_event", t_utc: tUtc, label: "Largest event Mw 1.26" }],
      focusRange: null,
    });
    fireEvent.click(screen.getByRole("button", { name: "Largest event at 2022-04-21 18:16:36 UTC" }));
    expect(props.onSeek).toHaveBeenCalledTimes(1);
    expect(props.onSeek).toHaveBeenLastCalledWith(Date.parse(seekIso));
  });

  it("clamps the seek of a sub-ms moment in the last ms of the window to the window end", () => {
    const { props } = renderScrubber({
      keyMoments: [
        {
          kind: "tl_change",
          t_utc: "2022-04-24T14:51:25.000400Z",
          label: "Traffic light green \u2192 yellow (training thresholds)",
        },
      ],
      focusRange: null,
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Traffic-light change at 2022-04-24 14:51:25 UTC" }),
    );
    expect(props.onSeek).toHaveBeenLastCalledWith(T_END_MS);
  });

  it("stacks coincident markers into separate lanes", () => {
    renderScrubber();
    const tl = screen.getByRole("button", { name: /^Traffic-light change at/ });
    const largest = screen.getByRole("button", { name: /^Largest event at/ });
    expect(tl.getAttribute("data-lane")).not.toBe(largest.getAttribute("data-lane"));
  });

  it("hatches the track after the end of telemetry and explains it in the legend", () => {
    renderScrubber();
    expect(screen.getByTestId("post-telemetry-region")).toBeInTheDocument();
    expect(screen.getByText("No telemetry (after the .FPA recording)")).toBeInTheDocument();
  });
});
