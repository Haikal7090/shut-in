/**
 * Local time lookups over the preloaded stage bundle (Requirements 4.2, 4.4).
 *
 * The 3D cloud shows exactly the events with `origin_utc <= t` (Property 8). Origin and frame
 * times are parsed from ISO 8601 to UTC epoch ms once per bundle, into a `Float64Array`; each
 * lookup after that is an upper-bound binary search, O(log n), with no string parsing and no
 * allocation. A scrubber drag over a Stage-3-sized bundle (13,135 events) therefore stays far
 * below the 200 ms budget of Requirement 4.4.
 *
 * - Times keep millisecond resolution: fractional seconds beyond 3 digits (Python emits
 *   microseconds) are truncated before parsing, the same in every browser.
 * - The bundle sends `events_3d` and `telemetry` sorted by time; `prepareEvents` and
 *   `prepareFrames` check that in O(n) and sort stably only when needed (ties keep input order).
 * - Pure: no React, no network, inputs never mutated. The prepared arrays may be the input
 *   arrays; treat everything returned as read-only.
 */
import type { SeismicEvent, TelemetryFrame } from "../api/types";

const TZ_DESIGNATOR = /(?:[zZ]|[+-]\d{2}(?::?\d{2})?)$/;
const SUB_MS_DIGITS = /(\.\d{3})\d+/;

/**
 * UTC epoch ms of an ISO 8601 time that carries a timezone (`Z` or `±hh:mm`).
 *
 * @throws RangeError for a string without a timezone or one `Date.parse` cannot read.
 */
export function parseUtcMs(iso: string): number {
  const value = iso.trim().replace(SUB_MS_DIGITS, "$1");
  const ms = TZ_DESIGNATOR.test(value) ? Date.parse(value) : Number.NaN;
  if (Number.isNaN(ms)) {
    throw new RangeError(`expected an ISO 8601 time with a timezone, got "${iso}"`);
  }
  return ms;
}

/**
 * Number of entries of the ascending `sortedMs` that are `<= tMs` (the index of the first entry
 * `> tMs`). 0 for an empty array, for `tMs` before the first entry, and for a NaN `tMs`.
 */
export function upperBound(sortedMs: ArrayLike<number>, tMs: number): number {
  let lo = 0;
  let hi = sortedMs.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (sortedMs[mid] <= tMs) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  return lo;
}

interface TimeSorted<T> {
  readonly items: readonly T[];
  readonly ms: Float64Array;
}

function sortByTime<T>(items: readonly T[], timeOf: (item: T) => string): TimeSorted<T> {
  const n = items.length;
  const ms = new Float64Array(n);
  let sorted = true;
  for (let i = 0; i < n; i++) {
    ms[i] = parseUtcMs(timeOf(items[i]));
    if (i > 0 && ms[i] < ms[i - 1]) {
      sorted = false;
    }
  }
  if (sorted) {
    return { items, ms };
  }
  // Array.prototype.sort is stable; the index tie-break states it explicitly.
  const order = Array.from({ length: n }, (_, i) => i).sort((a, b) => ms[a] - ms[b] || a - b);
  return { items: order.map((i) => items[i]), ms: Float64Array.from(order, (i) => ms[i]) };
}

/** Bundle events sorted by origin time, with the origin times as epoch ms. */
export interface PreparedEvents {
  /** Events in ascending `origin_utc` order (stable). */
  readonly events: readonly SeismicEvent[];
  /** `originMs[i]` is `events[i].origin_utc` as UTC epoch ms. */
  readonly originMs: Float64Array;
}

/**
 * Parse every `origin_utc` once and sort by it (stable). An already sorted input, such as the
 * bundle's `events_3d`, is reused without a copy.
 *
 * @throws RangeError when an `origin_utc` has no timezone or cannot be parsed.
 */
export function prepareEvents(events: readonly SeismicEvent[]): PreparedEvents {
  const { items, ms } = sortByTime(events, (e) => e.origin_utc);
  return { events: items, originMs: ms };
}

/**
 * How many events are visible at replay time `tMs`: those with `origin <= tMs`. They are
 * `prepared.events[0 .. count)`, so a renderer can use the count without allocating.
 * Events in the window `(tMs - ageMs, tMs]` are `[visibleCount(t - age), visibleCount(t))`.
 */
export function visibleCount(prepared: PreparedEvents, tMs: number): number {
  return upperBound(prepared.originMs, tMs);
}

/**
 * The events with `origin <= tMs`, in origin order. Allocates a slice: per animation frame,
 * prefer `visibleCount`.
 */
export function visibleEvents(prepared: PreparedEvents, tMs: number): readonly SeismicEvent[] {
  return prepared.events.slice(0, visibleCount(prepared, tMs));
}

/** Bundle telemetry sorted by time, with the frame times as epoch ms. */
export interface PreparedFrames {
  /** Frames in ascending `t_utc` order (stable). */
  readonly frames: readonly TelemetryFrame[];
  /** `tMs[i]` is `frames[i].t_utc` as UTC epoch ms. */
  readonly tMs: Float64Array;
}

/**
 * Parse every frame `t_utc` once and sort by it (stable). An already sorted input is reused.
 *
 * @throws RangeError when a `t_utc` has no timezone or cannot be parsed.
 */
export function prepareFrames(frames: readonly TelemetryFrame[]): PreparedFrames {
  const { items, ms } = sortByTime(frames, (f) => f.t_utc);
  return { frames: items, tMs: ms };
}

/**
 * Index of the last frame with `t <= tMs` (the frame on screen at the replay cursor), or -1
 * before the first frame. Past the last frame it stays at the last index: check
 * `isPostTelemetry` there, because the recording has ended.
 */
export function frameIndexAt(prepared: PreparedFrames, tMs: number): number {
  return upperBound(prepared.tMs, tMs) - 1;
}

/**
 * True when `tMs` is after the last telemetry frame (or there is none). Past the end of the
 * `.FPA` recording the replay has no pressures: show `q_slurry_bpm = 0` and missing pressures,
 * as `GET /replay/state` does (Requirement 4.6a), rather than holding the last frame.
 */
export function isPostTelemetry(prepared: PreparedFrames, tMs: number): boolean {
  const n = prepared.tMs.length;
  return n === 0 || tMs > prepared.tMs[n - 1];
}
