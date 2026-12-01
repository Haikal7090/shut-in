/**
 * Authoritative replay state and slip at the replay clock (Requirements 4.2, 8.5).
 *
 * Polls `GET /replay/state` (telemetry frame, traffic light, recent events) and `GET /slip/replay`
 * (slip tendency of every fitted plane) for the current replay instant. The clock and the local
 * views never wait for these calls (Requirement 9.4): the hook only starts requests from effects
 * and stores what comes back.
 *
 * - **When it polls:** on mount, when `stage` or the client changes, when `scenario` or `mu`
 *   change (slip only, at once), and when `tMs` changes, throttled to at most one poll per
 *   `intervalMs` (a leading poll, then one trailing poll with the latest `tMs`). A paused clock
 *   sends nothing.
 * - **At most one request in flight per endpoint.** A poll that finds its endpoint busy is
 *   skipped and repeated, with the latest `tMs`, when the busy request settles; a slow server
 *   therefore gets one request at a time and never starves. A request whose inputs became
 *   invalid is aborted: both on a stage change, the slip request on a `scenario` or `mu` change.
 * - **Errors** never throw into render. The last good values are kept and `error` holds the most
 *   recent failure until that endpoint succeeds again; the next poll retries.
 * - After a `scenario` or `mu` change, `slips` holds the previous assessments until the new ones
 *   arrive. Each `SlipAssessment` carries its own `scenario` and `mu`: label from those.
 */
import { useEffect, useMemo, useState } from "react";

import { api, isAbortError, type ApiClient } from "../api/client";
import type { ReplayState, Scenario, SlipAssessment } from "../api/types";

/** Minimum wall-clock gap between two polls driven by the replay clock, ms. */
export const DEFAULT_POLL_INTERVAL_MS = 500;

/** Client timeout of each poll request, ms. A hung request would otherwise block its endpoint. */
export const DEFAULT_POLL_TIMEOUT_MS = 10_000;

/** The part of the API client this hook uses (inject a stub in tests). */
export type ReplayClient = Pick<ApiClient, "getReplayState" | "getSlipReplay">;

export interface UseReplayStateOptions {
  readonly stage: number;
  /** Replay clock, UTC epoch ms. */
  readonly tMs: number;
  /** σhmin scenario of the slip assessment (Requirement 8.2). */
  readonly scenario: Scenario;
  /** Friction coefficient μ in [0.3, 1.0]; omitted or `null`: the configured default. */
  readonly mu?: number | null;
  /** Throttle interval, wall-clock ms. Default `DEFAULT_POLL_INTERVAL_MS`. */
  readonly intervalMs?: number;
  /** Per-request timeout, ms. Default `DEFAULT_POLL_TIMEOUT_MS`. */
  readonly timeoutMs?: number;
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  readonly client?: ReplayClient;
}

export interface ReplayStateResult {
  /** Latest `GET /replay/state` answer for this stage (its `t_utc` is the instant it describes). */
  readonly replayState: ReplayState | null;
  /** Latest `GET /slip/replay` answer for this stage. */
  readonly slips: readonly SlipAssessment[] | null;
  /** Replay instant (UTC epoch ms) `slips` was computed for; `SlipAssessment` has no time field. */
  readonly slipsTMs: number | null;
  /** Wall-clock time (`Date.now()`) of the last successful response from either endpoint. */
  readonly lastUpdatedMs: number | null;
  /** Most recent failure of either endpoint, `null` once both last succeeded. */
  readonly error: Error | null;
}

interface PollParams {
  readonly client: ReplayClient;
  readonly stage: number;
  readonly tMs: number;
  readonly scenario: Scenario;
  readonly mu: number | null;
  readonly intervalMs: number;
  readonly timeoutMs: number;
}

type Outcome<R> =
  | { readonly ok: true; readonly value: R; readonly params: PollParams }
  | { readonly ok: false; readonly error: Error; readonly params: PollParams };

