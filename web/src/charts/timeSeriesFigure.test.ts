import type { Shape } from "plotly.js-dist-min";
import { describe, expect, it } from "vitest";

import type { KeyMoment, SeismicEvent, TelemetryFrame } from "../api/types";
import { prepareEvents, prepareFrames } from "../replay/visible";
import { toPlotlyUtc } from "./plotlyUtc";
import {
  CURSOR_SHAPE_INDEX,
  FOCUS_TAIL_MS,
  NO_TELEMETRY_LABEL,
  RIGHT_EDGE_LABEL_FRACTION,
  VEIL_SHAPE_INDEX,
  buildTimeSeriesData,
  buildTimeSeriesLayout,
  cursorLayoutPatch,
  isNearRightEdge,
  resolveViewRange,
} from "./timeSeriesFigure";

const MIN = 60_000;
const HOUR = 60 * MIN;
const T_START = Date.UTC(2022, 3, 21, 11, 30, 0);
const T_TELEMETRY_END = T_START + 5 * HOUR;
const T_END = T_START + 75 * HOUR;

/** The UTC wall time of `ms` as `toISOString()` writes it, without the `Z`. */
const utcText = (ms: number) => new Date(ms).toISOString().slice(0, 23).replace("T", " ");
/** A timezone-free date string: no `Z` and no `±hh:mm` offset. */
const TZ_FREE = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}$/;

describe("toPlotlyUtc", () => {
  it("writes the UTC wall time without a time zone, whatever the machine time zone", () => {
    expect(toPlotlyUtc(T_START)).toBe("2022-04-21 11:30:00.000");
    expect(toPlotlyUtc(T_START + 1_234)).toBe("2022-04-21 11:30:01.234");
    expect(toPlotlyUtc(T_START)).toMatch(TZ_FREE);
    // Read back as UTC (append Z), the string is the same instant.
    expect(Date.parse(`${toPlotlyUtc(T_START + 1_234).replace(" ", "T")}Z`)).toBe(T_START + 1_234);
  });

  it("rejects a non-finite time", () => {
    expect(() => toPlotlyUtc(Number.NaN)).toThrow(RangeError);
  });
});

function frame(tMs: number): TelemetryFrame {
  return {
    p_line_psi: 4_000,
    p_treat_psi: 4_100,
    post_telemetry: false,
    q_slurry_bpm: 30,
    t_utc: new Date(tMs).toISOString(),
    temp_f: null,
    v_inj_bbl: 0,
  };
}

describe("resolveViewRange", () => {
  const base = { tStartMs: T_START, tEndMs: T_END, telemetryEndMs: T_TELEMETRY_END };

  it("opens on the pumping record plus 4 h, then widens once the clock passes it", () => {
    const focusEnd = T_TELEMETRY_END + FOCUS_TAIL_MS;
    expect(resolveViewRange({ ...base, tMs: T_START })).toEqual([T_START, focusEnd]);
    expect(resolveViewRange({ ...base, tMs: focusEnd })).toEqual([T_START, focusEnd]);
    expect(resolveViewRange({ ...base, tMs: focusEnd + 1 })).toEqual([T_START, T_END]);
  });

  it("uses a valid controlled range and ignores an invalid one", () => {
    const xRange = [T_START + HOUR, T_START + 2 * HOUR] as const;
    expect(resolveViewRange({ ...base, tMs: T_START, xRange })).toEqual([...xRange]);
    expect(
      resolveViewRange({ ...base, tMs: T_START, xRange: [T_START + HOUR, T_START + HOUR] }),
    ).toEqual([T_START, T_TELEMETRY_END + FOCUS_TAIL_MS]);
  });

  it("never exceeds the replay window and never returns an empty range", () => {
    const short = { tStartMs: T_START, tEndMs: T_START + HOUR, telemetryEndMs: T_START };
    expect(resolveViewRange({ ...short, tMs: T_START })).toEqual([T_START, T_START + HOUR]);
    const [a, b] = resolveViewRange({
      tStartMs: T_START,
      tEndMs: T_START,
      telemetryEndMs: null,
      tMs: T_START,
    });
    expect(b).toBeGreaterThan(a);
  });
});

