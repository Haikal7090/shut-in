import fc from "fast-check";
import { describe, expect, it } from "vitest";

import type { FaultPlane, SeismicEvent, WellTrajectoryPoint } from "../api/types";
import { prepareEvents } from "../replay/visible";
import { COLOR_TOKENS } from "../theme/tokens";
import {
  GLOW_ALPHA_MAX,
  MARKER_SIZE_MAX_PX,
  MARKER_SIZE_MIN_PX,
  PLANE_OPACITY,
  type Mesh3DTrace,
  type Scatter3DTrace,
  buildCloudColumns,
  buildFixedCloud,
  buildPlanePatches,
  cloudLayout,
  cloudTraces,
  createEventTraceMemo,
  drawSignature,
  eventTrace,
  glowFactor,
  glowTrace,
  markerSizePx,
  planeTraces,
  rgba,
  trajectoryLabel,
  trajectoryTrace,
} from "./traces";

const T0 = Date.parse("2022-04-21T16:00:00Z");
const MIN = 60_000;

function ev(minute: number, overrides: Partial<SeismicEvent> = {}): SeismicEvent {
  return {
    origin_utc: new Date(T0 + minute * MIN).toISOString(),
    x_ft: 100 + minute,
    y_ft: 200,
    depth_tvd_ft: 8_000 + minute,
    mw: 0.1,
    quality: "verified",
    cluster_id: "Cluster-1",
    error_ft: 10,
    location_method: "L2 msmx",
    ...overrides,
  };
}

function plane(overrides: Partial<FaultPlane> = {}): FaultPlane {
  return {
    plane_id: "Fault-1",
    cluster_id: "Cluster-1",
    strike_deg: 15,
    dip_deg: 80,
    // Upward normal of strike N15°E, dip 80° (East, North, Down).
    normal: [
      Math.sin(80 * (Math.PI / 180)) * Math.cos(15 * (Math.PI / 180)),
      -Math.sin(80 * (Math.PI / 180)) * Math.sin(15 * (Math.PI / 180)),
      -Math.cos(80 * (Math.PI / 180)),
    ],
    centroid_ft: [110, 200, 8_010],
    n_events: 40,
    planarity: 0.87,
    ...overrides,
  };
}

describe("markerSizePx (display scaling)", () => {
  it("gives the minimum size to a missing Mw", () => {
    expect(markerSizePx(null)).toBe(MARKER_SIZE_MIN_PX);
    expect(markerSizePx(undefined)).toBe(MARKER_SIZE_MIN_PX);
    expect(markerSizePx(Number.NaN)).toBe(MARKER_SIZE_MIN_PX);
  });

  it("clamps outside the mapped Mw range", () => {
    expect(markerSizePx(-3)).toBe(MARKER_SIZE_MIN_PX);
    expect(markerSizePx(4)).toBe(MARKER_SIZE_MAX_PX);
  });

  it("property: size is bounded and non-decreasing in Mw over the valid range", () => {
    fc.assert(
      fc.property(
        fc.double({ min: -3, max: 4, noNaN: true }),
        fc.double({ min: -3, max: 4, noNaN: true }),
        (a, b) => {
          const [lo, hi] = a <= b ? [a, b] : [b, a];
          expect(markerSizePx(lo)).toBeLessThanOrEqual(markerSizePx(hi));
          for (const mw of [lo, hi]) {
            expect(markerSizePx(mw)).toBeGreaterThanOrEqual(MARKER_SIZE_MIN_PX);
            expect(markerSizePx(mw)).toBeLessThanOrEqual(MARKER_SIZE_MAX_PX);
          }
        },
      ),
    );
  });
});

