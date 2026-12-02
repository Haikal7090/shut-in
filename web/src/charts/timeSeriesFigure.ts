/**
 * Plotly figure for the synced time-series charts (Requirements 4.2, 4.6a).
 *
 * Three stacked rows share one UTC date axis: treating pressure (psi, `--pressure`), slurry rate
 * (bpm, `--rate`) and the event rate (located events per bin, verified `--ecto` stacked under
 * low-confidence `--ecto-dim`). Units are in the axis titles, in `--text-muted`.
 *
 * Choices (documented here because the component only wires them up):
 * - **View range.** A controlled `xRange` wins. Otherwise the charts open on a focus view, from
 *   the first frame to 4 h after the last telemetry frame (`FOCUS_TAIL_MS`): the pumping record
 *   plus the trailing seismicity of Requirement 4.6, without the multi-day catalogue tail that
 *   would squash the pumping part (Stage 3: about 9 h of a 75 h window). When the replay clock
 *   passes the focus end, the view widens to the full replay window so the cursor stays visible.
 * - **Past and future.** The traces always show the whole stage. A translucent veil from the
 *   replay clock to the right dims the part that has not happened yet, so the past reads bright.
 *   Only the 3D cloud hides future events (Requirement 4.2).
 * - **Post-telemetry region** (Requirement 4.6a). From the last `.FPA` frame to the window end
 *   the rows are shaded and labelled "no telemetry (.FPA ended)". The lines simply end there:
 *   no frames are synthesized, so missing pressure never looks like 0 psi. Gaps inside the record
 *   (`null` pressure) stay gaps (`connectgaps: false`).
 * - **Key moments.** Shut-in is a dotted line across all rows, labelled above the plot; the
 *   largest event is a dotted line on the event row with its core-made label. The scrubber shows
 *   the full set of key moments. A label whose moment lies near the right edge of the view
 *   (`isNearRightEdge`) is anchored on its right side, so it extends leftward from the line and
 *   is not clipped by the plot edge. The label text is the core's, unchanged.
 * - **Cursor.** The veil and the cursor line are shapes 0 and 1. `cursorLayoutPatch` moves them
 *   with a shapes-only `Plotly.relayout`; the layout itself keeps them hidden until the first
 *   patch.
 * - **UTC axis.** Inputs are UTC epoch ms, but every x value handed to Plotly (trace x, shape
 *   `x0`/`x1`, annotation `x`, axis range) is a timezone-free UTC string from `toPlotlyUtc`.
 *   Plotly would read epoch-ms numbers in the browser's local time zone.
 *
 * Pure: builds plain Plotly objects from the prepared bundle, no React, no DOM.
 */
import type { Annotation, Data, Layout, LayoutUpdate, Shape } from "plotly.js-dist-min";

import type { KeyMoment } from "../api/types";
import { parseUtcMs, type PreparedEvents, type PreparedFrames } from "../replay/visible";
import { COLOR_TOKENS } from "../theme/tokens";
import { mutedFont, themedAxis, themedLayout, withAlpha } from "./chartTheme";
import { binEventRate, binRangeLabel, formatBinWidth } from "./eventRate";
import { toPlotlyUtc } from "./plotlyUtc";

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;

/** The focus view ends this long after the last telemetry frame. */
export const FOCUS_TAIL_MS = 4 * HOUR_MS;

/** Label of the shaded region after the `.FPA` recording ends (Requirement 4.6a). */
export const NO_TELEMETRY_LABEL = "no telemetry (.FPA ended)";

/** Index of the future veil in `layout.shapes` (moved by `cursorLayoutPatch`). */
export const VEIL_SHAPE_INDEX = 0;
/** Index of the cursor line in `layout.shapes` (moved by `cursorLayoutPatch`). */
export const CURSOR_SHAPE_INDEX = 1;

/** Row domains (paper fractions), top to bottom. */
export const ROW_DOMAINS = {
  pressure: [0.7, 1],
  rate: [0.4, 0.64],
  events: [0, 0.3],
} as const;

export type TimeRange = readonly [number, number];

