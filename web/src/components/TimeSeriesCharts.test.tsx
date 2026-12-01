import { render, waitFor } from "@testing-library/react";
import type { Config, Data, Layout, LayoutUpdate, Shape } from "plotly.js-dist-min";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { KeyMoment, QualityTier, SeismicEvent, TelemetryFrame } from "../api/types";
import { toPlotlyUtc } from "../charts/plotlyUtc";
import { CURSOR_SHAPE_INDEX, NO_TELEMETRY_LABEL, VEIL_SHAPE_INDEX } from "../charts/timeSeriesFigure";
import { prepareEvents, prepareFrames } from "../replay/visible";
import { COLOR_TOKENS } from "../theme/tokens";
import { TimeSeriesCharts } from "./TimeSeriesCharts";

const plotly = vi.hoisted(() => ({
  react: vi.fn<
    (el: HTMLElement, data: Data[], layout?: Partial<Layout>, config?: Partial<Config>) => Promise<HTMLElement>
  >((el) => Promise.resolve(el)),
  relayout: vi.fn<(el: HTMLElement, update: LayoutUpdate) => Promise<HTMLElement>>((el) =>
    Promise.resolve(el),
  ),
  purge: vi.fn<(el: HTMLElement) => void>(),
  Plots: { resize: vi.fn<(el: HTMLElement) => void>() },
}));
vi.mock("plotly.js-dist-min", () => ({ default: plotly }));

const MIN = 60_000;
const HOUR = 60 * MIN;
const T_START = Date.UTC(2022, 3, 21, 11, 30, 0);
const T_TELEMETRY_END = T_START + 5 * HOUR;
const T_END = T_START + 12 * HOUR;
const iso = (ms: number) => new Date(ms).toISOString();

function frame(tMs: number, pTreatPsi: number | null, qSlurryBpm: number): TelemetryFrame {
  return {
    p_line_psi: null,
    p_treat_psi: pTreatPsi,
    post_telemetry: false,
    q_slurry_bpm: qSlurryBpm,
    t_utc: iso(tMs),
    temp_f: null,
    v_inj_bbl: 0,
  };
}

function event(originMs: number, quality: QualityTier): SeismicEvent {
  return {
    cluster_id: null,
    depth_tvd_ft: 8_500,
    error_ft: 30,
    location_method: "test",
    mw: 0.2,
    origin_utc: iso(originMs),
    quality,
    x_ft: 0,
    y_ft: 0,
  };
}

const FRAMES = prepareFrames([
  frame(T_START, 5_000, 30),
  frame(T_START + HOUR, null, 30), // a gap in the pressure record
  frame(T_TELEMETRY_END, 4_000, 0),
]);
const EVENTS = prepareEvents([
  event(T_START + 10 * MIN, "verified"),
  event(T_START + 11 * MIN, "low_confidence"),
  event(T_START + 6 * HOUR, "low_confidence"),
]);
const KEY_MOMENTS: KeyMoment[] = [
  { kind: "shut_in", label: "Shut-in (pumps stopped)", t_utc: iso(T_START + 4.5 * HOUR) },
];

interface TraceView {
  type?: string;
  yaxis?: string;
  y?: unknown[];
  line?: { color?: string };
  marker?: { color?: string };
}

function charts(tMs: number) {
  return (
    <TimeSeriesCharts
      frames={FRAMES}
      events={EVENTS}
      tMs={tMs}
      tStartMs={T_START}
      tEndMs={T_END}
      keyMoments={KEY_MOMENTS}
    />
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("TimeSeriesCharts", () => {
  it("draws pressure, rate and the stacked event rate on three rows with a cursor shape", async () => {
    render(charts(T_START + 2 * HOUR));

    await waitFor(() => expect(plotly.react).toHaveBeenCalledTimes(1));
    const [, data, layout, config] = plotly.react.mock.calls[0];
    const traces = data as unknown as TraceView[];

    expect(traces.map((t) => [t.type, t.yaxis])).toEqual([
      ["scatter", "y"],
      ["scatter", "y2"],
      ["bar", "y3"],
      ["bar", "y3"],
    ]);
    expect(traces[0].line?.color).toBe(COLOR_TOKENS["--pressure"]);
    expect(traces[0].y).toEqual([5_000, null, 4_000]); // missing pressure stays missing
    expect(traces[1].line?.color).toBe(COLOR_TOKENS["--rate"]);
    expect(traces[2].marker?.color).toBe(COLOR_TOKENS["--ecto"]);
    expect(traces[3].marker?.color).toBe(COLOR_TOKENS["--ecto-dim"]);
    const sum = (values: unknown[] | undefined) =>
      (values ?? []).reduce<number>((acc, v) => acc + (typeof v === "number" ? v : 0), 0);
    expect(sum(traces[2].y)).toBe(1);
    expect(sum(traces[3].y)).toBe(2);

    const shapes = (layout?.shapes ?? []) as Partial<Shape>[];
    expect(shapes[CURSOR_SHAPE_INDEX]).toMatchObject({ type: "line", xref: "x", yref: "paper" });
    expect(layout?.annotations).toContainEqual(
      expect.objectContaining({ text: NO_TELEMETRY_LABEL }),
    );
    expect(config).toMatchObject({ displaylogo: false, showSendToCloud: false });

    await waitFor(() =>
      expect(plotly.relayout).toHaveBeenLastCalledWith(
        expect.anything(),
        expect.objectContaining({
          [`shapes[${CURSOR_SHAPE_INDEX}].x0`]: toPlotlyUtc(T_START + 2 * HOUR),
          [`shapes[${CURSOR_SHAPE_INDEX}].visible`]: true,
          [`shapes[${VEIL_SHAPE_INDEX}].x0`]: toPlotlyUtc(T_START + 2 * HOUR),
        }),
      ),
    );
  });

  it("moves the cursor with relayout only and ends on the latest clock value", async () => {
    const { rerender } = render(charts(T_START + HOUR));
    await waitFor(() => expect(plotly.relayout).toHaveBeenCalled());
    plotly.react.mockClear();
    plotly.relayout.mockClear();

    rerender(charts(T_START + HOUR + 1_000));
    rerender(charts(T_START + HOUR + 2_000));
    rerender(charts(T_START + HOUR + 3_000));

    await waitFor(() =>
      expect(plotly.relayout).toHaveBeenLastCalledWith(
        expect.anything(),
        expect.objectContaining({
          [`shapes[${CURSOR_SHAPE_INDEX}].x0`]: toPlotlyUtc(T_START + HOUR + 3_000),
        }),
      ),
    );
    // Throttled: three clock changes inside one interval do not mean three relayouts.
    expect(plotly.relayout.mock.calls.length).toBeLessThanOrEqual(2);
    expect(plotly.react).not.toHaveBeenCalled();
  });

  it("names the series, units and time zone for assistive technology", () => {
    const { container } = render(charts(T_START));
    expect(container.querySelector("figcaption")).toHaveTextContent(
      /Treating pressure in psi, slurry rate in bpm and located events per 5 min .* UTC time axis/,
    );
  });
});
