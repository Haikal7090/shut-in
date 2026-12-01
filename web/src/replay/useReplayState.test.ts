import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  type RequestOptions,
  type SlipReplayOptions,
  type UtcInstant,
} from "../api/client";
import type { ReplayState, Scenario, SlipAssessment } from "../api/types";
import { useReplayState, type ReplayClient, type UseReplayStateOptions } from "./useReplayState";

const T0_MS = Date.UTC(2022, 3, 21, 16, 0, 0);
const iso = (ms: number) => new Date(ms).toISOString();

function replayState(tMs: number): ReplayState {
  return {
    t_utc: iso(tMs),
    frame: {
      p_line_psi: 4_000,
      p_treat_psi: 4_100,
      post_telemetry: false,
      q_slurry_bpm: 30,
      t_utc: iso(tMs),
      temp_f: null,
      v_inj_bbl: 100,
    },
    n_visible: 10,
    post_telemetry: false,
    recent_events: [],
    traffic_light: {
      level: "green",
      thresholds: { include_low_confidence: true, red_mw: 1, window_minutes: 30, yellow_mw: 0.5 },
      triggering_event_utc: null,
      triggering_tier: null,
      window_mw_max: null,
    },
  };
}

function slip(scenario: Scenario): SlipAssessment {
  return {
    plane_id: "Fault-0",
    scenario,
    mu: 0.6,
    ts_min: 0.3,
    ts_mid: 0.4,
    ts_max: 0.5,
    dcfs_psi: 120,
    p_pore_psi: 3_500,
    p_ref_psi: 3_400,
    post_telemetry: false,
    inputs: {},
    sources: {},
  };
}

interface Call<R> {
  stage: number;
  tMs: number;
  scenario?: Scenario;
  mu?: number | null;
  signal: AbortSignal | undefined;
  resolve: (value: R) => void;
  reject: (err: unknown) => void;
}

function pending<R>(calls: Call<R>[], call: Omit<Call<R>, "resolve" | "reject">): Promise<R> {
  return new Promise<R>((resolve, reject) => {
    call.signal?.addEventListener("abort", () => reject(call.signal?.reason), { once: true });
    calls.push({ ...call, resolve, reject });
  });
}

/** A replay client whose calls stay pending until the test settles them; aborts reject. */
function pendingClient() {
  const replayCalls: Call<ReplayState>[] = [];
  const slipCalls: Call<SlipAssessment[]>[] = [];
  const client: ReplayClient = {
    getReplayState: (stage: number, t: UtcInstant, options: RequestOptions = {}) =>
      pending(replayCalls, { stage, tMs: Number(t), signal: options.signal }),
    getSlipReplay: (
      stage: number,
      t: UtcInstant,
      scenario?: Scenario,
      options: SlipReplayOptions = {},
    ) =>
      pending(slipCalls, {
        stage,
        tMs: Number(t),
        scenario,
        mu: options.mu,
        signal: options.signal,
      }),
  };
  return { client, replayCalls, slipCalls };
}

/** Let settled promises run their callbacks and React commit the result. */
async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

function setup(initial: Partial<UseReplayStateOptions> = {}) {
  const mock = pendingClient();
  let props: UseReplayStateOptions = {
    stage: 3,
    tMs: T0_MS,
    scenario: "literature",
    intervalMs: 500,
    client: mock.client,
    ...initial,
  };
  const hook = renderHook((p: UseReplayStateOptions) => useReplayState(p), {
    initialProps: props,
  });
  /** Re-render with some options changed, the others kept. */
  const rerender = (patch: Partial<UseReplayStateOptions>) => {
    props = { ...props, ...patch };
    hook.rerender(props);
  };
  return { ...mock, ...hook, rerender };
}

