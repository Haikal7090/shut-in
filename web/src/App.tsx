/**
 * SHUT-IN control room, LIVE, FORECAST and DEBRIEF modes (Requirements 4.1, 4.2, 10.1, 10.3, 11.2,
 * 11.3, 12.1, 12.2;
 * design-system.md "Layout").
 *
 * Top bar (wordmark, stage, mode tabs, UTC clock, traffic light, data provenance), then three
 * columns: replay controls, values at the cursor, geomechanics and stage facts on the left
 * (≈ 25 %); the centre (≈ 50 %) shows the 3D event cloud above the synced time-series charts in
 * LIVE mode and the `ForecastPanel` in FORECAST mode; The Medium on the right (≈ 25 %) from
 * 1024 px (Tailwind `lg`), so standard laptop and screen-recording viewports get all three. Below
 * 1024 px (tablet) the left and centre columns sit side by side and The Medium moves under them;
 * the page then scrolls.
 *
 * - **Mode** (`live` | `forecast` | `debrief`) is a controlled tablist in
 *   the top bar. One `role="tabpanel"` element holds the body and takes the selected mode's id;
 *   the other modes have empty, `hidden` panels so every tab's `aria-controls` resolves. A mode
 *   switch swaps only the centre column: the left column (so geomechanics shows in every mode,
 *   product.md) and The Medium stay mounted, and the clock, the alert loop and the Medium feed
 *   live in this shell, so switching never resets or pauses them. The 3D cloud and the charts
 *   unmount while FORECAST is shown (their Plotly plots are purged) and redraw on return.
 * - **Forecast inputs** that the operator last entered are kept here, so the FORECAST panel
 *   reopens with them after a trip to LIVE.
 *
 * Shared state lives here, once per page:
 * - **Stage:** the user's choice, else `default_stage` from `GET /stages` (Stage 3), else
 *   `FALLBACK_STAGE` while that request is pending. The stage bundle loads as soon as the stage is
 *   known, in parallel with `GET /stages`.
 * - **Clock:** `useReplayClock` over the bundle's replay window, opening at the bundle's
 *   `t_demo_start_utc`, paused (Requirement 10.1). A stage switch changes the window, which
 *   resets the clock, paused, to that stage's demo start. While no bundle is loaded the window is
 *   a placeholder and the clock cannot play.
 * - **Server state:** `useReplayState` polls `/replay/state` and `/slip/replay` for the clock.
 *   Until a bundle is loaded there is no replay instant to ask about, so it gets an idle client
 *   whose calls end as aborted (ignored) instead of polling a placeholder time.
 * - **σhmin scenario** (`literature` by default), shared by the slip panel, the alert loop and
 *   The Medium's answers.
 * - **The Medium:** `useMediumFeed` holds the messages; `useAlertLoop` feeds it. Neither ever
 *   blocks the clock (Requirement 9.4).
 *
 * Bundle loading and errors replace only the body: the top bar (stage selector, provenance) stays
 * usable, and a cold free-tier backend gets a "Waking up the backend…" message with no motion.
 * Plotly is never in the main chunk: `EventCloud3D` and `TimeSeriesCharts` load it with a dynamic
 * `import()` and show a placeholder meanwhile, so they need no `React.lazy` here.
 */
import { memo, useCallback, useEffect, useId, useMemo, useState } from "react";

import { api } from "./api/client";
import type { KeyMoment, Scenario, SlipAssessment, StageBundle, StageSummary } from "./api/types";
import { telemetryEndMs } from "./charts/timeSeriesFigure";
import { DebriefPanel } from "./components/DebriefPanel";
import { EventCloud3D } from "./components/EventCloud3D";
import { ForecastPanel } from "./components/ForecastPanel";
import { GeomechPanel } from "./components/GeomechPanel";
import { useFaultPlanes } from "./components/geomech/useFaultPlanes";
import { LiveMetrics } from "./components/LiveMetrics";
import { MediumPanel } from "./components/MediumPanel";
import { ProvenanceDialog } from "./components/ProvenanceDialog";
import { ReplayControls } from "./components/ReplayControls";
import { Scrubber } from "./components/Scrubber";
import { StageFacts } from "./components/StageFacts";
import { TimeSeriesCharts } from "./components/TimeSeriesCharts";
import { ENABLED_MODES, TopBar, type EnabledMode, type ModeIds } from "./components/TopBar";
import { DEFAULT_FORECAST_INPUTS, type ForecastInputs } from "./forecast/inputs";
import { useAlertLoop, type AlertLoopStatus } from "./medium/useAlertLoop";
import { useMediumFeed, type MediumFeed } from "./medium/useMediumFeed";
import { useReplayClock, type ReplayClock } from "./replay/clock";
import { useReplayState, type ReplayClient, type ReplayStateResult } from "./replay/useReplayState";
import { useStageBundle, type PreparedBundle } from "./replay/useStageBundle";
import { useStages } from "./replay/useStages";
import { parseUtcMs } from "./replay/visible";
import { formatUtc } from "./util/format";

