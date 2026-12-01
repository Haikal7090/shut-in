/**
 * Synced time-series charts below the 3D cloud (design-system.md "Layout"; Requirements 4.2, 4.6a).
 *
 * Treating pressure, slurry rate and event rate share one UTC time axis, with a cursor at the
 * replay clock. The figure itself (rows, colors, view range, post-telemetry region, past/future
 * veil) is built by `charts/timeSeriesFigure.ts`; this component wires it to the clock.
 *
 * Update cost per replay tick:
 * - The traces depend on the stage bundle and the bin width only, so `Plotly.react` runs on a
 *   stage change, on a view-range change (`xRange`, or the one switch to the full window when
 *   the clock passes the focus view) and on nothing else.
 * - The cursor moves with a shapes-only `Plotly.relayout`, throttled to one update per
 *   `CURSOR_UPDATE_INTERVAL_MS` (12.5 Hz) with a trailing update, so the cursor always ends on
 *   the final clock value after a scrub or a pause.
 *
 * Event-rate counts are a display aggregation of the bundle's located events
 * (`charts/eventRate.ts`), not an API value; all other numbers on the charts are bundle values
 * from the core.
 */
import { useCallback, useEffect, useMemo, useRef } from "react";

import type { KeyMoment } from "../api/types";
import { CHART_CONFIG } from "../charts/chartTheme";
import { chooseBinWidthMs, formatBinWidth } from "../charts/eventRate";
import {
  buildTimeSeriesData,
  buildTimeSeriesLayout,
  cursorLayoutPatch,
  resolveViewRange,
  telemetryEndMs,
  type TimeRange,
} from "../charts/timeSeriesFigure";
import type { PreparedEvents, PreparedFrames } from "../replay/visible";
import { PlotlyFigure, type PlotlyFigureHandle } from "./PlotlyFigure";

/** Minimum wall time between two cursor updates (12.5 Hz). */
export const CURSOR_UPDATE_INTERVAL_MS = 80;

export interface TimeSeriesChartsProps {
  frames: PreparedFrames;
  events: PreparedEvents;
  /** Replay clock, UTC epoch ms. */
  tMs: number;
  /** Replay window, UTC epoch ms (`prepared.tStartMs`, `prepared.tEndMs`). */
  tStartMs: number;
  tEndMs: number;
  /** Bundle key moments; shut-in and the largest event are marked. */
  keyMoments?: readonly KeyMoment[];
  /** Controlled x range (UTC epoch ms). Default: the focus view (see timeSeriesFigure.ts). */
  xRange?: TimeRange;
  /** Classes of the figure. It needs a definite height (default `h-80`). */
  className?: string;
}

interface CursorState {
  tMs: number;
  lastFlushAt: number;
  timer: ReturnType<typeof setTimeout> | null;
}

function utcTime(ms: number | null): string {
  return ms === null || !Number.isFinite(ms) ? "—" : `${new Date(ms).toISOString().slice(11, 19)} UTC`;
}

export function TimeSeriesCharts({
  frames,
  events,
  tMs,
  tStartMs,
  tEndMs,
  keyMoments,
  xRange,
  className = "h-80",
}: TimeSeriesChartsProps) {
  const tTelemetryEnd = telemetryEndMs(frames);
  const [v0, v1] = resolveViewRange({
    tStartMs,
    tEndMs,
    telemetryEndMs: tTelemetryEnd,
    tMs,
    xRange,
  });
  const binWidthMs = chooseBinWidthMs(v1 - v0);

  const data = useMemo(
    () => buildTimeSeriesData({ frames, events, tStartMs, tEndMs, binWidthMs }),
    [frames, events, tStartMs, tEndMs, binWidthMs],
  );
  const layout = useMemo(
    () =>
      buildTimeSeriesLayout({
        frames,
        tStartMs,
        tEndMs,
        viewRange: [v0, v1],
        binWidthMs,
        keyMoments,
      }),
    [frames, tStartMs, tEndMs, v0, v1, binWidthMs, keyMoments],
  );

  const figureRef = useRef<PlotlyFigureHandle>(null);
  const cursorRef = useRef<CursorState>({
    tMs,
    lastFlushAt: Number.NEGATIVE_INFINITY,
    timer: null,
  });

  const flushCursor = useCallback(() => {
    const cursor = cursorRef.current;
    if (cursor.timer !== null) {
      clearTimeout(cursor.timer);
      cursor.timer = null;
    }
    cursor.lastFlushAt = performance.now();
    figureRef.current?.relayout(cursorLayoutPatch(cursor.tMs));
  }, []);

  // Throttled cursor: at once when the last update is old enough, else one trailing update.
  useEffect(() => {
    const cursor = cursorRef.current;
    cursor.tMs = tMs;
    if (cursor.timer !== null) {
      return; // The pending trailing update reads the latest tMs.
    }
    const waitMs = cursor.lastFlushAt + CURSOR_UPDATE_INTERVAL_MS - performance.now();
    if (waitMs <= 0) {
      flushCursor();
    } else {
      cursor.timer = setTimeout(flushCursor, waitMs);
    }
  }, [tMs, flushCursor]);

  // A new layout object comes back with the cursor hidden: re-apply it right after the redraw.
  useEffect(() => {
    flushCursor();
  }, [layout, flushCursor]);

  useEffect(
    () => () => {
      const cursor = cursorRef.current;
      if (cursor.timer !== null) {
        clearTimeout(cursor.timer);
        cursor.timer = null;
      }
    },
    [],
  );

  return (
    <figure
      className={`relative min-w-0 overflow-hidden rounded-md border border-border bg-surface ${className}`}
    >
      <PlotlyFigure
        ref={figureRef}
        data={data}
        layout={layout}
        config={CHART_CONFIG}
        className="h-full w-full"
      />
      <figcaption className="sr-only">
        Treating pressure in psi, slurry rate in bpm and located events per{" "}
        {formatBinWidth(binWidthMs)} (verified and low-confidence, stacked), on a UTC time axis
        with a cursor at the replay clock. Telemetry ends at {utcTime(tTelemetryEnd)}; after that
        the charts are shaded and labelled no telemetry.
      </figcaption>
    </figure>
  );
}
