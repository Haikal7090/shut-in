/**
 * Key-moment marker on the scrubber (Requirement 4.5, design-system.md `KeyMomentMarker`).
 *
 * - One marker per `KeyMoment` from the stage bundle: breakdown, max pressure, shut-in, largest
 *   event, traffic-light change. Each kind has its own shape, so the kind never depends on color
 *   alone (design-system principle 3). `KeyMomentLegendItem` shows the same shape with its name.
 * - Positioned by time inside a `relative` parent that spans the visible scrubber window:
 *   `left = (t - tStartMs) / (tEndMs - tStartMs)`. `lane` lifts it into a stack row, so markers at
 *   the same time do not hide each other (the `Scrubber` assigns lanes).
 * - A native `<button>`: click, Enter and Space call `onSelect` with the moment's seek time
 *   (`momentSeekMs`), so the parent can seek the replay clock to it. The tooltip (label + UTC
 *   time) shows on hover and on keyboard focus and is the button's accessible description; it and
 *   the position use the moment's own time.
 * - The text comes from the core (`KeyMoment.label`); this component formats only the time.
 */
import { memo, useId, type ReactElement } from "react";

import type { KeyMoment } from "@/api/types";
import { clampTime, type ClockBounds } from "@/replay/clock";
import { parseUtcMs } from "@/replay/visible";

type KeyMomentKind = KeyMoment["kind"];

/** Height of one marker stack row, px. The `Scrubber` sizes its marker row with it. */
export const KEY_MOMENT_LANE_PX = 18;

/** Width of a marker's hit area, px (`size-4.5`). Markers closer than this go to separate lanes. */
export const KEY_MOMENT_MARKER_PX = 18;

const KIND_NAME: Record<KeyMomentKind, string> = {
  breakdown: "Breakdown",
  max_pressure: "Max pressure",
  shut_in: "Shut-in",
  largest_event: "Largest event",
  tl_change: "Traffic-light change",
};

/** Base color per kind. A traffic-light change takes the color of the level it changes to. */
const KIND_COLOR: Record<KeyMomentKind, string> = {
  breakdown: "text-pressure",
  max_pressure: "text-pressure",
  shut_in: "text-text",
  largest_event: "text-ecto",
  tl_change: "text-text-muted",
};

/** Fractional-second digits after the third (the core emits microseconds). */
const DIGITS_AFTER_MS = /\.\d{3}(\d+)/;

/**
 * Replay time to seek to for a key moment at `tUtc` (ISO 8601 with a timezone), UTC epoch ms,
 * clamped to `bounds`.
 *
 * `parseUtcMs` truncates to whole ms, but the backend compares at microsecond resolution. A moment
 * stamped at an event origin, such as `18:16:36.790790Z`, would seek to `.790`, before the event,
 * so `/replay/state` would not count it yet. When the digits after the third fractional digit are
 * not all zeros, the seek time is therefore the next whole ms (`.791`): the first ms instant at or
 * after the moment. Times with at most 3 fractional digits, or only zeros after the third
 * (`.790000Z`), are exact and seek to themselves.
 *
 * Pure. Throws `RangeError` for a time without a timezone (`parseUtcMs`) or invalid bounds
 * (`clampTime`).
 */
export function momentSeekMs(tUtc: string, bounds: ClockBounds): number {
  const ms = parseUtcMs(tUtc);
  const afterMs = DIGITS_AFTER_MS.exec(tUtc)?.[1] ?? "";
  return clampTime(/[1-9]/.test(afterMs) ? ms + 1 : ms, bounds);
}

const TL_TARGET_COLOR = {
  green: "text-tl-green",
  yellow: "text-tl-yellow",
  red: "text-tl-red",
} as const;

/**
 * Display color of a marker. For `tl_change` the core label reads
 * "Traffic light green → yellow (training thresholds)"; the color follows the level after the
 * arrow and falls back to the muted text color when the label has another shape. The shape and the
 * tooltip text carry the meaning; the color is a secondary cue.
 */
function markerColor(moment: KeyMoment): string {
  if (moment.kind !== "tl_change") {
    return KIND_COLOR[moment.kind];
  }
  const target = /\u2192\s*(green|yellow|red)\b/i.exec(moment.label)?.[1]?.toLowerCase();
  return target === "green" || target === "yellow" || target === "red"
    ? TL_TARGET_COLOR[target]
    : KIND_COLOR.tl_change;
}

/** `YYYY-MM-DD HH:MM:SS` of a UTC epoch-ms instant. */
function formatUtcSeconds(tMs: number): string {
  const d = new Date(tMs);
  return Number.isNaN(d.getTime()) ? "\u2014" : d.toISOString().slice(0, 19).replace("T", " ");
}