/**
 * Stage shown while `GET /stages` is pending, so its bundle can start loading at once. The
 * server's `default_stage` (`demo.default_stage` in `config/app.yaml`) replaces it on arrival.
 */
export const FALLBACK_STAGE = 3;

/** Wall-clock delay before the fault planes are requested again after a failure, ms. */
export const FAULT_PLANES_RETRY_MS = 10_000;

function idleRequest(): Promise<never> {
  return Promise.reject(new DOMException("No stage bundle is loaded yet", "AbortError"));
}

/** `useReplayState` client while no bundle is loaded: every call ends as an ignored abort. */
const IDLE_REPLAY_CLIENT: ReplayClient = {
  getReplayState: idleRequest,
  getSlipReplay: idleRequest,
};

function isoMs(iso: string | null | undefined): number | null {
  if (iso === null || iso === undefined) return null;
  try {
    return parseUtcMs(iso);
  } catch {
    return null;
  }
}

function momentMs(moments: readonly KeyMoment[], kind: KeyMoment["kind"]): number | null {
  return isoMs(moments.find((m) => m.kind === kind)?.t_utc);
}

export default function App() {
  const liveTabId = useId();
  const livePanelId = useId();
  const forecastTabId = useId();
  const forecastPanelId = useId();
  const debriefTabId = useId();
  const debriefPanelId = useId();
  const modeIds = useMemo<Record<EnabledMode, ModeIds>>(
    () => ({
      live: { tabId: liveTabId, panelId: livePanelId },
      forecast: { tabId: forecastTabId, panelId: forecastPanelId },
      debrief: { tabId: debriefTabId, panelId: debriefPanelId },
    }),
    [liveTabId, livePanelId, forecastTabId, forecastPanelId, debriefTabId, debriefPanelId],
  );
  const [mode, setMode] = useState<EnabledMode>("live");
  const [forecastInputs, setForecastInputs] = useState<ForecastInputs>(DEFAULT_FORECAST_INPUTS);

  const stagesState = useStages();
  const [chosenStage, setChosenStage] = useState<number | null>(null);
  const stage = chosenStage ?? stagesState.stages?.default_stage ?? FALLBACK_STAGE;
  const [scenario, setScenario] = useState<Scenario>("literature");
  const [provenanceOpen, setProvenanceOpen] = useState(false);

  const bundleState = useStageBundle(stage);
  const prepared = bundleState.prepared;
  const ready = bundleState.status === "ready";

  const clock = useReplayClock({
    tStartMs: prepared?.tStartMs ?? 0,
    tEndMs: prepared?.tEndMs ?? 0,
    initialMs: prepared?.tDemoStartMs,
  });
  const replay = useReplayState({
    stage,
    tMs: clock.tMs,
    scenario,
    client: ready ? api : IDLE_REPLAY_CLIENT,
  });
  const feed = useMediumFeed({ stage, tMs: clock.tMs, scenario });
  const alertStatus = useAlertLoop({
    stage,
    tMs: clock.tMs,
    playing: clock.playing,
    scenario,
    onMessage: feed.append,
  });

  const summary = stagesState.stages?.stages.find((s) => s.stage === stage) ?? null;
  const replayState = ready ? replay.replayState : null;

  const openProvenance = useCallback(() => setProvenanceOpen(true), []);
  const closeProvenance = useCallback(() => setProvenanceOpen(false), []);

  return (
    <div className="flex min-h-screen min-w-0 flex-col bg-bg text-text lg:h-screen">
      <TopBar
        stages={stagesState.stages?.stages ?? null}
        stage={stage}
        onStageChange={setChosenStage}
        stagesError={stagesState.error}
        onRetryStages={stagesState.retry}
        tMs={ready ? clock.tMs : null}
        trafficLight={replayState?.traffic_light ?? null}
        trafficLightSource={
          replayState === null
            ? undefined
            : `GET /replay/state (shutin_core traffic light) @ ${formatUtc(replayState.t_utc)}`
        }
        onOpenProvenance={openProvenance}
        provenanceOpen={provenanceOpen}
        mode={mode}
        onModeChange={setMode}
        modeIds={modeIds}
      />

      <main className="flex min-h-0 flex-1 flex-col">
        {/* One panel element for the selected mode (its key keeps the body mounted across a
            switch); the other mode's panel is empty and hidden. */}
        <div
          key="selected-mode-panel"
          id={modeIds[mode].panelId}
          role="tabpanel"
          aria-labelledby={modeIds[mode].tabId}
          className="flex min-h-0 flex-1 flex-col"
          data-mode={mode}
        >
          {bundleState.status === "ready" ? (
            <ControlRoomLayout
              mode={mode}
              stage={stage}
              bundle={bundleState.bundle}
              prepared={bundleState.prepared}
              summary={summary}
              clock={clock}
              replay={replay}
              scenario={scenario}
              onScenarioChange={setScenario}
              feed={feed}
              alertStatus={alertStatus}
              forecastInputs={forecastInputs}
              onForecastInputsChange={setForecastInputs}
            />
          ) : bundleState.status === "error" ? (
            <BundleError stage={stage} error={bundleState.error} onRetry={bundleState.retry} />
          ) : (
            <BundleLoading stage={stage} />
          )}
        </div>
        {ENABLED_MODES.filter((m) => m !== mode).map((m) => (
          <div key={m} id={modeIds[m].panelId} role="tabpanel" aria-labelledby={modeIds[m].tabId} hidden />
        ))}
      </main>

      <ProvenanceDialog open={provenanceOpen} onClose={closeProvenance} stage={stage} />
    </div>
  );
}

