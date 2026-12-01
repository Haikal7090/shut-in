import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError, type RequestOptions } from "../api/client";
import type { StageBundle } from "../api/types";
import { prepareBundle, useStageBundle, type BundleClient } from "./useStageBundle";

const T0_MS = Date.UTC(2022, 3, 21, 14, 0, 0);
const HOUR_MS = 3_600_000;
const iso = (ms: number) => new Date(ms).toISOString();

function makeBundle(stage: number): StageBundle {
  return {
    stage,
    t_start_utc: iso(T0_MS),
    t_end_utc: iso(T0_MS + 6 * HOUR_MS),
    t_demo_start_utc: iso(T0_MS + 2 * HOUR_MS),
    last_recorded_shutin_p_psi: 4_019,
    telemetry: [
      {
        p_line_psi: 4_000,
        p_treat_psi: 4_100,
        post_telemetry: false,
        q_slurry_bpm: 30,
        t_utc: iso(T0_MS),
        temp_f: null,
        v_inj_bbl: 0,
      },
    ],
    events_3d: [
      {
        cluster_id: null,
        depth_tvd_ft: 8_500,
        error_ft: 20,
        location_method: "L2 msmx",
        mw: 0.4,
        origin_utc: iso(T0_MS + HOUR_MS),
        quality: "verified",
        x_ft: 100,
        y_ft: 200,
      },
    ],
    key_moments: [],
    fault_planes: [],
    well_trajectory: [],
    trajectory_source: "check_shot_fallback",
  };
}

interface PendingCall {
  stage: number;
  signal: AbortSignal | undefined;
  resolve: (bundle: StageBundle) => void;
  reject: (err: unknown) => void;
}

/** A bundle client whose calls stay pending until the test settles them; aborts reject. */
function pendingClient() {
  const calls: PendingCall[] = [];
  const getBundle = vi.fn(
    (stage: number, options: RequestOptions = {}) =>
      new Promise<StageBundle>((resolve, reject) => {
        const { signal } = options;
        signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
        calls.push({ stage, signal, resolve, reject });
      }),
  );
  const client: BundleClient = { getBundle };
  return { client, calls, getBundle };
}

describe("prepareBundle", () => {
  it("parses the replay window once", () => {
    const prepared = prepareBundle(makeBundle(3));
    expect(prepared.tStartMs).toBe(T0_MS);
    expect(prepared.tEndMs).toBe(T0_MS + 6 * HOUR_MS);
    expect(prepared.tDemoStartMs).toBe(T0_MS + 2 * HOUR_MS);
    expect(Array.from(prepared.events.originMs)).toEqual([T0_MS + HOUR_MS]);
    expect(Array.from(prepared.frames.tMs)).toEqual([T0_MS]);
  });

  it("rejects a window that ends before it starts", () => {
    const bundle = { ...makeBundle(3), t_end_utc: iso(T0_MS - 1) };
    expect(() => prepareBundle(bundle)).toThrow(RangeError);
  });
});

describe("useStageBundle", () => {
  it("goes from loading to ready with the prepared bundle", async () => {
    const { client, calls } = pendingClient();
    const { result } = renderHook(() => useStageBundle(3, { client }));

    expect(result.current.status).toBe("loading");
    expect(calls).toHaveLength(1);
    expect(calls[0]!.stage).toBe(3);

    const bundle = makeBundle(3);
    await act(async () => calls[0]!.resolve(bundle));

    expect(result.current.status).toBe("ready");
    expect(result.current.bundle).toBe(bundle);
    expect(result.current.prepared?.tDemoStartMs).toBe(T0_MS + 2 * HOUR_MS);
    expect(result.current.error).toBeNull();
  });

  it("serves a revisited stage from the cache without a request", async () => {
    const { client, calls, getBundle } = pendingClient();
    const { result, rerender } = renderHook(({ stage }) => useStageBundle(stage, { client }), {
      initialProps: { stage: 1 },
    });
    await act(async () => calls[0]!.resolve(makeBundle(1)));
    expect(result.current.status).toBe("ready");

    rerender({ stage: 2 });
    expect(result.current.status).toBe("loading");
    await act(async () => calls[1]!.resolve(makeBundle(2)));
    expect(result.current.bundle?.stage).toBe(2);

    rerender({ stage: 1 });
    expect(result.current.status).toBe("ready");
    expect(result.current.bundle?.stage).toBe(1);
    expect(getBundle).toHaveBeenCalledTimes(2);
  });

  it("aborts the request of a stage the user left and ignores its answer", async () => {
    const { client, calls } = pendingClient();
    const { result, rerender } = renderHook(({ stage }) => useStageBundle(stage, { client }), {
      initialProps: { stage: 1 },
    });

    rerender({ stage: 2 });
    expect(calls[0]!.signal?.aborted).toBe(true);
    expect(calls[1]!.stage).toBe(2);
    expect(result.current.status).toBe("loading");

    await act(async () => calls[1]!.resolve(makeBundle(2)));
    expect(result.current.bundle?.stage).toBe(2);
  });

  it("aborts on unmount", () => {
    const { client, calls } = pendingClient();
    const { unmount } = renderHook(() => useStageBundle(1, { client }));
    unmount();
    expect(calls[0]!.signal?.aborted).toBe(true);
  });

  it("reports an error without throwing, and retry() loads again", async () => {
    const { client, calls } = pendingClient();
    const { result } = renderHook(() => useStageBundle(3, { client }));

    const failure = new ApiError({
      kind: "network",
      message: "GET /stages/{stage}/bundle failed",
      method: "GET",
      path: "/stages/{stage}/bundle",
      url: "http://api.test/stages/3/bundle",
    });
    await act(async () => calls[0]!.reject(failure));
    expect(result.current.status).toBe("error");
    expect(result.current.error).toBe(failure);

    act(() => result.current.retry());
    expect(result.current.status).toBe("loading");
    expect(calls).toHaveLength(2);
    await act(async () => calls[1]!.resolve(makeBundle(3)));
    expect(result.current.status).toBe("ready");
  });

  it("treats a bundle for the wrong stage as an error", async () => {
    const { client, calls } = pendingClient();
    const { result } = renderHook(() => useStageBundle(3, { client }));
    await act(async () => calls[0]!.resolve(makeBundle(2)));
    expect(result.current.status).toBe("error");
    expect(result.current.error?.message).toMatch(/stage 2/);
  });
});