function toError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

/** One endpoint: at most one request in flight; a busy `fire()` is replayed when it settles. */
class Channel<R> {
  private controller: AbortController | null = null;
  private dirty = false;
  private readonly request: (params: PollParams, signal: AbortSignal) => Promise<R>;
  private readonly params: () => PollParams;
  private readonly onSettled: (outcome: Outcome<R>) => void;

  constructor(
    request: (params: PollParams, signal: AbortSignal) => Promise<R>,
    params: () => PollParams,
    onSettled: (outcome: Outcome<R>) => void,
  ) {
    this.request = request;
    this.params = params;
    this.onSettled = onSettled;
  }

  fire(): void {
    if (this.controller !== null) {
      this.dirty = true;
      return;
    }
    this.start();
  }

  /** Abort the request in flight (its result is dropped) and forget a pending replay. */
  cancel(): void {
    this.controller?.abort();
    this.controller = null;
    this.dirty = false;
  }

  private start(): void {
    const controller = new AbortController();
    this.controller = controller;
    this.dirty = false;
    const params = this.params();
    let pending: Promise<R>;
    try {
      pending = this.request(params, controller.signal);
    } catch (err) {
      pending = Promise.reject(err);
    }
    pending
      .then(
        (value) => {
          if (!controller.signal.aborted) this.onSettled({ ok: true, value, params });
        },
        (err: unknown) => {
          if (!controller.signal.aborted && !isAbortError(err)) {
            this.onSettled({ ok: false, error: toError(err), params });
          }
        },
      )
      .finally(() => {
        if (this.controller !== controller) return; // cancelled meanwhile
        this.controller = null;
        if (this.dirty) this.start();
      });
  }
}

/** Leading + trailing throttle on `setTimeout`: at most one `fire` per interval. */
class Throttle {
  private timer: ReturnType<typeof setTimeout> | null = null;
  private trailing = false;
  private readonly fire: () => void;
  private readonly intervalMs: () => number;

  constructor(fire: () => void, intervalMs: () => number) {
    this.fire = fire;
    this.intervalMs = intervalMs;
  }

  trigger(): void {
    if (this.timer !== null) {
      this.trailing = true;
      return;
    }
    this.fire();
    this.coolDown();
  }

  cancel(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    this.trailing = false;
  }

  private coolDown(): void {
    this.timer = setTimeout(() => {
      this.timer = null;
      if (this.trailing) {
        this.trailing = false;
        this.fire();
        this.coolDown();
      }
    }, this.intervalMs());
  }
}

interface Stored extends ReplayStateResult {
  readonly client: ReplayClient;
  readonly stage: number;
  readonly replayError: Error | null;
  readonly slipsError: Error | null;
}

type StoredUpdate = (prev: Stored) => Stored;

const EMPTY_RESULT: ReplayStateResult = {
  replayState: null,
  slips: null,
  slipsTMs: null,
  lastUpdatedMs: null,
  error: null,
};

function emptyStored(client: ReplayClient, stage: number): Stored {
  return { ...EMPTY_RESULT, client, stage, replayError: null, slipsError: null };
}

/** `prev` if it belongs to the stage and client of `params`, else an empty state for them. */
function sameKey(prev: Stored, params: PollParams): Stored {
  return prev.client === params.client && prev.stage === params.stage
    ? prev
    : emptyStored(params.client, params.stage);
}

function withErrors(s: Stored): Stored {
  return { ...s, error: s.replayError ?? s.slipsError };
}

/** Owns the two channels and the throttle of one hook instance. */
class ReplayPoller {
  private current: PollParams | null = null;
  private readonly store: (update: StoredUpdate) => void;
  private readonly replay: Channel<ReplayState>;
  private readonly slip: Channel<SlipAssessment[]>;
  private readonly throttle: Throttle;