describe("useReplayState", () => {
  it("polls both endpoints on mount and stores the answers", async () => {
    const { result, replayCalls, slipCalls } = setup({ mu: 0.7 });
    expect(result.current.replayState).toBeNull();
    expect(replayCalls).toHaveLength(1);
    expect(slipCalls).toHaveLength(1);
    expect(replayCalls[0]).toMatchObject({ stage: 3, tMs: T0_MS });
    expect(slipCalls[0]).toMatchObject({ stage: 3, tMs: T0_MS, scenario: "literature", mu: 0.7 });

    const state = replayState(T0_MS);
    replayCalls[0]!.resolve(state);
    slipCalls[0]!.resolve([slip("literature")]);
    await flush();

    expect(result.current.replayState).toBe(state);
    expect(result.current.slips).toEqual([slip("literature")]);
    expect(result.current.slipsTMs).toBe(T0_MS);
    expect(result.current.lastUpdatedMs).toBe(Date.now());
    expect(result.current.error).toBeNull();
  });

  it("throttles clock changes to one leading and one trailing poll per interval", async () => {
    const { rerender, replayCalls, slipCalls } = setup();
    replayCalls[0]!.resolve(replayState(T0_MS));
    slipCalls[0]!.resolve([]);
    await flush();

    for (let i = 1; i <= 10; i++) {
      rerender({ tMs: T0_MS + i * 1_000 });
      await advance(16); // one animation frame
    }
    expect(replayCalls).toHaveLength(1); // still inside the first 500 ms window

    await advance(500);
    expect(replayCalls).toHaveLength(2);
    expect(replayCalls[1]!.tMs).toBe(T0_MS + 10_000); // the latest clock, not every tick
    expect(slipCalls).toHaveLength(2);

    await advance(2_000); // clock paused: no more polls
    expect(replayCalls).toHaveLength(2);
  });

  it("keeps one request in flight per endpoint and replays a skipped poll with the latest time", async () => {
    const { rerender, replayCalls } = setup();

    rerender({ tMs: T0_MS + 1_000 });
    await advance(600);
    rerender({ tMs: T0_MS + 2_000 });
    await advance(600);
    expect(replayCalls).toHaveLength(1); // the first request is still pending

    replayCalls[0]!.resolve(replayState(T0_MS));
    await flush();
    expect(replayCalls).toHaveLength(2);
    expect(replayCalls[1]!.tMs).toBe(T0_MS + 2_000);
    expect(replayCalls[0]!.signal?.aborted).toBe(false);
  });

  it("re-requests only the slip at once when the scenario changes, aborting the stale one", async () => {
    const { result, rerender, replayCalls, slipCalls } = setup();
    replayCalls[0]!.resolve(replayState(T0_MS));
    slipCalls[0]!.resolve([slip("literature")]);
    await flush();

    rerender({ scenario: "isip_upper_bound" });
    expect(slipCalls).toHaveLength(2);
    expect(slipCalls[1]!.scenario).toBe("isip_upper_bound");
    expect(replayCalls).toHaveLength(1);
    expect(result.current.slips).toEqual([slip("literature")]); // kept until the new answer

    rerender({ scenario: "literature" });
    expect(slipCalls[1]!.signal?.aborted).toBe(true);
    expect(slipCalls).toHaveLength(3);

    slipCalls[2]!.resolve([slip("literature")]);
    await flush();
    expect(result.current.slips?.[0]?.scenario).toBe("literature");
  });

  it("keeps the last good values on error and clears the error on the next success", async () => {
    const { result, rerender, replayCalls, slipCalls } = setup();
    const good = replayState(T0_MS);
    replayCalls[0]!.resolve(good);
    slipCalls[0]!.resolve([]);
    await flush();

    rerender({ tMs: T0_MS + 60_000 });
    await advance(500);
    const failure = new ApiError({
      kind: "timeout",
      message: "GET /replay/state timed out",
      method: "GET",
      path: "/replay/state",
      url: "http://api.test/replay/state",
    });
    replayCalls[1]!.reject(failure);
    slipCalls[1]!.resolve([]);
    await flush();
    expect(result.current.replayState).toBe(good);
    expect(result.current.error).toBe(failure);

    rerender({ tMs: T0_MS + 120_000 });
    await advance(500);
    replayCalls[2]!.resolve(replayState(T0_MS + 120_000));
    slipCalls[2]!.resolve([]);
    await flush();
    expect(result.current.replayState?.t_utc).toBe(iso(T0_MS + 120_000));
    expect(result.current.error).toBeNull();
  });

  it("aborts and resets on a stage change", async () => {
    const { result, rerender, replayCalls, slipCalls } = setup();
    replayCalls[0]!.resolve(replayState(T0_MS));
    slipCalls[0]!.resolve([]);
    await flush();
    expect(result.current.replayState).not.toBeNull();

    rerender({ tMs: T0_MS + 1_000 });
    await advance(500);
    expect(replayCalls).toHaveLength(2);

    rerender({ stage: 2 });
    expect(result.current.replayState).toBeNull();
    expect(replayCalls[1]!.signal?.aborted).toBe(true);
    expect(replayCalls[2]!.stage).toBe(2);
    expect(slipCalls[2]!.stage).toBe(2);
  });

  it("aborts in-flight requests on unmount", () => {
    const { unmount, replayCalls, slipCalls } = setup();
    unmount();
    expect(replayCalls[0]!.signal?.aborted).toBe(true);
    expect(slipCalls[0]!.signal?.aborted).toBe(true);
  });
});
