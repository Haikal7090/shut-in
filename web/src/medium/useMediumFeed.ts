/**
 * The Medium's message feed and the operator's questions (Requirements 9.1, 9.3, 9.4).
 *
 * - `messages` is newest first and capped at `maxMessages` (default `MAX_FEED_MESSAGES`).
 * - `append` takes a Medium reply (it is the alert loop's `onMessage`). It is stable.
 * - `ask(question)` sends `POST /medium/ask` at the current replay instant, stage and scenario.
 *   One question at a time: `ask` does nothing while `asking`. The call never blocks the replay
 *   (Requirement 9.4). A failure sets `askError` to a plain sentence without numbers; The Medium
 *   itself says when it cannot answer from the available data (Requirement 9.3).
 * - A stage change clears the feed and aborts a pending question: messages describe one stage.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, isAbortError, type ApiClient, type MediumReply } from "../api/client";
import type { AlertTrigger, MediumMessage, MediumSource, Scenario } from "../api/types";

/** Most messages kept in the feed. */
export const MAX_FEED_MESSAGES = 50;

/** Longest question `POST /medium/ask` accepts, characters. */
export const MAX_QUESTION_CHARS = 2_000;

export type MediumFeedClient = Pick<ApiClient, "postMediumAsk">;

export interface MediumFeedEntry {
  /** Unique within the feed, increasing. */
  readonly id: number;
  readonly kind: "alert" | "answer";
  readonly message: MediumMessage;
  /** `llm` or `fallback` (response header, else the body's `source`). */
  readonly source: MediumSource;
  /** Why the fallback answered (e.g. `llm_timeout`), else `null`. */
  readonly fallbackReason: string | null;
  /** The trigger behind an alert, else `null`. */
  readonly trigger: AlertTrigger | null;
  /** The operator's question behind an answer, else `null`. */
  readonly question: string | null;
}

export interface UseMediumFeedOptions {
  readonly stage: number;
  /** Replay clock, UTC epoch ms; questions are asked at this instant. */
  readonly tMs: number;
  readonly scenario: Scenario;
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  readonly client?: MediumFeedClient;
  readonly maxMessages?: number;
}

export interface MediumFeed {
  /** Newest first. */
  readonly messages: readonly MediumFeedEntry[];
  readonly latest: MediumFeedEntry | null;
  /** A question is waiting for its answer. */
  readonly asking: boolean;
  /** Why the last question got no answer, `null` otherwise. */
  readonly askError: string | null;
  /** Add an alert from the alert loop. Stable. */
  readonly append: (reply: MediumReply, trigger?: AlertTrigger) => void;
  /** Ask The Medium. Stable. Ignored while `asking` or for an empty question. */
  readonly ask: (question: string) => void;
  /** Empty the feed. Stable. */
  readonly clear: () => void;
}

const UNANSWERED = "The Medium did not answer";
const NO_ENTRIES: readonly MediumFeedEntry[] = [];

/** A failed question as a plain sentence, with no numbers in it. */
export function askFailureText(err: unknown): string {
  if (err instanceof ApiError) {
    switch (err.kind) {
      case "timeout":
        return `${UNANSWERED} (no reply in time). The replay continues.`;
      case "network":
        return `${UNANSWERED} (the server could not be reached). The replay continues.`;
      case "invalid_response":
        return `${UNANSWERED} (the reply could not be read). The replay continues.`;
      case "http":
        return err.status >= 400 && err.status < 500
          ? `${UNANSWERED} (the question was not accepted). The replay continues.`
          : `${UNANSWERED} (server error). The replay continues.`;
    }
  }
  return `${UNANSWERED} (unexpected error). The replay continues.`;
}

interface FeedState {
  readonly stage: number;
  readonly entries: readonly MediumFeedEntry[];
}

export function useMediumFeed({
  stage,
  tMs,
  scenario,
  client = api,
  maxMessages = MAX_FEED_MESSAGES,
}: UseMediumFeedOptions): MediumFeed {
  const [feed, setFeed] = useState<FeedState>({ stage, entries: [] });
  const [asking, setAsking] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);
  const nextId = useRef(1);
  const askController = useRef<AbortController | null>(null);
  const latestArgs = useRef({ stage, tMs, scenario, client, maxMessages });

  useEffect(() => {
    latestArgs.current = { stage, tMs, scenario, client, maxMessages };
  });

  if (feed.stage !== stage) {
    // Adjust state while rendering, so no frame shows the other stage's messages.
    setFeed({ stage, entries: [] });
    setAskError(null);
  }

  // A stage or client change (and unmount) abandons the pending question.
  useEffect(
    () => () => {
      askController.current?.abort();
      askController.current = null;
      setAsking(false);
    },
    [stage, client],
  );

  const add = useCallback((forStage: number, entry: Omit<MediumFeedEntry, "id">) => {
    const id = nextId.current;
    nextId.current += 1;
    const cap = Math.max(1, Math.floor(latestArgs.current.maxMessages));
    setFeed((prev) =>
      prev.stage !== forStage
        ? prev
        : { stage: prev.stage, entries: [{ ...entry, id }, ...prev.entries].slice(0, cap) },
    );
  }, []);

  const append = useCallback(
    (reply: MediumReply, trigger?: AlertTrigger) => {
      add(latestArgs.current.stage, {
        kind: "alert",
        message: reply.message,
        source: reply.source,
        fallbackReason: reply.fallbackReason,
        trigger: trigger ?? null,
        question: null,
      });
    },
    [add],
  );

  const ask = useCallback(
    (raw: string) => {
      const question = raw.trim();
      if (question.length === 0 || askController.current !== null) return;
      if (question.length > MAX_QUESTION_CHARS) {
        setAskError("The question is too long for The Medium. Shorten it and ask again.");
        return;
      }
      const args = latestArgs.current;
      const controller = new AbortController();
      askController.current = controller;
      setAsking(true);
      setAskError(null);

      let pending: Promise<MediumReply>;
      try {
        pending = args.client.postMediumAsk(
          { stage: args.stage, t_utc: args.tMs, question, scenario: args.scenario },
          { signal: controller.signal },
        );
      } catch (err) {
        pending = Promise.reject(err);
      }
      // Settle `asking` in the same callback as the answer or the error, so they render together.
      const finish = () => {
        if (askController.current !== controller) return; // abandoned meanwhile
        askController.current = null;
        setAsking(false);
      };
      pending.then(
        (reply) => {
          if (controller.signal.aborted) return;
          add(args.stage, {
            kind: "answer",
            message: reply.message,
            source: reply.source,
            fallbackReason: reply.fallbackReason,
            trigger: null,
            question,
          });
          finish();
        },
        (err: unknown) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          setAskError(askFailureText(err));
          finish();
        },
      );
    },
    [add],
  );

  const clear = useCallback(() => {
    setFeed((prev) => (prev.entries.length === 0 ? prev : { stage: prev.stage, entries: [] }));
  }, []);

  const entries = feed.stage === stage ? feed.entries : NO_ENTRIES;
  return {
    messages: entries,
    latest: entries[0] ?? null,
    asking,
    askError,
    append,
    ask,
    clear,
  };
}
