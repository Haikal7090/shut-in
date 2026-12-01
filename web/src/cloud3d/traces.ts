/**
 * Plotly traces and layout of the 3D event cloud (Requirements 4.2, 4.3, 7.4, 2.4).
 *
 * Frame: x = East (ft), y = North (ft), z = depth TVD (ft, positive down), straight from the
 * bundle. The depth axis is drawn reversed (`autorange: "reversed"`), so deeper events sit lower
 * on screen; no coordinate is negated.
 *
 * - **Events.** Only `verified` and `low_confidence` events with all three coordinates are drawn
 *   (unlocated events and check shots never are, Requirement 2.4). Each tier is its own trace,
 *   with its own color and symbol, so the tiers differ by more than color: verified = filled
 *   circle in `--ecto`, low confidence = open circle in `--ecto-dim`.
 * - **Size ∝ Mw** (`markerSizePx`): display scaling only, not physics. Missing Mw gets the
 *   smallest size.
 * - **Glow** (`glowTrace`): a translucent halo on events younger than the glow window, fading
 *   linearly with age. Display only; the component drops it under `prefers-reduced-motion`.
 * - **Well path** with its source label; the check-shot fallback is dashed and says so.
 * - **Fault planes**: translucent patches from the bundle's PCA normal and centroid
 *   (`planePatch.ts`); the patch size is display-only.
 * - Every number in hover text is a bundle value, only formatted here.
 * - Pure: no React, no DOM, no Plotly import (types only).
 */
import type { Layout } from "plotly.js-dist-min";

import type { FaultPlane, QualityTier, SeismicEvent, WellTrajectoryPoint } from "../api/types";
import { type PreparedEvents, upperBound } from "../replay/visible";
import { COLOR_TOKENS, FONT_TOKENS } from "../theme/tokens";
import { formatMw, formatNumber, formatUtc } from "../util/format";
import {
  type PatchExtent,
  type PlaneBasis,
  type Vec3,
  patchCorners,
  patchExtent,
  planeBasis,
} from "./planePatch";

// --- Trace shapes (the subset of Plotly attributes this view uses) ------------------------------

export interface Scatter3DTrace {
  type: "scatter3d";
  uid: string;
  name: string;
  mode: "markers" | "lines" | "lines+markers" | "text";
  x: (number | null)[];
  y: (number | null)[];
  z: (number | null)[];
  text?: string[];
  hovertemplate?: string;
  hoverinfo?: "skip";
  marker?: {
    size: number | number[];
    color: string | string[];
    symbol?: string;
    opacity?: number;
  };
  line?: { color: string; width: number; dash?: "solid" | "dash" };
  textfont?: { family: string; size: number; color: string };
  textposition?: "top center";
  showlegend: boolean;
  legendgroup?: string;
}

export interface Mesh3DTrace {
  type: "mesh3d";
  uid: string;
  name: string;
  x: number[];
  y: number[];
  z: number[];
  i: number[];
  j: number[];
  k: number[];
  color: string;
  opacity: number;
  flatshading: boolean;
  lighting: { ambient: number; diffuse: number; specular: number; roughness: number; fresnel: number };
  text: string[];
  hovertemplate: string;
  showscale: boolean;
  showlegend: boolean;
  legendgroup: string;
}

export type CloudTrace = Scatter3DTrace | Mesh3DTrace;

// --- Small helpers -----------------------------------------------------------------------------

function clamp(value: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, value));
}