describe("event columns and traces", () => {
  const prepared = prepareEvents([
    ev(1),
    ev(2, { quality: "low_confidence", mw: null, location_method: "Boot msmx" }),
    ev(3, { quality: "unlocated", x_ft: null, y_ft: null, depth_tvd_ft: null }),
    ev(4, { quality: "check_shot", location_method: "L2 Check" }),
    ev(5, { x_ft: null }),
    ev(6, { mw: 1.26 }),
  ]);

  it("keeps only located verified / low-confidence events with all coordinates", () => {
    const columns = buildCloudColumns(prepared);
    expect(columns.verified.x).toEqual([101, 106]);
    expect(Array.from(columns.verified.originMs)).toEqual([T0 + MIN, T0 + 6 * MIN]);
    expect(columns.low_confidence.x).toEqual([102]);
    expect(columns.verified.size[1]).toBeGreaterThan(columns.verified.size[0]);
    expect(columns.low_confidence.size[0]).toBe(MARKER_SIZE_MIN_PX);
  });

  it("writes hover text with the UTC origin, Mw (or n/a), tier and cluster", () => {
    const columns = buildCloudColumns(prepared);
    expect(columns.verified.text[1]).toBe(
      "16:06:00 UTC<br>Mw 1.26<br>Depth 8,006 ft TVD<br>verified (L2)<br>Cluster-1",
    );
    expect(columns.low_confidence.text[0]).toContain("Mw n/a");
    expect(columns.low_confidence.text[0]).toContain("low confidence (Bootstrap)");
  });

  it("styles the tiers by color and symbol, and draws only the first `count` events", () => {
    const columns = buildCloudColumns(prepared);
    const verified = eventTrace(columns.verified, 1);
    expect(verified.marker?.color).toBe(COLOR_TOKENS["--ecto"]);
    expect(verified.marker?.symbol).toBe("circle");
    expect(verified.x).toEqual([101]);
    const low = eventTrace(columns.low_confidence, 99);
    expect(low.marker?.color).toBe(COLOR_TOKENS["--ecto-dim"]);
    expect(low.marker?.symbol).toBe("circle-open");
    expect(low.x).toHaveLength(1);
  });

  it("reuses the trace object while the count is unchanged", () => {
    const memo = createEventTraceMemo(buildCloudColumns(prepared));
    const first = memo("verified", 1);
    expect(memo("verified", 1)).toBe(first);
    expect(memo("verified", 2)).not.toBe(first);
  });
});

describe("glow", () => {
  it("property: the glow factor is in [0, 1] and fades with age", () => {
    fc.assert(
      fc.property(
        fc.double({ min: 0, max: 1e7, noNaN: true }),
        fc.double({ min: 0, max: 1e7, noNaN: true }),
        fc.double({ min: 1, max: 1e7, noNaN: true }),
        (a, b, windowMs) => {
          const [young, old] = a <= b ? [a, b] : [b, a];
          const f = glowFactor(young, windowMs);
          expect(f).toBeGreaterThanOrEqual(0);
          expect(f).toBeLessThanOrEqual(1);
          expect(glowFactor(old, windowMs)).toBeLessThanOrEqual(f);
        },
      ),
    );
  });

  it("covers only events in (t − window, t], brighter when younger", () => {
    const columns = buildCloudColumns(prepareEvents([ev(0), ev(10), ev(25), ev(40), ev(50)]));
    const trace = glowTrace(columns, T0 + 40 * MIN, 30 * MIN);
    expect(trace.x).toEqual([125, 140]);
    expect(trace.marker?.color).toEqual([
      rgba(COLOR_TOKENS["--ecto"], GLOW_ALPHA_MAX / 2),
      rgba(COLOR_TOKENS["--ecto"], GLOW_ALPHA_MAX),
    ]);
    expect(trace.hoverinfo).toBe("skip");
    expect(glowTrace(columns, T0 + 40 * MIN, 0).x).toEqual([]);
  });
});

describe("well trajectory", () => {
  const points: WellTrajectoryPoint[] = [
    { x_ft: 0, y_ft: 0, depth_tvd_ft: 7_500, md_ft: null },
    { x_ft: 50, y_ft: 20, depth_tvd_ft: 8_200, md_ft: 9_000 },
    { x_ft: 90, y_ft: 40, depth_tvd_ft: 8_900, md_ft: null },
  ];

  it("labels the source, and says when the path is the check-shot fallback", () => {
    expect(trajectoryLabel("GDR 1283 survey", 120)).toBe("Well 16A(78)-32 path (GDR 1283 survey)");
    expect(trajectoryLabel("check_shot_fallback", 3)).toBe(
      "Well path: check-shot fallback (3 points, approximate)",
    );
    expect(trajectoryLabel("check_shot_fallback", 0)).toBe("Well path: not available");
  });

  it("dashes the approximate path and marks its stations; the survey is a solid line", () => {
    const fallback = trajectoryTrace(points, "check_shot_fallback");
    expect(fallback.z).toEqual([7_500, 8_200, 8_900]);
    expect(fallback.line?.dash).toBe("dash");
    expect(fallback.mode).toBe("lines+markers");
    expect(fallback.text?.[1]).toContain("MD 9,000 ft");
    const survey = trajectoryTrace(points, "GDR 1283 survey");
    expect(survey.line?.dash).toBe("solid");
    expect(survey.mode).toBe("lines");
  });
});

