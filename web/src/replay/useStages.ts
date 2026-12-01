/**
 * `GET /stages` for the app shell (Requirement 10.1): the loaded stages, their replay windows and
 * the stage the app opens on (`default_stage`, Stage 3 from `config/app.yaml`).
 *
 * Fetched once per mount. The request has a generous timeout because a free-tier backend may be
 * cold-starting. A failure never throws into render (`error`, then `retry()`); unmount aborts the
 * request in flight and drops its result.
 */
import { useCallback, useEffect, useState } from "react";

import { api, isAbortError, type ApiClient } from "../api/client";
import type { StagesResponse } from "../api/types";

/** Client timeout of the request, ms (same budget as the stage bundle). */
export const DEFAULT_STAGES_TIMEOUT_MS = 60_000;

/** The part of the API client this hook uses (inject a stub in tests). */
export type StagesClient = Pick<ApiClient, "listStages">;

export interface UseStagesOptions {
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  client?: StagesClient;
  timeoutMs?: number;
}

export interface UseStagesResult {
  readonly stages: StagesResponse | null;
  readonly loading: boolean;
  readonly error: Error | null;
  /** Load again (after an error). */
  readonly retry: () => void;
}

interface Slot {
  readonly client: StagesClient;
  readonly attempt: number;
  readonly stages: StagesResponse | null;
  readonly error: Error | null;
  readonly loading: boolean;
}

function toError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

export function useStages({
  client = api,
  timeoutMs = DEFAULT_STAGES_TIMEOUT_MS,
}: UseStagesOptions = {}): UseStagesResult {
  const [attempt, setAttempt] = useState(0);
  const [slot, setSlot] = useState<Slot>(() => ({
    client,
    attempt,
    stages: null,
    error: null,
    loading: true,
  }));

  let current = slot;
  if (slot.client !== client || slot.attempt !== attempt) {
    // Reset while rendering. A retry keeps the last good answer on screen until the new one.
    current = { client, attempt, stages: slot.client === client ? slot.stages : null, error: null, loading: true };
    setSlot(current);
  }

  useEffect(() => {
    const controller = new AbortController();
    const settle = (patch: Pick<Slot, "stages" | "error">) => {
      if (!controller.signal.aborted) {
        setSlot((prev) => ({
          client,
          attempt,
          loading: false,
          stages: patch.stages ?? prev.stages,
          error: patch.error,
        }));
      }
    };
    let request: Promise<StagesResponse>;
    try {
      request = client.listStages({ signal: controller.signal, timeoutMs });
    } catch (err) {
      request = Promise.reject(err);
    }
    request.then(
      (stages) => settle({ stages, error: null }),
      (err: unknown) => {
        if (!isAbortError(err)) settle({ stages: null, error: toError(err) });
      },
    );
    return () => controller.abort();
  }, [client, attempt, timeoutMs]);

  const retry = useCallback(() => setAttempt((a) => a + 1), []);

  return { stages: current.stages, loading: current.loading, error: current.error, retry };
}