interface ControlRoomLayoutProps {
  readonly mode: EnabledMode;
  readonly stage: number;
  readonly bundle: StageBundle;
  readonly prepared: PreparedBundle;
  readonly summary: StageSummary | null;
  readonly clock: ReplayClock;
  readonly replay: ReplayStateResult;
  readonly scenario: Scenario;
  readonly onScenarioChange: (scenario: Scenario) => void;
  readonly feed: MediumFeed;
  readonly alertStatus: AlertLoopStatus;
  readonly forecastInputs: ForecastInputs;
  readonly onForecastInputsChange: (inputs: ForecastInputs) => void;
}

/**
 * The three columns. Only the centre depends on the mode (keyed, so a switch remounts it); the
 * left and right columns keep their state across switches.
 */
function ControlRoomLayout({
  mode,
  stage,
  bundle,
  prepared,
  summary,
  clock,
  replay,
  scenario,
  onScenarioChange,
  feed,
  alertStatus,
  forecastInputs,
  onForecastInputsChange,
}: ControlRoomLayoutProps) {
  const { tMs } = clock;
  const { tStartMs, tEndMs } = prepared;
  const shutInMs = useMemo(() => momentMs(bundle.key_moments, "shut_in"), [bundle]);
  // The `.FPA` end from `GET /stages`; the bundle keeps the last frame, so it is the fallback.
  const tTelemetryEndMs = isoMs(summary?.telemetry_end_utc) ?? telemetryEndMs(prepared.frames);

  return (
    <div className="grid flex-1 grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-3 p-3 lg:min-h-0 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)]">
      {/* `lg:relative` makes the scrolling column the containing block of its absolutely
          positioned `sr-only` text, so that text is clipped by the column instead of
          stretching the document past the viewport. */}
      <div className="flex min-w-0 flex-col gap-3 lg:relative lg:min-h-0 lg:overflow-y-auto lg:pr-1" data-column="left">
        <section aria-label="Replay" className="flex flex-col gap-4 rounded-md border border-border bg-surface p-3">
          <ReplayControls
            playing={clock.playing}
            speed={clock.speed}
            onToggle={clock.toggle}
            onSpeedChange={clock.setSpeed}
            tMs={tMs}
            tStartMs={tStartMs}
            tEndMs={tEndMs}
            shutInMs={shutInMs ?? undefined}
          />
          <Scrubber
            tMs={tMs}
            tStartMs={tStartMs}
            tEndMs={tEndMs}
            onSeek={clock.seek}
            keyMoments={bundle.key_moments}
            telemetryEndMs={tTelemetryEndMs ?? undefined}
          />
        </section>

        <LiveMetrics
          stage={stage}
          frames={prepared.frames}
          events={prepared.events}
          tMs={tMs}
          replayState={replay.replayState}
          replayError={replay.error}
        />

        <GeomechSection
          stage={stage}
          slips={replay.slips}
          slipsTMs={replay.slipsTMs}
          scenario={scenario}
          onScenarioChange={onScenarioChange}
          replayError={replay.error}
        />

        <StageFacts bundle={bundle} summary={summary} shutInMs={shutInMs} />
      </div>

      {mode === "debrief" ? (
        <div key="debrief" className="flex min-w-0 flex-col gap-3 lg:min-h-0" data-column="centre" data-mode="debrief">
          <DebriefPanel stage={stage} className="lg:min-h-0 lg:flex-1" />
        </div>
      ) : mode === "forecast" ? (
        <div key="forecast" className="flex min-w-0 flex-col gap-3 lg:min-h-0" data-column="centre" data-mode="forecast">
          <ForecastPanel
            stage={stage}
            tMs={tMs}
            playing={clock.playing}
            initialInputs={forecastInputs}
            onInputsChange={onForecastInputsChange}
            className="lg:min-h-0 lg:flex-1"
          />
        </div>
      ) : (
        <div key="live" className="flex min-w-0 flex-col gap-3 lg:min-h-0" data-column="centre" data-mode="live">
          <div className="h-[30rem] min-h-0 overflow-hidden rounded-md border border-border bg-surface lg:h-auto lg:flex-[58_1_0%]">
            <EventCloud3D
              events={prepared.events}
              tMs={tMs}
              planes={bundle.fault_planes}
              trajectory={bundle.well_trajectory}
              trajectorySource={bundle.trajectory_source}
              className="h-full w-full"
            />
          </div>
          <TimeSeriesCharts
            frames={prepared.frames}
            events={prepared.events}
            tMs={tMs}
            tStartMs={tStartMs}
            tEndMs={tEndMs}
            keyMoments={bundle.key_moments}
            className="h-80 lg:h-auto lg:min-h-0 lg:flex-[42_1_0%]"
          />
        </div>
      )}

      <div className="col-span-2 min-w-0 lg:col-span-1 lg:min-h-0" data-column="right">
        <MediumPanel
          messages={feed.messages}
          latest={feed.latest}
          onAsk={feed.ask}
          asking={feed.asking}
          askError={feed.askError}
          status={alertStatus}
          className="h-[36rem] lg:h-full"
        />
      </div>
    </div>
  );
}

