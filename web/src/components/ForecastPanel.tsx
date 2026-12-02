/**
 * FORECAST what-if panel, the centre column of FORECAST mode (Requirements 11.1, 11.2, 11.3).
 *
 * The operator sets an added volume (bbl), a pump rate (bpm) and magnitude thresholds (Mw); the
 * panel asks `POST /forecast` for the replay clock (`useForecast`) and shows what the core
 * computed: Σ, b, Mc and N(≥Mc), expected N(≥m) and P(M ≥ m) per threshold, the injection
 * scenario, the post-shut-in Omori decay once the clock is past shut-in, and every parameter and
 * source. Zero client-side physics (tech.md rule 1): numbers are result fields, only rounded for
 * display (`forecast/format.ts` documents the rules).
 *
 * - **Inputs** are checked against the request bounds before any request (`forecast/inputs.ts`).
 *   While a field is invalid nothing is sent and the last valid inputs stay in force; the API's
 *   422 field messages are shown as well. `onInputsChange` reports every valid set, so the app can
 *   reopen the panel with them after a mode switch.
 * - **Freshness:** "Computed at" is the result's `t_utc`; a "Stale" badge appears once the replay
 *   clock has moved since. While playing the forecast refreshes at most every 5 s of wall time.
 * - **Status:** `insufficient_events` / `no_injected_volume` and the Omori statuses get a plain
 *   explanation instead of numbers. A failed request keeps the last good result on screen,
 *   labelled as such, with a Retry button.
 * - **Honesty copy** (product.md) is always visible: a model estimate, not a regulatory forecast,
 *   plus the core's note that low-confidence events count with approximate magnitudes.
 * - Only the summary line is `aria-live`, and it changes with the inputs or the status, not with
 *   every refresh. Nothing here animates.
 */
import { useId, useState } from "react";

import { ApiError } from "../api/client";
import type { ForecastResult } from "../api/types";
import {
  DEFAULT_FORECAST_INPUTS,
  checkDraft,
  draftFromInputs,
  formatMagnitudeList,
  sameInputs,
  type ForecastDraft,
  type ForecastInputs,
} from "../forecast/inputs";
import {
  DEFAULT_FORECAST_PLAYING_INTERVAL_MS,
  useForecast,
  type ForecastClient,
} from "../forecast/useForecast";
import { formatBbl, formatBpm, formatNumber, formatUtc } from "../util/format";
import { InfoIcon } from "./InfoTooltip";
import { FORECAST_HONESTY_TEXT, requestFieldLabel } from "./forecast/copy";
import { ForecastInputsForm } from "./forecast/ForecastInputsForm";
import { ForecastResults, forecastSource } from "./forecast/ForecastResults";
import { OmoriSection } from "./forecast/OmoriSection";
import { ParametersDetails } from "./forecast/ParametersDetails";

export interface ForecastPanelProps {
  readonly stage: number;
  /** Replay clock, UTC epoch ms. */
  readonly tMs: number;
  readonly playing: boolean;
  /** Inputs the panel opens with (default `DEFAULT_FORECAST_INPUTS`). Read once, on mount. */
  readonly initialInputs?: ForecastInputs;
  /** Called with each new valid set of inputs. */
  readonly onInputsChange?: (inputs: ForecastInputs) => void;
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  readonly client?: ForecastClient;
  /** Quiet period before a request, ms (default `DEFAULT_FORECAST_DEBOUNCE_MS`). */
  readonly debounceMs?: number;
  readonly className?: string;
}

const SEISMOGENIC_SUMMARY: Readonly<Record<ForecastResult["status"], string | null>> = {
  ok: null,
  insufficient_events: "No forecast at this clock: too few events with a magnitude so far.",
  no_injected_volume: "No forecast at this clock: no fluid injected yet.",
};

const OMORI_SUMMARY: Readonly<Record<ForecastResult["omori_status"], string>> = {
  ok: "Omori decay fitted after shut-in.",
  no_shut_in_yet: "No Omori decay yet: the pumps have not shut in.",
  insufficient_data: "No Omori decay: too few events since shut-in.",
};

