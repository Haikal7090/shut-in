/**
 * Data provenance panel (Requirements 3.3, 10.2, 10.2a, 10.2b, 10.2c).
 *
 * Presentational: the app passes `GET /provenance?stage` (`useProvenance`), and the panel can be
 * the content of a drawer or dialog opened from the top bar (pass `titleId` to label the dialog).
 *
 * - **Datasets** are the credit strings of the stage manifest, shown verbatim, with a CC-BY tag
 *   when the credit states it and a link only to the GDR pages that `data/README.md` cites.
 * - **Clock** shows the applied pumping-clock offset from the response. The window length and the
 *   pass threshold of the alignment check live in `config/app.yaml` and are not in the response,
 *   so the panel describes the rule in words and shows only the returned counts, ratio and result.
 * - **Stress values and sources** lists one row per `stress_sources` key: a label for the known
 *   keys, the raw key for any other, the citation, its source key and its verification level.
 *   No stress number is shown here; the values appear where they are used.
 * - Never colour alone: the alignment result has an icon, a PASS / FAIL label and a sentence.
 */
import { useId } from "react";

import type { AlignmentResult, ProvenanceInfo } from "../api/types";
import { formatNumber } from "../util/format";
import {
  VERIFICATION_MEANING,
  formatClockConversion,
  formatClockOffset,
  parseDatasetCredit,
  stressSourceRows,
} from "./provenance/provenanceText";

export const PROVENANCE_TITLE = "Data provenance";
export const TRAINING_THRESHOLDS_NOTE =
  "Traffic-light thresholds are training settings, not regulatory limits.";
export const LOW_CONFIDENCE_NOTE = "Low-confidence (Bootstrap) locations are shown dimmed.";

export interface ProvenancePanelProps {
  /** `GET /provenance?stage`; `null` while loading or after a failure. */
  provenance: ProvenanceInfo | null;
  /** Stage the provenance belongs to. */
  stage: number;
  /** A request is in flight. */
  loading?: boolean;
  /** Most recent fetch failure. */
  error?: Error | string | null;
  /** Called by the Retry button; without it no button is shown. */
  onRetry?: () => void;
  /** `id` of the panel heading, so a dialog can use `aria-labelledby`. */
  titleId?: string;
  className?: string;
}

function errorText(error: Error | string): string {
  const text = typeof error === "string" ? error : error.message || error.name;
  return text.replace(/\.+$/, "");
}

function SectionHeading({ id, children }: { id: string; children: string }) {
  return (
    <h3 id={id} className="text-xs font-semibold tracking-wide text-text uppercase">
      {children}
    </h3>
  );
}