describe("fault plane patches", () => {
  const prepared = prepareEvents([ev(1), ev(2), ev(3), ev(4), ev(5, { quality: "low_confidence" })]);

  it("draws a translucent patch per plane with its bundle values in the hover", () => {
    const patches = buildPlanePatches([plane()], prepared);
    expect(patches).toHaveLength(1);
    expect(patches[0].extent.fromEvents).toBe(true);
    const traces = planeTraces(patches);
    const mesh = traces.find((t): t is Mesh3DTrace => t.type === "mesh3d");
    expect(mesh?.opacity).toBe(PLANE_OPACITY);
    expect(PLANE_OPACITY).toBeLessThan(1);
    expect(mesh?.x).toHaveLength(4);
    expect(mesh?.text[0]).toContain("Fault-1 (Cluster-1)");
    expect(mesh?.text[0]).toContain("strike 15° · dip 80°");
    expect(mesh?.text[0]).toContain("display only");
    const labels = traces.find((t): t is Scatter3DTrace => t.type === "scatter3d" && t.mode === "text");
    expect(labels?.text).toEqual(["Fault-1"]);
  });

  it("skips a plane with an unusable normal and keeps the others", () => {
    const patches = buildPlanePatches(
      [plane({ plane_id: "Bad", normal: [0, 0, 0] }), plane({ plane_id: "Fault-2", cluster_id: "none" })],
      prepared,
    );
    expect(patches.map((p) => p.plane.plane_id)).toEqual(["Fault-2"]);
    expect(patches[0].extent.fromEvents).toBe(false);
  });
});

describe("figure", () => {
  const prepared = prepareEvents([ev(1), ev(2, { quality: "low_confidence" }), ev(3)]);
  const fixed = buildFixedCloud(prepared, [plane()], [], "check_shot_fallback");

  it("reverses the depth axis, keeps equal axis scales and the camera", () => {
    const layout = cloudLayout();
    expect(layout.scene?.zaxis?.autorange).toBe("reversed");
    expect(layout.scene?.zaxis?.title).toMatchObject({ text: "Depth TVD (ft, down)" });
    expect(layout.scene?.aspectmode).toBe("data");
    expect(layout.uirevision).toBeTruthy();
  });

  it("draws only the events up to the clock, with the glow only when enabled", () => {
    const memo = createEventTraceMemo(fixed.columns);
    const traces = cloudTraces(fixed, memo, T0 + 2 * MIN, { enabled: false, windowMs: 30 * MIN });
    const byUid = new Map(traces.map((t) => [t.uid, t]));
    expect(byUid.has("glow")).toBe(false);
    expect(byUid.get("events-verified")?.x).toEqual([101]);
    expect(byUid.get("events-low_confidence")?.x).toEqual([102]);
    expect(byUid.has("well")).toBe(true);
    expect(byUid.has("extent")).toBe(true);

    const glowing = cloudTraces(fixed, memo, T0 + 2 * MIN, { enabled: true, windowMs: 30 * MIN });
    expect(glowing.some((t) => t.uid === "glow")).toBe(true);
  });

  it("changes the draw signature only when the picture changes", () => {
    const off = { enabled: false, windowMs: 30 * MIN };
    expect(drawSignature(fixed, T0 + 2 * MIN, off)).toBe(drawSignature(fixed, T0 + 2.5 * MIN, off));
    expect(drawSignature(fixed, T0 + 2 * MIN, off)).not.toBe(drawSignature(fixed, T0 + 3 * MIN, off));
    const on = { enabled: true, windowMs: 30 * MIN };
    expect(drawSignature(fixed, T0 + 2 * MIN, on)).not.toBe(drawSignature(fixed, T0 + 2.5 * MIN, on));
    // Long after the last event nothing glows: the picture is static again.
    expect(drawSignature(fixed, T0 + 120 * MIN, on)).toBe(drawSignature(fixed, T0 + 121 * MIN, on));
  });
});
