/**
 * Traffic-light state (Requirements 5.3, 5.4, 10.3).
 *
 * - Never colour alone: every level has its own colour, icon shape (circle / triangle / octagon)
 *   and text label (design-system.md, principle 3).
 * - The visible label "training thresholds, not regulatory" opens a tooltip with the thresholds,
 *   the trailing window and the window maximum. Every number comes from `TrafficLightState`
 *   (computed by `shutin_core`); nothing is hard-coded here.
 * - When the triggering event is low-confidence (Bootstrap location), a text badge says so.
 * - The level and the badge sit in a polite live region, so screen readers hear level changes.
 *   The window maximum stays outside it: it changes often and would be noisy.
 * - The red glow is the only motion, and it is off under `prefers-reduced-motion`.
 */
import type { QualityTier, TrafficLightLevel, TrafficLightState } from "../api/types";
import { usePrefersReducedMotion } from "../hooks/usePrefersReducedMotion";
import { formatMw, formatNumber, formatUtc } from "../util/format";
import { InfoIcon, InfoTooltip } from "./InfoTooltip";

export const TRAINING_THRESHOLDS_LABEL = "training thresholds, not regulatory";
export const LOW_CONFIDENCE_FLAG = "low-confidence event";

type IconShape = "circle" | "triangle" | "octagon" | "none";

interface LevelLook {
  readonly text: string;
  readonly icon: IconShape;
  /** Text and icon colour. */
  readonly tone: string;
  /** Border and background tint of the level pill. */
  readonly frame: string;
}

// Literal class names so Tailwind can find them. The /10 tint keeps the coloured label above
// 4.5:1 contrast on --surface and --bg.
const LEVEL_LOOK: Readonly<Record<TrafficLightLevel, LevelLook>> = {
  green: { text: "GREEN", icon: "circle", tone: "text-tl-green", frame: "border-tl-green/60 bg-tl-green/10" },
  yellow: { text: "YELLOW", icon: "triangle", tone: "text-tl-yellow", frame: "border-tl-yellow/60 bg-tl-yellow/10" },
  red: { text: "RED", icon: "octagon", tone: "text-tl-red", frame: "border-tl-red/60 bg-tl-red/10" },
};

const NO_DATA_LOOK: LevelLook = {
  text: "NO DATA",
  icon: "none",
  tone: "text-text-muted",
  frame: "border-border bg-surface-2",
};

const TIER_TEXT: Readonly<Record<QualityTier, string>> = {
  verified: "verified",
  low_confidence: "low-confidence",
  unlocated: "unlocated",
  check_shot: "check shot",
};

export interface TrafficLightProps {
  /** Current state from the core; `null` before the first replay state arrives. */
  state: TrafficLightState | null;
  /** Single-row layout for the top bar. */
  compact?: boolean;
  /** Provenance shown in the tooltip, e.g. "get_replay_state". */
  source?: string;
  className?: string;
}

export function TrafficLight({ state, compact = false, source, className = "" }: TrafficLightProps) {
  const reducedMotion = usePrefersReducedMotion();
  const look = state === null ? NO_DATA_LOOK : LEVEL_LOOK[state.level];
  const lowConfidence = state?.triggering_tier === "low_confidence";
  const glow = state?.level === "red" && !reducedMotion;

  return (
    <div
      data-level={state?.level ?? "none"}
      data-glow={glow ? "on" : "off"}
      className={`flex ${compact ? "flex-row flex-wrap items-center gap-x-3 gap-y-1" : "flex-col items-start gap-2"} ${className}`}
    >
      <div role="status" aria-live="polite" aria-atomic="true" className="inline-flex flex-wrap items-center gap-2">
        <span
          className={`inline-flex items-center rounded-md border ${look.frame} ${compact ? "gap-1.5 px-2 py-0.5 text-sm" : "gap-2 px-2.5 py-1 text-base"}`}
        >
          <span className={`relative inline-flex shrink-0 ${compact ? "size-4" : "size-5"}`} aria-hidden="true">
            {glow ? <span className="absolute -inset-0.5 animate-pulse rounded-full bg-tl-red/40 blur-sm" /> : null}
            <LevelIcon shape={look.icon} className={`relative size-full ${look.tone}`} />
          </span>
          <span className="sr-only">Traffic light: </span>
          <span className={`font-semibold tracking-wider ${look.tone}`}>{look.text}</span>
        </span>
        {lowConfidence ? (
          <span className="inline-flex items-center gap-1 rounded-md border border-dashed border-ecto-dim px-1.5 py-0.5 text-xs text-text">
            <LowConfidenceIcon />
            <span className="sr-only">, triggered by a </span>
            {LOW_CONFIDENCE_FLAG}
          </span>
        ) : null}
      </div>

      {!compact && state !== null ? <WindowSummary state={state} /> : null}

      <InfoTooltip
        align={compact ? "end" : "start"}
        triggerClassName="text-xs text-text-muted hover:text-text"
        trigger={
          <>
            <InfoIcon />
            {TRAINING_THRESHOLDS_LABEL}
          </>
        }
      >
        <ThresholdDetails state={state} source={source} />
      </InfoTooltip>
    </div>
  );
}

