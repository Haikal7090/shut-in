import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  type AlertDetectInput,
  type MediumReply,
  type RequestOptions,
} from "../api/client";
import type { AlertTrigger } from "../api/types";
import {
  MAX_DETECT_INTERVAL_MS,
  useAlertLoop,
  type AlertLoopClient,
  type AlertMessageHandler,
  type UseAlertLoopOptions,
} from "./useAlertLoop";

const T0_MS = Date.UTC(2022, 3, 21, 16, 0, 0);
const MIN_MS = 60_000;
const HOUR_MS = 60 * MIN_MS;
const iso = (ms: number) => new Date(ms).toISOString();

function tlTrigger(tMs: number, toLevel = "yellow"): AlertTrigger {
  return { stage: 3, kind: "tl_change", t_utc: iso(tMs), detail: { from_level: "green", to_level: toLevel } };
}

function slipTrigger(tMs: number, planeId = "Fault-1"): AlertTrigger {
  return { stage: 3, kind: "slip_threshold", t_utc: iso(tMs), detail: { plane_id: planeId, ts_max: 0.5 } };
}

function reply(trigger: AlertTrigger): MediumReply {
  return {
    message: {
      t_utc: trigger.t_utc,
      severity: "warning",
      text: `What: ${trigger.kind}`,
      citations: [],
      source: "fallback",
    },
    source: "fallback",
    fallbackReason: "llm_timeout",
  };
}

interface Call<I, R> {
  input: I;
  signal: AbortSignal | undefined;
  timeoutMs: number | undefined;
  resolve: (value: R) => void;
  reject: (err: unknown) => void;
}

function pending<I, R>(calls: Call<I, R>[], input: I, options: RequestOptions): Promise<R> {
  return new Promise<R>((resolve, reject) => {
    options.signal?.addEventListener("abort", () => reject(options.signal?.reason), { once: true });
    calls.push({ input, signal: options.signal, timeoutMs: options.timeoutMs, resolve, reject });
  });
}

/** A client whose calls stay pending until the test settles them; aborts reject. */
function pendingClient() {
  const detectCalls: Call<AlertDetectInput, AlertTrigger[]>[] = [];
  const alertCalls: Call<AlertTrigger, MediumReply>[] = [];
  const client: AlertLoopClient = {
    detectAlerts: (input, options = {}) => pending(detectCalls, input, options),
    postMediumAlert: (trigger, options = {}) => pending(alertCalls, trigger, options),
  };
  return { client, detectCalls, alertCalls };
}

