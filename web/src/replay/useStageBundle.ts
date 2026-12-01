/**
 * Load the replay bundle of a stage once (design.md "Data flow at replay time", Requirement 4.4).
 *
 * `GET /stages/{stage}/bundle` is fetched on stage selection; the replay then runs and scrubs
 * locally on the prepared bundle (`visible.ts`), with no request per tick.
 *
 * - **Cache:** a module-level `WeakMap` from client to `Map<stage, bundle>`. A stage that loaded
 *   once is ready immediately when the user comes back to it, for the life of the page. Only
 *   successful loads are cached; an injected client (tests) gets its own cache.
 * - **Abort:** a stage change or unmount aborts the request in flight, and its result is dropped.
 * - **Errors** never throw into render: the result has `status: "error"` with the `ApiError` (or
 *   the `RangeError` of a malformed time) and `retry()` loads again.
 * - Use it once per page (the app shell). Two components that mount at the same time on an
 *   uncached stage each send a request.
 */
import { useCallback, useEffect, useState } from "react";

import { api, isAbortError, type ApiClient } from "../api/client";
import type { StageBundle } from "../api/types";
import {
  parseUtcMs,
  prepareEvents,
  prepareFrames,
  type PreparedEvents,
  type PreparedFrames,
} from "./visible";

/** Client timeout of the bundle request. Generous: a free-tier backend may be cold-starting. */
export const DEFAULT_BUNDLE_TIMEOUT_MS = 60_000;

/** A bundle with its times parsed to UTC epoch ms, ready for the clock and the local lookups. */
export interface PreparedBundle {
  readonly events: PreparedEvents;
  readonly frames: PreparedFrames;
  /** Replay window and opening time, UTC epoch ms (`useReplayClock` bounds and `initialMs`). */
  readonly tStartMs: number;
  readonly tEndMs: number;
  readonly tDemoStartMs: number;
}

/**
 * Parse a bundle's times once. Pure.
 *
 * @throws RangeError for a time without a timezone, an unparseable time, or `t_start > t_end`.
 */
export function prepareBundle(bundle: StageBundle): PreparedBundle {
  const tStartMs = parseUtcMs(bundle.t_start_utc);
  const tEndMs = parseUtcMs(bundle.t_end_utc);
  const tDemoStartMs = parseUtcMs(bundle.t_demo_start_utc);
  if (tStartMs > tEndMs) {
    throw new RangeError(
      `stage ${bundle.stage} bundle ends before it starts: ${bundle.t_start_utc} > ${bundle.t_end_utc}`,
    );
  }
  return {
    events: prepareEvents(bundle.events_3d),
    frames: prepareFrames(bundle.telemetry),
    tStartMs,
    tEndMs,
    tDemoStartMs,
  };
}

/** The part of the API client this hook uses (inject a stub in tests). */
export type BundleClient = Pick<ApiClient, "getBundle">;

export interface UseStageBundleOptions {
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  client?: BundleClient;
  /** Request timeout in ms. Default `DEFAULT_BUNDLE_TIMEOUT_MS`. */
  timeoutMs?: number;
}

export type StageBundleState =
  | {
      readonly status: "loading";
      readonly bundle: null;
      readonly prepared: null;
      readonly error: null;
    }
  | {
      readonly status: "ready";
      readonly bundle: StageBundle;
      readonly prepared: PreparedBundle;
      readonly error: null;
    }
  | {
      readonly status: "error";
      readonly bundle: null;
      readonly prepared: null;
      readonly error: Error;
    };

export type UseStageBundleResult = StageBundleState & {
  /** Load again after an error. A no-op for a stage that is already loaded. */
  readonly retry: () => void;
};

interface LoadedBundle {
  readonly bundle: StageBundle;
  readonly prepared: PreparedBundle;
}

const cacheByClient = new WeakMap<BundleClient, Map<number, LoadedBundle>>();

function cacheFor(client: BundleClient): Map<number, LoadedBundle> {
  let cache = cacheByClient.get(client);
  if (cache === undefined) {
    cache = new Map();
    cacheByClient.set(client, cache);
  }
  return cache;
}

const LOADING: StageBundleState = { status: "loading", bundle: null, prepared: null, error: null };

function readyState({ bundle, prepared }: LoadedBundle): StageBundleState {
  return { status: "ready", bundle, prepared, error: null };
}

function toError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

/** The state of one load: which client, stage and attempt it belongs to. */
interface Slot {
  readonly client: BundleClient;
  readonly stage: number;
  readonly attempt: number;
  readonly value: StageBundleState;
}

function openSlot(client: BundleClient, stage: number, attempt: number): Slot {
  const cached = cacheFor(client).get(stage);
  return { client, stage, attempt, value: cached ? readyState(cached) : LOADING };
}

/**
 * The bundle of `stage`: `loading`, then `ready` (with the raw `bundle` and its `prepared`
 * times) or `error`. Switching to a cached stage is `ready` in the same render.
 */
export function useStageBundle(
  stage: number,
  { client = api, timeoutMs = DEFAULT_BUNDLE_TIMEOUT_MS }: UseStageBundleOptions = {},
): UseStageBundleResult {
  const [attempt, setAttempt] = useState(0);
  const [slot, setSlot] = useState<Slot>(() => openSlot(client, stage, attempt));

  let current = slot;
  if (slot.client !== client || slot.stage !== stage || slot.attempt !== attempt) {
    // Reset while rendering (not in an effect) so no render pairs the new stage with the old
    // stage's bundle.
    current = openSlot(client, stage, attempt);
    setSlot(current);
  }

  useEffect(() => {
    const cached = cacheFor(client).get(stage);
    if (cached !== undefined) {
      // Another hook instance may have filled the cache after this render.
      setSlot((s) =>
        s.client === client && s.stage === stage && s.value.status === "ready"
          ? s
          : { client, stage, attempt, value: readyState(cached) },
      );
      return undefined;
    }

    const controller = new AbortController();
    const settle = (value: StageBundleState) => {
      if (!controller.signal.aborted) {
        setSlot({ client, stage, attempt, value });
      }
    };
    let request: Promise<StageBundle>;
    try {
      request = client.getBundle(stage, { signal: controller.signal, timeoutMs });
    } catch (err) {
      request = Promise.reject(err);
    }
    request
      .then((bundle) => {
        if (bundle.stage !== stage) {
          throw new Error(
            `GET /stages/${stage}/bundle returned the bundle of stage ${bundle.stage}`,
          );
        }
        const loaded: LoadedBundle = { bundle, prepared: prepareBundle(bundle) };
        cacheFor(client).set(stage, loaded);
        settle(readyState(loaded));
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted && !isAbortError(err)) {
          settle({ status: "error", bundle: null, prepared: null, error: toError(err) });
        }
      });
    return () => controller.abort();
  }, [client, stage, attempt, timeoutMs]);

  const retry = useCallback(() => setAttempt((a) => a + 1), []);

  return { ...current.value, retry };
}
