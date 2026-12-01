import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  advanceClock,
  clampTime,
  isSpeed,
  MAX_FRAME_WALL_MS,
  SPEEDS,
  type Speed,
  useReplayClock,
  type UseReplayClockOptions,
} from "./clock";

const T0_MS = Date.UTC(2022, 3, 21, 12, 0, 0);
const HOUR_MS = 3_600_000;
const BOUNDS = { tStartMs: T0_MS, tEndMs: T0_MS + 6 * HOUR_MS };

describe("advanceClock", () => {
  it("advances data time by speed × wall time", () => {
    expect(advanceClock(T0_MS, 60, 1_000, BOUNDS)).toBe(T0_MS + 60_000);
    expect(advanceClock(T0_MS, 1, 16, BOUNDS)).toBe(T0_MS + 16);
  });

  it("clamps the result to the replay window", () => {
    expect(advanceClock(BOUNDS.tEndMs - 1_000, 600, 1_000, BOUNDS)).toBe(BOUNDS.tEndMs);
    expect(advanceClock(BOUNDS.tStartMs - HOUR_MS, 1, 0, BOUNDS)).toBe(BOUNDS.tStartMs);
  });

  it("does not move for negative or NaN wall time", () => {
    expect(advanceClock(T0_MS + 5, 600, -100, BOUNDS)).toBe(T0_MS + 5);
    expect(advanceClock(T0_MS + 5, 600, Number.NaN, BOUNDS)).toBe(T0_MS + 5);
  });

  it("rejects speeds outside 1×, 10×, 60×, 300×, 600×, bad bounds and NaN time", () => {
    expect(() => advanceClock(T0_MS, 2 as Speed, 10, BOUNDS)).toThrow(RangeError);
    expect(() => advanceClock(T0_MS, 60, 10, { tStartMs: 10, tEndMs: 5 })).toThrow(RangeError);
    expect(() => advanceClock(Number.NaN, 60, 10, BOUNDS)).toThrow(RangeError);
  });
});

describe("isSpeed and clampTime", () => {
  it("accepts exactly the five replay speeds", () => {
    expect(SPEEDS).toEqual([1, 10, 60, 300, 600]);
    SPEEDS.forEach((s) => expect(isSpeed(s)).toBe(true));
    [0, 2, 59, 1200, -60, Number.NaN, "60"].forEach((s) => expect(isSpeed(s)).toBe(false));
  });

  it("clamps into the window", () => {
    expect(clampTime(BOUNDS.tEndMs + 1, BOUNDS)).toBe(BOUNDS.tEndMs);
    expect(clampTime(T0_MS + 42, BOUNDS)).toBe(T0_MS + 42);
  });
});

/** Controllable stand-in for requestAnimationFrame: frames fire only when the test asks. */
function installRaf() {
  let nextId = 1;
  const callbacks = new Map<number, FrameRequestCallback>();
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
    const id = nextId++;
    callbacks.set(id, cb);
    return id;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => {
    callbacks.delete(id);
  });
  return {
    get pending() {
      return callbacks.size;
    },
    frame(frameMs: number) {
      const due = [...callbacks.values()];
      callbacks.clear();
      act(() => due.forEach((cb) => cb(frameMs)));
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("useReplayClock", () => {
  it("opens paused at the clamped initial time with the default 60× speed", () => {
    const raf = installRaf();
    const { result } = renderHook(() =>
      useReplayClock({ ...BOUNDS, initialMs: BOUNDS.tStartMs - HOUR_MS }),
    );
    expect(result.current.tMs).toBe(BOUNDS.tStartMs);
    expect(result.current.playing).toBe(false);
    expect(result.current.speed).toBe(60);
    expect(raf.pending).toBe(0);
  });

  it("advances by speed × rAF gap, capping a long gap, and stops on pause", () => {
    const raf = installRaf();
    const { result } = renderHook(() => useReplayClock({ ...BOUNDS, initialMs: T0_MS }));

    act(() => result.current.play());
    raf.frame(1_000); // baseline frame
    expect(result.current.tMs).toBe(T0_MS);
    raf.frame(1_100);
    expect(result.current.tMs).toBe(T0_MS + 60 * 100);

    act(() => result.current.setSpeed(600));
    raf.frame(61_100); // tab was in the background for a minute
    expect(result.current.tMs).toBe(T0_MS + 6_000 + 600 * MAX_FRAME_WALL_MS);

    act(() => result.current.pause());
    expect(result.current.playing).toBe(false);
    expect(raf.pending).toBe(0);
  });

  it("auto-pauses at the end and restarts from the start on the next play", () => {
    const raf = installRaf();
    const { result } = renderHook(() =>
      useReplayClock({ ...BOUNDS, initialMs: BOUNDS.tEndMs - 1_000, initialSpeed: 10 }),
    );

    act(() => result.current.toggle());
    raf.frame(0);
    raf.frame(200);
    expect(result.current.tMs).toBe(BOUNDS.tEndMs);
    expect(result.current.playing).toBe(false);
    expect(raf.pending).toBe(0);

    act(() => result.current.play());
    expect(result.current.tMs).toBe(BOUNDS.tStartMs);
    expect(result.current.playing).toBe(true);
  });

  it("clamps seek and rejects an invalid speed", () => {
    installRaf();
    const { result } = renderHook(() => useReplayClock(BOUNDS));

    act(() => result.current.seek(BOUNDS.tEndMs + HOUR_MS));
    expect(result.current.tMs).toBe(BOUNDS.tEndMs);
    act(() => result.current.seek(T0_MS + HOUR_MS));
    expect(result.current.tMs).toBe(T0_MS + HOUR_MS);

    expect(() => result.current.setSpeed(120 as Speed)).toThrow(RangeError);
    expect(() => result.current.seek(Number.NaN)).toThrow(RangeError);
    expect(result.current.speed).toBe(60);
  });

  it("pauses and moves to the new initial time when the window changes", () => {
    const raf = installRaf();
    const next = { tStartMs: T0_MS + 48 * HOUR_MS, tEndMs: T0_MS + 54 * HOUR_MS };
    const { result, rerender } = renderHook((opts: UseReplayClockOptions) => useReplayClock(opts), {
      initialProps: { ...BOUNDS, initialMs: T0_MS + HOUR_MS },
    });

    act(() => result.current.play());
    expect(raf.pending).toBe(1);

    rerender({ ...next, initialMs: next.tStartMs + 2 * HOUR_MS });
    expect(result.current.tMs).toBe(next.tStartMs + 2 * HOUR_MS);
    expect(result.current.playing).toBe(false);
    expect(raf.pending).toBe(0);
  });

  it("cancels the pending frame on unmount", () => {
    const raf = installRaf();
    const { result, unmount } = renderHook(() => useReplayClock(BOUNDS));
    act(() => result.current.play());
    expect(raf.pending).toBe(1);
    unmount();
    expect(raf.pending).toBe(0);
  });
});
