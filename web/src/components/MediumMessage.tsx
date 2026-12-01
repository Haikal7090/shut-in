/**
 * One message from The Medium (Requirements 9.1, 9.2, 9.3, 9.4; design-system.md, `MediumMessage`).
 *
 * - **Severity** is an icon plus a text label (INFO / WARNING / CRITICAL), never colour alone.
 *   Critical messages get a `--tl-red` border.
 * - **UTC timestamp** of the message, and a source badge: `LLM` or `rule-based` (the fallback,
 *   with its reason in the tooltip).
 * - **Text** keeps its line breaks, so the fallback's `What:` / `Why:` / `Action:` lines stay
 *   lines; those labels are emphasised and digits use the monospace `num` font. The text is shown
 *   as received: this component never adds or changes a number.
 * - **Cited tools:** one chip per `ToolCitation` (`tool @ HH:MM:SS UTC`). A chip expands to the
 *   values that tool returned, so every number in the text can be traced (Requirement 9.1).
 * - No animation; the latest message gets a static ecto glow.
 */
import { useId, useState, type ReactNode } from "react";

import type {
  MediumMessage as MediumMessageData,
  MediumSource,
  Severity,
  ToolCitation,
} from "../api/types";
import { MISSING_VALUE, formatUtc } from "../util/format";
import { InfoTooltip } from "./InfoTooltip";

type SeverityIcon = "info" | "triangle" | "octagon";

interface SeverityLook {
  readonly text: string;
  readonly icon: SeverityIcon;
  readonly tone: string;
  readonly frame: string;
}

// Literal class names so Tailwind can find them.
const SEVERITY_LOOK: Readonly<Record<Severity, SeverityLook>> = {
  info: { text: "INFO", icon: "info", tone: "text-ecto", frame: "border-border border-l-ecto/70" },
  warning: { text: "WARNING", icon: "triangle", tone: "text-tl-yellow", frame: "border-tl-yellow/50 border-l-tl-yellow" },
  critical: { text: "CRITICAL", icon: "octagon", tone: "text-tl-red", frame: "border-tl-red border-l-tl-red" },
};

export const SOURCE_BADGE_TEXT: Readonly<Record<MediumSource, string>> = {
  llm: "LLM",
  fallback: "rule-based",
};

export interface MediumMessageProps {
  message: MediumMessageData;
  /** `llm` or `fallback`; default `message.source`. */
  source?: MediumSource;
  /** Why the fallback answered (e.g. `llm_timeout`). */
  fallbackReason?: string | null;
  /** Short kind label, e.g. "Traffic-light alert" or "Answer". */
  label?: string | null;
  /** The operator's question, shown above an answer. */
  question?: string | null;
  /** Larger text and a glow for the latest message. */
  prominent?: boolean;
  className?: string;
}

export function severityText(severity: Severity): string {
  return SEVERITY_LOOK[severity].text;
}

export function MediumMessage({
  message,
  source = message.source,
  fallbackReason = null,
  label = null,
  question = null,
  prominent = false,
  className = "",
}: MediumMessageProps) {
  const look = SEVERITY_LOOK[message.severity];
  const time = formatUtc(message.t_utc);

  return (
    <article
      aria-label={`${look.text} message from The Medium at ${time}`}
      data-severity={message.severity}
      data-source={source}
      className={`flex min-w-0 flex-col gap-2 rounded-md border border-l-2 bg-surface-2 ${look.frame} ${
        prominent ? "p-3 shadow-[0_0_18px_-8px_var(--ecto)]" : "p-2.5"
      } ${className}`}
    >
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <span className={`inline-flex items-center gap-1 font-semibold tracking-wider ${look.tone}`}>
          <SeverityGlyph icon={look.icon} />
          {look.text}
        </span>
        {label !== null ? <span className="text-text-muted">{label}</span> : null}
        <time dateTime={message.t_utc} className="num text-text-muted">
          {time}
        </time>
        <SourceBadge source={source} fallbackReason={fallbackReason} />
      </header>

      {question !== null ? (
        <p className="text-xs text-text-muted">
          You asked: <q className="text-text">{question}</q>
        </p>
      ) : null}

      <p
        data-role="message-text"
        className={`break-words whitespace-pre-line text-text ${prominent ? "text-sm leading-relaxed" : "text-[13px] leading-snug"}`}
      >
        {renderText(message.text)}
      </p>

      <Citations citations={message.citations} />
    </article>
  );
}

const LINE_LABEL = /^(What:|Why:|Action:)(\s*)/;
const NUMBER_TOKEN = /\d(?:[\d,.:]*\d)?/g;