function isNum(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** `rgba(r, g, b, a)` from a `#RRGGBB` token. */
export function rgba(hex: string, alpha: number): string {
  const match = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  if (match === null) {
    throw new RangeError(`expected a #RRGGBB color, got "${hex}"`);
  }
  const [r, g, b] = match.slice(1).map((part) => Number.parseInt(part, 16));
  return `rgba(${r}, ${g}, ${b}, ${Number(clamp(alpha, 0, 1).toFixed(3))})`;
}

/** Escape text for Plotly's pseudo-HTML hover labels (bundle strings are data, not markup). */
export function escapeHover(text: string): string {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

const HOVER_TEXT_ONLY = "%{text}<extra></extra>";

// --- Tiers -------------------------------------------------------------------------------------

/** Location tiers drawn in 3D. Unlocated events and check shots are never drawn. */
export type CloudTier = Extract<QualityTier, "verified" | "low_confidence">;
export const CLOUD_TIERS: readonly CloudTier[] = ["verified", "low_confidence"];

export interface TierStyle {
  readonly legend: string;
  readonly hover: string;
  readonly color: string;
  readonly symbol: "circle" | "circle-open";
  readonly opacity: number;
}

export const TIER_STYLE: Readonly<Record<CloudTier, TierStyle>> = {
  verified: {
    legend: "Verified events (L2)",
    hover: "verified (L2)",
    color: COLOR_TOKENS["--ecto"],
    symbol: "circle",
    // Translucent: the dense Stage 3 cloud (8,000+ visible events) must not hide the planes.
    opacity: 0.55,
  },
  low_confidence: {
    legend: "Low-confidence events (Bootstrap)",
    hover: "low confidence (Bootstrap): location and Mw approximate",
    color: COLOR_TOKENS["--ecto-dim"],
    symbol: "circle-open",
    opacity: 0.38,
  },
};

function isCloudTier(quality: QualityTier): quality is CloudTier {
  return quality === "verified" || quality === "low_confidence";
}

// --- Marker size (display scaling, not physics) ------------------------------------------------

/** Marker diameter (px) for missing Mw and for Mw at or below `MARKER_MW_LOW`. */
export const MARKER_SIZE_MIN_PX = 1.8;
/** Marker diameter (px) for Mw at or above `MARKER_MW_HIGH`. */
export const MARKER_SIZE_MAX_PX = 11;
/** Mw mapped to the smallest marker. */
export const MARKER_MW_LOW = -2;
/** Mw mapped to the largest marker (the catalogue maximum is Mw 1.29). */
export const MARKER_MW_HIGH = 1.5;

/**
 * Marker diameter in px, linear in Mw between `MARKER_MW_LOW` and `MARKER_MW_HIGH` and clamped
 * outside. A missing or non-finite Mw gets `MARKER_SIZE_MIN_PX`. Display scaling only.
 */
export function markerSizePx(mw: number | null | undefined): number {
  if (!isNum(mw)) {
    return MARKER_SIZE_MIN_PX;
  }
  const fraction = (clamp(mw, MARKER_MW_LOW, MARKER_MW_HIGH) - MARKER_MW_LOW) / (MARKER_MW_HIGH - MARKER_MW_LOW);
  return MARKER_SIZE_MIN_PX + fraction * (MARKER_SIZE_MAX_PX - MARKER_SIZE_MIN_PX);
}

// --- Event columns -----------------------------------------------------------------------------

/** One tier's drawable events, in origin order, as Plotly-ready columns. */
export interface TierColumns {
  readonly tier: CloudTier;
  /** Ascending origin times (UTC epoch ms). */
  readonly originMs: Float64Array;
  readonly x: readonly number[];
  readonly y: readonly number[];
  readonly z: readonly number[];
  readonly size: readonly number[];
  readonly text: readonly string[];
}

export type CloudColumns = Readonly<Record<CloudTier, TierColumns>>;

/** Hover text of one event: origin (UTC), Mw (or "Mw n/a"), depth, tier, cluster. */
export function eventHoverText(event: SeismicEvent, tier: CloudTier): string {
  const mw = isNum(event.mw) ? formatMw(event.mw) : "Mw n/a";
  return [
    formatUtc(event.origin_utc),
    mw,
    `Depth ${formatNumber(event.depth_tvd_ft, 0)} ft TVD`,
    TIER_STYLE[tier].hover,
    event.cluster_id ?? "no cluster",
  ]
    .map(escapeHover)
    .join("<br>");
}

interface ColumnBuilder {
  origin: number[];
  x: number[];
  y: number[];
  z: number[];
  size: number[];
  text: string[];
}

function emptyBuilder(): ColumnBuilder {
  return { origin: [], x: [], y: [], z: [], size: [], text: [] };
}

/**
 * Split the prepared events into per-tier columns, once per bundle. Events of other tiers and
 * events missing a coordinate are left out. Origin order is kept.
 */
export function buildCloudColumns(prepared: PreparedEvents): CloudColumns {
  const builders: Record<CloudTier, ColumnBuilder> = {
    verified: emptyBuilder(),
    low_confidence: emptyBuilder(),
  };
  prepared.events.forEach((event, index) => {
    if (!isCloudTier(event.quality)) {
      return;
    }
    const { x_ft, y_ft, depth_tvd_ft } = event;
    if (!isNum(x_ft) || !isNum(y_ft) || !isNum(depth_tvd_ft)) {
      return;
    }
    const b = builders[event.quality];
    b.origin.push(prepared.originMs[index]);
    b.x.push(x_ft);
    b.y.push(y_ft);
    b.z.push(depth_tvd_ft);
    b.size.push(markerSizePx(event.mw));
    b.text.push(eventHoverText(event, event.quality));
  });
  const finish = (tier: CloudTier): TierColumns => {
    const b = builders[tier];
    return { tier, originMs: Float64Array.from(b.origin), x: b.x, y: b.y, z: b.z, size: b.size, text: b.text };
  };
  return { verified: finish("verified"), low_confidence: finish("low_confidence") };
}

/** Events of the tier with origin `<= tMs` (they are the first ones, in origin order). */
export function visibleInTier(columns: TierColumns, tMs: number): number {
  return upperBound(columns.originMs, tMs);
}

/** Trace of the first `count` events of a tier. */
export function eventTrace(columns: TierColumns, count: number): Scatter3DTrace {
  const n = clamp(Math.floor(count), 0, columns.x.length);
  const style = TIER_STYLE[columns.tier];
  return {
    type: "scatter3d",
    uid: `events-${columns.tier}`,
    name: style.legend,
    legendgroup: `events-${columns.tier}`,
    mode: "markers",
    x: columns.x.slice(0, n),
    y: columns.y.slice(0, n),
    z: columns.z.slice(0, n),
    text: columns.text.slice(0, n),
    hovertemplate: HOVER_TEXT_ONLY,
    marker: {
      size: columns.size.slice(0, n),
      color: style.color,
      symbol: style.symbol,
      opacity: style.opacity,
    },
    showlegend: true,
  };
}

/**
 * `eventTrace` that returns the same trace object while a tier's count is unchanged, so a redraw
 * at the same count hands Plotly identical arrays and nothing is re-copied.
 */
export function createEventTraceMemo(columns: CloudColumns): (tier: CloudTier, count: number) => Scatter3DTrace {
  const last = new Map<CloudTier, { count: number; trace: Scatter3DTrace }>();
  return (tier, count) => {
    const hit = last.get(tier);
    if (hit !== undefined && hit.count === count) {
      return hit.trace;
    }
    const trace = eventTrace(columns[tier], count);
    last.set(tier, { count, trace });
    return trace;
  };
}

// --- Glow (display only; off under reduced motion) ---------------------------------------------

/** Default glow window: events younger than 30 min glow. */
export const GLOW_WINDOW_DEFAULT_MS = 30 * 60 * 1000;
/** Extra halo diameter (px) of a brand-new event; it shrinks to 0 at the end of the window. */
export const GLOW_EXTRA_SIZE_PX = 12;
/** Halo alpha of a brand-new event; it fades to 0 at the end of the window. */
export const GLOW_ALPHA_MAX = 0.45;

/** Glow strength in `(0, 1]` for an event of this age inside the window, else 0 (linear fade). */
export function glowFactor(ageMs: number, windowMs: number): number {
  if (!(windowMs > 0) || !Number.isFinite(windowMs) || !Number.isFinite(ageMs)) {
    return 0;
  }
  if (ageMs < 0 || ageMs >= windowMs) {
    return 0;
  }
  return 1 - ageMs / windowMs;
}

/** Index range `[lo, hi)` of the tier's events with origin in `(tMs − windowMs, tMs]`. */
export function recentRange(columns: TierColumns, tMs: number, windowMs: number): readonly [number, number] {
  const hi = upperBound(columns.originMs, tMs);
  if (!(windowMs > 0) || !Number.isFinite(windowMs)) {
    return [hi, hi];
  }
  return [Math.min(hi, upperBound(columns.originMs, tMs - windowMs)), hi];
}

/**
 * Halo trace for the events younger than `windowMs` at `tMs`: tier-colored, larger than the
 * event marker, with size and alpha fading linearly with age. Per-point alpha goes in the rgba
 * color because scatter3d only takes a scalar `marker.opacity`. No hover.
 */
export function glowTrace(columns: CloudColumns, tMs: number, windowMs: number): Scatter3DTrace {
  const x: number[] = [];
  const y: number[] = [];
  const z: number[] = [];
  const size: number[] = [];
  const color: string[] = [];
  for (const tier of CLOUD_TIERS) {
    const col = columns[tier];
    const [lo, hi] = recentRange(col, tMs, windowMs);
    for (let i = lo; i < hi; i++) {
      const f = glowFactor(tMs - col.originMs[i], windowMs);
      if (f <= 0) {
        continue;
      }
      x.push(col.x[i]);
      y.push(col.y[i]);
      z.push(col.z[i]);
      size.push(col.size[i] + GLOW_EXTRA_SIZE_PX * f);
      color.push(rgba(TIER_STYLE[tier].color, GLOW_ALPHA_MAX * f));
    }
  }
  return {
    type: "scatter3d",
    uid: "glow",
    name: "Recent events (glow)",
    mode: "markers",
    x,
    y,
    z,
    marker: { size, color, symbol: "circle", opacity: 1 },
    hoverinfo: "skip",
    showlegend: false,
  };
}

// --- Well trajectory ---------------------------------------------------------------------------

export const TRAJECTORY_SOURCE_SURVEY = "GDR 1283 survey";
export const TRAJECTORY_SOURCE_CHECK_SHOTS = "check_shot_fallback";

/** Plain-language label of the drawn well path, naming its source. */
export function trajectoryLabel(source: string, nPoints: number): string {
  if (nPoints <= 0) {
    return "Well path: not available";
  }
  if (source === TRAJECTORY_SOURCE_SURVEY) {
    return "Well 16A(78)-32 path (GDR 1283 survey)";
  }
  if (source === TRAJECTORY_SOURCE_CHECK_SHOTS) {
    const points = `${nPoints} ${nPoints === 1 ? "point" : "points"}`;
    return `Well path: check-shot fallback (${points}, approximate)`;
  }
  return `Well path (source: ${source})`;
}

function finitePoints(points: readonly WellTrajectoryPoint[]): WellTrajectoryPoint[] {
  return points.filter((p) => isNum(p.x_ft) && isNum(p.y_ft) && isNum(p.depth_tvd_ft));
}

/**
 * Well path as a line in `--text`. Anything but the survey is approximate: dashed, with a marker
 * on each station.
 */
export function trajectoryTrace(points: readonly WellTrajectoryPoint[], source: string): Scatter3DTrace {
  const stations = finitePoints(points);
  const label = trajectoryLabel(source, stations.length);
  const approximate = source !== TRAJECTORY_SOURCE_SURVEY;
  const color = COLOR_TOKENS["--text"];
  return {
    type: "scatter3d",
    uid: "well",
    name: label,
    legendgroup: "well",
    mode: approximate ? "lines+markers" : "lines",
    x: stations.map((p) => p.x_ft),
    y: stations.map((p) => p.y_ft),
    z: stations.map((p) => p.depth_tvd_ft),
    text: stations.map((p) => {
      const md = isNum(p.md_ft) ? `<br>MD ${formatNumber(p.md_ft, 0)} ft` : "";
      return `${escapeHover(label)}<br>TVD ${formatNumber(p.depth_tvd_ft, 0)} ft${md}`;
    }),
    hovertemplate: HOVER_TEXT_ONLY,
    line: { color, width: 5, dash: approximate ? "dash" : "solid" },
    ...(approximate ? { marker: { size: 4, color, symbol: "diamond" } } : {}),
    showlegend: true,
  };
}

// --- Fault planes ------------------------------------------------------------------------------

/** Fill opacity of a plane patch: translucent, so events behind it stay visible. */
export const PLANE_OPACITY = 0.28;
/** Fill and outline color of the plane patches: stands out against the `--ecto` event cloud. */
export const PLANE_COLOR = COLOR_TOKENS["--tl-yellow"];
/** Outline width (px) of the plane patches. */
export const PLANE_OUTLINE_WIDTH_PX = 2.5;
export const PLANES_LEGEND = "Fault planes (PCA fit; patch size display only)";

/** One plane, ready to draw. */
export interface PlanePatch {
  readonly plane: FaultPlane;
  readonly basis: PlaneBasis;
  readonly extent: PatchExtent;
  readonly corners: readonly [Vec3, Vec3, Vec3, Vec3];
}

/**
 * Patch geometry of each plane, sized from the verified events of its cluster (the events the
 * plane was fitted to). A plane with an unusable normal or centroid is skipped, so one bad record
 * cannot blank the whole view.
 */
export function buildPlanePatches(planes: readonly FaultPlane[], prepared: PreparedEvents): PlanePatch[] {
  const clusters = new Set(planes.map((p) => p.cluster_id));
  const pointsByCluster = new Map<string, Vec3[]>();
  for (const event of prepared.events) {
    const { cluster_id, x_ft, y_ft, depth_tvd_ft } = event;
    if (event.quality !== "verified" || cluster_id === null || !clusters.has(cluster_id)) {
      continue;
    }
    if (!isNum(x_ft) || !isNum(y_ft) || !isNum(depth_tvd_ft)) {
      continue;
    }
    let points = pointsByCluster.get(cluster_id);
    if (points === undefined) {
      points = [];
      pointsByCluster.set(cluster_id, points);
    }
    points.push([x_ft, y_ft, depth_tvd_ft]);
  }

  const patches: PlanePatch[] = [];
  for (const plane of planes) {
    try {
      const basis = planeBasis(plane.normal);
      const extent = patchExtent(plane.centroid_ft, basis, pointsByCluster.get(plane.cluster_id) ?? [], plane.n_events);
      const corners = patchCorners(plane.centroid_ft, basis, extent.halfStrikeFt, extent.halfDipFt);
      patches.push({ plane, basis, extent, corners });
    } catch (err) {
      if (!(err instanceof RangeError)) {
        throw err;
      }
      console.warn(`[EventCloud3D] skipping plane ${plane.plane_id}: ${err.message}`);
    }
  }
  return patches;
}

/** Hover text of a plane: id, strike/dip, event count, planarity (bundle values) and the caveat. */
export function planeHoverText(plane: FaultPlane): string {
  return [
    `${plane.plane_id} (${plane.cluster_id})`,
    `strike ${formatNumber(plane.strike_deg, 0)}° · dip ${formatNumber(plane.dip_deg, 0)}°`,
    `${formatNumber(plane.n_events, 0)} verified events · planarity ${formatNumber(plane.planarity, 2)}`,
    "PCA fit; patch size is display only",
  ]
    .map(escapeHover)
    .join("<br>");
}

/**
 * One translucent `mesh3d` rectangle per plane (two triangles), one outline trace for all patch
 * edges, and one text trace with the plane ids at the up-dip edges. Empty for no planes.
 */
export function planeTraces(patches: readonly PlanePatch[]): CloudTrace[] {
  if (patches.length === 0) {
    return [];
  }
  const meshes: Mesh3DTrace[] = patches.map(({ plane, corners }, index) => {
    const hover = planeHoverText(plane);
    return {
      type: "mesh3d",
      uid: `plane-${plane.plane_id}`,
      name: PLANES_LEGEND,
      legendgroup: "planes",
      showlegend: index === 0,
      x: corners.map((c) => c[0]),
      y: corners.map((c) => c[1]),
      z: corners.map((c) => c[2]),
      i: [0, 0],
      j: [1, 2],
      k: [2, 3],
      color: PLANE_COLOR,
      opacity: PLANE_OPACITY,
      flatshading: true,
      // Flat, unlit fill: the patch reads the same from every camera angle.
      lighting: { ambient: 1, diffuse: 0, specular: 0, roughness: 1, fresnel: 0 },
      text: corners.map(() => hover),
      hovertemplate: HOVER_TEXT_ONLY,
      showscale: false,
    };
  });

  const outline: Scatter3DTrace = {
    type: "scatter3d",
    uid: "plane-outlines",
    name: "Fault plane outlines",
    legendgroup: "planes",
    mode: "lines",
    x: [],
    y: [],
    z: [],
    line: { color: PLANE_COLOR, width: PLANE_OUTLINE_WIDTH_PX },
    hoverinfo: "skip",
    showlegend: false,
  };
  const labels: Scatter3DTrace = {
    type: "scatter3d",
    uid: "plane-labels",
    name: "Fault plane ids",
    legendgroup: "planes",
    mode: "text",
    x: [],
    y: [],
    z: [],
    text: [],
    textfont: { family: FONT_TOKENS.mono, size: 11, color: COLOR_TOKENS["--text"] },
    textposition: "top center",
    hoverinfo: "skip",
    showlegend: false,
  };
  for (const { plane, corners } of patches) {
    for (const index of [0, 1, 2, 3, 0]) {
      outline.x.push(corners[index][0]);
      outline.y.push(corners[index][1]);
      outline.z.push(corners[index][2]);
    }
    // A null vertex breaks the line between patches.
    outline.x.push(null);
    outline.y.push(null);
    outline.z.push(null);
    labels.x.push((corners[0][0] + corners[1][0]) / 2);
    labels.y.push((corners[0][1] + corners[1][1]) / 2);
    labels.z.push((corners[0][2] + corners[1][2]) / 2);
    labels.text?.push(escapeHover(plane.plane_id));
  }
  return [...meshes, outline, labels];
}

// --- Scene extent ------------------------------------------------------------------------------

export interface SceneBounds {
  readonly min: Vec3;
  readonly max: Vec3;
}

/** Padding added on each side of the scene extent: 5 % of the span, at least 50 ft. */
const BOUNDS_PAD_FRACTION = 0.05;
const BOUNDS_PAD_MIN_FT = 50;

/**
 * Extent of everything the scene can ever show (all drawable events of the stage, the well path
 * and the plane patches), padded. `null` when there is nothing to draw.
 */
export function sceneBounds(
  columns: CloudColumns,
  trajectory: readonly WellTrajectoryPoint[],
  patches: readonly PlanePatch[],
): SceneBounds | null {
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  const add = (x: number, y: number, z: number) => {
    const p = [x, y, z];
    for (let axis = 0; axis < 3; axis++) {
      lo[axis] = Math.min(lo[axis], p[axis]);
      hi[axis] = Math.max(hi[axis], p[axis]);
    }
  };
  for (const tier of CLOUD_TIERS) {
    const col = columns[tier];
    for (let i = 0; i < col.x.length; i++) {
      add(col.x[i], col.y[i], col.z[i]);
    }
  }
  for (const p of finitePoints(trajectory)) {
    add(p.x_ft, p.y_ft, p.depth_tvd_ft);
  }
  for (const patch of patches) {
    for (const c of patch.corners) {
      add(c[0], c[1], c[2]);
    }
  }
  if (!Number.isFinite(lo[0])) {
    return null;
  }
  const pad = (axis: number) => Math.max(BOUNDS_PAD_MIN_FT, (hi[axis] - lo[axis]) * BOUNDS_PAD_FRACTION);
  return {
    min: [lo[0] - pad(0), lo[1] - pad(1), lo[2] - pad(2)],
    max: [hi[0] + pad(0), hi[1] + pad(1), hi[2] + pad(2)],
  };
}

/**
 * Two invisible points at the scene corners. Autorange then spans the whole stage from the first
 * frame, so the axes do not rescale while events appear during the replay.
 */
export function boundsTrace(bounds: SceneBounds): Scatter3DTrace {
  return {
    type: "scatter3d",
    uid: "extent",
    name: "Scene extent",
    mode: "markers",
    x: [bounds.min[0], bounds.max[0]],
    y: [bounds.min[1], bounds.max[1]],
    z: [bounds.min[2], bounds.max[2]],
    marker: { size: 1, color: COLOR_TOKENS["--bg"], opacity: 0 },
    hoverinfo: "skip",
    showlegend: false,
  };
}

// --- Whole figure ------------------------------------------------------------------------------

/** Everything that depends on the bundle only (built once per stage). */
export interface FixedCloud {
  readonly columns: CloudColumns;
  readonly patches: readonly PlanePatch[];
  /** Extent, plane and well traces: the same at every replay time. */
  readonly fixedTraces: readonly CloudTrace[];
  readonly trajectoryLabel: string;
}

export function buildFixedCloud(
  events: PreparedEvents,
  planes: readonly FaultPlane[],
  trajectory: readonly WellTrajectoryPoint[],
  trajectorySource: string,
): FixedCloud {
  const columns = buildCloudColumns(events);
  const patches = buildPlanePatches(planes, events);
  const bounds = sceneBounds(columns, trajectory, patches);
  const well = trajectoryTrace(trajectory, trajectorySource);
  return {
    columns,
    patches,
    fixedTraces: [...(bounds === null ? [] : [boundsTrace(bounds)]), ...planeTraces(patches), well],
    trajectoryLabel: well.name,
  };
}

export interface GlowOptions {
  /** False under `prefers-reduced-motion`: no glow trace at all. */
  readonly enabled: boolean;
  readonly windowMs: number;
}

/**
 * Traces at replay time `tMs`: the fixed traces, then the glow (when enabled), then the
 * verified and the low-confidence events with origin `<= tMs`.
 */
export function cloudTraces(
  fixed: FixedCloud,
  eventTraceFor: (tier: CloudTier, count: number) => Scatter3DTrace,
  tMs: number,
  glow: GlowOptions,
): CloudTrace[] {
  const traces: CloudTrace[] = [...fixed.fixedTraces];
  if (glow.enabled) {
    traces.push(glowTrace(fixed.columns, tMs, glow.windowMs));
  }
  for (const tier of CLOUD_TIERS) {
    traces.push(eventTraceFor(tier, visibleInTier(fixed.columns[tier], tMs)));
  }
  return traces;
}

/**
 * Identifies what `cloudTraces` would draw at `tMs`: equal signatures mean an identical picture,
 * so the redraw can be skipped (for example while paused, or when no event is young enough to glow).
 */
export function drawSignature(fixed: FixedCloud, tMs: number, glow: GlowOptions): string {
  const parts: string[] = [];
  let glowing = false;
  for (const tier of CLOUD_TIERS) {
    const col = fixed.columns[tier];
    parts.push(String(visibleInTier(col, tMs)));
    if (glow.enabled) {
      const [lo, hi] = recentRange(col, tMs, glow.windowMs);
      glowing ||= hi > lo;
    }
  }
  parts.push(!glow.enabled ? "glow-off" : glowing ? `glow@${tMs}` : "glow-empty");
  return parts.join("|");
}

// --- Layout ------------------------------------------------------------------------------------

/** Keeps the user's camera across data updates. */
export const CLOUD_UIREVISION = "event-cloud-3d";

export const AXIS_TITLES = {
  x: "East (ft)",
  y: "North (ft)",
  z: "Depth TVD (ft, down)",
} as const;

/** `Partial<SceneAxis>` (the package does not export `SceneAxis` itself). */
type SceneAxisLayout = NonNullable<NonNullable<Partial<Layout>["scene"]>["xaxis"]>;

function sceneAxis(title: string): SceneAxisLayout {
  return {
    title: { text: title, font: { family: FONT_TOKENS.sans, size: 11, color: COLOR_TOKENS["--text-muted"] } },
    color: COLOR_TOKENS["--text-muted"],
    tickfont: { family: FONT_TOKENS.mono, size: 10, color: COLOR_TOKENS["--text-muted"] },
    tickformat: ",.0f",
    gridcolor: COLOR_TOKENS["--border"],
    zerolinecolor: COLOR_TOKENS["--border"],
    linecolor: COLOR_TOKENS["--border"],
    showbackground: true,
    backgroundcolor: COLOR_TOKENS["--bg"],
    showspikes: false,
  };
}

/** Dark 3D scene: equal-scale axes (`aspectmode: "data"`) and the depth axis reversed (down). */
export function cloudLayout(): Partial<Layout> {
  return {
    autosize: true,
    uirevision: CLOUD_UIREVISION,
    paper_bgcolor: COLOR_TOKENS["--surface"],
    margin: { l: 0, r: 0, t: 0, b: 0, pad: 0 },
    font: { family: FONT_TOKENS.sans, size: 11, color: COLOR_TOKENS["--text-muted"] },
    showlegend: true,
    // Horizontal legend in the top-left corner (Plotly wraps it into rows on a narrow plot). The
    // scene domain below stops short of the top, so the legend stays clear of the axis ticks.
    legend: {
      orientation: "h",
      x: 0.01,
      y: 0.99,
      xanchor: "left",
      yanchor: "top",
      bgcolor: rgba(COLOR_TOKENS["--surface"], 0.8),
      bordercolor: COLOR_TOKENS["--border"],
      borderwidth: 1,
      font: { family: FONT_TOKENS.sans, size: 11, color: COLOR_TOKENS["--text"] },
    },
    hoverlabel: {
      bgcolor: COLOR_TOKENS["--surface-2"],
      bordercolor: COLOR_TOKENS["--border"],
      font: { family: FONT_TOKENS.mono, size: 11, color: COLOR_TOKENS["--text"] },
    },
    scene: {
      bgcolor: "rgba(0, 0, 0, 0)",
      // The top 10 % is left to the legend.
      domain: { x: [0, 1], y: [0, 0.9] },
      aspectmode: "data",
      xaxis: sceneAxis(AXIS_TITLES.x),
      yaxis: sceneAxis(AXIS_TITLES.y),
      zaxis: { ...sceneAxis(AXIS_TITLES.z), autorange: "reversed" },
      camera: { eye: { x: 1.5, y: -1.5, z: 0.6 } },
    },
  };
}
