/**
 * Metric cards at the replay cursor (left column; Requirements 4.2, 4.4, 4.6a).
 *
 * - Treating pressure, slurry rate and cumulative volume come from `cursorValues`: the server
 *   replay state when it describes the instant on screen (paused), else the downsampled bundle
 *   frame at the cursor (playing or scrubbing), so the cards follow a drag without waiting for the
 *   network. Each card's tooltip names the source and the instant. After the `.FPA` recording
 *   ends, pressures are missing ("— no telemetry"), never 0 psi.
 * - Window max Mw is the traffic light's trailing-window maximum from the server state only (a
 *   core statistic, never recomputed here); while the clock moves it is the latest poll's value,
 *   and the tooltip gives that poll's instant.
 * - Located events is the number of bundle events with origin ≤ the replay clock: exactly the
 *   events the 3D cloud draws (`visibleCount`, Property 8).
 */
import type { ReplayState } from "../api/types";
import { cursorValues } from "../replay/cursorValues";
import { visibleCount, type PreparedEvents, type PreparedFrames } from "../replay/visible";
import { DECIMALS, formatNumber, formatUtc } from "../util/format";
import { MetricCard } from "./MetricCard";

export interface LiveMetricsProps {
  readonly stage: number;
  readonly frames: PreparedFrames;
  readonly events: PreparedEvents;
  /** Replay clock, UTC epoch ms. */
  readonly tMs: number;
  /** Latest `GET /replay/state` answer (`useReplayState`). */
  readonly replayState: ReplayState | null;
  /** Most recent replay-state polling failure. */
  readonly replayError: Error | null;
}

export function LiveMetrics({ stage, frames, events, tMs, replayState, replayError }: LiveMetricsProps) {
  const values = cursorValues(frames, replayState, tMs, stage);
  const light = replayState?.traffic_light ?? null;
  const windowSource =
    replayState === null || light === null
      ? undefined
      : `GET /replay/state traffic light, trailing ${formatNumber(light.thresholds.window_minutes, Number.isInteger(light.thresholds.window_minutes) ? 0 : 1)} min @ ${formatUtc(replayState.t_utc)}`;

  return (
    <section aria-label="Values at the replay clock" className="flex flex-col gap-2">
      <div className="grid grid-cols-2 gap-2">
        <MetricCard
          label="Treating pressure"
          value={values.pTreatPsi}
          unit="psi"
          decimals={DECIMALS.psi}
          source={values.source}
        />
        <MetricCard
          label="Slurry rate"
          value={values.qSlurryBpm}
          unit="bpm"
          decimals={DECIMALS.bpm}
          source={values.source}
        />
        <MetricCard
          label="Cumulative volume"
          value={values.vInjBbl}
          unit="bbl"
          decimals={DECIMALS.bbl}
          source={values.source}
        />
        <MetricCard
          label="Window max"
          value={light?.window_mw_max ?? null}
          unit="Mw"
          unitPlacement="before"
          decimals={DECIMALS.mw}
          source={windowSource}
          missingLabel={replayState === null ? "waiting for the server" : "no events in window"}
        />
        <MetricCard
          label="Located events (3D)"
          value={visibleCount(events, tMs)}
          unit="events"
          source={`GET /stages/${stage}/bundle events_3d with origin ≤ replay clock`}
          className="col-span-2"
        />
      </div>
      <p className="text-[11px] leading-snug text-text-muted" data-role="metrics-source" data-source={values.sourceKind}>
        {values.sourceKind === "server"
          ? "Server replay state at this instant (1 s telemetry)."
          : "Downsampled stage bundle at the cursor while the clock moves; the server state replaces it once the replay is paused."}
        {values.postTelemetry ? " The .FPA recording has ended: no pressure data, rate 0." : null}
      </p>
      {replayError !== null ? (
        <p className="rounded-md border border-tl-yellow/50 bg-surface-2 px-2 py-1 text-xs text-text" data-role="replay-error">
          Server replay state unavailable ({replayError.message || replayError.name}). Showing stage bundle values;
          the replay continues.
        </p>
      ) : null}
    </section>
  );
}
