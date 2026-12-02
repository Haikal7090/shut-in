/**
 * `POST /forecast` for the FORECAST panel (Requirements 11.2, 11.3).
 *
 * The core computes the what-if for the replay clock and the operator's inputs; this hook only
 * decides when to ask and keeps the answers. It starts requests from effects and never blocks the
 * replay clock (Requirement 9.4).
 *
 * - **When it asks:** at once on mount and on a stage (or client) change; `debounceMs` (400 ms)
 *   after the last change of the inputs (`vAddBbl`, `rateBpm`, `mValues`); `debounceMs` after the
 *   last clock move while paused, so a scrub sends one request once it settles, and after the
 *   clock pauses; while playing, at most once per `playingIntervalMs` (5 s) of wall time, with the
 *   latest clock.
 * - **One request in flight.** A change of the stage or the inputs, and a clock move while paused,
 *   abort the request in flight: its answer would describe other inputs or another instant. A
 *   refresh that falls due while playing waits for the request in flight and then asks with the
 *   latest clock, so a slow server is never starved.
 * - **Errors** never throw into render. The last good result stays, `error` holds the latest
 *   failure until a request succeeds, and `retry()` asks again at once.
 * - A stage change drops the other stage's result.
 * - `resultTMs` / `resultInputs` are what the request behind `result` was sent with, so the panel
 *   can tell when the clock (`clockStale`) or the inputs (`inputsStale`) have moved since.
 */
import { useCallback, useEffect, useState } from "react";

import { api, isAbortError, type ApiClient, type ForecastInput } from "../api/client";
import type { ForecastResult } from "../api/types";
import { magnitudesKey, sameInputs, type ForecastInputs } from "./inputs";

/** Quiet period after an input change or a paused clock move before a request, ms. */
export const DEFAULT_FORECAST_DEBOUNCE_MS = 400;

/** Smallest wall-clock gap between two requests while the replay plays, ms. */
export const DEFAULT_FORECAST_PLAYING_INTERVAL_MS = 5_000;

/** Client timeout of one request, ms (a free-tier backend may be cold-starting). */
export const DEFAULT_FORECAST_TIMEOUT_MS = 30_000;

/** The part of the API client this hook uses (inject a stub in tests). */
export type ForecastClient = Pick<ApiClient, "postForecast">;

export interface UseForecastOptions extends ForecastInputs {
  readonly stage: number;
  /** Replay clock, UTC epoch ms. */
  readonly tMs: number;
  readonly playing: boolean;
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  readonly client?: ForecastClient;
  readonly debounceMs?: number;
  readonly playingIntervalMs?: number;
  readonly timeoutMs?: number;
}

export interface UseForecastResult {
  /** Latest successful answer for this stage, kept through later failures. */
  readonly result: ForecastResult | null;
  /** Replay clock (UTC epoch ms) the request behind `result` was sent with. */
  readonly resultTMs: number | null;
  /** Inputs the request behind `result` was sent with. */
  readonly resultInputs: ForecastInputs | null;
  /** A request is in flight. */
  readonly loading: boolean;
  /** Most recent failure, `null` once a request succeeds. */
  readonly error: Error | null;
  /** The replay clock has moved since `result` was computed. */
  readonly clockStale: boolean;
  /** The inputs have changed since `result` was computed. */
  readonly inputsStale: boolean;
  /** Ask again now (after an error). */
  readonly retry: () => void;
}

interface Params extends ForecastInputs {
  readonly client: ForecastClient;
  readonly stage: number;
  readonly tMs: number;
  readonly playing: boolean;
  readonly debounceMs: number;
  readonly playingIntervalMs: number;
  readonly timeoutMs: number;
}

interface Stored {
  readonly client: ForecastClient;
  readonly stage: number;
  readonly result: ForecastResult | null;
  readonly resultParams: Params | null;
  readonly error: Error | null;
  readonly loading: boolean;
}

type StoredUpdate = (prev: Stored) => Stored;

function emptyStored(client: ForecastClient, stage: number): Stored {
  return { client, stage, result: null, resultParams: null, error: null, loading: false };
}

function sameKey(s: Stored, p: Pick<Params, "client" | "stage">): boolean {
  return s.client === p.client && s.stage === p.stage;
}

function toError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

function requestBody(p: Params): ForecastInput {
  const body: ForecastInput = { stage: p.stage, t_utc: p.tMs, v_add_bbl: p.vAddBbl, rate_bpm: p.rateBpm };
  return p.mValues === null ? body : { ...body, m_values: [...p.mValues] };
}

/** Timers and the request in flight of one hook instance. */
class ForecastScheduler {
  private current: Params | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private controller: AbortController | null = null;
  /** A refresh fell due while a request was in flight: ask again once it settles. */
  private waiting = false;
  private lastStartWallMs = Number.NEGATIVE_INFINITY;
  private readonly store: (update: StoredUpdate) => void;

  constructor(store: (update: StoredUpdate) => void) {
    this.store = store;
  }

  update(next: Params): void {
    const prev = this.current;
    this.current = next;
    if (prev === null || prev.client !== next.client || prev.stage !== next.stage) {
      this.stop();
      this.store((s) => (sameKey(s, next) ? s : emptyStored(next.client, next.stage)));
      this.start();
      return;
    }
    if (!sameInputs(prev, next)) {
      this.abort();
      this.debounce();
      return;
    }
    const moved = prev.tMs !== next.tMs;
    const paused = prev.playing && !next.playing;
    if (!moved && !paused) return;
    if (next.playing) {
      this.throttle();
    } else {
      this.abort();
      this.debounce();
    }
  }