function Datasets({ datasets, headingId }: { datasets: readonly string[]; headingId: string }) {
  const credits = datasets.map(parseDatasetCredit);
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-2" data-role="datasets">
      <SectionHeading id={headingId}>Datasets</SectionHeading>
      {credits.length === 0 ? (
        <p className="text-xs text-text-muted">The stage manifest lists no dataset credits.</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {credits.map((credit) => (
            <li key={credit.text} className="rounded-md border border-border bg-surface-2 px-2 py-1.5 text-xs">
              {credit.label !== null || credit.ccBy || credit.url !== null ? (
                <div className="mb-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5">
                  {credit.label !== null ? (
                    <span className="font-semibold text-text">{credit.label}</span>
                  ) : null}
                  {credit.ccBy ? (
                    <span
                      className="rounded border border-ecto/60 px-1 text-[11px] leading-4 font-medium text-ecto"
                      data-role="license"
                    >
                      CC-BY
                      <span className="sr-only"> (Creative Commons Attribution license)</span>
                    </span>
                  ) : null}
                  {credit.url !== null ? (
                    <a
                      href={credit.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-ecto underline underline-offset-2 hover:text-text"
                    >
                      gdr.openei.org
                      <span className="sr-only">: {credit.label} page, opens in a new tab</span>
                    </a>
                  ) : null}
                </div>
              ) : null}
              <p className="leading-relaxed break-words text-text">{credit.text}</p>
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-text-muted">Credit these datasets when you reuse the data.</p>
    </section>
  );
}

function Clock({ offsetH, headingId }: { offsetH: number; headingId: string }) {
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-1.5" data-role="clock">
      <SectionHeading id={headingId}>Clock</SectionHeading>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-text-muted">Pumping clock offset (.FPA)</dt>
        <dd>
          <span className="num text-text" data-role="clock-offset">
            {formatClockOffset(offsetH)}
          </span>{" "}
          <span className="num text-text-muted">({formatClockConversion(offsetH)})</span>
        </dd>
        <dt className="text-text-muted">Microseismic catalogue</dt>
        <dd className="text-text">UTC, as published</dd>
        <dt className="text-text-muted">Replay and display</dt>
        <dd className="text-text">UTC</dd>
      </dl>
      <p className="text-xs leading-relaxed text-text-muted">
        The pumping clock offset is configurable (<code className="font-mono">clock.pumping_clock_offset_h</code>{" "}
        in <code className="font-mono">config/app.yaml</code>). The hour-level offset is checked against
        the catalogue below; the minute-level offset is not verified.
      </p>
    </section>
  );
}

function PassFailIcon({ passed }: { passed: boolean }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" data-icon={passed ? "pass" : "fail"} className="size-4 shrink-0">
      <circle cx="8" cy="8" r="7" fill="none" stroke="currentColor" strokeWidth="1.5" />
      {passed ? (
        <path d="M4.6 8.3 7 10.6l4.4-5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
      ) : (
        <path d="M5.4 5.4l5.2 5.2M10.6 5.4l-5.2 5.2" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
      )}
    </svg>
  );
}

function Alignment({
  alignment,
  appliedOffsetH,
  headingId,
}: {
  alignment: AlignmentResult;
  appliedOffsetH: number;
  headingId: string;
}) {
  const { passed } = alignment;
  const tone = passed ? "border-tl-green/60 bg-tl-green/10 text-tl-green" : "border-tl-red/60 bg-tl-red/10 text-tl-red";
  const testedOffset = formatClockOffset(alignment.offset_h);
  const appliedOffset = formatClockOffset(appliedOffsetH);
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-1.5" data-role="alignment">
      <SectionHeading id={headingId}>Clock alignment check</SectionHeading>
      <p className="flex flex-wrap items-center gap-2 text-xs">
        <span
          className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-semibold tracking-wider ${tone}`}
          data-role="alignment-result"
          data-passed={passed ? "true" : "false"}
        >
          <PassFailIcon passed={passed} />
          <span className="sr-only">Alignment check: </span>
          {passed ? "PASS" : "FAIL"}
        </span>
        <span className="text-text">
          {passed
            ? "The tested offset fits the catalogue: seismicity starts after the pumps do."
            : "The tested offset does not fit the catalogue."}
        </span>
      </p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-text-muted">Offset tested</dt>
        <dd className="num text-text">{testedOffset}</dd>
        <dt className="text-text-muted">Located events before pump start</dt>
        <dd className="num text-text" data-role="n-pre">
          {formatNumber(alignment.n_pre_start_30min, 0)}
        </dd>
        <dt className="text-text-muted">Located events after pump start</dt>
        <dd className="num text-text" data-role="n-post">
          {formatNumber(alignment.n_post_start_30min, 0)}
        </dd>
        <dt className="text-text-muted">Ratio before / after</dt>
        <dd className="num text-text" data-role="ratio">
          {formatNumber(alignment.pre_start_ratio, 2)}
        </dd>
      </dl>
      <p className="text-xs leading-relaxed text-text-muted">
        Counts located events in equal windows just before and just after downhole pump start. The
        check passes when events appear after pump start and the before / after ratio is at or below
        the configured maximum (<code className="font-mono">alignment</code> settings in{" "}
        <code className="font-mono">config/app.yaml</code>). A wrong offset would place seismicity
        before the pumps started.
      </p>
      {testedOffset !== appliedOffset ? (
        <p
          role="note"
          className="rounded-md border border-tl-yellow/50 bg-surface-2 px-2 py-1.5 text-xs text-text"
          data-role="offset-mismatch"
        >
          The check was run for <span className="num">{testedOffset}</span>, but the replay uses{" "}
          <span className="num">{appliedOffset}</span>. The demo slices may be out of date.
        </p>
      ) : null}
    </section>
  );
}

function StressSources({
  sources,
  headingId,
}: {
  sources: Readonly<Record<string, string>>;
  headingId: string;
}) {
  const rows = stressSourceRows(sources);
  const levels = [...new Set(rows.map((row) => row.verification))].filter(
    (level): level is string => level !== null && level in VERIFICATION_MEANING,
  );
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-1.5" data-role="stress-sources">
      <SectionHeading id={headingId}>Stress values and sources</SectionHeading>
      <p className="text-xs leading-relaxed text-text-muted">
        Every stress value in <code className="font-mono">config/stress_state.yaml</code> carries a
        source and a verification level. The values themselves appear where they are used (Geomechanics
        panel).
      </p>
      {rows.length === 0 ? (
        <p className="text-xs text-text-muted">No stress sources were returned.</p>
      ) : (
        <table className="w-full table-fixed border-collapse text-left text-xs">
          <caption className="sr-only">Stress values and their sources</caption>
          <thead>
            <tr className="text-text-muted">
              <th scope="col" className="w-[34%] pr-2 pb-1 font-medium">
                Quantity
              </th>
              <th scope="col" className="pr-2 pb-1 font-medium">
                Source
              </th>
              <th scope="col" className="w-[5.5rem] pb-1 font-medium">
                Verification
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.key} className="border-t border-border align-top" data-key={row.key}>
                <th scope="row" className="py-1.5 pr-2 font-medium break-words text-text">
                  {row.known ? row.label : <code className="font-mono">{row.key}</code>}
                </th>
                <td className="py-1.5 pr-2 break-words">
                  {row.citation !== "" ? <p className="leading-relaxed text-text">{row.citation}</p> : null}
                  {row.sourceKey !== null ? (
                    <p className="font-mono text-[11px] text-text-muted">key: {row.sourceKey}</p>
                  ) : null}
                </td>
                <td className="py-1.5 break-words text-text">
                  {row.verification ?? <span className="text-text-muted">—</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {levels.length > 0 ? (
        <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-[11px] text-text-muted">
          {levels.map((level) => (
            <div key={level} className="contents">
              <dt className="font-mono text-text">{level}</dt>
              <dd>{VERIFICATION_MEANING[level]}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </section>
  );
}

export function ProvenancePanel({
  provenance,
  stage,
  loading = false,
  error = null,
  onRetry,
  titleId,
  className = "",
}: ProvenancePanelProps) {
  const baseId = useId();
  const headingId = titleId ?? `${baseId}-title`;
  const busy = loading && provenance === null;

  return (
    <section
      aria-labelledby={headingId}
      aria-busy={busy}
      className={`flex min-w-0 flex-col gap-4 rounded-md border border-border bg-surface p-3 ${className}`}
    >
      <header className="flex items-baseline justify-between gap-2">
        <h2 id={headingId} className="text-sm font-semibold text-text">
          {PROVENANCE_TITLE}
        </h2>
        <span className="text-xs text-text-muted">
          Stage <span className="num text-text">{stage}</span>
        </span>
      </header>

      <div role="status" aria-live="polite" className="text-xs text-text-muted empty:hidden">
        {busy ? `Loading the data provenance of Stage ${stage}.` : null}
      </div>

      {error !== null ? (
        <div
          className="flex flex-wrap items-center gap-2 rounded-md border border-tl-yellow/50 bg-surface-2 px-2 py-1.5 text-xs text-text"
          data-role="error"
        >
          <p>
            <span className="font-semibold">Provenance unavailable:</span> {errorText(error)}.
            {provenance !== null ? " Showing the last data received." : null}
          </p>
          {onRetry !== undefined ? (
            <button
              type="button"
              onClick={onRetry}
              className="rounded border border-border px-2 py-0.5 font-medium text-text hover:bg-surface"
            >
              Retry
            </button>
          ) : null}
        </div>
      ) : null}

      {provenance !== null ? (
        <>
          <Datasets datasets={provenance.datasets} headingId={`${baseId}-datasets`} />
          <Clock offsetH={provenance.clock_offset_h} headingId={`${baseId}-clock`} />
          <Alignment
            alignment={provenance.alignment}
            appliedOffsetH={provenance.clock_offset_h}
            headingId={`${baseId}-alignment`}
          />
          <StressSources sources={provenance.stress_sources} headingId={`${baseId}-stress`} />
        </>
      ) : !busy && error === null ? (
        <p className="text-xs text-text-muted">No provenance loaded.</p>
      ) : null}

      <section aria-labelledby={`${baseId}-notes`} className="flex flex-col gap-1.5" data-role="notes">
        <SectionHeading id={`${baseId}-notes`}>Notes</SectionHeading>
        <ul className="list-disc pl-4 text-xs leading-relaxed text-text">
          <li>{TRAINING_THRESHOLDS_NOTE}</li>
          <li>{LOW_CONFIDENCE_NOTE}</li>
        </ul>
      </section>

      {provenance !== null ? (
        <footer className="border-t border-border pt-2 text-[11px] leading-snug text-text-muted">
          From /provenance (Stage <span className="num">{stage}</span> slice manifest and{" "}
          <code className="font-mono">config/stress_state.yaml</code>).
        </footer>
      ) : null}
    </section>
  );
}
