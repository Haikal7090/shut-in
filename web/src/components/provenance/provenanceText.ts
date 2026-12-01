/**
 * Display helpers for the data provenance panel (Requirements 3.3, 10.2, 10.2a, 10.2b).
 *
 * They only label and split the text `GET /provenance` returns. They add no number and change no
 * credit or citation: unknown keys and unrecognised text are shown as received.
 */
import { formatNumber } from "../../util/format";

/** Human-friendly labels for the `ProvenanceInfo.stress_sources` keys, in display order. */
export const STRESS_SOURCE_LABELS: Readonly<Record<string, string>> = {
  reference_depth: "Reference depth (TVD)",
  sv: "Vertical stress Sv gradient",
  shmin_literature: "σhmin gradient, literature scenario (default)",
  shmin_isip_upper_bound: "σhmin gradient, ISIP-implied upper bound",
  shmax_range: "SHmax gradient range (no preferred value)",
  pore_pressure: "Pore-pressure gradient (hydrostatic)",
  shmax_azimuth: "SHmax azimuth",
  mu_default: "Friction coefficient μ (default)",
  validation_plane: "Validation plane (published mean microseismic plane)",
};

/** Meaning of the verification levels used in `config/stress_state.yaml`. */
export const VERIFICATION_MEANING: Readonly<Record<string, string>> = {
  verbatim: "read verbatim from the cited text",
  snippet: "seen only in a summary; to be re-checked against the primary source",
  derived: "computed from other entries or from the job data",
};

/**
 * GDR submission pages that `data/README.md` cites. Only these get a link; other datasets are
 * credited as text.
 */
export const GDR_SUBMISSION_URLS: Readonly<Record<string, string>> = {
  "1379": "https://gdr.openei.org/submissions/1379",
  "1558": "https://gdr.openei.org/submissions/1558",
};

export interface DatasetCredit {
  /** The credit string exactly as the API returned it. */
  readonly text: string;
  /** Short name such as `GDR 1379`, or `null` when the credit names no GDR submission. */
  readonly label: string | null;
  /** True when the credit states a CC-BY license. */
  readonly ccBy: boolean;
  /** Official GDR page from `data/README.md`, or `null`. */
  readonly url: string | null;
}

const GDR_ID = /\bGDR\s+(?:submission\s+)?(\d{3,5})\b/i;
const CC_BY = /\bCC[\s-]?BY\b/i;

export function parseDatasetCredit(text: string): DatasetCredit {
  const id = GDR_ID.exec(text)?.[1] ?? null;
  return {
    text,
    label: id === null ? null : `GDR ${id}`,
    ccBy: CC_BY.test(text),
    url: id === null ? null : (GDR_SUBMISSION_URLS[id] ?? null),
  };
}

export interface StressSourceRow {
  readonly key: string;
  /** Human label, or the raw key when the key is unknown. */
  readonly label: string;
  readonly known: boolean;
  /** Citation text (may be empty when the source key has no citation). */
  readonly citation: string;
  /** `source key` from the trailing `[...]` block, or `null`. */
  readonly sourceKey: string | null;
  /** `verification` level from the trailing `[...]` block, or `null`. */
  readonly verification: string | null;
}

// "<citation> [source key: <key>]" or "<citation> [source key: <key>; verification: <level>]".
const SOURCE_SUFFIX = /^([\s\S]*?)\s*\[source key:\s*([^;\]]+?)\s*(?:;\s*verification:\s*([^\]]+?)\s*)?\]\s*$/;

/** Split a stress-source text into citation, source key and verification level. */
export function parseSourceText(
  text: string,
): Pick<StressSourceRow, "citation" | "sourceKey" | "verification"> {
  const match = SOURCE_SUFFIX.exec(text);
  if (match === null) {
    return { citation: text.trim(), sourceKey: null, verification: null };
  }
  return {
    citation: (match[1] ?? "").trim(),
    sourceKey: match[2] ?? null,
    verification: match[3] ?? null,
  };
}

/** Rows of the stress-source table: known keys in display order, then unknown keys as received. */
export function stressSourceRows(sources: Readonly<Record<string, string>>): StressSourceRow[] {
  const knownKeys = Object.keys(STRESS_SOURCE_LABELS).filter((key) => key in sources);
  const otherKeys = Object.keys(sources).filter((key) => !(key in STRESS_SOURCE_LABELS));
  return [...knownKeys, ...otherKeys].map((key) => {
    const label = STRESS_SOURCE_LABELS[key];
    return {
      key,
      label: label ?? key,
      known: label !== undefined,
      ...parseSourceText(sources[key] ?? ""),
    };
  });
}

/** Hours with no more decimals than needed (at most 2): `5`, `5.5`, `5.75`. */
function hoursText(hours: number): string {
  const abs = Math.abs(hours);
  const decimals = Number.isInteger(abs) ? 0 : Number.isInteger(abs * 10) ? 1 : 2;
  return formatNumber(abs, decimals);
}

/** A clock offset as a UTC designator: `-5` → `UTC−5 h`, `5.5` → `UTC+5.5 h`, `0` → `UTC±0 h`. */
export function formatClockOffset(offsetH: number): string {
  if (!Number.isFinite(offsetH)) return "—";
  const text = hoursText(offsetH);
  if (text === "0") return "UTC±0 h";
  return `UTC${offsetH < 0 ? "\u2212" : "+"}${text} h`;
}

/** The conversion the offset implies: `-5` → `t_UTC = t_local + 5 h`. */
export function formatClockConversion(offsetH: number): string {
  if (!Number.isFinite(offsetH)) return "—";
  const text = hoursText(offsetH);
  if (text === "0") return "t_UTC = t_local";
  return `t_UTC = t_local ${offsetH < 0 ? "+" : "\u2212"} ${text} h`;
}
