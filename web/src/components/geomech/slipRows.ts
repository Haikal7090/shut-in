/**
 * Pure view-model helpers for the geomechanics panel (Requirements 7.5, 8.2, 8.2a, 8.5, 8.5a).
 *
 * Nothing here computes physics. It groups the `SlipAssessment`s of `GET /slip/replay` by plane,
 * labels post-telemetry bounds, classifies each assessment for display (band, hydraulically open,
 * unavailable), compares the band with the assessment's own μ, and picks a common bar scale.
 */
import type { FaultPlane, FaultPlanesResponse, Scenario, SlipAssessment } from "../../api/types";

/** `SlipAssessment.reason` when `σn' <= 0` (core `geomech.slip.SIGMA_N_NONPOSITIVE`). */
export const SIGMA_N_NONPOSITIVE = "sigma_n_nonpositive";

/** Smallest right end of the slip-tendency bar scale. */
export const DEFAULT_TS_SCALE_MAX = 1.2;

/**
 * Which pressure an assessment was evaluated at:
 * - `current`: the recorded bottomhole pressure;
 * - `lower` / `upper`: post-telemetry bounds (pre-job hydrostatic / last recorded shut-in);
 * - `bounded`: post-telemetry, but not part of a lower/upper pair.
 */
export type BoundKind = "current" | "lower" | "upper" | "bounded";

export interface SlipEntry {
  readonly bound: BoundKind;
  readonly assessment: SlipAssessment;
}

export interface PlaneRowData {
  readonly planeId: string;
  /** From `GET /fault-planes`, `null` when the plane is not (yet) known there. */
  readonly plane: FaultPlane | null;
  /** Acute angle to the published reference plane, degrees; `null` when not reported. */
  readonly angleDeg: number | null;
  readonly withinTolerance: boolean | null;
  /** Slip assessments of this plane, lower bound first in post-telemetry mode. */
  readonly entries: readonly SlipEntry[];
  readonly postTelemetry: boolean;
}

export type BandVsMu = "below" | "reaches" | "above";

export type SlipStatus =
  | {
      readonly kind: "band";
      readonly min: number;
      readonly mid: number;
      readonly max: number;
      readonly mu: number;
      readonly vsMu: BandVsMu;
    }
  | { readonly kind: "open" }
  | { readonly kind: "unavailable"; readonly reason: string | null };

/** The σhmin value and its citation as reported by the core for one scenario. */
export interface ScenarioFacts {
  readonly gradientPsiPerFt: number;
  readonly source: string | null;
}

export type ScenarioFactsMap = Partial<Record<Scenario, ScenarioFacts>>;

