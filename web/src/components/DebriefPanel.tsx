/**
 * DEBRIEF panel, the centre column of DEBRIEF mode (Requirements 12.1, 12.2, 12.2a-12.2c; P3).
 *
 * - **Timeline:** the stage's annotated key moments and traffic-light changes from
 *   `GET /debrief/timeline`, in UTC. Labels come from the core; this panel only lays them out.
 *   Traffic-light entries are training thresholds, not regulatory limits.
 * - **Report:** "Draft report" asks `POST /medium/report`: The Medium drafts a Markdown post-job
 *   report from MCP tool results. The panel shows the three checks (`report_drafted`,
 *   `report_format_valid`, `every_number_cites_tool`) and `satisfied` with an icon and a text label
 *   each (never colour alone), any format problems or uncited numbers, the rendered report, the
 *   tools it cites and a Markdown download. A report that is not `satisfied` is labelled so
 *   and is still shown, never hidden.
 * - Zero client-side physics (tech.md rule 1): every number is text the server produced.
 */
import { useId } from "react";

import type { ReportResponse, TimelineEntry } from "../api/types";
import { parseMarkdown, type InlinePart, type MarkdownBlock } from "../debrief/markdown";
import { useDebrief, type DebriefClient } from "../debrief/useDebrief";
import { formatUtc } from "../util/format";

export interface DebriefPanelProps {
  readonly stage: number;
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  readonly client?: DebriefClient;
  readonly className?: string;
}

const KIND_LABEL: Readonly<Record<TimelineEntry["kind"], string>> = {
  breakdown: "Breakdown",
  max_pressure: "Max pressure",
  shut_in: "Shut-in",
  largest_event: "Largest event",
  tl_change: "Traffic light",
};

const NOTABLE: ReadonlySet<TimelineEntry["kind"]> = new Set(["shut_in", "largest_event"]);

export function reportFileName(stage: number): string {
  return `shut-in-stage-${stage}-report.md`;
}

function Check({ ok, label }: { ok: boolean; label: string }) {
  return (
    <li className="flex items-center gap-1.5" data-ok={ok ? "true" : "false"}>
      <span aria-hidden="true" className={`num ${ok ? "text-tl-green" : "text-tl-red"}`}>
        {ok ? "\u2713" : "\u2717"}
      </span>
      <span className="text-text">{label}</span>
      <span className="text-text-muted">{ok ? "passed" : "failed"}</span>
    </li>
  );
}

