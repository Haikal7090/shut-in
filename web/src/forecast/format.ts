/**
 * Display formatting of FORECAST values: expected counts, probabilities and fitted parameters.
 *
 * Display only: these helpers round values the core computed and never derive new ones. Fixed
 * decimals (`util/format.ts`) would print a tiny expected count such as 0.0004 as "0.00", which
 * reads as "cannot happen"; these rules keep significant figures instead.
 *
 * `formatSig(value, sig)`:
 *
 * | Value                      | Rule                                   | Examples        |
 * |----------------------------|----------------------------------------|-----------------|
 * | exactly 0                  | "0"                                    | 0               |
 * | `|v| ≥ 10^sig`             | integer with thousands separators      | 12,345          |
 * | `0.001 ≤ |v| < 10^sig`     | `sig` significant figures              | 12.3, 0.0123    |
 * | `0 < |v| < 0.001`          | scientific, `sig` significant figures  | 4.2 × 10⁻⁵      |
 * | missing or not finite      | "—"                                    | —               |
 *
 * - `formatCount` (expected N): 3 significant figures from 1 up, 2 below 1.
 * - `formatPercent` (P as a percentage, number part only): "0" for exactly 0, "> 99.9" from
 *   99.95 %, one decimal from 10 %, else 2 significant figures by the table ("3.2", "0.045",
 *   "1.2 × 10⁻⁴"). A probability that is not exactly 0 never shows as "0".
 */
import { MISSING_VALUE, formatNumber } from "../util/format";

/** Values below this magnitude are written in scientific notation. */
export const SCIENTIFIC_BELOW = 1e-3;

/** Percentages from this value up are written "> 99.9". */
export const PERCENT_SATURATED_FROM = 99.95;

const SUPERSCRIPT: Readonly<Record<string, string>> = {
  "-": "\u207B",
  "0": "\u2070",
  "1": "\u00B9",
  "2": "\u00B2",
  "3": "\u00B3",
  "4": "\u2074",
  "5": "\u2075",
  "6": "\u2076",
  "7": "\u2077",
  "8": "\u2078",
  "9": "\u2079",
};

const sigFormatters = new Map<number, Intl.NumberFormat>();

function sigFormatter(sig: number): Intl.NumberFormat {
  let formatter = sigFormatters.get(sig);
  if (formatter === undefined) {
    formatter = new Intl.NumberFormat("en-US", { maximumSignificantDigits: sig, useGrouping: true });
    sigFormatters.set(sig, formatter);
  }
  return formatter;
}

function isPresent(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** `4.2 × 10⁻⁵`, trailing zeros of the mantissa dropped (`1 × 10⁻⁴`). */
function scientific(value: number, sig: number): string {
  const [mantissa, exponent] = value.toExponential(sig - 1).split("e");
  const trimmed = mantissa.includes(".") ? mantissa.replace(/\.?0+$/, "") : mantissa;
  const power = String(Number(exponent))
    .split("")
    .map((ch) => SUPERSCRIPT[ch] ?? ch)
    .join("");
  return `${trimmed} \u00D7 10${power}`;
}

/**
 * `value` with `sig` significant figures by the rules in the module comment.
 *
 * @throws RangeError when `sig` is not an integer in [1, 21].
 */
export function formatSig(value: number | null | undefined, sig = 3): string {
  if (!Number.isInteger(sig) || sig < 1 || sig > 21) {
    throw new RangeError(`sig must be an integer in [1, 21], got ${sig}`);
  }
  if (!isPresent(value)) return MISSING_VALUE;
  if (value === 0) return "0";
  const abs = Math.abs(value);
  if (abs < SCIENTIFIC_BELOW) return scientific(value, sig);
  if (abs >= 10 ** sig) return formatNumber(value, 0);
  return sigFormatter(sig).format(value);
}

/** An expected event count: 3 significant figures from 1 up, 2 below ("12.3", "0.042"). */
export function formatCount(value: number | null | undefined): string {
  if (!isPresent(value)) return MISSING_VALUE;
  return formatSig(value, Math.abs(value) < 1 ? 2 : 3);
}

/** A probability in [0, 1] as the number part of a percentage ("3.2" for 0.032). */
export function formatPercent(p: number | null | undefined): string {
  if (!isPresent(p)) return MISSING_VALUE;
  if (p <= 0) return "0";
  const pct = p * 100;
  if (pct >= PERCENT_SATURATED_FROM) return "> 99.9";
  if (pct >= 10) return formatNumber(pct, 1);
  return formatSig(pct, 2);
}