describe("buildTimeSeriesLayout", () => {
  const frames = prepareFrames([frame(T_START), frame(T_TELEMETRY_END)]);
  const keyMoments: KeyMoment[] = [
    { kind: "shut_in", label: "Shut-in (pumps stopped)", t_utc: new Date(T_START + 4.5 * HOUR).toISOString() },
  ];
  const layout = buildTimeSeriesLayout({
    frames,
    tStartMs: T_START,
    tEndMs: T_END,
    viewRange: [T_START, T_TELEMETRY_END + FOCUS_TAIL_MS],
    binWidthMs: 5 * MIN,
    keyMoments,
  });

  it("keeps the veil and the cursor at fixed indices, hidden until the first patch", () => {
    const veil = layout.shapes?.[VEIL_SHAPE_INDEX];
    const cursor = layout.shapes?.[CURSOR_SHAPE_INDEX];
    expect(veil).toMatchObject({ type: "rect", yref: "paper", layer: "above", visible: false });
    expect(cursor).toMatchObject({ type: "line", yref: "paper", layer: "above", visible: false });
  });

  it("shades and labels the region after the last telemetry frame (Requirement 4.6a)", () => {
    expect(layout.shapes).toContainEqual(
      expect.objectContaining({
        type: "rect",
        x0: utcText(T_TELEMETRY_END),
        x1: utcText(T_END),
        layer: "below",
      }),
    );
    expect(layout.annotations).toContainEqual(
      expect.objectContaining({ text: NO_TELEMETRY_LABEL, x: utcText(T_TELEMETRY_END) }),
    );
  });

  it("puts units in the axis titles and the bin width on the event row", () => {
    expect(layout.yaxis?.title).toMatchObject({ text: "Treating (psi)" });
    expect(layout.yaxis2?.title).toMatchObject({ text: "Slurry (bpm)" });
    expect(layout.yaxis3?.title).toMatchObject({ text: "Events / 5 min" });
    expect(layout.xaxis).toMatchObject({
      type: "date",
      range: [utcText(T_START), utcText(T_TELEMETRY_END + FOCUS_TAIL_MS)],
    });
    expect(layout.transition).toEqual({ duration: 0 });
  });

  it("labels the shut-in key moment", () => {
    expect(layout.annotations).toContainEqual(
      expect.objectContaining({
        text: "Shut-in (pumps stopped)",
        x: utcText(T_START + 4.5 * HOUR),
        xanchor: "center", // mid-view: the default anchor
      }),
    );
  });

  it("gives Plotly only timezone-free UTC strings for shapes, annotations and the range", () => {
    const xs = [
      ...((layout.shapes ?? []) as Partial<Shape>[]).flatMap((s) => [s.x0, s.x1]),
      ...(layout.annotations ?? []).map((a) => a.x),
      ...((layout.xaxis?.range ?? []) as unknown[]),
    ];
    expect(xs.length).toBeGreaterThan(0);
    for (const x of xs) {
      expect(x).toMatch(TZ_FREE);
    }
  });
});

