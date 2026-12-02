/**
 * Control-room top bar (design-system.md "Layout"; Requirements 4.1, 10.1, 10.3).
 *
 * Wordmark · stage selector · mode tabs · UTC replay clock · traffic light · data provenance.
 *
 * - **Stage selector:** one toggle button per stage that `GET /stages` reports (`aria-pressed`).
 *   Until that answer arrives only the current stage is shown; if it fails, a Retry button.
 * - **Mode tabs** (`role="tablist"`, controlled by `mode` / `onModeChange`): LIVE and FORECAST
 *   are selectable tabs, each with its tab and panel id from `modeIds` (`aria-selected`,
 *   `aria-controls`, roving `tabIndex` on the selected tab). DEBRIEF (P3) is not built yet: it
 *   stays focusable with `aria-disabled="true"`, a visible phase badge and a "coming soon"
 *   description, so the state never depends on a hover tooltip. ←/→, Home and End move focus over
 *   all tabs and select the enabled tab they land on (automatic activation); landing on DEBRIEF
 *   only moves focus.
 * - **UTC clock:** the replay clock (canonical time is UTC, tech.md rule 3), in the `num` font.
 *   It is a `role="timer"` region, which screen readers do not announce on every change.
 * - **Traffic light:** the compact `TrafficLight`, from the server replay state.
 * - **Data provenance:** opens the provenance dialog (`onOpenProvenance`).
 *
 * Presentational: the app shell owns the stage, the mode, the clock and the dialog state.
 */
import { useId, useRef, type KeyboardEvent } from "react";

import type { StageSummary, TrafficLightState } from "../api/types";
import { TrafficLight } from "./TrafficLight";

export const TAGLINE = "The pumps stopped. The ground didn't.";

export type ModeId = "live" | "forecast" | "debrief";

/** Modes that are built and selectable. */
export type EnabledMode = "live" | "forecast";

export const ENABLED_MODES: readonly EnabledMode[] = ["live", "forecast"];

export type ModePhase = "P2" | "P3";

interface ModeTab {
  readonly id: ModeId;
  readonly label: string;
  /** Delivery phase of a mode that is not built yet (its tab is disabled); `null` when built. */
  readonly phase: ModePhase | null;
}

export const MODE_TABS: readonly ModeTab[] = [
  { id: "live", label: "LIVE", phase: null },
  { id: "forecast", label: "FORECAST", phase: null },
  { id: "debrief", label: "DEBRIEF", phase: "P3" },
];

export function isEnabledMode(id: ModeId): id is EnabledMode {
  return (ENABLED_MODES as readonly ModeId[]).includes(id);
}

export function comingSoonText(phase: ModePhase): string {
  return `${phase} \u2014 coming soon`;
}

/** `id` of a mode's tab and of the panel it controls. */
export interface ModeIds {
  readonly tabId: string;
  readonly panelId: string;
}

export interface TopBarProps {
  /** Stages from `GET /stages`; `null` while loading or after a failure. */
  readonly stages: readonly StageSummary[] | null;
  readonly stage: number;
  readonly onStageChange: (stage: number) => void;
  /** `GET /stages` failed; shows a Retry button next to the current stage. */
  readonly stagesError?: Error | null;
  readonly onRetryStages?: () => void;
  /** Replay clock, UTC epoch ms; `null` before a stage bundle is loaded. */
  readonly tMs: number | null;
  /** Server traffic-light state; `null` before the first replay state. */
  readonly trafficLight: TrafficLightState | null;
  /** Provenance of the traffic light, for its tooltip. */
  readonly trafficLightSource?: string;
  readonly onOpenProvenance: () => void;
  /** The provenance dialog is open. */
  readonly provenanceOpen?: boolean;
  /** Selected mode. */
  readonly mode: EnabledMode;
  readonly onModeChange: (mode: EnabledMode) => void;
  /** Tab and panel ids of every enabled mode. */
  readonly modeIds: Readonly<Record<EnabledMode, ModeIds>>;
}

function utcClockParts(tMs: number | null): { time: string; date: string; iso: string | undefined } {
  if (tMs === null || !Number.isFinite(tMs)) {
    return { time: "--:--:--", date: "\u2014", iso: undefined };
  }
  const d = new Date(tMs);
  if (Number.isNaN(d.getTime())) {
    return { time: "--:--:--", date: "\u2014", iso: undefined };
  }
  const iso = d.toISOString();
  return { time: iso.slice(11, 19), date: iso.slice(0, 10), iso };
}

function StageSelector({
  stages,
  stage,
  onStageChange,
  stagesError,
  onRetryStages,
}: Pick<TopBarProps, "stages" | "stage" | "onStageChange" | "stagesError" | "onRetryStages">) {
  const labelId = useId();
  const options = stages === null ? [stage] : stages.map((s) => s.stage);
  return (
    <div className="flex items-center gap-2">
      <span id={labelId} className="text-xs text-text-muted">
        Stage
      </span>
      <div
        role="group"
        aria-labelledby={labelId}
        className="inline-flex overflow-hidden rounded-md border border-border bg-surface-2"
      >
        {options.map((n, i) => {
          const pressed = n === stage;
          return (
            <button
              key={n}
              type="button"
              aria-pressed={pressed}
              aria-label={`Stage ${n}`}
              disabled={stages === null && !pressed}
              onClick={() => {
                if (!pressed) onStageChange(n);
              }}
              className={[
                "num min-w-8 cursor-pointer px-2.5 py-1 text-sm focus-visible:relative focus-visible:z-10",
                i > 0 ? "border-l border-border" : "",
                pressed ? "bg-ecto/15 font-semibold text-ecto" : "text-text-muted hover:text-text",
              ].join(" ")}
            >
              {n}
            </button>
          );
        })}
      </div>
      {stages === null && stagesError ? (
        <button
          type="button"
          onClick={onRetryStages}
          className="rounded border border-tl-yellow/60 px-2 py-0.5 text-xs text-text hover:bg-surface-2"
          title={stagesError.message}
        >
          Stages unavailable · Retry
        </button>
      ) : null}
    </div>
  );
}