function summaryText(result: ForecastResult | null, error: Error | null, inputs: ForecastInputs): string {
  if (result === null) {
    return error === null
      ? `Computing the forecast for ${formatBbl(inputs.vAddBbl)} at ${formatBpm(inputs.rateBpm)}.`
      : "The forecast could not be computed.";
  }
  const head =
    SEISMOGENIC_SUMMARY[result.status] ??
    `Forecast for ${formatBbl(result.v_add_bbl)} more at ${formatBpm(result.rate_bpm)}.`;
  return `${head} ${OMORI_SUMMARY[result.omori_status]}`;
}

function Badge({ tone, children, role }: { tone: "yellow" | "muted"; children: string; role: string }) {
  const toneClass = tone === "yellow" ? "border-tl-yellow/60 text-tl-yellow" : "border-border text-text-muted";
  return (
    <span className={`rounded border px-1.5 py-px text-[11px] font-medium ${toneClass}`} data-role={role}>
      {children}
    </span>
  );
}

function ComputedAt({
  result,
  clockStale,
  loading,
  playing,
}: {
  result: ForecastResult | null;
  clockStale: boolean;
  loading: boolean;
  playing: boolean;
}) {
  return (
    <div className="flex flex-col items-end gap-1 text-xs" data-role="computed-at">
      <div className="flex flex-wrap items-center justify-end gap-1.5">
        {result !== null ? (
          <p className="text-text-muted">
            Computed at <span className="num text-text">{formatUtc(result.t_utc)}</span>
          </p>
        ) : null}
        {result !== null && clockStale ? (
          <Badge tone="yellow" role="stale">
            Stale · clock moved
          </Badge>
        ) : null}
        {loading ? (
          <Badge tone="muted" role="computing">
            Computing…
          </Badge>
        ) : null}
      </div>
      {playing ? (
        <p className="text-[11px] text-text-muted">
          Refreshes every <span className="num">{formatNumber(DEFAULT_FORECAST_PLAYING_INTERVAL_MS / 1000)}</span> s
          while playing
        </p>
      ) : null}
    </div>
  );
}

function HonestyNote({ eventSelection }: { eventSelection: string | null }) {
  return (
    <div
      role="note"
      className="flex gap-2 rounded-md border border-border bg-surface-2 px-3 py-2 text-xs leading-relaxed"
      data-role="forecast-honesty"
    >
      <InfoIcon className="mt-0.5 size-3.5 text-text-muted" />
      <div className="flex min-w-0 flex-col gap-0.5">
        <p className="text-text">{FORECAST_HONESTY_TEXT}</p>
        {eventSelection !== null ? (
          <p className="text-text-muted" data-role="event-selection">
            Events used: {eventSelection}.
          </p>
        ) : null}
      </div>
    </div>
  );
}

function ErrorBox({ error, result, onRetry }: { error: Error; result: ForecastResult | null; onRetry: () => void }) {
  const fields = error instanceof ApiError && error.status === 422 ? (error.body?.fields ?? []) : [];
  return (
    <div
      role="alert"
      className="flex flex-col gap-1.5 rounded-md border border-tl-yellow/50 bg-surface-2 px-3 py-2 text-xs text-text"
      data-role="forecast-error"
    >
      <p className="break-words">
        <span className="font-semibold">Forecast unavailable:</span> {error.message || error.name}
      </p>
      {fields.length > 0 ? (
        <ul className="list-disc pl-4" aria-label="Fields the API rejected" data-role="api-field-errors">
          {fields.map((field, i) => (
            <li key={`${field.field}-${i}`}>
              <span className="font-medium">{requestFieldLabel(field.field)}:</span> {field.message}
            </li>
          ))}
        </ul>
      ) : null}
      <p className="text-text-muted">
        {result !== null ? (
          <>
            Showing the last good result, computed at <span className="num">{formatUtc(result.t_utc)}</span>.
          </>
        ) : (
          "No forecast has been computed yet."
        )}
      </p>
      <button
        type="button"
        onClick={onRetry}
        className="self-start rounded border border-ecto/60 px-2 py-0.5 font-medium text-ecto hover:bg-ecto/10"
      >
        Retry
      </button>
    </div>
  );
}

