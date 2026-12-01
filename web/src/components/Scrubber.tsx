/**
 * Replay scrubber with key-moment markers (Requirements 4.4, 4.5).
 *
 * Presentational: it reads the replay time and calls `onSeek`; the shared clock
 * (`useReplayClock().seek`, synchronous) owns the time, so every view re-renders from the same
 * instant on the next React render. A drag calls `onSeek` on every `input` event, which keeps
 * scrub latency far below the 200 ms budget of Requirement 4.4.
 *
 * Keyboard (on the slider): ←/↓ −1 min, →/↑ +1 min, PageDown −10 min, PageUp +10 min, Home/End
 * jump to the ends of the visible window. `aria-valuetext` reads the UTC time.
 *
 * Window ("Full" vs "Job ±6 h"): a stage window runs from the start of telemetry to the last
 * event, about 75 h for Stage 3, while pumping lasts about 4 h and every key moment of the demo
 * data falls within about 8.5 h. On the full window those markers would crowd the first 12 % of the
 * track, so the scrubber also offers a job window and opens on it:
 * `[first job moment − 6 h, last job moment + 6 h]` clipped to the stage window, where the job
 * moments are breakdown, max pressure and shut-in (all moments when none of those exist). Pass
 * `focusRange` to use another window, or `null` to show only the full window. The toggle is hidden
 * when the job window covers the full window. In the job window the slider spans only that
 * window, and markers outside it are not drawn; a note says when the clock is outside it.
 *
 * Markers closer than one marker width (measured with `ResizeObserver`) stack into up to
 * `MAX_LANES` rows; beyond that they overlap, but each stays a separate button in time order, so
 * Tab still reaches every one.
 *
 * Optional `telemetryEndMs` (the end of the `.FPA` recording) hatches the later part of the track:
 * no pressure data there (Requirement 4.6a).
 */
import { useCallback, useEffect, useMemo, useState, type KeyboardEvent } from "react";

import type { KeyMoment } from "@/api/types";
import { clampTime } from "@/replay/clock";
import { parseUtcMs } from "@/replay/visible";

import {
  KEY_MOMENT_LANE_PX,
  KEY_MOMENT_MARKER_PX,
  KeyMomentLegendItem,
  KeyMomentMarker,
} from "./KeyMomentMarker";

const MINUTE_MS = 60_000;
/** Arrow-key step. */
const STEP_MS = MINUTE_MS;
/** PageUp / PageDown step. */
const PAGE_MS = 10 * MINUTE_MS;
/** Padding of the default job window around the job moments. */
const JOB_PAD_MS = 6 * 60 * MINUTE_MS;
const JOB_KINDS: ReadonlySet<KeyMoment["kind"]> = new Set(["breakdown", "max_pressure", "shut_in"]);
/** Most marker stack rows; more coincident markers overlap. */
const MAX_LANES = 3;
/** Marker spacing as a fraction of the track before the track width is known (jsdom, first paint). */
const FALLBACK_MIN_GAP_FRAC = 0.05;
const KIND_ORDER: readonly KeyMoment["kind"][] = [
  "breakdown",
  "max_pressure",
  "shut_in",
  "largest_event",
  "tl_change",
];

/** A zoom window for the scrubber, UTC epoch ms, with the label of its toggle button. */
export interface FocusRange {
  readonly startMs: number;
  readonly endMs: number;
  readonly label: string;
}

export interface ScrubberProps {
  /** Replay time, UTC epoch ms. */
  readonly tMs: number;
  /** Stage replay window, UTC epoch ms (the bundle's `t_start_utc` / `t_end_utc`). */
  readonly tStartMs: number;
  readonly tEndMs: number;
  /** Called with a UTC epoch-ms time inside the visible window on every drag step, key or marker click. */
  readonly onSeek: (tUtcMs: number) => void;
  /** The bundle's `key_moments`. */
  readonly keyMoments: readonly KeyMoment[];
  /** End of the `.FPA` recording, UTC epoch ms; the track after it is hatched "no telemetry". */
  readonly telemetryEndMs?: number;
  /** Job-window override. Default: derived from the key moments (see the module comment); `null` disables it. */
  readonly focusRange?: FocusRange | null;
}

interface PlacedMoment {
  readonly moment: KeyMoment;
  readonly ms: number;
}