/** Let settled promises run their callbacks and React commit the result. */
async function flush() {
  await act(async () => {
    for (let i = 0; i < 10; i++) await vi.advanceTimersByTimeAsync(0);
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

function setup(initial: Partial<UseAlertLoopOptions> = {}) {
  const mock = pendingClient();
  const onMessage = vi.fn<AlertMessageHandler>();
  let props: UseAlertLoopOptions = {
    stage: 3,
    tMs: T0_MS,
    playing: true,
    scenario: "literature",
    onMessage,
    client: mock.client,
    intervalMs: 2_000,
    ...initial,
  };
  const hook = renderHook((p: UseAlertLoopOptions) => useAlertLoop(p), { initialProps: props });
  /** Re-render with some options changed, the others kept. */
  const rerender = (patch: Partial<UseAlertLoopOptions>) => {
    props = { ...props, ...patch };
    hook.rerender(props);
  };
  return { ...mock, ...hook, rerender, onMessage };
}

describe("useAlertLoop", () => {
  it("checks the played interval each tick and posts one alert per trigger, in trigger order", async () => {
    const { result, rerender, detectCalls, alertCalls, onMessage } = setup({ mu: 0.7 });
    await advance(2_000);
    expect(detectCalls).toHaveLength(0); // nothing played yet

    rerender({ tMs: T0_MS + 1 * MIN_MS });
    rerender({ tMs: T0_MS + 2 * MIN_MS });
    expect(detectCalls).toHaveLength(0); // the clock never triggers a request itself
    await advance(2_000);
    expect(detectCalls).toHaveLength(1);
    expect(detectCalls[0]!.input).toEqual({
      stage: 3,
      t_prev_utc: T0_MS,
      t_utc: T0_MS + 2 * MIN_MS,
      scenario: "literature",
      mu: 0.7,
    });
    expect(detectCalls[0]!.timeoutMs).toBeGreaterThan(0);

    const early = tlTrigger(T0_MS + 30_000);
    const late = slipTrigger(T0_MS + 90_000);
    detectCalls[0]!.resolve([late, early]);
    await flush();
    expect(alertCalls.map((c) => c.input)).toEqual([early, late]);
    expect(result.current.pendingAlerts).toBe(2);

    alertCalls[1]!.resolve(reply(late)); // the later trigger answers first
    await flush();
    expect(onMessage).not.toHaveBeenCalled();

    alertCalls[0]!.resolve(reply(early));
    await flush();
    expect(onMessage.mock.calls).toEqual([
      [reply(early), early],
      [reply(late), late],
    ]);
    expect(result.current).toEqual({ unreachable: false, error: null, pendingAlerts: 0 });

    rerender({ tMs: T0_MS + 3 * MIN_MS });
    await advance(2_000);
    expect(detectCalls[1]!.input).toMatchObject({ t_prev_utc: T0_MS + 2 * MIN_MS, t_utc: T0_MS + 3 * MIN_MS });
  });

  it("restarts from the new time on a backward seek, a paused seek or a long jump, without calls", async () => {
    const { rerender, detectCalls } = setup();

    rerender({ tMs: T0_MS + 1 * MIN_MS });
    rerender({ tMs: T0_MS + 30_000 }); // backward seek while playing
    await advance(2_000);
    expect(detectCalls).toHaveLength(0);

    rerender({ playing: false });
    rerender({ tMs: T0_MS + 90 * MIN_MS }); // forward seek while paused
    await advance(2_000);
    rerender({ playing: true });
    rerender({ tMs: T0_MS + 150 * MIN_MS }); // scrub jump while playing (> 5 min)
    await advance(2_000);
    expect(detectCalls).toHaveLength(0);

    rerender({ tMs: T0_MS + 151 * MIN_MS });
    await advance(2_000);
    expect(detectCalls).toHaveLength(1);
    expect(detectCalls[0]!.input).toMatchObject({
      t_prev_utc: T0_MS + 150 * MIN_MS,
      t_utc: T0_MS + 151 * MIN_MS,
    });
  });

  it("aborts the pending check on a backward seek", async () => {
    const { rerender, detectCalls, alertCalls } = setup();
    rerender({ tMs: T0_MS + 1 * MIN_MS });
    await advance(2_000);
    rerender({ tMs: T0_MS });
    expect(detectCalls[0]!.signal?.aborted).toBe(true);
    await flush();
    expect(alertCalls).toHaveLength(0);
  });

  it("checks the last step when the clock pauses itself at the end of the window", async () => {
    const { rerender, detectCalls } = setup();
    rerender({ tMs: T0_MS + 1 * MIN_MS, playing: false });
    await advance(2_000);
    expect(detectCalls[0]!.input).toMatchObject({ t_prev_utc: T0_MS, t_utc: T0_MS + 1 * MIN_MS });
  });

  it("keeps one detect request in flight and then covers the whole interval", async () => {
    const { rerender, detectCalls } = setup();
    rerender({ tMs: T0_MS + 1 * MIN_MS });
    await advance(2_000);
    rerender({ tMs: T0_MS + 2 * MIN_MS });
    await advance(2_000);
    rerender({ tMs: T0_MS + 3 * MIN_MS });
    await advance(2_000);
    expect(detectCalls).toHaveLength(1);

    detectCalls[0]!.resolve([]);
    await flush();
    await advance(2_000);
    expect(detectCalls).toHaveLength(2);
    expect(detectCalls[1]!.input).toMatchObject({ t_prev_utc: T0_MS + 1 * MIN_MS, t_utc: T0_MS + 3 * MIN_MS });
  });

  it("reports unreachable on a network error, retries the same interval and recovers", async () => {
    const { result, rerender, detectCalls } = setup();
    rerender({ tMs: T0_MS + 1 * MIN_MS });
    await advance(2_000);
    const failure = new ApiError({
      kind: "network",
      message: "POST /alerts/detect failed",
      method: "POST",
      path: "/alerts/detect",
      url: "http://api.test/alerts/detect",
    });
    detectCalls[0]!.reject(failure);
    await flush();
    expect(result.current.unreachable).toBe(true);
    expect(result.current.error).toBe(failure);

    await advance(2_000);
    expect(detectCalls[1]!.input).toMatchObject({ t_prev_utc: T0_MS, t_utc: T0_MS + 1 * MIN_MS });
    detectCalls[1]!.resolve([]);
    await flush();
    expect(result.current.unreachable).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it("posts a trigger reported twice only once", async () => {
    const { rerender, detectCalls, alertCalls } = setup();
    const trigger = tlTrigger(T0_MS + 1 * MIN_MS, "red");
    rerender({ tMs: T0_MS + 1 * MIN_MS });
    await advance(2_000);
    detectCalls[0]!.resolve([trigger]);
    await flush();
    rerender({ tMs: T0_MS + 2 * MIN_MS });
    await advance(2_000);
    detectCalls[1]!.resolve([{ ...trigger, t_utc: "2022-04-21T16:01:00+00:00" }]);
    await flush();
    expect(alertCalls).toHaveLength(1);
  });

  it("never asks for more than the 6 h the API accepts", async () => {
    const { rerender, detectCalls } = setup({ seekJumpMs: 24 * HOUR_MS });
    rerender({ tMs: T0_MS + 8 * HOUR_MS });
    await advance(2_000);
    expect(detectCalls[0]!.input).toMatchObject({
      t_prev_utc: T0_MS + 8 * HOUR_MS - MAX_DETECT_INTERVAL_MS,
      t_utc: T0_MS + 8 * HOUR_MS,
    });
  });

  it("drops the other stage's pending alerts on a stage change and aborts on unmount", async () => {
    const { result, rerender, unmount, detectCalls, alertCalls, onMessage } = setup();
    const trigger = tlTrigger(T0_MS + 30_000);
    rerender({ tMs: T0_MS + 1 * MIN_MS });
    await advance(2_000);
    detectCalls[0]!.resolve([trigger]);
    await flush();
    expect(result.current.pendingAlerts).toBe(1);

    rerender({ stage: 2 });
    expect(alertCalls[0]!.signal?.aborted).toBe(true);
    await flush();
    expect(onMessage).not.toHaveBeenCalled();
    expect(result.current.pendingAlerts).toBe(0);

    rerender({ tMs: T0_MS + 2 * MIN_MS });
    await advance(2_000);
    expect(detectCalls[1]!.input).toMatchObject({ stage: 2, t_prev_utc: T0_MS + 1 * MIN_MS });
    unmount();
    expect(detectCalls[1]!.signal?.aborted).toBe(true);
  });
});
