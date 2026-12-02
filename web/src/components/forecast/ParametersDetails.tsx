/**
 * Collapsible "Parameters and sources" of a `ForecastResult` (product.md: show the assumptions
 * behind every value, with its source). `parameters_used` and `sources` are listed key → value as
 * the core reported them; numbers are only rounded (4 significant figures, `forecast/format.ts`).
 *
 * Memoised on the result, so the lists do not re-render with every replay frame.
 */
import { memo } from "react";

import type { ForecastResult } from "../../api/types";
import { formatSig } from "../../forecast/format";

export interface ParametersDetailsProps {
  readonly result: ForecastResult;
}

export const ParametersDetails = memo(function ParametersDetails({ result }: ParametersDetailsProps) {
  const parameters = Object.entries(result.parameters_used ?? {});
  const sources = Object.entries(result.sources ?? {});
  return (
    <details className="rounded-md border border-border bg-surface px-3 py-2 text-xs" data-role="forecast-parameters">
      <summary className="cursor-pointer text-text-muted hover:text-text">Parameters and sources</summary>
      <div className="mt-2 grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="flex min-w-0 flex-col gap-1">
          <h4 className="font-semibold text-text">Parameters used</h4>
          {parameters.length === 0 ? (
            <p className="text-text-muted">None reported.</p>
          ) : (
            <dl className="flex flex-col">
              {parameters.map(([key, value]) => (
                <div key={key} className="flex items-baseline justify-between gap-2 border-b border-border/60 py-0.5 last:border-b-0" data-param={key}>
                  <dt className="num break-all text-text-muted">{key}</dt>
                  <dd className="num whitespace-nowrap text-text">{formatSig(value, 4)}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <h4 className="font-semibold text-text">Sources</h4>
          {sources.length === 0 ? (
            <p className="text-text-muted">None reported.</p>
          ) : (
            <dl className="flex flex-col gap-1">
              {sources.map(([key, text]) => (
                <div key={key} className="flex flex-col" data-source={key}>
                  <dt className="num text-text-muted">{key}</dt>
                  <dd className="break-words text-text">{text}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </div>
    </details>
  );
});
