/**
 * Post-shut-in Omori decay of a `ForecastResult` (Requirement 11.3).
 *
 * With `omori_status == "ok"`: the fitted K, c and p, the modelled rate at the clock, the
 * expected count over the forecast horizon, the shut-in the core used (as known at the clock),
 * and the decay chart (points from `omori_curve`, a "now" line at `omori_t_now_h`). Otherwise a
 * plain explanation and no chart. Every number is a result field, rounded for display.
 *
 * The shut-in time is shown exactly as the result gives it: it is detected on the telemetry up to
 * the clock, so it can move while the rate channel hovers around the pumping threshold.
 *
 * Memoised: it re-renders (and redraws the chart) when the result changes, not with every frame.
 */
import { memo, useId, useMemo, type ReactNode } from "react";

import type { ForecastResult } from "../../api/types";
import { CHART_CONFIG } from "../../charts/chartTheme";
import { formatCount, formatSig } from "../../forecast/format";
import { buildOmoriData, buildOmoriLayout } from "../../forecast/omoriFigure";
import { formatNumber, formatUtc } from "../../util/format";
import { InfoIcon, InfoTooltip } from "../InfoTooltip";
import { PlotlyFigure } from "../PlotlyFigure";
import { OMORI_STATUS_TEXT } from "./copy";
import { forecastSource } from "./ForecastResults";

export interface OmoriSectionProps {
  readonly result: ForecastResult;
}

function hours(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return formatNumber(value, Number.isInteger(value) ? 0 : 1);
}

function param(params: Readonly<Record<string, number>> | null, key: string): number | null {
  return params !== null && Object.hasOwn(params, key) ? params[key] : null;
}

function Item({ label, children, source }: { label: string; children: ReactNode; source?: string | null }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5 rounded-md border border-border bg-surface px-2.5 py-1.5">
      <dt className="flex items-center gap-1 text-[11px] text-text-muted">
        <span className="truncate">{label}</span>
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
      <dd className="num truncate text-sm text-text">{children}</dd>
    </div>
  );
}

function Unit({ children }: { children: ReactNode }) {
  return <span className="text-xs text-text-muted"> {children}</span>;
}

function OmoriChart({ result }: OmoriSectionProps) {
  const curve = useMemo(() => result.omori_curve ?? [], [result]);
  const tNowH = result.omori_t_now_h ?? null;
  const tEndH = curve.length > 0 ? curve[curve.length - 1].t_h_since_shut_in : null;
  const horizon = result.omori_horizon_h ?? null;
  const data = useMemo(() => buildOmoriData(curve), [curve]);
  const layout = useMemo(
    () => buildOmoriLayout({ tNowH, tEndH, windowLabel: horizon === null ? null : `next ${hours(horizon)} h` }),
    [tNowH, tEndH, horizon],
  );
  if (curve.length === 0) return null;
  return (
    <figure className="relative h-56 min-w-0 overflow-hidden rounded-md border border-border bg-surface" data-role="omori-chart">
      <PlotlyFigure data={data} layout={layout} config={CHART_CONFIG} className="h-full w-full" />
      <figcaption className="sr-only">
        Modelled rate of events at or above Mc after shut-in, events per hour on a logarithmic axis
        against hours since shut-in, from the Omori law fitted by shutin_core. The vertical line marks
        the replay clock, {hours(tNowH)} hours after shut-in; the shaded band is the forecast window.
      </figcaption>
    </figure>
  );
}

export const OmoriSection = memo(function OmoriSection({ result }: OmoriSectionProps) {
  const titleId = useId();
  const status = result.omori_status;
  const shutIn = result.shut_in_utc ?? null;
  const shutInSource = forecastSource(result, "shut_in");
  const omoriSource = forecastSource(result, "omori");
  const params = result.omori_params ?? null;
  const k = param(params, "k");
  const c = param(params, "c");
  const p = param(params, "p");

  return (
    <section aria-labelledby={titleId} className="flex flex-col gap-2 border-t border-border pt-3" data-role="omori" data-status={status}>
      <header className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
        <h3 id={titleId} className="text-sm font-semibold text-text">
          After shut-in: Omori decay
        </h3>
        <span className="text-xs text-text-muted">
          n(t) = K / (c + t)<sup>p</sup>, events ≥ Mc per hour, t in hours since shut-in
        </span>
      </header>

      {status === "ok" ? (
        <>
          <div role="group" aria-label="Omori decay values">
            <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <Item label="Shut-in used" source={shutInSource}>
                {formatUtc(shutIn)}
              </Item>
              <Item label="Clock after shut-in">
                {formatNumber(result.omori_t_now_h ?? null, 2)}
                <Unit>h</Unit>
              </Item>
              <Item label="Rate now" source={omoriSource}>
                {formatCount(result.omori_rate_now_per_h ?? null)}
                <Unit>events/h</Unit>
              </Item>
              <Item label={`Expected, next ${hours(result.omori_horizon_h)} h`} source={omoriSource}>
                {formatCount(result.omori_expected_remaining ?? null)}
                <Unit>events</Unit>
              </Item>
              <Item label="K (productivity)">{formatSig(k, 3)}</Item>
              <Item label="c (time offset)">
                {formatSig(c, 3)}
                <Unit>h</Unit>
              </Item>
              <Item label="p (decay exponent)">{formatNumber(p, 2)}</Item>
            </dl>
          </div>
          <OmoriChart result={result} />
        </>
      ) : (
        <p className="rounded-md border border-dashed border-border bg-surface-2 px-3 py-2 text-xs leading-relaxed text-text" data-role="omori-status">
          {OMORI_STATUS_TEXT[status]}
          {shutIn !== null ? (
            <>
              {" "}
              Shut-in used: <span className="num">{formatUtc(shutIn)}</span>.
            </>
          ) : null}
        </p>
      )}
    </section>
  );
});
