/**
 * Geomechanics panel (Requirements 7.5, 8.2, 8.2a, 8.5, 8.5a).
 *
 * Presentational and controlled: the app passes the slip assessments of `GET /slip/replay`
 * (`useReplayState`), the fault planes of `GET /fault-planes` (`useFaultPlanes`) and the selected
 * σhmin scenario; the panel calls `onScenarioChange` when the user switches.
 *
 * - **Every number comes from the core** (tech.md rule 1): Ts band, μ, pressures, ΔCFS, σhmin
 *   gradients and their citations come from `SlipAssessment` (`inputs` / `sources`), the angles
 *   and the reference plane from `FaultPlanesResponse`. The panel only rounds them.
 * - **Both σhmin scenarios are always visible** (domain-physics.md): a segmented switch with an
 *   explanation that shows each gradient with its source once the core has reported it.
 * - **Ts is a band** over the SHmax range (min / mid / max), drawn against the assessment's own μ.
 * - **Hydraulically open** (`ts_*` null, `reason = "sigma_n_nonpositive"`) is a state, not an
 *   error: the panel explains it and, under the literature scenario, points to the ISIP upper
 *   bound. Under the default scenario this is the normal state while pumping.
 * - **Post-telemetry** (`post_telemetry`): a label, then a lower and an upper bound per plane.
 * - After a scenario or μ change the previous assessments stay on screen, dimmed and labelled
 *   with their own scenario, until the new ones arrive.
 */
import { useState } from "react";

import type { FaultPlanesResponse, Scenario, SlipAssessment } from "../api/types";
import { PlaneRow } from "./geomech/PlaneRow";
import { SCENARIO_LABEL, ScenarioToggle } from "./geomech/ScenarioToggle";
import { fmtBearing, fmtFixed, fmtUtcTime } from "./geomech/fmt";
import {
  bandScaleMax,
  buildPlaneRows,
  displayedSettings,
  isStale,
  mergeScenarioFacts,
  scenarioFacts,
  slipStatus,
  type PlaneRowData,
  type ScenarioFactsMap,
} from "./geomech/slipRows";

export const POST_TELEMETRY_LABEL = "Post-telemetry: pressure bounded";

export interface GeomechPanelProps {
  /** `GET /slip/replay` at `slipsTMs`; `null` before the first answer. */
  slips: readonly SlipAssessment[] | null;
  /** Replay instant (UTC epoch ms) `slips` were computed for. */
  slipsTMs: number | null;
  /** `GET /fault-planes` of the stage; `null` while loading. */
  faultPlanes: FaultPlanesResponse | null;
  /** Selected σhmin scenario. */
  scenario: Scenario;
  onScenarioChange: (scenario: Scenario) => void;
  /** Requested μ; `null`/omitted: the configured default. Only used to detect stale values. */
  mu?: number | null;
  /** A request for the current selection is in flight. */
  loading?: boolean;
  /** Most recent fetch failure; the last good values stay on screen. */
  error?: Error | string | null;
  className?: string;
}

/** σhmin per scenario, remembered across scenario switches so both can be shown. */
function useRememberedScenarioFacts(slips: readonly SlipAssessment[] | null): ScenarioFactsMap {
  const [remembered, setRemembered] = useState<ScenarioFactsMap>({});
  const merged = mergeScenarioFacts(remembered, scenarioFacts(slips));
  if (merged !== remembered) {
    // Adjust state while rendering (guarded, so it settles in one extra render).
    setRemembered(merged);
  }
  return merged;
}

function errorText(error: Error | string): string {
  return typeof error === "string" ? error : error.message || error.name;
}

function allHydraulicallyOpen(rows: readonly PlaneRowData[]): boolean {
  const entries = rows.flatMap((row) => row.entries);
  return entries.length > 0 && entries.every((entry) => slipStatus(entry.assessment).kind === "open");
}

function ReferencePlaneNote({ faultPlanes }: { faultPlanes: FaultPlanesResponse }) {
  const { reference, plane_tolerance_deg: tolerance } = faultPlanes;
  return (
    <div className="flex flex-col gap-0.5 text-xs text-text-muted" data-role="reference-plane">
      <p>
        <span aria-hidden="true">∠ </span>Angle to the published mean plane, strike{" "}
        <span className="num text-text">{fmtBearing(reference.strike_deg)}</span> (
        <span className="num">{fmtFixed(reference.strike_deg, 0)}°</span>), dip{" "}
        <span className="num text-text">{fmtFixed(reference.dip_deg, 0)}°</span>. Tolerance{" "}
        <span className="num text-text">{fmtFixed(tolerance, Number.isInteger(tolerance) ? 0 : 1)}°</span>.
      </p>
      <p className="break-words">Reference: {reference.source}</p>
    </div>
  );
}