interface LaidOutMarker extends PlacedMoment {
  readonly lane: number;
}

function formatUtc(tMs: number, from: number, to: number): string {
  const d = new Date(tMs);
  return Number.isNaN(d.getTime()) ? "\u2014" : d.toISOString().slice(from, to).replace("T", " ");
}

/**
 * Moments with a parseable time, sorted by time (stable). Malformed times are skipped.
 *
 * `ms` is the moment's own time as `parseUtcMs` reads it (truncated to whole ms). It drives layout
 * only: the in-view filter, marker and tick positions, and the job window. Seeking does not use
 * it: a marker click seeks to `momentSeekMs`, which rounds sub-ms times up and clamps them to the
 * visible window.
 */
function placeMoments(keyMoments: readonly KeyMoment[]): PlacedMoment[] {
  const placed: PlacedMoment[] = [];
  for (const moment of keyMoments) {
    try {
      placed.push({ moment, ms: parseUtcMs(moment.t_utc) });
    } catch {
      // A contract violation (naive or garbled time); one bad marker must not break the replay.
    }
  }
  return placed.sort((a, b) => a.ms - b.ms);
}

/** Default job window: job moments ± 6 h, clipped to the stage window; `null` without moments. */
function deriveJobRange(
  placed: readonly PlacedMoment[],
  tStartMs: number,
  tEndMs: number,
): FocusRange | null {
  const job = placed.filter((p) => JOB_KINDS.has(p.moment.kind));
  const anchors = job.length > 0 ? job : placed;
  if (anchors.length === 0) {
    return null;
  }
  return {
    startMs: Math.max(tStartMs, anchors[0].ms - JOB_PAD_MS),
    endMs: Math.min(tEndMs, anchors[anchors.length - 1].ms + JOB_PAD_MS),
    label: "Job \u00b16 h",
  };
}

/**
 * Greedy stacking: each marker (ascending `fracs`) takes the lowest lane whose last marker is at
 * least `minGapFrac` to its left. With all `maxLanes` busy it reuses the lane whose last marker is
 * furthest left, so the overlap is as small as possible.
 */
function assignLanes(fracs: readonly number[], minGapFrac: number, maxLanes: number): number[] {
  const laneEnds: number[] = [];
  return fracs.map((frac) => {
    let lane = laneEnds.findIndex((end) => frac - end >= minGapFrac);
    if (lane === -1 && laneEnds.length < maxLanes) {
      lane = laneEnds.length;
    } else if (lane === -1) {
      lane = laneEnds.indexOf(Math.min(...laneEnds));
    }
    laneEnds[lane] = frac;
    return lane;
  });
}

/** Content width of `el` in px, tracked with `ResizeObserver`; 0 until measured or where unsupported. */
function useWidthPx(el: HTMLElement | null): number {
  const [widthPx, setWidthPx] = useState(0);
  useEffect(() => {
    if (el === null || typeof ResizeObserver === "undefined") {
      return undefined;
    }
    const observer = new ResizeObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (entry !== undefined) {
        setWidthPx(entry.contentRect.width);
      }
    });
    observer.observe(el); // the first observation reports the initial size
    return () => observer.disconnect();
  }, [el]);
  return widthPx;
}

function fractionOf(tMs: number, startMs: number, endMs: number): number {
  const spanMs = endMs - startMs;
  return spanMs > 0 ? Math.min(Math.max((tMs - startMs) / spanMs, 0), 1) : 0;
}

const SEGMENT_BASE =
  "px-2 py-0.5 text-xs font-medium focus-visible:relative focus-visible:z-10 cursor-pointer";
const SEGMENT_ON = "bg-ecto/15 text-ecto";
const SEGMENT_OFF = "text-text-muted hover:text-text";

