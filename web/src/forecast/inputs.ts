/**
 * FORECAST what-if inputs: the opening values, the client-side bounds and the parsing of the
 * input fields (Requirement 11.2).
 *
 * - **Defaults** are operator inputs (the scenario the panel opens on), not results. They live
 *   here and nowhere else.
 * - **Bounds** mirror `ForecastRequest` in `core/shutin_core/schemas.py` (`v_add_bbl` 0–50,000 bbl,
 *   `rate_bpm` above 0 and up to 120 bpm, 1–10 `m_values` each in Mw −3…4). They only block
 *   obviously invalid requests; the API validates again and the panel shows its 422 messages too.
 *   `inputs.test.ts` fails when they drift from `openapi.json`.
 * - Nothing here computes a physics value: parsing turns field text into the request fields.
 */
import { formatNumber } from "../util/format";

/** Added volume the panel opens with, bbl (an operator input). */
export const DEFAULT_V_ADD_BBL = 500;

/** Pump rate the panel opens with, bpm (an operator input). */
export const DEFAULT_RATE_BPM = 30;

/** Client-side bounds of the request fields (see the module comment). */
export const FORECAST_BOUNDS = {
  vAddBbl: { min: 0, max: 50_000 },
  rateBpm: { exclusiveMin: 0, max: 120 },
  mw: { min: -3, max: 4 },
  maxMValues: 10,
} as const;

/** One valid set of what-if inputs, in request units. */
export interface ForecastInputs {
  readonly vAddBbl: number;
  readonly rateBpm: number;
  /** Magnitude thresholds (Mw); `null` omits `m_values`, so the core reports its defaults. */
  readonly mValues: readonly number[] | null;
}

export const DEFAULT_FORECAST_INPUTS: ForecastInputs = Object.freeze({
  vAddBbl: DEFAULT_V_ADD_BBL,
  rateBpm: DEFAULT_RATE_BPM,
  mValues: null,
});

/** The text of the input fields while the operator edits them. */
export interface ForecastDraft {
  readonly volume: string;
  readonly rate: string;
  /** Comma- or space-separated magnitudes; ignored while `useDefaultM` is on. */
  readonly magnitudes: string;
  readonly useDefaultM: boolean;
}

export type FieldCheck<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly message: string };

export interface DraftCheck {
  /** The inputs when every field is valid, else `null`. */
  readonly inputs: ForecastInputs | null;
  /** One message per invalid field, `null` for a valid one. */
  readonly errors: {
    readonly volume: string | null;
    readonly rate: string | null;
    readonly magnitudes: string | null;
  };
}

/** `0.5, 1, 1.5`: magnitudes as editable text, every value written exactly. */
export function formatMagnitudeList(values: readonly number[]): string {
  return values.map(String).join(", ");
}

export function draftFromInputs(inputs: ForecastInputs): ForecastDraft {
  return {
    volume: String(inputs.vAddBbl),
    rate: String(inputs.rateBpm),
    magnitudes: inputs.mValues === null ? "" : formatMagnitudeList(inputs.mValues),
    useDefaultM: inputs.mValues === null,
  };
}

/** A finite number from field text (a typographic minus counts as "-"), else `null`. */
function toNumber(text: string): number | null {
  const t = text.trim().replace(/\u2212/g, "-");
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

export function parseVolume(text: string): FieldCheck<number> {
  const { min, max } = FORECAST_BOUNDS.vAddBbl;
  const n = toNumber(text);
  return n !== null && n >= min && n <= max
    ? { ok: true, value: n }
    : { ok: false, message: `Enter an added volume from ${formatNumber(min)} to ${formatNumber(max)} bbl.` };
}

export function parseRate(text: string): FieldCheck<number> {
  const { exclusiveMin, max } = FORECAST_BOUNDS.rateBpm;
  const n = toNumber(text);
  return n !== null && n > exclusiveMin && n <= max
    ? { ok: true, value: n }
    : { ok: false, message: `Enter a pump rate above ${formatNumber(exclusiveMin)} and up to ${formatNumber(max)} bpm.` };
}

export function parseMagnitudes(text: string): FieldCheck<number[]> {
  const { min, max } = FORECAST_BOUNDS.mw;
  const tokens = text.split(/[\s,;]+/).filter((token) => token !== "");
  if (tokens.length === 0) {
    return { ok: false, message: "Enter at least one magnitude, or use the core defaults." };
  }
  if (tokens.length > FORECAST_BOUNDS.maxMValues) {
    return { ok: false, message: `Enter at most ${FORECAST_BOUNDS.maxMValues} magnitudes.` };
  }
  const values: number[] = [];
  for (const token of tokens) {
    const n = toNumber(token);
    if (n === null) {
      return { ok: false, message: `"${token}" is not a number.` };
    }
    if (n < min || n > max) {
      return { ok: false, message: `Each magnitude must be from Mw ${formatNumber(min)} to Mw ${formatNumber(max)}.` };
    }
    values.push(n);
  }
  return { ok: true, value: values };
}

/** Every field of the draft checked; `inputs` is set only when all of them are valid. */
export function checkDraft(draft: ForecastDraft): DraftCheck {
  const volume = parseVolume(draft.volume);
  const rate = parseRate(draft.rate);
  const magnitudes: FieldCheck<number[] | null> = draft.useDefaultM
    ? { ok: true, value: null }
    : parseMagnitudes(draft.magnitudes);
  const errors = {
    volume: volume.ok ? null : volume.message,
    rate: rate.ok ? null : rate.message,
    magnitudes: magnitudes.ok ? null : magnitudes.message,
  };
  const inputs =
    volume.ok && rate.ok && magnitudes.ok
      ? { vAddBbl: volume.value, rateBpm: rate.value, mValues: magnitudes.value }
      : null;
  return { inputs, errors };
}

/** Same request fields (magnitudes compared in order, `null` only equal to `null`). */
export function sameInputs(a: ForecastInputs, b: ForecastInputs): boolean {
  return a.vAddBbl === b.vAddBbl && a.rateBpm === b.rateBpm && magnitudesKey(a.mValues) === magnitudesKey(b.mValues);
}

/** A comparable key of a magnitude list (`null` for the core defaults). */
export function magnitudesKey(values: readonly number[] | null): string | null {
  return values === null ? null : values.join(",");
}
