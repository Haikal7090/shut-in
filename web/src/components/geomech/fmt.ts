/**
 * Display formatting for the geomechanics panel. Private to `components/geomech/` and
 * `GeomechPanel.tsx`: it only rounds values the core computed and never derives new numbers.
 */

/** Shown in place of a value that is missing or not finite. */
export const DASH = "—";

/** Fixed decimals with en-US thousands grouping ("6,817", "0.752"). "-0" is written "0". */
export function fmtFixed(value: number, decimals: number): string {
  if (!Number.isFinite(value)) {
    return DASH;
  }
  const text = value.toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  return /^-0(\.0+)?$/.test(text) ? text.slice(1) : text;
}

/** Like `fmtFixed`, with a "+" in front of values that do not round to zero ("+1,234", "-35"). */
export function fmtSigned(value: number, decimals: number): string {
  const text = fmtFixed(value, decimals);
  if (text === DASH || /^0(\.0+)?$/.test(text) || text.startsWith("-")) {
    return text;
  }
  return `+${text}`;
}

/** `HH:MM:SS` of a UTC epoch-ms instant (no suffix), or "—". */
export function fmtUtcTime(tMs: number): string {
  if (!Number.isFinite(tMs)) {
    return DASH;
  }
  const date = new Date(tMs);
  return Number.isNaN(date.getTime()) ? DASH : date.toISOString().slice(11, 19);
}

/**
 * Quadrant bearing of an azimuth in degrees clockwise from North, rounded to 1°:
 * 15 → "N15°E", 120 → "S60°E", 195 → "S15°W", 340 → "N20°W".
 */
export function fmtBearing(azimuthDeg: number): string {
  if (!Number.isFinite(azimuthDeg)) {
    return DASH;
  }
  const deg = Math.round(((azimuthDeg % 360) + 360) % 360) % 360;
  if (deg <= 90) return `N${deg}°E`;
  if (deg < 180) return `S${180 - deg}°E`;
  if (deg <= 270) return `S${deg - 180}°W`;
  return `N${360 - deg}°W`;
}
