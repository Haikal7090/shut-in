/**
 * `GET /fault-planes?stage` for the geomechanics panel (Requirement 7.5).
 *
 * Fetched once per stage: the planes and their angles to the reference plane do not change during
 * the replay. A stage change or unmount aborts the request in flight and drops its result; a
 * failure never throws into render (`error`, then `retry()`).
 */
import { useCallback, useEffect, useState } from "react";

import { api, isAbortError, type ApiClient } from "../../api/client";
import type { FaultPlanesResponse } from "../../api/types";

/** Client timeout of the request, ms (a free-tier backend may be cold-starting). */
export const DEFAULT_FAULT_PLANES_TIMEOUT_MS = 30_000;

/** The part of the API client this hook uses (inject a stub in tests). */
export type FaultPlanesClient = Pick<ApiClient, "getFaultPlanes">;

export interface UseFaultPlanesOptions {
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  client?: FaultPlanesClient;
  timeoutMs?: number;
}

export interface UseFaultPlanesResult {
  readonly faultPlanes: FaultPlanesResponse | null;
  readonly loading: boolean;
  readonly error: Error | null;
  /** Load again (after an error). */
  readonly retry: () => void;
}

interface Slot {
  readonly client: FaultPlanesClient;
  readonly stage: number;
  readonly attempt: number;
  readonly faultPlanes: FaultPlanesResponse | null;
  readonly error: Error | null;
  readonly loading: boolean;
}

function openSlot(client: FaultPlanesClient, stage: number, attempt: number): Slot {
  return { client, stage, attempt, faultPlanes: null, error: null, loading: true };
}

function toError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

export function useFaultPlanes(
  stage: number,
  { client = api, timeoutMs = DEFAULT_FAULT_PLANES_TIMEOUT_MS }: UseFaultPlanesOptions = {},
): UseFaultPlanesResult {
  const [attempt, setAttempt] = useState(0);
  const [slot, setSlot] = useState<Slot>(() => openSlot(client, stage, attempt));

  let current = slot;
  if (slot.client !== client || slot.stage !== stage || slot.attempt !== attempt) {
    // Reset while rendering so no render pairs the new stage with the old stage's planes.
    current = openSlot(client, stage, attempt);
    setSlot(current);
  }

  useEffect(() => {
    const controller = new AbortController();
    const settle = (patch: Pick<Slot, "faultPlanes" | "error">) => {
      if (!controller.signal.aborted) {
        setSlot({ client, stage, attempt, loading: false, ...patch });
      }
    };
    let request: Promise<FaultPlanesResponse>;
    try {
      request = client.getFaultPlanes(stage, { signal: controller.signal, timeoutMs });
    } catch (err) {
      request = Promise.reject(err);
    }
    request.then(
      (faultPlanes) => {
        if (faultPlanes.stage !== stage) {
          settle({
            faultPlanes: null,
            error: new Error(`GET /fault-planes?stage=${stage} returned stage ${faultPlanes.stage}`),
          });
          return;
        }
        settle({ faultPlanes, error: null });
      },
      (err: unknown) => {
        if (!isAbortError(err)) settle({ faultPlanes: null, error: toError(err) });
      },
    );
    return () => controller.abort();
  }, [client, stage, attempt, timeoutMs]);

  const retry = useCallback(() => setAttempt((a) => a + 1), []);

  return { faultPlanes: current.faultPlanes, loading: current.loading, error: current.error, retry };
}
