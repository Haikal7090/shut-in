/**
 * `GET /provenance?stage` for the data provenance panel (Requirements 3.3, 10.2–10.2b).
 *
 * Fetched once per stage: datasets, clock offset, stress sources and the alignment result do not
 * change during the replay. A stage change or unmount aborts the request in flight and drops its
 * result; a failure never throws into render (`error`, then `retry()`).
 */
import { useCallback, useEffect, useState } from "react";

import { api, isAbortError, type ApiClient } from "../../api/client";
import type { ProvenanceInfo } from "../../api/types";

/** Client timeout of the request, ms (a free-tier backend may be cold-starting). */
export const DEFAULT_PROVENANCE_TIMEOUT_MS = 30_000;

/** The part of the API client this hook uses (inject a stub in tests). */
export type ProvenanceClient = Pick<ApiClient, "getProvenance">;

export interface UseProvenanceOptions {
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  client?: ProvenanceClient;
  timeoutMs?: number;
}

export interface UseProvenanceResult {
  readonly provenance: ProvenanceInfo | null;
  readonly loading: boolean;
  readonly error: Error | null;
  /** Load again (after an error). */
  readonly retry: () => void;
}

interface Slot {
  readonly client: ProvenanceClient;
  readonly stage: number;
  readonly attempt: number;
  readonly provenance: ProvenanceInfo | null;
  readonly error: Error | null;
  readonly loading: boolean;
}

function openSlot(client: ProvenanceClient, stage: number, attempt: number): Slot {
  return { client, stage, attempt, provenance: null, error: null, loading: true };
}

function toError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

export function useProvenance(
  stage: number,
  { client = api, timeoutMs = DEFAULT_PROVENANCE_TIMEOUT_MS }: UseProvenanceOptions = {},
): UseProvenanceResult {
  const [attempt, setAttempt] = useState(0);
  const [slot, setSlot] = useState<Slot>(() => openSlot(client, stage, attempt));

  let current = slot;
  if (slot.client !== client || slot.stage !== stage || slot.attempt !== attempt) {
    // Reset while rendering so no render pairs the new stage with the old stage's provenance.
    current = openSlot(client, stage, attempt);
    setSlot(current);
  }

  useEffect(() => {
    const controller = new AbortController();
    const settle = (patch: Pick<Slot, "provenance" | "error">) => {
      if (!controller.signal.aborted) {
        setSlot({ client, stage, attempt, loading: false, ...patch });
      }
    };
    let request: Promise<ProvenanceInfo>;
    try {
      request = client.getProvenance(stage, { signal: controller.signal, timeoutMs });
    } catch (err) {
      request = Promise.reject(err);
    }
    request.then(
      (provenance) => settle({ provenance, error: null }),
      (err: unknown) => {
        if (!isAbortError(err)) settle({ provenance: null, error: toError(err) });
      },
    );
    return () => controller.abort();
  }, [client, stage, attempt, timeoutMs]);

  const retry = useCallback(() => setAttempt((a) => a + 1), []);

  return { provenance: current.provenance, loading: current.loading, error: current.error, retry };
}