// Transparent native range input over a drawn track. The thumb is 16 px wide, so the drawn track
// and the markers are inset by 8 px (`inset-x-2` / `mx-2`) to line up with the thumb's centre.
// No transition on the thumb: it follows the clock exactly (and reduced motion needs none).
const RANGE_CLASS = [
  "absolute inset-0 h-6 w-full cursor-pointer appearance-none bg-transparent",
  "disabled:cursor-not-allowed disabled:opacity-50",
  "[&::-webkit-slider-runnable-track]:h-6 [&::-webkit-slider-runnable-track]:bg-transparent",
  "[&::-webkit-slider-thumb]:mt-1 [&::-webkit-slider-thumb]:size-4",
  "[&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:rounded-full",
  "[&::-webkit-slider-thumb]:border-2 [&::-webkit-slider-thumb]:border-bg",
  "[&::-webkit-slider-thumb]:bg-ecto",
  "[&::-moz-range-track]:bg-transparent [&::-moz-range-thumb]:size-4",
  "[&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-2",
  "[&::-moz-range-thumb]:border-bg [&::-moz-range-thumb]:bg-ecto",
].join(" ");

const HATCH_STYLE = {
  backgroundImage:
    "repeating-linear-gradient(135deg, var(--text-muted) 0 1px, transparent 1px 4px)",
} as const;