describe("key-moment labels near the right edge of the view", () => {
  const VIEW = [T_START, T_START + 10 * HOUR] as const;
  const LARGEST_LABEL = "Largest event Mw 1.26 (low confidence)";
  const SHUT_IN_LABEL = "Shut-in (pumps stopped)";

  function labels(tShutInMs: number, tLargestMs: number) {
    const keyMoments: KeyMoment[] = [
      { kind: "shut_in", label: SHUT_IN_LABEL, t_utc: new Date(tShutInMs).toISOString() },
      { kind: "largest_event", label: LARGEST_LABEL, t_utc: new Date(tLargestMs).toISOString() },
    ];
    const layout = buildTimeSeriesLayout({
      frames: prepareFrames([frame(T_START), frame(T_TELEMETRY_END)]),
      tStartMs: T_START,
      tEndMs: T_END,
      viewRange: VIEW,
      binWidthMs: 5 * MIN,
      keyMoments,
    });
    const byText = (text: string) => layout.annotations?.find((a) => a.text === text);
    return { shutIn: byText(SHUT_IN_LABEL), largest: byText(LARGEST_LABEL) };
  }

  it("counts the last RIGHT_EDGE_LABEL_FRACTION of the span (and beyond) as near the edge", () => {
    const edge = VIEW[1] - RIGHT_EDGE_LABEL_FRACTION * (VIEW[1] - VIEW[0]);
    expect(isNearRightEdge(edge, VIEW)).toBe(true);
    expect(isNearRightEdge(edge - 1, VIEW)).toBe(false);
    expect(isNearRightEdge(VIEW[1] + HOUR, VIEW)).toBe(true);
    expect(isNearRightEdge(VIEW[0], VIEW)).toBe(false);
    expect(isNearRightEdge(Number.NaN, VIEW)).toBe(false);
  });

  it("anchors a label near the right edge on its right side, so it extends leftward", () => {
    const t = T_START + 9.5 * HOUR; // 95 % of the view
    const { shutIn, largest } = labels(t, t);
    expect(largest).toMatchObject({ x: utcText(t), xanchor: "right", xshift: -3 });
    expect(shutIn).toMatchObject({ x: utcText(t), xanchor: "right" });
  });

  it("keeps the default anchors for a label in the middle of the view", () => {
    const t = T_START + 5 * HOUR; // 50 % of the view
    const { shutIn, largest } = labels(t, t);
    expect(largest).toMatchObject({ x: utcText(t), xanchor: "left", xshift: 3 });
    expect(shutIn).toMatchObject({ x: utcText(t), xanchor: "center" });
  });
});

describe("buildTimeSeriesData", () => {
  it("puts every trace x value on the axis as the UTC string of its instant", () => {
    const event: SeismicEvent = {
      cluster_id: null,
      depth_tvd_ft: 8_500,
      error_ft: 30,
      location_method: "test",
      mw: 0.2,
      origin_utc: new Date(T_START + 7 * MIN).toISOString(),
      quality: "verified",
      x_ft: 0,
      y_ft: 0,
    };
    const data = buildTimeSeriesData({
      frames: prepareFrames([frame(T_START), frame(T_START + 1_000)]),
      events: prepareEvents([event]),
      tStartMs: T_START,
      tEndMs: T_START + 9 * MIN,
      binWidthMs: 5 * MIN,
    }) as unknown as { x: unknown[] }[];

    expect(data[0].x).toEqual([utcText(T_START), utcText(T_START + 1_000)]);
    expect(data[1].x).toEqual(data[0].x);
    // 5 min bins from 11:30: centres at 11:32:30 and 11:37:30 UTC.
    const centres = [utcText(T_START + 2.5 * MIN), utcText(T_START + 7.5 * MIN)];
    expect(data[2].x).toEqual(centres);
    expect(data[3].x).toEqual(centres);
    for (const trace of data) {
      for (const x of trace.x) {
        expect(x).toMatch(TZ_FREE);
      }
    }
  });
});

describe("cursorLayoutPatch", () => {
  it("moves and shows the veil and the cursor, or hides both for a non-finite time", () => {
    expect(cursorLayoutPatch(T_START)).toEqual({
      [`shapes[${VEIL_SHAPE_INDEX}].x0`]: utcText(T_START),
      [`shapes[${VEIL_SHAPE_INDEX}].visible`]: true,
      [`shapes[${CURSOR_SHAPE_INDEX}].x0`]: utcText(T_START),
      [`shapes[${CURSOR_SHAPE_INDEX}].x1`]: utcText(T_START),
      [`shapes[${CURSOR_SHAPE_INDEX}].visible`]: true,
    });
    expect(cursorLayoutPatch(Number.NaN)).toEqual({
      [`shapes[${VEIL_SHAPE_INDEX}].visible`]: false,
      [`shapes[${CURSOR_SHAPE_INDEX}].visible`]: false,
    });
  });
});