function own<T>(record: { readonly [key: string]: T } | undefined, key: string): T | undefined {
  return record !== undefined && Object.hasOwn(record, key) ? record[key] : undefined;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function entriesFor(assessments: readonly SlipAssessment[]): SlipEntry[] {
  const post = assessments.some((a) => a.post_telemetry);
  if (!post) {
    return assessments.map((assessment) => ({ bound: "current", assessment }));
  }
  if (assessments.length === 2) {
    // The API sends (lower, upper); order by pressure so a reordering cannot swap the labels.
    const [a, b] = assessments;
    const [lower, upper] = b.p_pore_psi < a.p_pore_psi ? [b, a] : [a, b];
    return [
      { bound: "lower", assessment: lower },
      { bound: "upper", assessment: upper },
    ];
  }
  return assessments.map((assessment) => ({ bound: "bounded", assessment }));
}

/**
 * One row per plane: planes in `GET /fault-planes` order, then any plane that only appears in
 * `slips`, in first-seen order.
 */
export function buildPlaneRows(
  slips: readonly SlipAssessment[] | null,
  faultPlanes: FaultPlanesResponse | null,
): PlaneRowData[] {
  const byPlane = new Map<string, SlipAssessment[]>();
  for (const slip of slips ?? []) {
    const group = byPlane.get(slip.plane_id);
    if (group === undefined) {
      byPlane.set(slip.plane_id, [slip]);
    } else {
      group.push(slip);
    }
  }

  const order: string[] = [];
  const planes = new Map<string, FaultPlane>();
  for (const plane of faultPlanes?.planes ?? []) {
    if (!planes.has(plane.plane_id)) {
      planes.set(plane.plane_id, plane);
      order.push(plane.plane_id);
    }
  }
  for (const planeId of byPlane.keys()) {
    if (!planes.has(planeId)) order.push(planeId);
  }

  return order.map((planeId) => {
    const assessments = byPlane.get(planeId) ?? [];
    const angle = own(faultPlanes?.angle_to_reference_deg, planeId);
    const within = own(faultPlanes?.within_tolerance, planeId);
    return {
      planeId,
      plane: planes.get(planeId) ?? null,
      angleDeg: isFiniteNumber(angle) ? angle : null,
      withinTolerance: typeof within === "boolean" ? within : null,
      entries: entriesFor(assessments),
      postTelemetry: assessments.some((a) => a.post_telemetry),
    };
  });
}

/** How to show one assessment: a Ts band against its μ, hydraulically open, or unavailable. */
export function slipStatus(assessment: SlipAssessment): SlipStatus {
  const { ts_min: min, ts_mid: mid, ts_max: max, mu } = assessment;
  if (isFiniteNumber(min) && isFiniteNumber(mid) && isFiniteNumber(max)) {
    const vsMu: BandVsMu = min >= mu ? "above" : max >= mu ? "reaches" : "below";
    return { kind: "band", min, mid, max, mu, vsMu };
  }
  if (assessment.reason === SIGMA_N_NONPOSITIVE) {
    return { kind: "open" };
  }
  return { kind: "unavailable", reason: assessment.reason ?? null };
}

/**
 * Right end of the shared bar scale: at least `DEFAULT_TS_SCALE_MAX`, with headroom above the
 * largest `ts_max` and μ so every band and μ line fits. Display geometry only.
 */
export function bandScaleMax(slips: readonly SlipAssessment[] | null): number {
  let scaleMax = DEFAULT_TS_SCALE_MAX;
  for (const slip of slips ?? []) {
    if (isFiniteNumber(slip.ts_max)) scaleMax = Math.max(scaleMax, slip.ts_max * 1.1);
    if (isFiniteNumber(slip.mu)) scaleMax = Math.max(scaleMax, slip.mu * 1.25);
  }
  return scaleMax;
}

/** Position of `value` on `[0, scaleMax]` as a percentage clamped to `[0, 100]`. */
export function scalePct(value: number, scaleMax: number): number {
  if (!isFiniteNumber(value) || !(scaleMax > 0)) return 0;
  return Math.min(100, Math.max(0, (value / scaleMax) * 100));
}

/**
 * True when the displayed assessments do not match the selection yet: a different scenario, or a
 * different μ when one was requested (`mu` `null`/`undefined` means the configured default).
 */
export function isStale(
  slips: readonly SlipAssessment[] | null,
  scenario: Scenario,
  mu: number | null | undefined,
): boolean {
  if (slips === null) return false;
  return slips.some(
    (s) => s.scenario !== scenario || (isFiniteNumber(mu) && Math.abs(s.mu - mu) > 1e-9),
  );
}

/** The scenario and μ the displayed assessments were computed with (the first one's). */
export function displayedSettings(
  slips: readonly SlipAssessment[] | null,
): { readonly scenario: Scenario; readonly mu: number } | null {
  const first = slips?.[0];
  return first === undefined ? null : { scenario: first.scenario, mu: first.mu };
}

/** σhmin gradient and citation per scenario, from `inputs` / `sources` of the assessments. */
export function scenarioFacts(slips: readonly SlipAssessment[] | null): ScenarioFactsMap {
  const facts: ScenarioFactsMap = {};
  for (const slip of slips ?? []) {
    if (facts[slip.scenario] !== undefined) continue;
    const gradient = own(slip.inputs, "shmin_gradient_psi_per_ft");
    if (!isFiniteNumber(gradient)) continue;
    facts[slip.scenario] = {
      gradientPsiPerFt: gradient,
      source: own(slip.sources, "shmin_gradient_psi_per_ft") ?? null,
    };
  }
  return facts;
}

/** `prev` with the scenarios of `next` added or replaced; `prev` itself when nothing changed. */
export function mergeScenarioFacts(prev: ScenarioFactsMap, next: ScenarioFactsMap): ScenarioFactsMap {
  let merged = prev;
  for (const key of Object.keys(next) as Scenario[]) {
    const value = next[key];
    const old = prev[key];
    if (
      value !== undefined &&
      (old === undefined || old.gradientPsiPerFt !== value.gradientPsiPerFt || old.source !== value.source)
    ) {
      merged = { ...merged, [key]: value };
    }
  }
  return merged;
}

/** A value from `inputs`, or `null` when absent or not finite. */
export function inputValue(assessment: SlipAssessment, key: string): number | null {
  const value = own(assessment.inputs, key);
  return isFiniteNumber(value) ? value : null;
}

/** The citation of an input from `sources`, or `null`. */
export function inputSource(assessment: SlipAssessment, key: string): string | null {
  return own(assessment.sources, key) ?? null;
}
