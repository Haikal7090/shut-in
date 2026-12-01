/**
 * Display formatting for numbers, field units and UTC times (design-system.md, "Typography").
 *
 * - Every number keeps a fixed number of decimals and en-US thousands separators (`6,817`), so
 *   digits do not shift while the replay runs (render them with the `num` utility).
 * - Missing values (`null`, `undefined`, NaN, ±Infinity) render as `MISSING_VALUE` ("—"), never as
 *   `0` or `NaN`: post-telemetry pressures are `null` (Requirement 4.6a).
 * - A value that rounds to zero never renders as `-0`.
 * - These helpers only format numbers the core already computed. They never derive physics values.
 */
import { parseUtcMs } from "../replay/visible";

/** Placeholder shown instead of a missing value. */
export const MISSING_VALUE = "—";

/** Default display precision per field unit. */
export const DECIMALS = {
  psi: 0,
  bpm: 1,
  bbl: 0,
  mw: 2,
} as const;

const MAX_DECIMALS = 20;
const formatters = new Map<number, Intl.NumberFormat>();

function formatterFor(decimals: number): Intl.NumberFormat {
  let formatter = formatters.get(decimals);
  if (formatter === undefined) {
    formatter = new Intl.NumberFormat("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
      useGrouping: true,
    });
    formatters.set(decimals, formatter);
  }
  return formatter;
}

function checkDecimals(decimals: number): void {
  if (!Number.isInteger(decimals) || decimals < 0 || decimals > MAX_DECIMALS) {
    throw new RangeError(`decimals must be an integer in [0, ${MAX_DECIMALS}], got ${decimals}`);
  }
}

function isPresent(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** True when `value` rounds to zero at `decimals` (so it must not get a sign). */
function roundsToZero(value: number, decimals: number): boolean {
  return Number(Math.abs(value).toFixed(decimals)) === 0;
}

/**
 * `value` with `decimals` fixed decimals and thousands separators: `formatNumber(6817.4, 0)` →
 * `"6,817"`. Missing or non-finite values give `MISSING_VALUE`.
 *
 * @throws RangeError when `decimals` is not an integer in [0, 20].
 */
export function formatNumber(value: number | null | undefined, decimals = 0): string {
  checkDecimals(decimals);
  if (!isPresent(value)) {
    return MISSING_VALUE;
  }
  return formatterFor(decimals).format(roundsToZero(value, decimals) ? 0 : value);
}

/**
 * A change with an explicit sign: `+120`, `-3.5`, and `0` (no sign) when it rounds to zero.
 * Missing or non-finite values give `MISSING_VALUE`.
 */
export function formatDelta(value: number | null | undefined, decimals = 0): string {
  const text = formatNumber(value, decimals);
  if (!isPresent(value) || roundsToZero(value, decimals) || value < 0) {
    return text;
  }
  return `+${text}`;
}

function withUnit(text: string, unit: string): string {
  return text === MISSING_VALUE ? MISSING_VALUE : `${text} ${unit}`;
}

/** Pressure: `"6,817 psi"`. */
export function formatPsi(value: number | null | undefined, decimals: number = DECIMALS.psi): string {
  return withUnit(formatNumber(value, decimals), "psi");
}

/** Pumping rate: `"36.4 bpm"`. */
export function formatBpm(value: number | null | undefined, decimals: number = DECIMALS.bpm): string {
  return withUnit(formatNumber(value, decimals), "bpm");
}

/** Volume: `"4,261 bbl"`. */
export function formatBbl(value: number | null | undefined, decimals: number = DECIMALS.bbl): string {
  return withUnit(formatNumber(value, decimals), "bbl");
}

/** Moment magnitude, unit first as in the design system: `"Mw 1.26"`. */
export function formatMw(value: number | null | undefined, decimals: number = DECIMALS.mw): string {
  const text = formatNumber(value, decimals);
  return text === MISSING_VALUE ? MISSING_VALUE : `Mw ${text}`;
}

// ECMAScript time values are limited to ±8.64e15 ms from the epoch.
const MAX_TIME_MS = 8.64e15;

/**
 * Time of day in UTC, truncated to the second: `"18:16:36 UTC"`.
 *
 * Accepts epoch milliseconds or an ISO 8601 string that carries a timezone (`Z` or `±hh:mm`,
 * parsed by `parseUtcMs`). A missing, invalid or timezone-less input gives `MISSING_VALUE`: a
 * naive time cannot be shown as UTC without guessing its clock.
 */
export function formatUtc(value: number | string | null | undefined): string {
  let ms: number;
  if (typeof value === "string") {
    try {
      ms = parseUtcMs(value);
    } catch {
      return MISSING_VALUE;
    }
  } else if (isPresent(value)) {
    ms = value;
  } else {
    return MISSING_VALUE;
  }
  if (Math.abs(ms) > MAX_TIME_MS) {
    return MISSING_VALUE;
  }
  const date = new Date(ms);
  const hms = [date.getUTCHours(), date.getUTCMinutes(), date.getUTCSeconds()]
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
  return `${hms} UTC`;
}
