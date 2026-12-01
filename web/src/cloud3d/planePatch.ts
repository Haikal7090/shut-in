/**
 * Display geometry of a fitted fault plane in the 3D event cloud (Requirement 7.4).
 *
 * Frame: (East, North, Down) in feet, the frame of `SeismicEvent` (`x_ft`, `y_ft`,
 * `depth_tvd_ft`) and of `FaultPlane.normal` / `centroid_ft`. Down is positive, so the 3D view
 * reverses its depth axis rather than this code flipping signs.
 *
 * - **Orientation and position come from the core.** The normal and the centroid are the PCA fit
 *   in the stage bundle (`shutin_core.geomech.planes`). Nothing here re-fits or changes them.
 * - **The patch extent is display-only.** A fitted plane is infinite; the rectangle drawn for it
 *   is sized to cover most of the cluster's verified events (`patchExtent`), or from `n_events`
 *   when those events are not available. It is not a fault size and is never used in physics.
 * - Pure: no React, no Plotly, inputs never mutated.
 */

/** A point or direction `(East, North, Down)`; points are in feet. */
export type Vec3 = readonly [number, number, number];

/** Orthonormal frame of a plane. */
export interface PlaneBasis {
  /** Unit normal pointing upward (`Down <= 0`), the sign convention of the core. */
  readonly normal: Vec3;
  /** Horizontal unit vector along strike (right-hand rule: the plane dips to its right). */
  readonly strike: Vec3;
  /** Unit vector down the dip, in the plane (`Down >= 0`). */
  readonly dip: Vec3;
}

/** Half-lengths of the drawn rectangle along strike and along dip, in feet. */
export interface PatchExtent {
  readonly halfStrikeFt: number;
  readonly halfDipFt: number;
  /** True when sized from the cluster's events, false for the `n_events` fallback. */
  readonly fromEvents: boolean;
}

/** Smallest drawn half-length (ft), so a tight cluster still shows a visible patch. */
export const PATCH_HALF_MIN_FT = 100;
/** Largest drawn half-length (ft), so one diffuse cluster cannot cover the whole scene. */
export const PATCH_HALF_MAX_FT = 2500;
/** The patch half-length covers this fraction of the events' in-plane distances from the centroid. */
export const PATCH_EVENT_QUANTILE = 0.9;
/** Fewer matched events than this: use the `n_events` fallback size. */
export const PATCH_MIN_EVENTS = 3;
/** Fallback half-length per square root of `n_events` (ft), before clamping. */
export const PATCH_FALLBACK_FT_PER_SQRT_N = 40;

// A normal whose horizontal part is this small is a horizontal plane: its strike is undefined.
const HORIZONTAL_TOL = 1e-9;

export function dot(a: Vec3, b: Vec3): number {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

export function cross(a: Vec3, b: Vec3): Vec3 {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

export function norm(a: Vec3): number {
  return Math.hypot(a[0], a[1], a[2]);
}

function isFiniteVec(a: Vec3): boolean {
  return Number.isFinite(a[0]) && Number.isFinite(a[1]) && Number.isFinite(a[2]);
}

function clamp(value: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, value));
}

/**
 * Orthonormal basis of the plane with this normal (any length, any sign).
 *
 * The normal is scaled to unit length and flipped to point upward, as the core stores it. With an
 * upward normal the horizontal part `(n_E, n_N)` points in the dip direction, so the right-hand-rule
 * strike is that direction turned 90° anticlockwise: `strike = (−n_N, n_E, 0) / h` with
 * `h = hypot(n_E, n_N)`, and `dip = normal × strike` points down the dip. A horizontal plane
 * (strike undefined) gets strike North and dip East, matching the core's `strike = 0` report.
 *
 * @throws RangeError when the normal has a non-finite component or zero length.
 */
export function planeBasis(normal: Vec3): PlaneBasis {
  const length = norm(normal);
  if (!isFiniteVec(normal) || !(length > 0) || !Number.isFinite(length)) {
    throw new RangeError(`plane normal must be finite and non-zero, got [${normal.join(", ")}]`);
  }
  const sign = normal[2] > 0 ? -1 : 1;
  const n: Vec3 = [
    (sign * normal[0]) / length,
    (sign * normal[1]) / length,
    (sign * normal[2]) / length,
  ];
  const h = Math.hypot(n[0], n[1]);
  const strike: Vec3 = h > HORIZONTAL_TOL ? [-n[1] / h, n[0] / h, 0] : [0, 1, 0];
  const d = cross(n, strike);
  const dLength = norm(d);
  const dip: Vec3 = [d[0] / dLength, d[1] / dLength, d[2] / dLength];
  return { normal: n, strike, dip };
}