function ModeTabs({ mode, onModeChange, modeIds }: Pick<TopBarProps, "mode" | "onModeChange" | "modeIds">) {
  const baseId = useId();
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const select = (tab: ModeTab) => {
    if (isEnabledMode(tab.id) && tab.id !== mode) onModeChange(tab.id);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const current = tabRefs.current.findIndex((el) => el === document.activeElement);
    if (current === -1) return;
    const last = MODE_TABS.length - 1;
    let next: number;
    switch (event.key) {
      case "ArrowRight":
        next = current === last ? 0 : current + 1;
        break;
      case "ArrowLeft":
        next = current === 0 ? last : current - 1;
        break;
      case "Home":
        next = 0;
        break;
      case "End":
        next = last;
        break;
      default:
        return;
    }
    event.preventDefault();
    tabRefs.current[next]?.focus();
    select(MODE_TABS[next]);
  };

  const hintId = (tab: ModeTab) => `${baseId}-${tab.id}-hint`;

  return (
    <div className="inline-flex">
      <div
        role="tablist"
        aria-label="Mode"
        onKeyDown={onKeyDown}
        className="inline-flex rounded-md border border-border bg-surface-2 p-0.5"
      >
        {MODE_TABS.map((tab, i) => {
          const ids = isEnabledMode(tab.id) ? modeIds[tab.id] : null;
          const selected = ids !== null && tab.id === mode;
          return (
            <button
              key={tab.id}
              ref={(el) => {
                tabRefs.current[i] = el;
              }}
              id={ids?.tabId ?? `${baseId}-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={ids?.panelId}
              aria-disabled={ids === null ? true : undefined}
              aria-describedby={ids === null ? hintId(tab) : undefined}
              tabIndex={selected ? 0 : -1}
              title={tab.phase === null ? undefined : comingSoonText(tab.phase)}
              onClick={() => select(tab)}
              className={[
                "inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-semibold tracking-wider",
                selected
                  ? "bg-surface text-ecto shadow-sm ring-1 ring-ecto/50"
                  : ids !== null
                    ? "cursor-pointer text-text hover:bg-surface"
                    : "cursor-not-allowed text-text-muted",
              ].join(" ")}
            >
              {tab.label}
              {tab.phase !== null ? (
                <span
                  aria-hidden="true"
                  className="rounded border border-border px-1 text-[10px] font-medium tracking-normal"
                >
                  {tab.phase}
                </span>
              ) : null}
            </button>
          );
        })}
      </div>
      {/* Descriptions of the disabled tabs; aria-describedby reads hidden elements. */}
      {MODE_TABS.map((tab) =>
        tab.phase === null ? null : (
          <span key={tab.id} id={hintId(tab)} hidden>
            {comingSoonText(tab.phase)}
          </span>
        ),
      )}
    </div>
  );
}

function UtcClock({ tMs }: { tMs: number | null }) {
  const { time, date, iso } = utcClockParts(tMs);
  return (
    <div role="timer" aria-label="Replay clock (UTC)" className="flex flex-col items-end leading-tight">
      <p className="flex items-baseline gap-1.5">
        <time dateTime={iso} className="num text-lg text-text">
          {time}
        </time>
        <span className="num text-xs text-text-muted">UTC</span>
      </p>
      <span className="num text-[11px] text-text-muted">{date}</span>
    </div>
  );
}

function ProvenanceIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className="size-3.5 shrink-0">
      <path
        d="M3 2.5h7l3 3V13.5H3Z M10 2.5v3h3 M5.5 8h5 M5.5 10.5h5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function TopBar({
  stages,
  stage,
  onStageChange,
  stagesError = null,
  onRetryStages,
  tMs,
  trafficLight,
  trafficLightSource,
  onOpenProvenance,
  provenanceOpen = false,
  mode,
  onModeChange,
  modeIds,
}: TopBarProps) {
  return (
    <header className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-border bg-surface px-4 py-2">
      <div className="flex items-baseline gap-3">
        <h1 className="font-display text-2xl font-bold tracking-[0.2em] text-ecto">SHUT-IN</h1>
        <p className="hidden text-xs text-text-muted 2xl:block">{TAGLINE}</p>
      </div>

      <StageSelector
        stages={stages}
        stage={stage}
        onStageChange={onStageChange}
        stagesError={stagesError}
        onRetryStages={onRetryStages}
      />

      <ModeTabs mode={mode} onModeChange={onModeChange} modeIds={modeIds} />

      <div className="ml-auto flex flex-wrap items-center gap-x-5 gap-y-2">
        <UtcClock tMs={tMs} />
        <TrafficLight state={trafficLight} compact source={trafficLightSource} />
        <button
          type="button"
          onClick={onOpenProvenance}
          aria-haspopup="dialog"
          aria-expanded={provenanceOpen}
          className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface-2 px-2.5 py-1 text-xs font-medium text-text hover:border-ecto/60"
        >
          <ProvenanceIcon />
          Data provenance
        </button>
      </div>
    </header>
  );
}
