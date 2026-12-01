/**
 * One labelled value with its unit (design-system.md, "Components"; Requirements 4.6a, 10.3).
 *
 * - The value uses the `num` utility (JetBrains Mono, tabular figures) and is never animated.
 * - The unit is always shown next to the value, in `--text-muted`.
 * - A missing value (`null`, or non-finite) renders as "—" with a label ("no telemetry" by
 *   default): after the `.FPA` recording ends, pressures are `null` (Requirement 4.6a), and a
 *   missing pressure must never look like 0 psi.
 * - The card only formats values the core computed; `source` names where they came from.
 */
import { MISSING_VALUE, formatDelta, formatNumber } from "../util/format";
import { InfoIcon, InfoTooltip } from "./InfoTooltip";

export const DEFAULT_MISSING_LABEL = "no telemetry";

export interface MetricCardProps {
  label: string;
  /** Value in `unit`; `null` when missing. */
  value: number | null;
  /** Field unit, e.g. "psi", "bpm", "bbl", "Mw". */
  unit: string;
  /** Fixed decimals for the value and the delta (default 0). */
  decimals?: number;
  /** Change in `unit`, shown with its sign. Hidden when `null` or when the value is missing. */
  delta?: number | null;
  /** Provenance for the tooltip, e.g. "GDR 1379 · get_replay_state". */
  source?: string;
  /** Text next to "—" when the value is missing (default "no telemetry"). */
  missingLabel?: string;
  /** "before" for units written first, as in "Mw 1.26" (default "after", as in "6,817 psi"). */
  unitPlacement?: "before" | "after";
  className?: string;
}

function isFiniteNumber(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function MetricCard({
  label,
  value,
  unit,
  decimals = 0,
  delta = null,
  source,
  missingLabel = DEFAULT_MISSING_LABEL,
  unitPlacement = "after",
  className = "",
}: MetricCardProps) {
  const missing = !isFiniteNumber(value);
  const showDelta = !missing && isFiniteNumber(delta);
  const unitFirst = unitPlacement === "before";
  const unitEl = <span className="num text-sm text-text-muted">{unit}</span>;

  return (
    <div
      role="group"
      aria-label={label}
      data-missing={missing ? "true" : "false"}
      className={`flex min-w-0 flex-col gap-1 rounded-md border border-border bg-surface px-3 py-2 ${className}`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-xs text-text-muted">{label}</span>
        {source !== undefined ? (
          <InfoTooltip
            align="end"
            triggerLabel={`Source of ${label}`}
            triggerClassName="text-text-muted hover:text-text"
            trigger={<InfoIcon />}
          >
            Source: {source}
          </InfoTooltip>
        ) : null}
      </div>

      {missing ? (
        <div className="flex items-baseline gap-1.5">
          <span className="num text-xl font-medium text-text-muted">{MISSING_VALUE}</span>
          <span className="text-xs text-text-muted">{missingLabel}</span>
        </div>
      ) : (
        <div className="flex items-baseline gap-1.5">
          {unitFirst ? unitEl : null}
          {/* font-medium: JetBrains Mono is self-hosted at 400/500 only; 600 would be synthesized. */}
          <span data-role="value" className="num text-xl font-medium text-text">
            {formatNumber(value, decimals)}
          </span>
          {unitFirst ? null : unitEl}
        </div>
      )}

      {showDelta ? (
        <div className="num text-xs text-text-muted">
          <span aria-hidden="true">Δ </span>
          <span className="sr-only">change </span>
          {unitFirst ? `${unit} ${formatDelta(delta, decimals)}` : `${formatDelta(delta, decimals)} ${unit}`}
        </div>
      ) : null}
    </div>
  );
}
