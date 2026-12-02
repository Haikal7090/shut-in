import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, type ForecastInput, type RequestOptions } from "../api/client";
import type { ForecastResult } from "../api/types";
import { useForecast, type ForecastClient, type UseForecastOptions } from "./useForecast";

const T0_MS = Date.UTC(2022, 3, 21, 18, 21, 0);
const iso = (ms: number) => new Date(ms).toISOString();

function forecastResult(tMs: number, vAddBbl = 500): ForecastResult {
  return {
    status: "ok",
    t_utc: iso(tMs),
    stage: 3,
    sigma: -0.4,
    b: 1.2,
    mc: -0.8,
    n_ge_mc: 900,
    rows: [{ m: 0.5, expected_n_ge_m: 0.3, prob_m_ge: 0.26 }],
    v_inj_bbl_to_clock: 3_000,
    v_add_bbl: vAddBbl,
    rate_bpm: 30,
    duration_min: 16.7,
    omori_status: "no_shut_in_yet",
    parameters_used: {},
    sources: {},
  };
}

interface Call {
  input: ForecastInput;
  signal: AbortSignal | undefined;
  resolve: (value: ForecastResult) => void;
  reject: (err: unknown) => void;
}

/** A forecast client whose calls stay pending until the test settles them; aborts reject. */
function pendingClient() {
  const calls: Call[] = [];
  const client: ForecastClient = {
    postForecast: (input: ForecastInput, options: RequestOptions = {}) =>
      new Promise<ForecastResult>((resolve, reject) => {
        options.signal?.addEventListener("abort", () => reject(options.signal?.reason), { once: true });
        calls.push({ input, signal: options.signal, resolve, reject });
      }),
  };
  return { client, calls };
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

function setup(initial: Partial<UseForecastOptions> = {}) {
  const mock = pendingClient();
  let props: UseForecastOptions = {
    stage: 3,
    tMs: T0_MS,
    playing: false,
    vAddBbl: 500,
    rateBpm: 30,
    mValues: null,
    client: mock.client,
    ...initial,
  };
  const hook = renderHook((p: UseForecastOptions) => useForecast(p), { initialProps: props });
  const rerender = (patch: Partial<UseForecastOptions>) => {
    props = { ...props, ...patch };
    hook.rerender(props);
  };
  return { ...mock, ...hook, rerender };
}

describe("useForecast", () => {
  it("asks at once on mount with the request body and stores the answer", async () => {
    const { result, calls } = setup({ mValues: [0.5, 1.5] });
    expect(calls).toHaveLength(1);
    expect(calls[0]!.input).toEqual({ stage: 3, t_utc: T0_MS, v_add_bbl: 500, rate_bpm: 30, m_values: [0.5, 1.5] });
    expect(result.current.loading).toBe(true);

    const answer = forecastResult(T0_MS);
    calls[0]!.resolve(answer);
    await flush();
    expect(result.current.result).toBe(answer);
    expect(result.current.resultTMs).toBe(T0_MS);
    expect(result.current.loading).toBe(false);
    expect(result.current.clockStale).toBe(false);
  });

  it("omits m_values for the core defaults", () => {
    const { calls } = setup({ mValues: null });
    expect(calls[0]!.input).not.toHaveProperty("m_values");
  });

  it("debounces input changes and aborts the request for the old inputs", async () => {
    const { result, rerender, calls } = setup();
    calls[0]!.resolve(forecastResult(T0_MS));
    await flush();

    rerender({ vAddBbl: 600 });
    expect(result.current.inputsStale).toBe(true);
    await advance(200);
    rerender({ vAddBbl: 700 });
    await advance(399);
    expect(calls).toHaveLength(1); // still inside the quiet period of the last change
    await advance(1);
    expect(calls).toHaveLength(2);
    expect(calls[1]!.input.v_add_bbl).toBe(700);

    rerender({ rateBpm: 40 });
    expect(calls[1]!.signal?.aborted).toBe(true);
    await advance(400);
    expect(calls).toHaveLength(3);
    expect(calls[2]!.input).toMatchObject({ v_add_bbl: 700, rate_bpm: 40 });
  });

  it("sends one request when a paused scrub settles", async () => {
    const { rerender, calls } = setup();
    calls[0]!.resolve(forecastResult(T0_MS));
    await flush();

    for (let i = 1; i <= 10; i++) {
      rerender({ tMs: T0_MS + i * 60_000 });
      await advance(50);
    }
    expect(calls).toHaveLength(1);
    await advance(400);
    expect(calls).toHaveLength(2);
    expect(calls[1]!.input.t_utc).toBe(T0_MS + 600_000);
  });

  it("refreshes at most once per interval while playing, with the latest clock", async () => {
    const { rerender, calls } = setup({ playingIntervalMs: 5_000 });
    calls[0]!.resolve(forecastResult(T0_MS));
    await flush();

    rerender({ playing: true });
    let t = T0_MS;
    for (let i = 0; i < 700; i++) {
      t += 16 * 60; // one animation frame at 60x
      rerender({ tMs: t });
      await advance(16);
      const last = calls[calls.length - 1]!;
      last.resolve(forecastResult(Number(last.input.t_utc)));
    }
    // About 11.2 s of wall time: the mount request plus refreshes at ~5 s and ~10 s.
    expect(calls.length).toBeGreaterThanOrEqual(2);
    expect(calls.length).toBeLessThanOrEqual(3);
    expect(calls.every((c) => c.signal?.aborted !== true)).toBe(true);

    rerender({ playing: false });
    await advance(400);
    const final = calls[calls.length - 1]!;
    expect(final.input.t_utc).toBe(t); // the paused instant
  });

  it("keeps the last good result on error and clears the error on the next success", async () => {
    const { result, rerender, calls } = setup();
    const good = forecastResult(T0_MS);
    calls[0]!.resolve(good);
    await flush();

    rerender({ tMs: T0_MS + 60_000 });
    await advance(400);
    const failure = new ApiError({
      kind: "http",
      status: 503,
      message: "POST /forecast failed with HTTP 503",
      method: "POST",
      path: "/forecast",
      url: "http://api.test/forecast",
    });
    calls[1]!.reject(failure);
    await flush();
    expect(result.current.result).toBe(good);
    expect(result.current.error).toBe(failure);
    expect(result.current.clockStale).toBe(true);
    expect(result.current.loading).toBe(false);

    act(() => result.current.retry());
    expect(calls).toHaveLength(3);
    calls[2]!.resolve(forecastResult(T0_MS + 60_000));
    await flush();
    expect(result.current.error).toBeNull();
    expect(result.current.resultTMs).toBe(T0_MS + 60_000);
  });

  it("drops the other stage's result and aborts on unmount", async () => {
    const { result, rerender, unmount, calls } = setup();
    calls[0]!.resolve(forecastResult(T0_MS));
    await flush();
    expect(result.current.result).not.toBeNull();

    rerender({ stage: 2 });
    expect(result.current.result).toBeNull();
    expect(calls[1]!.input.stage).toBe(2);

    unmount();
    expect(calls[1]!.signal?.aborted).toBe(true);
  });
});