/** The shape of each kind in a 12 × 12 box. */
function iconShape(kind: KeyMomentKind): ReactElement {
  switch (kind) {
    case "breakdown": // diamond: the rock breaks
      return <path d="M6 0.8 L11.2 6 L6 11.2 L0.8 6 Z" />;
    case "max_pressure": // upward triangle: the pressure peak
      return <path d="M6 1 L11.4 11 L0.6 11 Z" />;
    case "shut_in": // square: stop
      return <rect x="1.5" y="1.5" width="9" height="9" rx="1" />;
    case "largest_event": // four-point burst: the event
      return <path d="M6 0 L7.5 4.5 L12 6 L7.5 7.5 L6 12 L4.5 7.5 L0 6 L4.5 4.5 Z" />;
    case "tl_change": // flag: a new traffic-light level
      return <path d="M1.8 0.6 H3.2 V11.4 H1.8 Z M3.2 1 L11 3.9 L3.2 6.8 Z" />;
    default: {
      const unhandled: never = kind;
      return unhandled;
    }
  }
}

/** Distinct shape per kind, 12 × 12, drawn in `currentColor` with a background-colored outline. */
function KeyMomentIcon({ kind, className = "" }: { kind: KeyMomentKind; className?: string }) {
  return (
    <svg
      viewBox="0 0 12 12"
      width="12"
      height="12"
      aria-hidden="true"
      focusable="false"
      className={`fill-current stroke-bg ${className}`}
      strokeWidth={0.8}
      data-icon={kind}
    >
      {iconShape(kind)}
    </svg>
  );
}

export interface KeyMomentMarkerProps {
  readonly moment: KeyMoment;
  /** Start of the visible scrubber window, UTC epoch ms. */
  readonly tStartMs: number;
  /** End of the visible scrubber window, UTC epoch ms. */
  readonly tEndMs: number;
  /**
   * Called on click, Enter or Space with the moment's seek time: `momentSeekMs(moment.t_utc,
   * { tStartMs, tEndMs })`, UTC epoch ms, so it is always inside the visible window.
   */
  readonly onSelect: (tUtcMs: number, moment: KeyMoment) => void;
  /** Stack row, 0 = nearest the track. Default 0. */
  readonly lane?: number;
}

/**
 * A marker for one key moment. The parent must be `position: relative` and as wide as the visible
 * window. A moment outside `[tStartMs, tEndMs]` is pinned to the nearer edge; the `Scrubber` does
 * not render those.
 *
 * @throws RangeError when `moment.t_utc` has no timezone (see `parseUtcMs`).
 */
export const KeyMomentMarker = memo(function KeyMomentMarker({
  moment,
  tStartMs,
  tEndMs,
  onSelect,
  lane = 0,
}: KeyMomentMarkerProps) {
  const tooltipId = useId();
  const tMs = parseUtcMs(moment.t_utc);
  const spanMs = tEndMs - tStartMs;
  const frac = spanMs > 0 ? Math.min(Math.max((tMs - tStartMs) / spanMs, 0), 1) : 0;
  const name = KIND_NAME[moment.kind];
  const when = `${formatUtcSeconds(tMs)} UTC`;

  // Keep the tooltip inside the scrubber near its ends.
  const tooltipAlign =
    frac < 0.2 ? "left-0" : frac > 0.8 ? "right-0" : "left-1/2 -translate-x-1/2";

  return (
    <button
      type="button"
      className={[
        "group absolute grid size-4.5 -translate-x-1/2 place-items-center rounded-sm",
        "hover:z-10 focus-visible:z-10",
        markerColor(moment),
      ].join(" ")}
      style={{ left: `${frac * 100}%`, bottom: `${lane * KEY_MOMENT_LANE_PX}px` }}
      aria-label={`${name} at ${when}`}
      aria-describedby={tooltipId}
      data-kind={moment.kind}
      data-lane={lane}
      onClick={() => onSelect(momentSeekMs(moment.t_utc, { tStartMs, tEndMs }), moment)}
    >
      <KeyMomentIcon
        kind={moment.kind}
        className="transition-transform group-hover:scale-125 group-focus-visible:scale-125 motion-reduce:transition-none"
      />
      <span
        id={tooltipId}
        role="tooltip"
        className={[
          "pointer-events-none absolute bottom-full mb-1.5 hidden w-max max-w-56",
          "rounded border border-border bg-surface-2 px-2 py-1 text-left text-xs leading-snug",
          "font-normal text-text shadow-lg group-hover:block group-focus-visible:block",
          tooltipAlign,
        ].join(" ")}
      >
        <span className="block font-medium">{name}</span>
        <span className="block text-text-muted">{moment.label}</span>
        <span className="num block text-text-muted">{when}</span>
      </span>
    </button>
  );
});

/** Legend entry: the marker shape of `kind` and its name. */
export function KeyMomentLegendItem({ kind }: { kind: KeyMomentKind }) {
  return (
    <span className="inline-flex items-center gap-1 text-xs text-text-muted" data-kind={kind}>
      <KeyMomentIcon kind={kind} className={KIND_COLOR[kind]} />
      {KIND_NAME[kind]}
    </span>
  );
}