interface GeomechSectionProps {
  readonly stage: number;
  readonly slips: readonly SlipAssessment[] | null;
  readonly slipsTMs: number | null;
  readonly scenario: Scenario;
  readonly onScenarioChange: (scenario: Scenario) => void;
  readonly replayError: Error | null;
}

/**
 * Geomechanics panel with its fault planes. The planes are requested once the stage bundle has
 * loaded (the backend is awake by then) and again every `FAULT_PLANES_RETRY_MS` after a failure.
 * Memoised: its props change with the slip polls, not with every clock frame.
 */
const GeomechSection = memo(function GeomechSection({
  stage,
  slips,
  slipsTMs,
  scenario,
  onScenarioChange,
  replayError,
}: GeomechSectionProps) {
  const { faultPlanes, loading, error, retry } = useFaultPlanes(stage);

  useEffect(() => {
    if (error === null) return undefined;
    const timer = setTimeout(retry, FAULT_PLANES_RETRY_MS);
    return () => clearTimeout(timer);
  }, [error, retry]);

  return (
    <GeomechPanel
      slips={slips}
      slipsTMs={slipsTMs}
      faultPlanes={faultPlanes}
      scenario={scenario}
      onScenarioChange={onScenarioChange}
      loading={loading}
      error={error ?? replayError}
    />
  );
});

function BundleLoading({ stage }: { stage: number }) {
  return (
    <div role="status" className="m-auto flex max-w-md flex-col items-center gap-2 p-6 text-center" data-role="bundle-loading">
      <span aria-hidden="true" className="size-2.5 rounded-full bg-ecto" />
      <p className="text-base font-medium text-text">Waking up the backend…</p>
      <p className="text-sm leading-relaxed text-text-muted">
        Loading the Stage <span className="num">{stage}</span> replay data. A free-tier server can take up to a
        minute to start. The stage selector and the data provenance stay available meanwhile.
      </p>
    </div>
  );
}

function BundleError({ stage, error, onRetry }: { stage: number; error: Error; onRetry: () => void }) {
  return (
    <div role="alert" className="m-auto flex max-w-lg flex-col items-center gap-3 p-6 text-center" data-role="bundle-error">
      <p className="text-base font-medium text-text">
        The Stage <span className="num">{stage}</span> replay data could not be loaded.
      </p>
      <p className="text-sm break-words text-text-muted">{error.message || error.name}</p>
      <p className="text-xs text-text-muted">
        API: <code className="font-mono">{api.baseUrl || "same origin"}</code>. A backend that was asleep may need
        one more try.
      </p>
      <button
        type="button"
        onClick={onRetry}
        className="rounded-md border border-ecto/60 px-3 py-1 text-sm font-medium text-ecto hover:bg-ecto/10"
      >
        Retry
      </button>
    </div>
  );
}
