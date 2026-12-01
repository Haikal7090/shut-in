import fc from "fast-check";
import { describe, expect, it } from "vitest";

import {
  PATCH_HALF_MAX_FT,
  PATCH_HALF_MIN_FT,
  type Vec3,
  dot,
  fallbackHalfSizeFt,
  norm,
  patchCorners,
  patchExtent,
  planeBasis,
} from "./planePatch";

const DEG = Math.PI / 180;

/** Upward normal (East, North, Down) of a right-hand-rule strike/dip (core convention). */
function normalFromStrikeDip(strikeDeg: number, dipDeg: number): Vec3 {
  const s = strikeDeg * DEG;
  const d = dipDeg * DEG;
  return [Math.sin(d) * Math.cos(s), -Math.sin(d) * Math.sin(s), -Math.cos(d)];
}

/** Azimuth (degrees clockwise from North) of the horizontal part of a vector. */
function azimuthDeg(v: Vec3): number {
  return (((Math.atan2(v[0], v[1]) / DEG) % 360) + 360) % 360;
}

function angleDiffDeg(a: number, b: number): number {
  const d = Math.abs(a - b) % 360;
  return Math.min(d, 360 - d);
}

describe("planeBasis", () => {
  it("gives strike North and dip East-and-down for a plane striking N, dipping 60° E", () => {
    const basis = planeBasis(normalFromStrikeDip(0, 60));
    expect(basis.strike[0]).toBeCloseTo(0, 12);
    expect(basis.strike[1]).toBeCloseTo(1, 12);
    expect(basis.strike[2]).toBe(0);
    expect(basis.dip[0]).toBeCloseTo(0.5, 12);
    expect(basis.dip[1]).toBeCloseTo(0, 12);
    expect(basis.dip[2]).toBeCloseTo(Math.sqrt(3) / 2, 12);
  });

  it("flips a downward normal to point up and normalizes it", () => {
    const basis = planeBasis([0, 0, 5]);
    expect(Math.abs(basis.normal[0])).toBe(0);
    expect(Math.abs(basis.normal[1])).toBe(0);
    expect(basis.normal[2]).toBe(-1);
    // Horizontal plane: strike undefined, reported as North (strike 0, as the core does).
    expect(basis.strike).toEqual([0, 1, 0]);
    expect(basis.dip[0]).toBeCloseTo(1, 12);
  });

  it("rejects a zero or non-finite normal", () => {
    expect(() => planeBasis([0, 0, 0])).toThrow(RangeError);
    expect(() => planeBasis([Number.NaN, 0, 1])).toThrow(RangeError);
  });

  it("property: the basis is orthonormal, strike matches the right-hand rule, dip points down", () => {
    fc.assert(
      fc.property(
        fc.double({ min: 0, max: 359.999, noNaN: true }),
        fc.double({ min: 0.5, max: 90, noNaN: true }),
        (strikeDeg, dipDeg) => {
          const { normal, strike, dip } = planeBasis(normalFromStrikeDip(strikeDeg, dipDeg));
          for (const v of [normal, strike, dip]) {
            expect(norm(v)).toBeCloseTo(1, 9);
          }
          expect(Math.abs(dot(normal, strike))).toBeLessThan(1e-9);
          expect(Math.abs(dot(normal, dip))).toBeLessThan(1e-9);
          expect(Math.abs(dot(strike, dip))).toBeLessThan(1e-9);
          expect(dip[2]).toBeGreaterThanOrEqual(0);
          // Vertical planes have a 180° strike ambiguity in the core; skip the azimuth check there.
          if (dipDeg < 89.9) {
            expect(angleDiffDeg(azimuthDeg(strike), strikeDeg)).toBeLessThan(1e-6);
            expect(Math.asin(Math.min(1, dip[2])) / DEG).toBeCloseTo(dipDeg, 6);
          }
        },
      ),
      { numRuns: 200 },
    );
  });
});