/**
 * A key-moment label is "near the right edge" when its moment lies in the last 40 % of the view
 * span. Sizing: the longest core label, "Largest event Mw 1.26 (low confidence)" (38 characters
 * of 10 px Inter, about 215 px with its shift and background), against the plot area of the
 * center column (half the viewport after the grid padding and gaps, minus the 2 px border and
 * the 72 px of side margins): about 585 px at 1366 px (215 / 585 ≈ 0.37) and 540 px at 1280 px
 * (≈ 0.40). At the 1024 px three-column minimum the plot is about 415 px and the label needs
 * ≈ 0.52 of the span, so a left-anchored label for a moment between ≈ 48 % and 60 % of the span
 * can run past the right edge. Staying at or below 0.5 also keeps a right-anchored label off the
 * left edge: it starts at 60 % of the span or later and needs at most 40 % (52 % at 1024 px).
 */
export const RIGHT_EDGE_LABEL_FRACTION = 0.4;

/**
 * True when `tMs` lies in the last `RIGHT_EDGE_LABEL_FRACTION` of `viewRange` (or after it), so
 * its label should extend leftward (`xanchor: "right"`). False for a non-finite time.
 */
export function isNearRightEdge(tMs: number, viewRange: TimeRange): boolean {
  const [v0, v1] = viewRange;
  return tMs >= v1 - RIGHT_EDGE_LABEL_FRACTION * (v1 - v0);
}

/** Time of the last telemetry frame (UTC epoch ms), or `null` for a bundle without telemetry. */
export function telemetryEndMs(frames: PreparedFrames): number | null {
  const n = frames.tMs.length;
  return n === 0 ? null : frames.tMs[n - 1];
}

function isValidRange(range: TimeRange | undefined): range is TimeRange {
  return (
    range !== undefined &&
    Number.isFinite(range[0]) &&
    Number.isFinite(range[1]) &&
    range[1] > range[0]
  );
}

export interface ViewRangeInput {
  readonly tStartMs: number;
  readonly tEndMs: number;
  readonly telemetryEndMs: number | null;
  /** Replay clock, UTC epoch ms. */
  readonly tMs: number;
  /** Controlled range; ignored unless finite with `xRange[1] > xRange[0]`. */
  readonly xRange?: TimeRange;
}

/** The x range of the charts (rules in the module docstring). Never empty. */
export function resolveViewRange({
  tStartMs,
  tEndMs,
  telemetryEndMs: tTelemetryEndMs,
  tMs,
  xRange,
}: ViewRangeInput): [number, number] {
  if (isValidRange(xRange)) {
    return [xRange[0], xRange[1]];
  }
  const focusEnd =
    tTelemetryEndMs === null ? tEndMs : Math.min(tEndMs, tTelemetryEndMs + FOCUS_TAIL_MS);
  const end = tMs > focusEnd ? tEndMs : focusEnd;
  if (end > tStartMs) {
    return [tStartMs, end];
  }
  // A zero-length window: give the axis half an hour on each side.
  return [tStartMs - 30 * MINUTE_MS, tStartMs + 30 * MINUTE_MS];
}

export interface TimeSeriesDataInput {
  readonly frames: PreparedFrames;
  readonly events: PreparedEvents;
  readonly tStartMs: number;
  readonly tEndMs: number;
  readonly binWidthMs: number;
}

/**
 * The four traces: treating pressure (row 1), slurry rate (row 2), and the event-rate bars of
 * verified and low-confidence events, stacked (row 3). Bins cover the replay window and any
 * bundle event before it.
 */
export function buildTimeSeriesData({
  frames,
  events,
  tStartMs,
  tEndMs,
  binWidthMs,
}: TimeSeriesDataInput): Data[] {
  const x = Array.from(frames.tMs, toPlotlyUtc);
  const nEvents = events.originMs.length;
  const t0 = nEvents > 0 ? Math.min(tStartMs, events.originMs[0]) : tStartMs;
  const t1 = nEvents > 0 ? Math.max(tEndMs, events.originMs[nEvents - 1]) : tEndMs;
  const hist = binEventRate(events, t0, Math.max(t0, t1), binWidthMs);
  const centers = hist.binStartMs.map((s) => toPlotlyUtc(s + binWidthMs / 2));
  const ranges = hist.binStartMs.map((s) => binRangeLabel(s, binWidthMs));
  const barWidth = binWidthMs * 0.9;

  return [
    {
      type: "scatter",
      mode: "lines",
      name: "Treating pressure",
      x,
      y: frames.frames.map((f) => f.p_treat_psi),
      xaxis: "x",
      yaxis: "y",
      line: { color: COLOR_TOKENS["--pressure"], width: 1.5 },
      connectgaps: false,
      showlegend: false,
      hovertemplate: "Treating %{y:,.0f} psi<extra></extra>",
    },
    {
      type: "scatter",
      mode: "lines",
      name: "Slurry rate",
      x,
      y: frames.frames.map((f) => f.q_slurry_bpm),
      xaxis: "x",
      yaxis: "y2",
      line: { color: COLOR_TOKENS["--rate"], width: 1.5 },
      connectgaps: false,
      showlegend: false,
      hovertemplate: "Slurry %{y:.1f} bpm<extra></extra>",
    },
    {
      type: "bar",
      name: "Verified (L2)",
      x: centers,
      y: [...hist.verified],
      width: barWidth,
      xaxis: "x",
      yaxis: "y3",
      marker: { color: COLOR_TOKENS["--ecto"] },
      customdata: ranges,
      hovertemplate: "Verified %{y} · %{customdata}<extra></extra>",
    },
    {
      type: "bar",
      name: "Low confidence (Bootstrap)",
      x: centers,
      y: [...hist.lowConfidence],
      width: barWidth,
      xaxis: "x",
      yaxis: "y3",
      marker: { color: COLOR_TOKENS["--ecto-dim"] },
      customdata: ranges,
      hovertemplate: "Low confidence %{y} · %{customdata}<extra></extra>",
    },
  ];
}