  constructor(store: (update: StoredUpdate) => void) {
    this.store = store;
    const params = () => {
      if (this.current === null) throw new Error("ReplayPoller fired before update()");
      return this.current;
    };

    this.replay = new Channel<ReplayState>(
      (p, signal) => p.client.getReplayState(p.stage, p.tMs, { signal, timeoutMs: p.timeoutMs }),
      params,
      (outcome) =>
        store((prev) => {
          const base = sameKey(prev, outcome.params);
          return withErrors(
            outcome.ok
              ? { ...base, replayState: outcome.value, replayError: null, lastUpdatedMs: Date.now() }
              : { ...base, replayError: outcome.error },
          );
        }),
    );

    this.slip = new Channel<SlipAssessment[]>(
      (p, signal) =>
        p.client.getSlipReplay(p.stage, p.tMs, p.scenario, {
          mu: p.mu,
          signal,
          timeoutMs: p.timeoutMs,
        }),
      params,
      (outcome) =>
        store((prev) => {
          const base = sameKey(prev, outcome.params);
          return withErrors(
            outcome.ok
              ? {
                  ...base,
                  slips: outcome.value,
                  slipsTMs: outcome.params.tMs,
                  slipsError: null,
                  lastUpdatedMs: Date.now(),
                }
              : { ...base, slipsError: outcome.error },
          );
        }),
    );

    this.throttle = new Throttle(
      () => {
        this.replay.fire();
        this.slip.fire();
      },
      () => this.current?.intervalMs ?? DEFAULT_POLL_INTERVAL_MS,
    );
  }

  update(next: PollParams): void {
    const prev = this.current;
    this.current = next;
    if (prev === null || prev.client !== next.client || prev.stage !== next.stage) {
      this.stop();
      this.store((s) => sameKey(s, next)); // drop the other stage's values
      this.throttle.trigger();
      return;
    }
    if (prev.scenario !== next.scenario || prev.mu !== next.mu) {
      this.slip.cancel();
      this.slip.fire();
    }
    if (prev.tMs !== next.tMs) {
      this.throttle.trigger();
    }
  }

  /** Abort everything; the next `update()` starts afresh. */
  dispose(): void {
    this.stop();
    this.current = null;
  }

  private stop(): void {
    this.throttle.cancel();
    this.replay.cancel();
    this.slip.cancel();
  }
}

function validInterval(intervalMs: number): number {
  return Number.isFinite(intervalMs) ? Math.max(0, intervalMs) : DEFAULT_POLL_INTERVAL_MS;
}

/**
 * Throttled, non-blocking `GET /replay/state` + `GET /slip/replay` for the replay clock. Values
 * reset to `null` on a stage change and are otherwise kept until a newer answer arrives.
 */
export function useReplayState({
  stage,
  tMs,
  scenario,
  mu = null,
  intervalMs = DEFAULT_POLL_INTERVAL_MS,
  timeoutMs = DEFAULT_POLL_TIMEOUT_MS,
  client = api,
}: UseReplayStateOptions): ReplayStateResult {
  const [stored, setStored] = useState<Stored>(() => emptyStored(client, stage));
  const [poller] = useState(() => new ReplayPoller(setStored));
  const interval = validInterval(intervalMs);

  useEffect(() => {
    poller.update({ client, stage, tMs, scenario, mu, intervalMs: interval, timeoutMs });
  }, [poller, client, stage, tMs, scenario, mu, interval, timeoutMs]);

  useEffect(() => () => poller.dispose(), [poller]);

  // Until the first answer for a new stage arrives, show nothing rather than the old stage.
  const view = stored.client === client && stored.stage === stage ? stored : null;
  return useMemo(
    () =>
      view === null
        ? EMPTY_RESULT
        : {
            replayState: view.replayState,
            slips: view.slips,
            slipsTMs: view.slipsTMs,
            lastUpdatedMs: view.lastUpdatedMs,
            error: view.error,
          },
    [view],
  );
}