  retry(): void {
    this.abort();
    this.start();
  }

  /** Abort everything; the next `update()` starts afresh. */
  dispose(): void {
    this.stop();
    this.current = null;
  }

  private stop(): void {
    this.clearTimer();
    this.controller?.abort();
    this.controller = null;
    this.waiting = false;
  }

  private clearTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  /** Abort the request in flight (its answer is dropped) and forget a pending refresh. */
  private abort(): void {
    this.waiting = false;
    const controller = this.controller;
    if (controller === null) return;
    controller.abort();
    this.controller = null;
    const current = this.current;
    if (current !== null) {
      this.store((s) => (sameKey(s, current) && s.loading ? { ...s, loading: false } : s));
    }
  }

  private debounce(): void {
    this.clearTimer();
    const delay = this.current?.debounceMs ?? DEFAULT_FORECAST_DEBOUNCE_MS;
    this.timer = setTimeout(() => {
      this.timer = null;
      this.fire();
    }, delay);
  }

  /** While playing: one refresh per interval; the one already scheduled reads the latest clock. */
  private throttle(): void {
    if (this.timer !== null || this.waiting) return;
    const interval = this.current?.playingIntervalMs ?? DEFAULT_FORECAST_PLAYING_INTERVAL_MS;
    const delay = Math.max(0, this.lastStartWallMs + interval - Date.now());
    this.timer = setTimeout(() => {
      this.timer = null;
      this.fire();
    }, delay);
  }

  private fire(): void {
    if (this.controller !== null) {
      this.waiting = true;
      return;
    }
    this.start();
  }

  private start(): void {
    const params = this.current;
    if (params === null) return;
    this.clearTimer();
    this.waiting = false;
    const controller = new AbortController();
    this.controller = controller;
    this.lastStartWallMs = Date.now();
    this.store((s) => (sameKey(s, params) ? { ...s, loading: true } : s));

    let request: Promise<ForecastResult>;
    try {
      request = params.client.postForecast(requestBody(params), {
        signal: controller.signal,
        timeoutMs: params.timeoutMs,
      });
    } catch (err) {
      request = Promise.reject(err);
    }
    request
      .then(
        (result) => {
          if (controller.signal.aborted) return;
          this.store((s) =>
            sameKey(s, params) ? { ...s, result, resultParams: params, error: null } : s,
          );
        },
        (err: unknown) => {
          if (controller.signal.aborted || isAbortError(err)) return;
          this.store((s) => (sameKey(s, params) ? { ...s, error: toError(err) } : s));
        },
      )
      .finally(() => {
        if (this.controller !== controller) return; // aborted or disposed meanwhile
        this.controller = null;
        if (this.waiting) {
          this.start();
          return;
        }
        this.store((s) => (sameKey(s, params) ? { ...s, loading: false } : s));
      });
  }
}

function validDelay(ms: number, fallback: number): number {
  return Number.isFinite(ms) ? Math.max(0, ms) : fallback;
}

/**
 * Debounced, throttled, abortable `POST /forecast` for the replay clock and the what-if inputs.
 * Pass only valid inputs (the panel keeps the last valid set while a field is being fixed).
 */
export function useForecast({
  stage,
  tMs,
  playing,
  vAddBbl,
  rateBpm,
  mValues,
  client = api,
  debounceMs = DEFAULT_FORECAST_DEBOUNCE_MS,
  playingIntervalMs = DEFAULT_FORECAST_PLAYING_INTERVAL_MS,
  timeoutMs = DEFAULT_FORECAST_TIMEOUT_MS,
}: UseForecastOptions): UseForecastResult {
  const [stored, setStored] = useState<Stored>(() => emptyStored(client, stage));
  const [scheduler] = useState(() => new ForecastScheduler(setStored));
  const mKey = magnitudesKey(mValues);
  const debounce = validDelay(debounceMs, DEFAULT_FORECAST_DEBOUNCE_MS);
  const interval = validDelay(playingIntervalMs, DEFAULT_FORECAST_PLAYING_INTERVAL_MS);

  useEffect(() => {
    scheduler.update({
      client,
      stage,
      tMs,
      playing,
      vAddBbl,
      rateBpm,
      mValues,
      debounceMs: debounce,
      playingIntervalMs: interval,
      timeoutMs,
    });
    // `mValues` is compared by content (`mKey`), not by array identity.
  }, [scheduler, client, stage, tMs, playing, vAddBbl, rateBpm, mKey, debounce, interval, timeoutMs]);

  useEffect(() => () => scheduler.dispose(), [scheduler]);

  const retry = useCallback(() => scheduler.retry(), [scheduler]);

  // Until the first answer for a new stage arrives, show nothing rather than the old stage.
  const view = sameKey(stored, { client, stage }) ? stored : emptyStored(client, stage);
  const params = view.resultParams;
  const resultInputs: ForecastInputs | null =
    params === null ? null : { vAddBbl: params.vAddBbl, rateBpm: params.rateBpm, mValues: params.mValues };
  return {
    result: view.result,
    resultTMs: params?.tMs ?? null,
    resultInputs,
    loading: view.loading,
    error: view.error,
    clockStale: params !== null && params.tMs !== tMs,
    inputsStale: resultInputs !== null && !sameInputs(resultInputs, { vAddBbl, rateBpm, mValues }),
    retry,
  };
}