function Inline({ parts }: { parts: readonly InlinePart[] }) {
  return (
    <>
      {parts.map((part, i) =>
        part.kind === "code" ? (
          <code key={i} className="font-mono text-[0.85em]">
            {part.text}
          </code>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  );
}

function Block({ block }: { block: MarkdownBlock }) {
  switch (block.kind) {
    case "heading":
      return block.level === 1 ? (
        <h3 className="text-sm font-semibold text-text">
          <Inline parts={block.parts} />
        </h3>
      ) : (
        <h4 className="mt-2 text-xs font-semibold tracking-wide text-ecto">
          <Inline parts={block.parts} />
        </h4>
      );
    case "paragraph":
      return (
        <p className="text-xs leading-relaxed text-text">
          <Inline parts={block.parts} />
        </p>
      );
    case "list":
      return (
        <ul className="list-disc pl-4 text-xs leading-relaxed text-text">
          {block.items.map((item, i) => (
            <li key={i}>
              <Inline parts={item} />
            </li>
          ))}
        </ul>
      );
    case "table":
      return (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr>
                {block.header.map((cell, i) => (
                  <th key={i} scope="col" className="border-b border-border px-2 py-1 font-medium text-text-muted">
                    <Inline parts={cell} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, i) => (
                    <td key={i} className="num border-b border-border/50 px-2 py-1 text-text">
                      <Inline parts={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
  }
}

function downloadMarkdown(report: ReportResponse): void {
  const blob = new Blob([report.markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = reportFileName(report.stage);
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function ReportView({ report }: { report: ReportResponse }) {
  const { result } = report;
  const toolNames = [...new Set(report.citations.map((c) => c.tool))];
  return (
    <div className="flex flex-col gap-3" data-role="report">
      <div
        role="status"
        className={`rounded-md border px-3 py-2 text-xs ${
          result.satisfied ? "border-tl-green/50" : "border-tl-yellow/60"
        } bg-surface-2`}
        data-role="report-checks"
        data-satisfied={result.satisfied ? "true" : "false"}
      >
        <p className="font-semibold text-text">
          {result.satisfied
            ? "Report checks passed: drafted, valid format, every number cites a tool."
            : "Report checks not satisfied: treat this draft with care."}
        </p>
        <ul className="mt-1 flex flex-col gap-0.5" aria-label="Report checks">
          <Check ok={result.report_drafted} label="Drafted" />
          <Check ok={result.report_format_valid} label="Format valid" />
          <Check ok={result.every_number_cites_tool} label="Every number cites a tool" />
        </ul>
        {report.format_problems.length > 0 ? (
          <ul className="mt-1 list-disc pl-4 text-text-muted" data-role="format-problems">
            {report.format_problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        ) : null}
        {report.uncited_numbers.length > 0 ? (
          <p className="mt-1 text-text-muted" data-role="uncited-numbers">
            Uncited numbers: <span className="num">{report.uncited_numbers.join(", ")}</span>
          </p>
        ) : null}
        {report.unavailable_tools.length > 0 ? (
          <p className="mt-1 text-text-muted" data-role="unavailable-tools">
            Tool results unavailable, stated as such in the report: {report.unavailable_tools.join(", ")}.
          </p>
        ) : null}
      </div>

      <article
        aria-label={`Post-job report, Stage ${report.stage}`}
        className="flex flex-col gap-2 rounded-md border border-border bg-surface-2 p-3"
        data-role="report-body"
      >
        {parseMarkdown(report.markdown).map((block, i) => (
          <Block key={i} block={block} />
        ))}
      </article>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-text-muted">
        <p data-role="report-citations">
          Cited tools: {toolNames.join(", ") || "none"} · drafted from data up to{" "}
          <span className="num">{formatUtc(report.t_utc)}</span>
        </p>
        <button
          type="button"
          onClick={() => downloadMarkdown(report)}
          className="rounded border border-ecto/60 px-2 py-0.5 font-medium text-ecto hover:bg-ecto/10"
        >
          Download Markdown
        </button>
      </div>
    </div>
  );
}

export function DebriefPanel({ stage, client, className = "" }: DebriefPanelProps) {
  const titleId = useId();
  const {
    timeline,
    timelineLoading,
    timelineError,
    retryTimeline,
    report,
    reporting,
    reportError,
    draftReport,
  } = useDebrief(stage, client);
  const stageReport = report !== null && report.stage === stage ? report : null;

  return (
    <section
      aria-labelledby={titleId}
      className={`flex min-w-0 flex-col gap-4 rounded-md border border-border bg-surface p-4 lg:overflow-y-auto ${className}`}
      data-role="debrief-panel"
    >
      <header className="flex flex-col gap-0.5">
        <h2 id={titleId} className="text-sm font-semibold text-text">
          Debrief
        </h2>
        <p className="text-xs text-text-muted">
          Stage <span className="num">{stage}</span> · what happened, in UTC. Traffic-light entries use training
          thresholds, not regulatory limits.
        </p>
      </header>

      <section aria-label="Timeline" className="flex flex-col gap-2" data-role="timeline">
        <h3 className="text-xs font-semibold tracking-wide text-ecto">Timeline</h3>
        {timelineError !== null ? (
          <div role="alert" className="flex flex-col gap-1.5 text-xs text-text" data-role="timeline-error">
            <p className="break-words">
              <span className="font-semibold">Timeline unavailable:</span> {timelineError.message || timelineError.name}
            </p>
            <button
              type="button"
              onClick={retryTimeline}
              className="self-start rounded border border-ecto/60 px-2 py-0.5 font-medium text-ecto hover:bg-ecto/10"
            >
              Retry
            </button>
          </div>
        ) : timeline === null ? (
          <p role="status" className="text-xs text-text-muted">
            {timelineLoading ? "Loading the timeline…" : "No timeline."}
          </p>
        ) : timeline.length === 0 ? (
          <p className="text-xs text-text-muted">No key moment was detected for this stage.</p>
        ) : (
          <ol className="flex flex-col divide-y divide-border/50 text-xs" aria-label="Key moments">
            {timeline.map((entry, i) => (
              <li
                key={`${entry.t_utc}-${entry.kind}-${i}`}
                className="grid grid-cols-[9.5rem_7rem_1fr] items-baseline gap-2 py-1"
                data-kind={entry.kind}
              >
                <time dateTime={entry.t_utc} className="num text-text-muted">
                  {formatUtc(entry.t_utc)}
                </time>
                <span className={NOTABLE.has(entry.kind) ? "font-semibold text-ecto" : "text-text-muted"}>
                  {KIND_LABEL[entry.kind]}
                </span>
                <span className="min-w-0 break-words text-text">{entry.label}</span>
              </li>
            ))}
          </ol>
        )}
      </section>

      <section aria-label="Post-job report" className="flex flex-col gap-2" data-role="report-section">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold tracking-wide text-ecto">Post-job report</h3>
          <button
            type="button"
            onClick={draftReport}
            disabled={reporting}
            className="rounded border border-ecto/60 px-2 py-0.5 text-xs font-medium text-ecto hover:bg-ecto/10 disabled:cursor-wait disabled:opacity-60"
          >
            {reporting ? "Drafting…" : stageReport === null ? "Draft report" : "Draft again"}
          </button>
        </div>
        <p className="text-xs text-text-muted">
          The Medium drafts the report from tool results. Every number in it cites the tool that produced it.
        </p>
        {reportError !== null ? (
          <p role="alert" className="break-words text-xs text-text" data-role="report-error">
            <span className="font-semibold">Report unavailable:</span> {reportError.message || reportError.name}
          </p>
        ) : null}
        {stageReport !== null ? <ReportView report={stageReport} /> : null}
      </section>
    </section>
  );
}