describe("patchCorners", () => {
  it("property: every corner lies on the plane, at hypot(a, b) from the centroid", () => {
    fc.assert(
      fc.property(
        fc.double({ min: 0, max: 359.999, noNaN: true }),
        fc.double({ min: 0, max: 90, noNaN: true }),
        fc.tuple(
          fc.double({ min: -10_000, max: 10_000, noNaN: true }),
          fc.double({ min: -10_000, max: 10_000, noNaN: true }),
          fc.double({ min: 0, max: 12_000, noNaN: true }),
        ),
        fc.double({ min: 0, max: 3_000, noNaN: true }),
        fc.double({ min: 0, max: 3_000, noNaN: true }),
        (strikeDeg, dipDeg, centroid, halfStrike, halfDip) => {
          const basis = planeBasis(normalFromStrikeDip(strikeDeg, dipDeg));
          const corners = patchCorners(centroid, basis, halfStrike, halfDip);
          expect(corners).toHaveLength(4);
          for (const corner of corners) {
            const offset: Vec3 = [corner[0] - centroid[0], corner[1] - centroid[1], corner[2] - centroid[2]];
            expect(Math.abs(dot(offset, basis.normal))).toBeLessThan(1e-6);
            expect(norm(offset)).toBeCloseTo(Math.hypot(halfStrike, halfDip), 6);
          }
        },
      ),
      { numRuns: 200 },
    );
  });

  it("puts the up-dip edge first: its corners are shallower for a dipping plane", () => {
    const basis = planeBasis(normalFromStrikeDip(15, 80));
    const [a, b, c, d] = patchCorners([100, 200, 8_500], basis, 500, 300);
    expect(a[2]).toBeCloseTo(b[2], 9);
    expect(c[2]).toBeCloseTo(d[2], 9);
    expect(a[2]).toBeLessThan(c[2]);
  });

  it("rejects a negative half-length or a non-finite centroid", () => {
    const basis = planeBasis([0, 0, -1]);
    expect(() => patchCorners([0, 0, 0], basis, -1, 10)).toThrow(RangeError);
    expect(() => patchCorners([0, Number.NaN, 0], basis, 1, 10)).toThrow(RangeError);
  });
});

describe("patchExtent", () => {
  const basis = planeBasis(normalFromStrikeDip(0, 90)); // vertical plane striking North
  const centroid: Vec3 = [0, 0, 8_000];

  it("sizes the patch from the events' in-plane spread (90 % quantile)", () => {
    // Ten events along strike at 100..1000 ft North and along dip at 50..500 ft down.
    const points: Vec3[] = Array.from({ length: 10 }, (_, i) => [0, (i + 1) * 100, 8_000 + (i + 1) * 50]);
    const extent = patchExtent(centroid, basis, points, 10);
    expect(extent.fromEvents).toBe(true);
    expect(extent.halfStrikeFt).toBeCloseTo(900, 6);
    expect(extent.halfDipFt).toBeCloseTo(450, 6);
  });

  it("clamps to the display limits", () => {
    const tight: Vec3[] = [
      [0, 1, 8_000],
      [0, -1, 8_001],
      [0, 2, 7_999],
    ];
    const extent = patchExtent(centroid, basis, tight, 3);
    expect(extent.halfStrikeFt).toBe(PATCH_HALF_MIN_FT);
    expect(extent.halfDipFt).toBe(PATCH_HALF_MIN_FT);

    const wide: Vec3[] = [
      [0, 50_000, 8_000],
      [0, -50_000, 8_000],
      [0, 40_000, 8_000],
    ];
    expect(patchExtent(centroid, basis, wide, 3).halfStrikeFt).toBe(PATCH_HALF_MAX_FT);
  });

  it("falls back to the n_events size with fewer than 3 usable events", () => {
    const extent = patchExtent(centroid, basis, [[0, 10, 8_000], [Number.NaN, 0, 0]], 400);
    expect(extent).toEqual({ halfStrikeFt: 800, halfDipFt: 800, fromEvents: false });
  });

  it("property: the fallback size grows with n_events and stays within the limits", () => {
    fc.assert(
      fc.property(fc.nat({ max: 100_000 }), fc.nat({ max: 100_000 }), (a, b) => {
        const [lo, hi] = a <= b ? [a, b] : [b, a];
        expect(fallbackHalfSizeFt(lo)).toBeLessThanOrEqual(fallbackHalfSizeFt(hi));
        expect(fallbackHalfSizeFt(hi)).toBeGreaterThanOrEqual(PATCH_HALF_MIN_FT);
        expect(fallbackHalfSizeFt(hi)).toBeLessThanOrEqual(PATCH_HALF_MAX_FT);
      }),
    );
  });
});