export function ForecastPanel({
  stage,
  tMs,
  playing,
  initialInputs = DEFAULT_FORECAST_INPUTS,
  onInputsChange,
  client,
  debounceMs,
  className = "",
}: ForecastPanelProps) {
  const titleId = useId();
  const [draft, setDraft] = useState<ForecastDraft>(() => draftFromInputs(initialInputs));
  const [committed, setCommitted] = useState<ForecastInputs>(
    () => checkDraft(draftFromInputs(initialInputs)).inputs ?? DEFAULT_FORECAST_INPUTS,
  );
  const check = checkDraft(draft);

  const { result, resultInputs, loading, error, clockStale, inputsStale, retry } = useForecast({
    stage,
    tMs,
    playing,
    ...committed,
    client,
    debounceMs,
  });

  const applyDraft = (next: ForecastDraft) => {
    setDraft(next);
    const { inputs } = checkDraft(next);
    if (inputs !== null && !sameInputs(inputs, committed)) {
      setCommitted(inputs);
      onInputsChange?.(inputs);
    }
  };

  // The magnitudes of a result computed with the core defaults, to show and to start editing from.
  const defaultMagnitudesText =
    result !== null && resultInputs !== null && resultInputs.mValues === null
      ? formatMagnitudeList((result.rows ?? []).map((row) => row.m))
      : "";
  const blocked = check.inputs === null;
  const eventSelection = result === null ? null : forecastSource(result, "event_selection");

  let resultNote: string | null = null;
  if (result !== null) {
    if (error !== null) resultNote = `Last good result, computed at ${formatUtc(result.t_utc)}.`;
    else if (inputsStale) resultNote = "Showing the result for the previous inputs until the new one arrives.";
  }

  return (
    <section
      aria-labelledby={titleId}
      aria-busy={loading && result === null}
      className={`flex min-w-0 flex-col gap-4 rounded-md border border-border bg-surface p-4 lg:overflow-y-auto ${className}`}
      data-role="forecast-panel"
    >
      <header className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h2 id={titleId} className="text-sm font-semibold text-text">
            Forecast
          </h2>
          <p className="text-xs text-text-muted">
            Stage <span className="num">{stage}</span> · what-if from the data up to the replay clock
          </p>
        </div>
        <ComputedAt result={result} clockStale={clockStale} loading={loading} playing={playing} />
      </header>

      <HonestyNote eventSelection={eventSelection} />

      <ForecastInputsForm
        draft={draft}
        errors={check.errors}
        onDraftChange={(patch) => applyDraft({ ...draft, ...patch })}
        onReset={() => applyDraft(draftFromInputs(DEFAULT_FORECAST_INPUTS))}
        defaultMagnitudesText={defaultMagnitudesText}
      />

      {blocked ? (
        <p className="text-xs text-tl-yellow" data-role="inputs-blocked">
          Fix the highlighted field to update the forecast.
          {result !== null ? " The values below are for the last valid inputs." : null}
        </p>
      ) : null}

      <p role="status" aria-live="polite" className="text-xs text-text" data-role="forecast-summary">
        {summaryText(result, error, committed)}
      </p>

      {error !== null ? <ErrorBox error={error} result={result} onRetry={retry} /> : null}

      {result !== null ? (
        <div className="flex flex-col gap-4" data-role="forecast-body" data-stale={inputsStale ? "true" : "false"}>
          {resultNote !== null ? (
            <p className="-mb-2 text-[11px] text-text-muted" data-role="result-note">
              {resultNote}
            </p>
          ) : null}
          <ForecastResults result={result} />
          <OmoriSection result={result} />
          <ParametersDetails result={result} />
        </div>
      ) : null}
    </section>
  );
}