export function Scrubber({
  tMs,
  tStartMs,
  tEndMs,
  onSeek,
  keyMoments,
  telemetryEndMs,
  focusRange,
}: ScrubberProps) {
  const [jobView, setJobView] = useState(true);
  const [markerRowEl, setMarkerRowEl] = useState<HTMLDivElement | null>(null);
  const markerRowPx = useWidthPx(markerRowEl);
  // Stable while `onSeek` is (the clock's `seek` is), so the memoised markers skip re-rendering
  // on every clock frame. A marker passes `momentSeekMs(t_utc, visible window)`: sub-ms moments
  // round up to the next whole ms (the backend compares in µs), and the result is already inside
  // the visible window, so no clamping is needed here.
  const seekMoment = useCallback((tUtcMs: number) => onSeek(tUtcMs), [onSeek]);

  const placed = useMemo(() => placeMoments(keyMoments), [keyMoments]);

  const focus = useMemo<FocusRange | null>(() => {
    const range = focusRange === undefined ? deriveJobRange(placed, tStartMs, tEndMs) : focusRange;
    if (range === null) {
      return null;
    }
    const startMs = Math.max(tStartMs, range.startMs);
    const endMs = Math.min(tEndMs, range.endMs);
    const coversAll = startMs <= tStartMs && endMs >= tEndMs;
    return startMs < endMs && !coversAll ? { ...range, startMs, endMs } : null;
  }, [focusRange, placed, tStartMs, tEndMs]);

  const zoomed = jobView && focus !== null;
  const viewStartMs = zoomed ? focus.startMs : tStartMs;
  const viewEndMs = zoomed ? focus.endMs : tEndMs;
  const viewBounds = { tStartMs: viewStartMs, tEndMs: viewEndMs };
  const valueMs = clampTime(tMs, viewBounds);
  const canSeek = viewStartMs < viewEndMs;

  const markers = useMemo<LaidOutMarker[]>(() => {
    const inView = placed.filter((p) => p.ms >= viewStartMs && p.ms <= viewEndMs);
    const fracs = inView.map((p) => fractionOf(p.ms, viewStartMs, viewEndMs));
    const minGapFrac =
      markerRowPx > 0 ? KEY_MOMENT_MARKER_PX / markerRowPx : FALLBACK_MIN_GAP_FRAC;
    const lanes = assignLanes(fracs, minGapFrac, MAX_LANES);
    return inView.map((p, i) => ({ ...p, lane: lanes[i] }));
  }, [placed, viewStartMs, viewEndMs, markerRowPx]);

  const laneCount = markers.reduce((n, m) => Math.max(n, m.lane + 1), 0);
  const kindsPresent = KIND_ORDER.filter((kind) => placed.some((p) => p.moment.kind === kind));

  const hatchFrac =
    telemetryEndMs !== undefined && Number.isFinite(telemetryEndMs) && telemetryEndMs < viewEndMs
      ? fractionOf(telemetryEndMs, viewStartMs, viewEndMs)
      : null;

  const seekTo = (next: number) => {
    if (canSeek && !Number.isNaN(next)) {
      onSeek(clampTime(next, viewBounds));
    }
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    let next: number;
    switch (e.key) {
      case "ArrowLeft":
      case "ArrowDown":
        next = valueMs - STEP_MS;
        break;
      case "ArrowRight":
      case "ArrowUp":
        next = valueMs + STEP_MS;
        break;
      case "PageDown":
        next = valueMs - PAGE_MS;
        break;
      case "PageUp":
        next = valueMs + PAGE_MS;
        break;
      case "Home":
        next = viewStartMs;
        break;
      case "End":
        next = viewEndMs;
        break;
      default:
        return;
    }
    e.preventDefault(); // replace the native step (1 ms with step="any")
    seekTo(next);
  };

  const outsideNote =
    zoomed && tMs > viewEndMs
      ? "Replay time is after this window."
      : zoomed && tMs < viewStartMs
        ? "Replay time is before this window."
        : null;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-wide text-text-muted">Timeline</span>
        {focus !== null && (
          <div
            role="group"
            aria-label="Timeline window"
            className="inline-flex overflow-hidden rounded-md border border-border bg-surface-2"
          >
            <button
              type="button"
              aria-pressed={!zoomed}
              className={`${SEGMENT_BASE} ${zoomed ? SEGMENT_OFF : SEGMENT_ON}`}
              onClick={() => setJobView(false)}
            >
              Full
            </button>
            <button
              type="button"
              aria-pressed={zoomed}
              className={`${SEGMENT_BASE} border-l border-border ${zoomed ? SEGMENT_ON : SEGMENT_OFF}`}
              onClick={() => setJobView(true)}
            >
              {focus.label}
            </button>
          </div>
        )}
      </div>

      <div
        ref={setMarkerRowEl}
        className="relative mx-2"
        style={{ height: `${laneCount * KEY_MOMENT_LANE_PX}px` }}
        data-testid="key-moment-row"
      >
        {markers.map(({ moment, lane }, i) => (
          <KeyMomentMarker
            key={`${moment.kind}-${moment.t_utc}-${i}`}
            moment={moment}
            tStartMs={viewStartMs}
            tEndMs={viewEndMs}
            lane={lane}
            onSelect={seekMoment}
          />
        ))}
      </div>

      <div className="relative h-6">
        <div className="pointer-events-none absolute inset-x-2 top-1/2 h-1.5 -translate-y-1/2 overflow-hidden rounded-full bg-surface-2">
          {hatchFrac !== null && (
            <div
              className="absolute inset-y-0 right-0 opacity-60"
              style={{ left: `${hatchFrac * 100}%`, ...HATCH_STYLE }}
              data-testid="post-telemetry-region"
            />
          )}
          <div
            className="absolute inset-y-0 left-0 bg-ecto/40"
            style={{ width: `${fractionOf(valueMs, viewStartMs, viewEndMs) * 100}%` }}
          />
          {markers.map(({ moment, ms }, i) => (
            <div
              key={`${moment.kind}-${moment.t_utc}-${i}`}
              className="absolute inset-y-0 w-px bg-text-muted/70"
              style={{ left: `${fractionOf(ms, viewStartMs, viewEndMs) * 100}%` }}
            />
          ))}
        </div>
        <input
          type="range"
          aria-label="Replay time"
          aria-valuetext={`${formatUtc(valueMs, 0, 19)} UTC`}
          min={viewStartMs}
          max={viewEndMs}
          step="any"
          value={valueMs}
          disabled={!canSeek}
          className={RANGE_CLASS}
          onChange={(e) => seekTo(Number(e.currentTarget.value))}
          onKeyDown={onKeyDown}
        />
      </div>

      <div className="num flex justify-between px-2 text-xs text-text-muted">
        <span>{formatUtc(viewStartMs, 5, 16)}</span>
        <span>{formatUtc(viewEndMs, 5, 16)} UTC</span>
      </div>

      {outsideNote !== null && <p className="px-2 text-xs text-text-muted">{outsideNote}</p>}

      {(kindsPresent.length > 0 || hatchFrac !== null) && (
        <div className="flex flex-wrap gap-x-3 gap-y-1 px-2 pt-0.5">
          {kindsPresent.map((kind) => (
            <KeyMomentLegendItem key={kind} kind={kind} />
          ))}
          {hatchFrac !== null && (
            <span className="inline-flex items-center gap-1 text-xs text-text-muted">
              <span
                aria-hidden="true"
                className="inline-block h-2.5 w-3 rounded-sm opacity-60"
                style={HATCH_STYLE}
              />
              No telemetry (after the .FPA recording)
            </span>
          )}
        </div>
      )}
    </div>
  );
}