export function GeomechPanel({
  slips,
  slipsTMs,
  faultPlanes,
  scenario,
  onScenarioChange,
  mu = null,
  loading = false,
  error = null,
  className = "",
}: GeomechPanelProps) {
  const facts = useRememberedScenarioFacts(slips);
  const rows = buildPlaneRows(slips, faultPlanes);
  const scaleMax = bandScaleMax(slips);
  const displayed = displayedSettings(slips);
  const stale = isStale(slips, scenario, mu);
  const postTelemetry = rows.some((row) => row.postTelemetry);
  const allOpen = allHydraulicallyOpen(rows);
  const busy = stale || (loading && slips === null);

  return (
    <section
      aria-label="Geomechanics"
      aria-busy={busy}
      className={`flex min-w-0 flex-col gap-3 rounded-md border border-border bg-surface p-3 ${className}`}
    >
      <header className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-text">Geomechanics</h2>
        <span className="text-xs text-text-muted">slip tendency Ts vs friction μ</span>
      </header>

      <ScenarioToggle scenario={scenario} onScenarioChange={onScenarioChange} facts={facts} />

      <div role="status" aria-live="polite" className="text-xs text-text-muted empty:hidden">
        {stale && displayed !== null
          ? `Updating to ${SCENARIO_LABEL[scenario]}. Showing ${SCENARIO_LABEL[displayed.scenario]} values until then.`
          : busy
            ? "Loading the slip assessment."
            : null}
      </div>

      {error !== null ? (
        <p className="rounded-md border border-tl-yellow/50 bg-surface-2 px-2 py-1.5 text-xs text-text" data-role="error">
          <span className="font-semibold">Geomechanics data unavailable:</span> {errorText(error)}.{" "}
          {slips !== null ? "Showing the last values received." : "Retrying with the replay."}
        </p>
      ) : null}

      {postTelemetry ? (
        <div role="note" className="rounded-md border border-border bg-surface-2 px-2 py-1.5 text-xs" data-role="post-telemetry">
          <p className="font-semibold text-text">{POST_TELEMETRY_LABEL}</p>
          <p className="leading-relaxed text-text-muted">
            The pumping record has ended, so the bottomhole pressure is not measured. Each plane is
            assessed at a lower bound (pre-job hydrostatic pore pressure) and an upper bound (last
            recorded shut-in bottomhole pressure).
          </p>
        </div>
      ) : null}

      {allOpen && displayed !== null ? (
        <div className="flex flex-col gap-1.5 rounded-md border border-dashed border-ecto/50 bg-surface-2 px-2 py-1.5 text-xs" data-role="all-open">
          {displayed.scenario === "literature" ? (
            <>
              <p className="leading-relaxed text-text">
                Every plane is hydraulically open under the literature σhmin: the fluid pressure is
                above the normal stress on each plane, so slip tendency is undefined. The ISIP upper
                bound uses a higher σhmin and gives slip tendency for comparison.
              </p>
              {scenario === "literature" ? (
                <button
                  type="button"
                  onClick={() => onScenarioChange("isip_upper_bound")}
                  className="self-start rounded border border-ecto/60 px-2 py-0.5 font-medium text-ecto hover:bg-ecto/10"
                >
                  Show the ISIP upper bound
                </button>
              ) : null}
            </>
          ) : (
            <p className="leading-relaxed text-text">
              Every plane is hydraulically open, even under the higher ISIP-implied σhmin: the fluid
              pressure is above the normal stress on each plane.
            </p>
          )}
        </div>
      ) : null}

      {faultPlanes !== null ? <ReferencePlaneNote faultPlanes={faultPlanes} /> : null}

      {rows.length > 0 ? (
        <ul aria-label="Fault planes" className={`flex flex-col gap-2 ${stale ? "opacity-60" : ""}`} data-stale={stale ? "true" : "false"}>
          {rows.map((row) => (
            <PlaneRow key={row.planeId} row={row} scaleMax={scaleMax} />
          ))}
        </ul>
      ) : slips !== null || faultPlanes !== null ? (
        <p className="text-xs text-text-muted">No fault plane was fitted for this stage, so there is nothing to assess.</p>
      ) : error === null ? (
        <p className="text-xs text-text-muted">Loading fault planes and slip assessment.</p>
      ) : null}

      <footer className="flex flex-col gap-0.5 border-t border-border pt-2 text-[11px] leading-snug text-text-muted">
        {slipsTMs !== null && displayed !== null ? (
          <p data-role="slip-provenance">
            Values from shutin_core via /slip/replay @{" "}
            <span className="num text-text">{fmtUtcTime(slipsTMs)}</span> UTC ·{" "}
            {SCENARIO_LABEL[displayed.scenario]}, μ <span className="num">{fmtFixed(displayed.mu, 2)}</span>
          </p>
        ) : null}
        {faultPlanes !== null ? (
          <p>
            Planes and angles via /fault-planes (Stage <span className="num">{faultPlanes.stage}</span>, PCA on
            verified events).
          </p>
        ) : null}
      </footer>
    </section>
  );
}