function momentMs(moments: readonly KeyMoment[] | undefined, kind: KeyMoment["kind"]) {
  const moment = moments?.find((m) => m.kind === kind);
  if (moment === undefined) {
    return null;
  }
  try {
    return { tMs: parseUtcMs(moment.t_utc), label: moment.label };
  } catch {
    return null; // A malformed key-moment time must not break the charts.
  }
}

function verticalLine(
  tMs: number,
  yref: Partial<Shape>["yref"],
  color: string,
  dash: "dot" | "dash",
  layer: "above" | "below",
): Partial<Shape> {
  const x = toPlotlyUtc(tMs);
  return {
    type: "line",
    xref: "x",
    yref,
    x0: x,
    x1: x,
    y0: 0,
    y1: 1,
    line: { color, width: 1, dash },
    layer,
  };
}

export interface TimeSeriesLayoutInput {
  readonly frames: PreparedFrames;
  readonly tStartMs: number;
  readonly tEndMs: number;
  readonly viewRange: TimeRange;
  readonly binWidthMs: number;
  readonly keyMoments?: readonly KeyMoment[];
}

/** Layout: three rows on one date axis, the cursor shapes (hidden), the post-telemetry region. */
export function buildTimeSeriesLayout({
  frames,
  tStartMs,
  tEndMs,
  viewRange,
  binWidthMs,
  keyMoments,
}: TimeSeriesLayoutInput): Partial<Layout> {
  const [v0, v1] = viewRange;
  const muted = COLOR_TOKENS["--text-muted"];
  const shapes: Partial<Shape>[] = [
    {
      // VEIL_SHAPE_INDEX: dims the future, from the cursor to the right edge.
      type: "rect",
      xref: "x",
      yref: "paper",
      x0: toPlotlyUtc(v0),
      x1: toPlotlyUtc(Math.max(tEndMs, v1)),
      y0: 0,
      y1: 1,
      fillcolor: COLOR_TOKENS["--bg"],
      opacity: 0.5,
      line: { width: 0 },
      layer: "above",
      visible: false,
    },
    {
      // CURSOR_SHAPE_INDEX: the replay clock, across all rows.
      type: "line",
      xref: "x",
      yref: "paper",
      x0: toPlotlyUtc(v0),
      x1: toPlotlyUtc(v0),
      y0: 0,
      y1: 1,
      line: { color: COLOR_TOKENS["--text"], width: 1.25 },
      layer: "above",
      visible: false,
    },
  ];
  const annotations: Partial<Annotation>[] = [];

  const tTelemetryEnd = telemetryEndMs(frames);
  const regionStart = tTelemetryEnd ?? tStartMs;
  if (regionStart < tEndMs) {
    shapes.push(
      {
        type: "rect",
        xref: "x",
        yref: "paper",
        x0: toPlotlyUtc(regionStart),
        x1: toPlotlyUtc(tEndMs),
        y0: 0,
        y1: 1,
        fillcolor: COLOR_TOKENS["--surface-2"],
        line: { width: 0 },
        layer: "below",
      },
      verticalLine(regionStart, "paper", muted, "dash", "below"),
    );
    annotations.push({
      xref: "x",
      yref: "paper",
      x: toPlotlyUtc(regionStart),
      y: 1,
      xanchor: "left",
      yanchor: "top",
      xshift: 4,
      yshift: -2,
      align: "left",
      showarrow: false,
      text: tTelemetryEnd === null ? "no telemetry" : NO_TELEMETRY_LABEL,
      font: mutedFont(10),
    });
  }

  const shutIn = momentMs(keyMoments, "shut_in");
  if (shutIn !== null) {
    shapes.push(verticalLine(shutIn.tMs, "paper", muted, "dot", "below"));
    annotations.push({
      xref: "x",
      yref: "paper",
      x: toPlotlyUtc(shutIn.tMs),
      y: 1,
      // Centered, half the label would pass the right edge; anchor it there on its right side.
      xanchor: isNearRightEdge(shutIn.tMs, viewRange) ? "right" : "center",
      yanchor: "bottom",
      yshift: 2,
      showarrow: false,
      text: shutIn.label,
      font: mutedFont(10),
    });
  }

  const largest = momentMs(keyMoments, "largest_event");
  if (largest !== null) {
    shapes.push(verticalLine(largest.tMs, "y3 domain", muted, "dot", "above"));
    // Right of the line by default; left of it near the right edge (same 3 px gap).
    const leftOfLine = isNearRightEdge(largest.tMs, viewRange);
    annotations.push({
      xref: "x",
      yref: "y3 domain",
      x: toPlotlyUtc(largest.tMs),
      y: 1,
      xanchor: leftOfLine ? "right" : "left",
      yanchor: "top",
      xshift: leftOfLine ? -3 : 3,
      showarrow: false,
      text: largest.label,
      font: mutedFont(10),
      bgcolor: withAlpha(COLOR_TOKENS["--surface"], 0.75),
    });
  }

  const axisTitle = (text: string) => ({ text, font: mutedFont(10), standoff: 6 });

  return {
    ...themedLayout(),
    // Keeps a user zoom across re-renders until the view range itself changes.
    uirevision: `${v0}:${v1}`,
    margin: { l: 60, r: 12, t: 22, b: 40, pad: 0 },
    hovermode: "x unified",
    hoversubplots: "axis",
    dragmode: "zoom",
    showlegend: true,
    legend: {
      orientation: "h",
      x: 1,
      xanchor: "right",
      y: ROW_DOMAINS.events[1],
      yanchor: "bottom",
      font: mutedFont(10),
      bgcolor: "rgba(0, 0, 0, 0)",
    },
    barmode: "stack",
    xaxis: themedAxis({
      type: "date",
      range: [toPlotlyUtc(v0), toPlotlyUtc(v1)],
      domain: [0, 1],
      anchor: "y3",
      hoverformat: "%Y-%m-%d %H:%M:%S UTC",
      title: { text: "Time (UTC)", font: mutedFont(10), standoff: 4 },
    }),
    yaxis: themedAxis({
      domain: [...ROW_DOMAINS.pressure],
      anchor: "x",
      rangemode: "tozero",
      fixedrange: true,
      tickformat: ",.0f",
      title: axisTitle("Treating (psi)"),
    }),
    yaxis2: themedAxis({
      domain: [...ROW_DOMAINS.rate],
      anchor: "x",
      rangemode: "tozero",
      fixedrange: true,
      title: axisTitle("Slurry (bpm)"),
    }),
    yaxis3: themedAxis({
      domain: [...ROW_DOMAINS.events],
      anchor: "x",
      rangemode: "tozero",
      fixedrange: true,
      tickformat: ",d",
      title: axisTitle(`Events / ${formatBinWidth(binWidthMs)}`),
    }),
    shapes,
    annotations,
  };
}

/**
 * Shapes-only `Plotly.relayout` update that moves the veil and the cursor to `tMs` and shows
 * them. A non-finite `tMs` hides both.
 */
export function cursorLayoutPatch(tMs: number): LayoutUpdate {
  // shapes[0] is VEIL_SHAPE_INDEX and shapes[1] is CURSOR_SHAPE_INDEX (checked by the tests).
  if (!Number.isFinite(tMs)) {
    return { "shapes[0].visible": false, "shapes[1].visible": false };
  }
  const x = toPlotlyUtc(tMs);
  return {
    "shapes[0].x0": x,
    "shapes[0].visible": true,
    "shapes[1].x0": x,
    "shapes[1].x1": x,
    "shapes[1].visible": true,
  };
}
