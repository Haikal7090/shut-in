/**
 * Slip-tendency band bar (Requirements 8.2a, 8.5): the min–max range of Ts over the SHmax grid as
 * a bar, the median as a tick, and the friction coefficient μ as a dashed line, on a shared
 * `[0, scaleMax]` scale. The bar never animates. The state is also given as text by the caller
 * (never colour alone); the accessible name carries the numbers.
 */
import type { BandVsMu } from "./slipRows";
import { scalePct } from "./slipRows";
import { fmtFixed } from "./fmt";

// Literal class names so Tailwind can find them.
const BAND_FILL: Readonly<Record<BandVsMu, string>> = {
  below: "bg-ecto/70",
  reaches: "bg-tl-yellow",
  above: "bg-tl-red",
};

export interface SlipBandProps {
  min: number;
  mid: number;
  max: number;
  mu: number;
  vsMu: BandVsMu;
  /** Right end of the scale (shared by every bar of the panel). */
  scaleMax: number;
  className?: string;
}

export function SlipBand({ min, mid, max, mu, vsMu, scaleMax, className = "" }: SlipBandProps) {
  const left = scalePct(min, scaleMax);
  const right = scalePct(max, scaleMax);
  const label =
    `Slip tendency ${fmtFixed(min, 2)} to ${fmtFixed(max, 2)}, median ${fmtFixed(mid, 2)}; ` +
    `friction coefficient μ ${fmtFixed(mu, 2)}`;

  return (
    <div role="img" aria-label={label} data-vs-mu={vsMu} className={`relative h-4 w-full ${className}`}>
      <div className="absolute inset-x-0 top-1/2 h-1.5 -translate-y-1/2 rounded-full border border-border bg-surface-2" />
      <div
        data-role="band"
        className={`absolute top-1/2 h-2.5 -translate-y-1/2 rounded-sm ${BAND_FILL[vsMu]}`}
        style={{ left: `${left}%`, width: `${Math.max(0, right - left)}%`, minWidth: "3px" }}
      />
      <div
        data-role="mid"
        className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-text"
        style={{ left: `${scalePct(mid, scaleMax)}%` }}
      />
      <div
        data-role="mu"
        className="absolute -inset-y-0.5 -translate-x-1/2 border-l-2 border-dashed border-text-muted"
        style={{ left: `${scalePct(mu, scaleMax)}%` }}
      />
    </div>
  );
}