/**
 * The four corners of the drawn rectangle, in perimeter order: up-dip edge first (from the
 * strike's start to its end), then the down-dip edge back. Every corner lies on the plane through
 * `centroid` with the basis normal.
 *
 * @throws RangeError when the centroid is not finite or a half-length is negative or not finite.
 */
export function patchCorners(
  centroid: Vec3,
  basis: PlaneBasis,
  halfStrikeFt: number,
  halfDipFt: number,
): readonly [Vec3, Vec3, Vec3, Vec3] {
  if (!isFiniteVec(centroid)) {
    throw new RangeError(`plane centroid must be finite, got [${centroid.join(", ")}]`);
  }
  for (const half of [halfStrikeFt, halfDipFt]) {
    if (!Number.isFinite(half) || half < 0) {
      throw new RangeError(`patch half-length must be finite and >= 0 ft, got ${half}`);
    }
  }
  const { strike: s, dip: d } = basis;
  const at = (a: number, b: number): Vec3 => [
    centroid[0] + a * s[0] + b * d[0],
    centroid[1] + a * s[1] + b * d[1],
    centroid[2] + a * s[2] + b * d[2],
  ];
  return [
    at(-halfStrikeFt, -halfDipFt),
    at(halfStrikeFt, -halfDipFt),
    at(halfStrikeFt, halfDipFt),
    at(-halfStrikeFt, halfDipFt),
  ];
}

/** Fallback half-length from the plane's event count: `40 ft · √n_events`, clamped. */
export function fallbackHalfSizeFt(nEvents: number): number {
  const n = Number.isFinite(nEvents) ? Math.max(0, nEvents) : 0;
  return clamp(PATCH_FALLBACK_FT_PER_SQRT_N * Math.sqrt(n), PATCH_HALF_MIN_FT, PATCH_HALF_MAX_FT);
}

/** Nearest-rank quantile of non-negative values (sorted in place). */
function quantile(values: Float64Array, q: number): number {
  values.sort();
  const rank = Math.max(1, Math.ceil(q * values.length));
  return values[rank - 1];
}

/**
 * Display extent of a plane's patch.
 *
 * From the cluster's events when at least `PATCH_MIN_EVENTS` finite points are given: each
 * half-length is the `PATCH_EVENT_QUANTILE` quantile of the events' absolute in-plane offsets from
 * the centroid along strike and along dip. Otherwise both half-lengths are
 * `fallbackHalfSizeFt(nEvents)`. Both are clamped to `[PATCH_HALF_MIN_FT, PATCH_HALF_MAX_FT]`.
 */
export function patchExtent(
  centroid: Vec3,
  basis: PlaneBasis,
  points: readonly Vec3[],
  nEvents: number,
): PatchExtent {
  const along = new Float64Array(points.length);
  const down = new Float64Array(points.length);
  let count = 0;
  if (isFiniteVec(centroid)) {
    for (const p of points) {
      if (!isFiniteVec(p)) {
        continue;
      }
      const offset: Vec3 = [p[0] - centroid[0], p[1] - centroid[1], p[2] - centroid[2]];
      along[count] = Math.abs(dot(offset, basis.strike));
      down[count] = Math.abs(dot(offset, basis.dip));
      count += 1;
    }
  }
  if (count < PATCH_MIN_EVENTS) {
    const half = fallbackHalfSizeFt(nEvents);
    return { halfStrikeFt: half, halfDipFt: half, fromEvents: false };
  }
  return {
    halfStrikeFt: clamp(
      quantile(along.subarray(0, count), PATCH_EVENT_QUANTILE),
      PATCH_HALF_MIN_FT,
      PATCH_HALF_MAX_FT,
    ),
    halfDipFt: clamp(
      quantile(down.subarray(0, count), PATCH_EVENT_QUANTILE),
      PATCH_HALF_MIN_FT,
      PATCH_HALF_MAX_FT,
    ),
    fromEvents: true,
  };
}