/** Digits in the monospace font; text unchanged. */
function withNumbers(text: string, keyPrefix: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(NUMBER_TOKEN)) {
    const start = match.index;
    if (start > last) parts.push(text.slice(last, start));
    parts.push(
      <span key={`${keyPrefix}-${start}`} className="num">
        {match[0]}
      </span>,
    );
    last = start + match[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

/** The message text with its line breaks; `What:` / `Why:` / `Action:` labels emphasised. */
function renderText(text: string): ReactNode[] {
  return text.split("\n").flatMap((line, i) => {
    const nodes: ReactNode[] = i > 0 ? ["\n"] : [];
    const label = LINE_LABEL.exec(line);
    if (label !== null) {
      nodes.push(
        <span key={`label-${i}`} className="font-semibold text-ecto">
          {label[1]}
        </span>,
        label[2] ?? "",
      );
      nodes.push(...withNumbers(line.slice(label[0].length), `n${i}`));
    } else {
      nodes.push(...withNumbers(line, `n${i}`));
    }
    return nodes;
  });
}

function readableReason(reason: string): string {
  return reason.replace(/[_-]+/g, " ").trim();
}

function SourceBadge({ source, fallbackReason }: { source: MediumSource; fallbackReason: string | null }) {
  const fallback = source === "fallback";
  return (
    <InfoTooltip
      align="end"
      triggerLabel={fallback ? "Source: rule-based fallback" : "Source: LLM"}
      triggerClassName={`rounded border px-1.5 py-px text-[11px] font-medium ${
        fallback ? "border-dashed border-text-muted/60 text-text-muted" : "border-ecto/50 text-ecto"
      }`}
      trigger={<span data-role="source-badge">{SOURCE_BADGE_TEXT[source]}</span>}
    >
      {fallback ? (
        <>
          <p className="font-semibold">Rule-based fallback</p>
          <p>The LLM was unavailable or too slow, so this text is a template filled from the same tool results.</p>
          {fallbackReason !== null && fallbackReason.trim() !== "" ? (
            <p className="mt-1 text-text-muted">Reason: {readableReason(fallbackReason)}</p>
          ) : null}
        </>
      ) : (
        <>
          <p className="font-semibold">Composed by the LLM</p>
          <p>Written from tool results only. Every number traces to a cited tool below.</p>
        </>
      )}
    </InfoTooltip>
  );
}

const VALUE_FORMAT = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4, useGrouping: true });

/** A cited value as the tool returned it (up to 4 decimals, no `-0`). */
export function formatCitedValue(value: number): string {
  if (!Number.isFinite(value)) return MISSING_VALUE;
  return VALUE_FORMAT.format(Math.abs(value) < 5e-5 ? 0 : value);
}

function Citations({ citations }: { citations: readonly ToolCitation[] }) {
  const baseId = useId();
  const [open, setOpen] = useState<ReadonlySet<number>>(() => new Set());

  if (citations.length === 0) {
    return <p className="text-[11px] text-text-muted">No tool cited.</p>;
  }

  const toggle = (index: number) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });

  return (
    <div className="flex flex-col gap-1.5" data-role="citations">
      <ul aria-label="Cited tools" className="flex flex-wrap gap-1.5">
        {citations.map((citation, index) => {
          const expanded = open.has(index);
          return (
            <li key={index}>
              <button
                type="button"
                aria-expanded={expanded}
                aria-controls={`${baseId}-${index}`}
                onClick={() => toggle(index)}
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] hover:border-ecto/60 ${
                  expanded ? "border-ecto/60 bg-ecto/10 text-text" : "border-border bg-surface text-text-muted"
                }`}
              >
                <Chevron expanded={expanded} />
                <span className="font-mono text-text">{citation.tool}</span> @{" "}
                <span className="num">{formatUtc(citation.t_utc)}</span>
              </button>
            </li>
          );
        })}
      </ul>
      {citations.map((citation, index) => (
        <CitationValues
          key={index}
          id={`${baseId}-${index}`}
          citation={citation}
          hidden={!open.has(index)}
        />
      ))}
    </div>
  );
}

function CitationValues({ id, citation, hidden }: { id: string; citation: ToolCitation; hidden: boolean }) {
  const entries = Object.entries(citation.values);
  return (
    <div
      id={id}
      hidden={hidden}
      role="region"
      aria-label={`Values from ${citation.tool}`}
      className="rounded-md border border-border bg-surface px-2 py-1.5 text-[11px]"
    >
      <p className="mb-1 text-text-muted">
        <span className="font-mono text-text">{citation.tool}</span> @{" "}
        <span className="num">{formatUtc(citation.t_utc)}</span>
      </p>
      {entries.length === 0 ? (
        <p className="text-text-muted">This tool returned no numbers.</p>
      ) : (
        <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-0.5">
          {entries.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="truncate font-mono text-text-muted" title={key}>
                {key}
              </dt>
              <dd className="num text-right text-text">{formatCitedValue(value)}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function Chevron({ expanded }: { expanded: boolean }) {
  return (
    <svg viewBox="0 0 12 12" aria-hidden="true" className="size-2.5 shrink-0">
      <path
        d={expanded ? "M2.5 4.5 6 8l3.5-3.5" : "M4.5 2.5 8 6l-3.5 3.5"}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function SeverityGlyph({ icon }: { icon: SeverityIcon }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" data-icon={icon} className="size-3.5 shrink-0">
      {icon === "info" ? (
        <>
          <circle cx="8" cy="8" r="6.75" fill="none" stroke="currentColor" strokeWidth="1.5" />
          <path d="M8 7.2v4.3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          <circle cx="8" cy="4.8" r="0.95" fill="currentColor" />
        </>
      ) : null}
      {icon === "triangle" ? (
        <>
          <path d="M8 1.2 15.4 14.6H.6Z" fill="currentColor" strokeLinejoin="round" />
          <path d="M8 6v3.6" className="stroke-bg" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="8" cy="12.1" r="1" className="fill-bg" />
        </>
      ) : null}
      {icon === "octagon" ? (
        <>
          <polygon points="5.1,0.8 10.9,0.8 15.2,5.1 15.2,10.9 10.9,15.2 5.1,15.2 0.8,10.9 0.8,5.1" fill="currentColor" />
          <path d="M8 4.2v4.6" className="stroke-bg" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="8" cy="11.5" r="1" className="fill-bg" />
        </>
      ) : null}
    </svg>
  );
}