function windowMinutesText(minutes: number): string {
  return formatNumber(minutes, Number.isInteger(minutes) ? 0 : 1);
}

function WindowSummary({ state }: { state: TrafficLightState }) {
  const minutes = windowMinutesText(state.thresholds.window_minutes);
  return (
    <p className="text-xs text-text-muted">
      {state.window_mw_max === null ? (
        <>
          No events in the trailing <span className="num text-text">{minutes}</span> min
        </>
      ) : (
        <>
          Window max <span className="num text-text">{formatMw(state.window_mw_max)}</span> (trailing{" "}
          <span className="num">{minutes}</span> min)
        </>
      )}
    </p>
  );
}

function ThresholdDetails({ state, source }: { state: TrafficLightState | null; source?: string }) {
  return (
    <>
      <p className="font-semibold">Training / calibration thresholds</p>
      <p className="text-text-muted">Not regulatory limits. Configurable per job.</p>
      {state === null ? (
        <p className="mt-1">No traffic-light state yet. Thresholds arrive with the replay state.</p>
      ) : (
        <dl className="mt-1 grid grid-cols-[auto_auto] gap-x-3 gap-y-0.5">
          <dt className="text-text-muted">Green</dt>
          <dd className="num">Mw &lt; {formatNumber(state.thresholds.yellow_mw, 2)}</dd>
          <dt className="text-text-muted">Yellow</dt>
          <dd className="num">Mw ≥ {formatNumber(state.thresholds.yellow_mw, 2)}</dd>
          <dt className="text-text-muted">Red</dt>
          <dd className="num">Mw ≥ {formatNumber(state.thresholds.red_mw, 2)}</dd>
          <dt className="text-text-muted">Window</dt>
          <dd>
            trailing <span className="num">{windowMinutesText(state.thresholds.window_minutes)}</span> min
          </dd>
          <dt className="text-text-muted">Low-confidence events</dt>
          <dd>{state.thresholds.include_low_confidence ? "counted (flagged)" : "excluded"}</dd>
          <dt className="text-text-muted">Window max</dt>
          <dd className="num">{state.window_mw_max === null ? "no events" : formatMw(state.window_mw_max)}</dd>
          {state.triggering_event_utc !== null ? (
            <>
              <dt className="text-text-muted">Triggering event</dt>
              <dd>
                <span className="num">{formatUtc(state.triggering_event_utc)}</span>
                {state.triggering_tier !== null ? `, ${TIER_TEXT[state.triggering_tier]}` : null}
                {state.triggering_tier === "low_confidence" ? " (location and Mw approximate)" : null}
              </dd>
            </>
          ) : null}
        </dl>
      )}
      {source !== undefined ? <p className="mt-1 text-text-muted">Source: {source}</p> : null}
    </>
  );
}

function LevelIcon({ shape, className }: { shape: IconShape; className: string }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" data-icon={shape} className={className}>
      {shape === "circle" ? <circle cx="8" cy="8" r="7" fill="currentColor" /> : null}
      {shape === "triangle" ? (
        <>
          <path d="M8 1.2 15.4 14.6H.6Z" fill="currentColor" strokeLinejoin="round" />
          <path d="M8 6v3.6" className="stroke-bg" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="8" cy="12.1" r="1" className="fill-bg" />
        </>
      ) : null}
      {shape === "octagon" ? (
        <>
          <polygon points="5.1,0.8 10.9,0.8 15.2,5.1 15.2,10.9 10.9,15.2 5.1,15.2 0.8,10.9 0.8,5.1" fill="currentColor" />
          <path d="M4.4 8h7.2" className="stroke-bg" strokeWidth="2" strokeLinecap="round" />
        </>
      ) : null}
      {shape === "none" ? (
        <circle cx="8" cy="8" r="6.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2.5 2" />
      ) : null}
    </svg>
  );
}

/** Dashed hollow dot: the same "dimmed" cue as low-confidence events in the 3D cloud. */
function LowConfidenceIcon() {
  return (
    <svg viewBox="0 0 12 12" aria-hidden="true" data-icon="low-confidence" className="size-3 shrink-0 text-ecto-dim">
      <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2 1.5" />
    </svg>
  );
}
