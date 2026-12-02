/**
 * Seismogenic-index + Gutenberg–Richter part of a `ForecastResult` (Requirements 11.1, 11.2).
 *
 * Σ, b, Mc and N(≥Mc) as metric cards with their sources, the injection scenario the core used,
 * and one table row per magnitude threshold with the expected count N(≥m) and P(M ≥ m). Every
 * number is a field of the result, rounded for display by `forecast/format.ts`. A non-`ok` status
 * gets a plain explanation and no rows; a missing value is "—", never 0.
 *
 * Memoised: it re-renders when the result changes, not with every replay frame.
 */
import { memo } from "react";

import type { ForecastResult } from "../../api/types";
import { formatCount, formatPercent } from "../../forecast/format";
import { DECIMALS, formatNumber, formatUtc } from "../../util/format";
import { InfoIcon, InfoTooltip } from "../InfoTooltip";
import { MetricCard } from "../MetricCard";
import { FORECAST_STATUS_TEXT } from "./copy";

export interface ForecastResultsProps {
  readonly result: ForecastResult;
}

/** `sources[key]` of the result, or `null`. */
export function forecastSource(result: ForecastResult, key: string): string | null {
  const sources = result.sources ?? {};
  return Object.hasOwn(sources, key) ? sources[key] : null;
}

/** Tooltip text: what the value is, the core's source, and the request and clock it answered. */
function citation(result: ForecastResult, key: string, what: string): string {
  const source = forecastSource(result, key);
  const call = `POST /forecast @ ${formatUtc(result.t_utc)}`;
  return source === null ? `${what}. ${call}` : `${what}. ${source} · ${call}`;
}

function Fact({ label, value, unit, source }: { label: string; value: string; unit: string | null; source?: string | null }) {
  return (
    <div className="flex items-baseline justify-between gap-2 border-b border-border/60 py-1 last:border-b-0">
      <dt className="flex items-center gap-1 text-text-muted">
        {label}
        {source ? (
          <InfoTooltip
            align="end"
            triggerLabel={`Source of ${label}`}
            triggerClassName="text-text-muted hover:text-text"
            trigger={<InfoIcon className="size-3" />}
          >
            {source}
          </InfoTooltip>
        ) : null}
      </dt>
      <dd className="num whitespace-nowrap text-text">
        {value}
        {unit !== null ? <span className="text-text-muted"> {unit}</span> : null}
      </dd>
    </div>
  );
}

function ScenarioFacts({ result }: ForecastResultsProps) {
  const duration = result.duration_min ?? null;
  return (
    <div role="group" aria-label="Injection scenario used">
      <dl className="flex flex-col text-xs">
        <Fact
          label="Injected up to the clock"
          value={formatNumber(result.v_inj_bbl_to_clock, DECIMALS.bbl)}
          unit="bbl"
          source={forecastSource(result, "v_inj_bbl_to_clock")}
        />
        <Fact label="Added volume" value={formatNumber(result.v_add_bbl, DECIMALS.bbl)} unit="bbl" />
        <Fact
          label="Pump rate"
          value={formatNumber(result.rate_bpm, DECIMALS.bpm)}
          unit="bpm"
          source={forecastSource(result, "rate_bpm")}
        />
        {duration === null ? (
          <Fact label="Pumping time" value="—" unit="no added volume" />
        ) : (
          <Fact label="Pumping time" value={formatNumber(duration, 1)} unit="min" />
        )}
      </dl>
    </div>
  );
}

function ProbabilityBar({ p }: { p: number }) {
  const widthPct = Number.isFinite(p) ? Math.min(100, Math.max(0, p * 100)) : 0;
  return (
    <span aria-hidden="true" className="inline-block h-1.5 w-12 overflow-hidden rounded-full bg-surface-2 align-middle">
      <span className="block h-full bg-ecto/70" style={{ width: `${widthPct}%` }} />
    </span>
  );
}

function MagnitudeTable({ result }: ForecastResultsProps) {
  const rows = result.rows ?? [];
  return (
    <table className="w-full border-collapse text-sm" data-role="forecast-rows">
      <caption className="mb-1.5 text-left text-xs leading-snug text-text-muted">
        Expected events from the added <span className="num text-text">{formatNumber(result.v_add_bbl, DECIMALS.bbl)}</span>{" "}
        bbl, and the chance of at least one (Poisson).
      </caption>
      <thead>
        <tr className="border-b border-border text-xs text-text-muted">
          <th scope="col" className="py-1 pr-2 text-left font-medium">
            Threshold
          </th>
          <th scope="col" className="py-1 px-2 text-right font-medium">
            Expected N(≥ m)
          </th>
          <th scope="col" className="py-1 pl-2 text-right font-medium">
            P(M ≥ m)
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.m} className="border-b border-border/60 last:border-b-0" data-m={row.m}>
            <th scope="row" className="num py-1.5 pr-2 text-left font-normal text-text">
              <span className="text-text-muted">Mw ≥ </span>
              {formatNumber(row.m, DECIMALS.mw)}
            </th>
            <td className="num py-1.5 px-2 text-right text-text" data-role="expected-n">
              {formatCount(row.expected_n_ge_m)}
              <span className="text-xs text-text-muted"> events</span>
            </td>
            <td className="num py-1.5 pl-2 text-right text-text" data-role="prob">
              <span className="inline-flex items-center justify-end gap-2">
                <ProbabilityBar p={row.prob_m_ge} />
                <span>
                  {formatPercent(row.prob_m_ge)}
                  <span className="text-xs text-text-muted"> %</span>
                </span>
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export const ForecastResults = memo(function ForecastResults({ result }: ForecastResultsProps) {
  const ok = result.status === "ok";
  const missingLabel = ok ? "not reported" : "not estimated";
  return (
    <div className="flex flex-col gap-3" data-role="forecast-results" data-status={result.status}>
      {result.status !== "ok" ? (
        <p
          role="note"
          className="rounded-md border border-dashed border-border bg-surface-2 px-3 py-2 text-xs leading-relaxed text-text"
          data-role="forecast-status"
        >
          {FORECAST_STATUS_TEXT[result.status]}
        </p>
      ) : null}

      {/* Short labels: four cards fit the centre column at 1280 px; the tooltips spell them out. */}
      <div className="grid grid-cols-2 gap-2 xl:grid-cols-4">
        <MetricCard
          label="Seismogenic Σ"
          value={result.sigma}
          unit=""
          decimals={2}
          source={citation(result, "sigma", "Seismogenic index Σ at Mc, from the data up to the clock")}
          missingLabel={missingLabel}
        />
        <MetricCard
          label="b-value"
          value={result.b}
          unit=""
          decimals={2}
          source={citation(result, "b", "Gutenberg–Richter b-value up to the clock")}
          missingLabel={missingLabel}
        />
        <MetricCard
          label="Mc"
          value={result.mc ?? null}
          unit="Mw"
          unitPlacement="before"
          decimals={DECIMALS.mw}
          source={citation(result, "mc", "Magnitude of completeness")}
          missingLabel={missingLabel}
        />
        <MetricCard
          label="Events ≥ Mc"
          value={result.n_ge_mc ?? null}
          unit="events"
          source={citation(result, "event_selection", "Events at or above Mc up to the clock")}
          missingLabel={ok ? "not reported" : "not counted"}
        />
      </div>

      <div className="grid gap-4 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        {ok ? (
          <MagnitudeTable result={result} />
        ) : (
          <p className="text-xs text-text-muted" data-role="no-rows">
            No expected counts: the model has no Σ and b at this clock.
          </p>
        )}
        <ScenarioFacts result={result} />
      </div>
    </div>
  );
});
