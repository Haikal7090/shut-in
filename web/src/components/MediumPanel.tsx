/**
 * The Medium panel (Requirements 9.1, 9.2, 9.3, 9.4; design-system.md, right column).
 *
 * Presentational: the app passes the feed of `useMediumFeed` (newest first), the status of
 * `useAlertLoop`, and `onAsk`, which sends `POST /medium/ask`.
 *
 * - The latest message is shown first and larger; earlier messages follow in a scrollable feed.
 * - New messages are announced through a polite live region that holds only the newest one, so
 *   opening a citation chip is not read out as a new alert.
 * - The ask form: up to `MAX_QUESTION_CHARS` characters, Enter submits (Shift+Enter: new line),
 *   disabled while a question is pending. The text is cleared once the answer arrives and kept
 *   when the question failed.
 * - When The Medium cannot be reached the panel says so and that the replay continues
 *   (Requirement 9.4).
 * - The pulsing presence dot while The Medium composes is the only motion, and it is off under
 *   `prefers-reduced-motion`.
 */
import { memo, useId, useState, type FormEvent, type KeyboardEvent } from "react";

import { usePrefersReducedMotion } from "../hooks/usePrefersReducedMotion";
import type { AlertLoopStatus } from "../medium/useAlertLoop";
import { MAX_QUESTION_CHARS, type MediumFeedEntry } from "../medium/useMediumFeed";
import { formatNumber, formatUtc } from "../util/format";
import { MediumMessage, severityText } from "./MediumMessage";

export const MEDIUM_FOOTNOTE = "Numbers come from shutin_core tools; The Medium never computes them.";
export const UNREACHABLE_TEXT = "The Medium is unreachable. The replay continues.";

export interface MediumPanelProps {
  /** Feed, newest first. */
  messages: readonly MediumFeedEntry[];
  /** Message shown on top; default `messages[0]`. */
  latest?: MediumFeedEntry | null;
  /** Ask The Medium (`POST /medium/ask`); receives the trimmed question. */
  onAsk: (question: string) => void;
  /** A question is pending. */
  asking?: boolean;
  /** Why the last question got no answer. */
  askError?: string | null;
  /** Alert-loop status (`useAlertLoop`). */
  status?: AlertLoopStatus | null;
  className?: string;
}

/** Short kind label of a feed entry. */
export function entryLabel(entry: MediumFeedEntry): string {
  if (entry.kind === "answer") return "Answer";
  switch (entry.trigger?.kind) {
    case "tl_change":
      return "Traffic-light alert";
    case "slip_threshold":
      return "Slip alert";
    default:
      return "Alert";
  }
}

function announcement(entry: MediumFeedEntry | null): string {
  if (entry === null) return "";
  const what = entry.kind === "answer" ? "Answer" : "Alert";
  return `${what} from The Medium, ${severityText(entry.message.severity)}, ${formatUtc(entry.message.t_utc)}: ${entry.message.text}`;
}

function FeedMessage({ entry, prominent = false }: { entry: MediumFeedEntry; prominent?: boolean }) {
  return (
    <MediumMessage
      message={entry.message}
      source={entry.source}
      fallbackReason={entry.fallbackReason}
      label={entryLabel(entry)}
      question={entry.question}
      prominent={prominent}
    />
  );
}

function PresenceDot({ busy, unreachable }: { busy: boolean; unreachable: boolean }) {
  const reducedMotion = usePrefersReducedMotion();
  const pulse = busy && !reducedMotion;
  return (
    <span
      aria-hidden="true"
      data-pulse={pulse ? "on" : "off"}
      className={`inline-block size-2 shrink-0 rounded-full ${
        unreachable ? "border border-text-muted" : "bg-ecto"
      } ${pulse ? "animate-pulse" : ""}`}
    />
  );
}

function StatusLine({ status, asking }: { status: AlertLoopStatus | null; asking: boolean }) {
  const pending = status?.pendingAlerts ?? 0;
  let text: string | null = null;
  if (status?.unreachable) text = UNREACHABLE_TEXT;
  else if (pending > 0) text = pending === 1 ? "Composing an alert…" : "Composing alerts…";
  else if (asking) text = "Considering your question…";
  return (
    <p
      role="status"
      data-role="medium-status"
      className={`text-xs empty:hidden ${status?.unreachable ? "rounded-md border border-tl-yellow/50 bg-surface-2 px-2 py-1 text-text" : "text-text-muted"}`}
    >
      {text}
    </p>
  );
}

