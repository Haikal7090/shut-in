/**
 * Event-rate histogram for the time-series charts (Requirement 4.2).
 *
 * The counts come from the stage bundle's `events_3d` (located events only: verified `L2 msmx`
 * and low-confidence `Boot msmx`; no unlocated events, no check shots). They are a display
 * aggregation of catalogue rows per time bin. No physics or statistics are computed here: Mc,
 * b-value and the traffic light come from the core through the API.
 *
 * - Bins are half-open `[edge, edge + width)`, with edges on UTC multiples of the width (5 min
 *   bins start at :00, :05, ...), so bins line up with the clock.
 * - The two tiers are counted separately so the chart can stack them with different colors
 *   (product.md: verified and low-confidence events must look different). Other tiers are not
 *   in `events_3d`; if one appears it is skipped and not counted.
 * - The bin width follows the visible time span (`chooseBinWidthMs`): about 100–150 bins on
 *   screen, from a fixed list of clock-friendly widths. The Stage 3 default view (about 9 h)
 *   gets 5 min bins; the full 75 h window gets 30 min bins.
 *
 * Pure: no React, no Plotly, inputs never mutated.
 */
import type { PreparedEvents } from "../replay/visible";

const MINUTE_MS = 60_000;

/** Bin widths the chart may use, in minutes (each divides a day, so edges match clock times). */
export const BIN_WIDTHS_MIN = [1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720, 1440] as const;

/** Upper bound on bins across the visible span. */
export const MAX_VISIBLE_BINS = 150;

/** Refuse histograms larger than this (a guard against a tiny width over a long window). */
export const MAX_TOTAL_BINS = 100_000;

/**
 * The smallest width in `BIN_WIDTHS_MIN` that puts at most `maxBins` bins across `spanMs`, as
 * ms. Spans longer than `maxBins` days get the largest width. A non-finite or non-positive span
 * gets the smallest width.
 */
export function chooseBinWidthMs(spanMs: number, maxBins: number = MAX_VISIBLE_BINS): number {
  if (!Number.isFinite(spanMs) || spanMs <= 0) {
    return BIN_WIDTHS_MIN[0] * MINUTE_MS;
  }
  const limit = Math.max(1, Math.floor(maxBins));
  for (const minutes of BIN_WIDTHS_MIN) {
    if (Math.ceil(spanMs / (minutes * MINUTE_MS)) <= limit) {
      return minutes * MINUTE_MS;
    }
  }
  return BIN_WIDTHS_MIN[BIN_WIDTHS_MIN.length - 1] * MINUTE_MS;
}

/** Event counts per time bin, split by location tier. */
export interface EventRateHistogram {
  readonly binWidthMs: number;
  /** Left bin edges, UTC epoch ms, ascending, each a multiple of `binWidthMs`. */
  readonly binStartMs: readonly number[];
  /** Verified (L2) events per bin. */
  readonly verified: readonly number[];
  /** Low-confidence (Bootstrap) events per bin. */
  readonly lowConfidence: readonly number[];
  /** Events counted (both tiers, inside `[t0Ms, t1Ms]`). */
  readonly nCounted: number;
}

/**
 * Count the located events with `t0Ms <= origin <= t1Ms` per bin of `binWidthMs`.
 *
 * The bins run from the edge at or before `t0Ms` to the bin that holds `t1Ms`, so there is at
 * least one bin and every counted event falls in exactly one.
 *
 * @throws RangeError for a non-finite time, `t1Ms < t0Ms`, a width that is not a positive finite
 *   number, or more than `MAX_TOTAL_BINS` bins.
 */
export function binEventRate(
  prepared: PreparedEvents,
  t0Ms: number,
  t1Ms: number,
  binWidthMs: number,
): EventRateHistogram {
  if (!Number.isFinite(t0Ms) || !Number.isFinite(t1Ms) || t1Ms < t0Ms) {
    throw new RangeError(`expected finite t0Ms <= t1Ms, got ${t0Ms} and ${t1Ms}`);
  }
  if (!Number.isFinite(binWidthMs) || binWidthMs <= 0) {
    throw new RangeError(`expected a positive bin width, got ${binWidthMs}`);
  }
  const firstEdge = Math.floor(t0Ms / binWidthMs) * binWidthMs;
  const nBins = Math.floor((t1Ms - firstEdge) / binWidthMs) + 1;
  if (nBins > MAX_TOTAL_BINS) {
    throw new RangeError(`${nBins} bins exceed the limit of ${MAX_TOTAL_BINS}`);
  }

  const binStartMs = Array.from({ length: nBins }, (_, i) => firstEdge + i * binWidthMs);
  const verified = new Array<number>(nBins).fill(0);
  const lowConfidence = new Array<number>(nBins).fill(0);
  let nCounted = 0;

  const { events, originMs } = prepared;
  for (let i = 0; i < events.length; i++) {
    const t = originMs[i];
    if (!(t >= t0Ms && t <= t1Ms)) {
      continue;
    }
    const tier = events[i].quality;
    if (tier !== "verified" && tier !== "low_confidence") {
      continue;
    }
    const bin = Math.min(nBins - 1, Math.floor((t - firstEdge) / binWidthMs));
    if (tier === "verified") {
      verified[bin] += 1;
    } else {
      lowConfidence[bin] += 1;
    }
    nCounted += 1;
  }

  return { binWidthMs, binStartMs, verified, lowConfidence, nCounted };
}

/** A bin width for axis titles: "5 min", "2 h". */
export function formatBinWidth(binWidthMs: number): string {
  const minutes = binWidthMs / MINUTE_MS;
  if (minutes < 60 || minutes % 60 !== 0) {
    return `${Number(minutes.toFixed(2))} min`;
  }
  return `${minutes / 60} h`;
}

function utcHourMinute(ms: number): string {
  return new Date(ms).toISOString().slice(11, 16);
}

/** The UTC clock range of a bin, for hover text: "16:05–16:10 UTC". */
export function binRangeLabel(binStartMs: number, binWidthMs: number): string {
  return `${utcHourMinute(binStartMs)}–${utcHourMinute(binStartMs + binWidthMs)} UTC`;
}