function AskForm({
  onAsk,
  asking,
  askError,
}: {
  onAsk: (question: string) => void;
  asking: boolean;
  askError: string | null;
}) {
  const inputId = useId();
  const hintId = useId();
  const [text, setText] = useState("");
  const [wasAsking, setWasAsking] = useState(asking);
  if (wasAsking !== asking) {
    // Adjust state while rendering: clear the question once its answer arrived.
    setWasAsking(asking);
    if (!asking && askError === null) setText("");
  }
  const question = text.trim();
  const canSubmit = !asking && question.length > 0 && question.length <= MAX_QUESTION_CHARS;

  const submit = () => {
    if (canSubmit) onAsk(question);
  };
  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    submit();
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-1.5" aria-label="Ask The Medium">
      <label htmlFor={inputId} className="text-xs font-medium text-text">
        Ask The Medium
      </label>
      <textarea
        id={inputId}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        maxLength={MAX_QUESTION_CHARS}
        rows={2}
        disabled={asking}
        aria-describedby={hintId}
        placeholder="Why did the light change? Is Fault-1 close to slipping?"
        className="w-full resize-y rounded-md border border-border bg-surface-2 px-2 py-1.5 text-sm text-text placeholder:text-text-muted disabled:opacity-60"
      />
      <div className="flex items-center justify-between gap-2">
        <span id={hintId} className="text-[11px] text-text-muted">
          Enter to ask, Shift+Enter for a new line ·{" "}
          <span className="num">
            {formatNumber(text.length)}/{formatNumber(MAX_QUESTION_CHARS)}
          </span>
        </span>
        <button
          type="submit"
          disabled={!canSubmit}
          className="rounded-md border border-ecto/60 px-3 py-1 text-xs font-medium text-ecto hover:bg-ecto/10 disabled:cursor-not-allowed disabled:border-border disabled:text-text-muted disabled:hover:bg-transparent"
        >
          {asking ? "Asking…" : "Ask"}
        </button>
      </div>
      {askError !== null ? (
        <p role="alert" className="rounded-md border border-tl-yellow/50 bg-surface-2 px-2 py-1 text-xs text-text">
          {askError}
        </p>
      ) : null}
    </form>
  );
}

function MediumPanelView({
  messages,
  latest,
  onAsk,
  asking = false,
  askError = null,
  status = null,
  className = "",
}: MediumPanelProps) {
  const top = latest === undefined ? (messages[0] ?? null) : latest;
  const earlier = top === null ? messages : messages.filter((entry) => entry.id !== top.id);
  const busy = asking || (status?.pendingAlerts ?? 0) > 0;

  return (
    <section
      aria-label="The Medium"
      aria-busy={busy}
      className={`flex min-h-0 min-w-0 flex-col gap-3 rounded-md border border-border bg-surface p-3 ${className}`}
    >
      <header className="flex items-center justify-between gap-2">
        <h2 className="inline-flex items-center gap-2 text-sm font-semibold text-ecto">
          <PresenceDot busy={busy} unreachable={status?.unreachable ?? false} />
          The Medium
        </h2>
        <span className="text-xs text-text-muted">copilot, listening to the replay</span>
      </header>

      <StatusLine status={status} asking={asking} />

      <div aria-live="polite" aria-atomic="true" className="sr-only" data-role="medium-announcer">
        {announcement(top)}
      </div>

      <div data-role="latest">
        {top !== null ? (
          <FeedMessage entry={top} prominent />
        ) : (
          <p className="rounded-md border border-dashed border-border px-3 py-2 text-xs leading-relaxed text-text-muted">
            All quiet for now. The Medium posts an alert when the traffic light changes or slip
            tendency nears friction, and answers your questions below.
          </p>
        )}
      </div>

      {earlier.length > 0 ? (
        <div className="flex min-h-0 flex-1 flex-col gap-1.5">
          <h3 className="text-xs font-medium text-text-muted">Earlier messages</h3>
          <ol
            aria-label="Earlier messages from The Medium"
            tabIndex={0}
            className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto pr-1"
          >
            {earlier.map((entry) => (
              <li key={entry.id}>
                <FeedMessage entry={entry} />
              </li>
            ))}
          </ol>
        </div>
      ) : null}

      <AskForm onAsk={onAsk} asking={asking} askError={askError} />

      <footer className="border-t border-border pt-2 text-[11px] leading-snug text-text-muted">
        {MEDIUM_FOOTNOTE}
      </footer>
    </section>
  );
}

/** The Medium panel. Memoised: it re-renders only when its props change, not on every frame. */
export const MediumPanel = memo(MediumPanelView);
