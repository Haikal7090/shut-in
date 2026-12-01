// Feature: shut-in-core, Property 7: Replay clock advances linearly with speed
//
// For any replay speed (1×–600×) and any sequence of wall-time steps, the replay clock advances by
// `speed × Δwall` and is monotonic non-decreasing in wall time.
//
// **Validates: Requirements 4.1**
//
// The design places the replay clock in the frontend, so this property uses fast-check instead of
// Hypothesis. The pure `advanceClock` is the core of the property; the last test checks that the
// `useReplayClock` hook keeps it when driven by (stubbed) animation frames.
import { act, renderHook } from "@testing-library/react";
import fc from "fast-check";
import { afterEach, describe, expect, it, vi } from "vitest";

import { advanceClock, type ClockBounds, MAX_FRAME_WALL_MS, SPEEDS, useReplayClock } from "./clock";

const NUM_RUNS = 200;
const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;
const YEAR_2022_START_MS = Date.UTC(2022, 0, 1);
const YEAR_2022_END_MS = Date.UTC(2023, 0, 1);

/** Wall-clock steps: up to 60 steps of up to 10 s (the hook caps a frame at 250 ms; the pure function does not). */
const MAX_STEPS = 60;
const MAX_STEP_WALL_MS = 10_000;
/** Largest data-time advance one generated step sequence can produce: 600 × 60 × 10 s = 100 h. */
const MAX_DATA_ADVANCE_MS = Math.max(...SPEEDS) * MAX_STEPS * MAX_STEP_WALL_MS;

const speedArb = fc.constantFrom(...SPEEDS);
const epochMs2022Arb = fc.integer({ min: YEAR_2022_START_MS, max: YEAR_2022_END_MS });

/** A valid wall-clock step in ms: whole frames and fractional rAF gaps. */
const wallStepArb = fc.oneof(
  fc.integer({ min: 0, max: MAX_STEP_WALL_MS }),
  fc.double({ min: 0, max: MAX_STEP_WALL_MS, noNaN: true }),
);
const wallStepsArb = fc.array(wallStepArb, { maxLength: MAX_STEPS });

/** Wall steps that must not move the clock: negative (down to −Infinity) or NaN. */
const invalidStepArb = fc.oneof(
  fc.double({ max: -Number.MIN_VALUE, noNaN: true }),
  fc.constant(Number.NaN),
);

function isInvalidStep(dWallMs: number): boolean {
  return Number.isNaN(dWallMs) || dWallMs < 0;
}

/** A replay window in 2022 plus a start time inside it, at least `minGapMs` before `tEndMs`. */
function windowWithStartArb(minGapMs: number, maxDurationMs: number) {
  return fc
    .record({
      tStartMs: epochMs2022Arb,
      durationMs: fc.integer({ min: minGapMs, max: maxDurationMs }),
    })
    .chain(({ tStartMs, durationMs }) =>
      fc.integer({ min: tStartMs, max: tStartMs + durationMs - minGapMs }).map((t0Ms) => ({
        bounds: { tStartMs, tEndMs: tStartMs + durationMs } satisfies ClockBounds,
        t0Ms,
      })),
    );
}

function sum(xs: readonly number[]): number {
  return xs.reduce((a, b) => a + b, 0);
}

/**
 * Floating-point allowance for folding `nSteps` additions at epoch-ms magnitude (~1.6e12 ms, where
 * one ulp is ~2.4e-4 ms): 4 ulp per addition. Integer inputs are exact, fractional ones are not.
 */
function foldTolMs(nSteps: number, ...magnitudesMs: number[]): number {
  return (nSteps + 1) * 4 * Number.EPSILON * Math.max(...magnitudesMs.map(Math.abs));
}

describe("Property 7: advanceClock", () => {
  it("advances by speed × Δwall per step and by speed × Σ wall steps overall when the window does not clamp", () => {
    fc.assert(
      fc.property(speedArb, epochMs2022Arb, wallStepsArb, (speed, t0Ms, stepsMs) => {
        const bounds = { tStartMs: t0Ms - HOUR_MS, tEndMs: t0Ms + MAX_DATA_ADVANCE_MS + HOUR_MS };
        let tMs = t0Ms;
        for (const dWallMs of stepsMs) {
          const nextMs = advanceClock(tMs, speed, dWallMs, bounds);
          expect(Math.abs(nextMs - tMs - speed * dWallMs)).toBeLessThanOrEqual(foldTolMs(0, nextMs));
          tMs = nextMs;
        }
        const expectedMs = t0Ms + speed * sum(stepsMs);
        expect(Math.abs(tMs - expectedMs)).toBeLessThanOrEqual(
          foldTolMs(stepsMs.length, t0Ms, expectedMs),
        );
      }),
      { numRuns: NUM_RUNS },
    );
  });

  it("never runs backwards and never leaves [tStartMs, tEndMs], whatever the wall step", () => {
    const anyWallStepArb = fc.oneof(wallStepArb, fc.double()); // fc.double() adds NaN, ±Infinity, -0
    fc.assert(
      fc.property(
        speedArb,
        windowWithStartArb(0, 12 * HOUR_MS),
        fc.array(anyWallStepArb, { maxLength: MAX_STEPS }),
        (speed, { bounds, t0Ms }, stepsMs) => {
          let tMs = t0Ms;
          for (const dWallMs of stepsMs) {
            const nextMs = advanceClock(tMs, speed, dWallMs, bounds);
            expect(nextMs).toBeGreaterThanOrEqual(tMs);
            expect(nextMs).toBeGreaterThanOrEqual(bounds.tStartMs);
            expect(nextMs).toBeLessThanOrEqual(bounds.tEndMs);
            tMs = nextMs;
          }
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });

  it("deviates from the linear value only by clamping to the window", () => {
    // Any start, inside or outside the window: one step is exactly the clamped linear value.
    const windowArb = fc
      .record({ tStartMs: epochMs2022Arb, durationMs: fc.integer({ min: 0, max: 12 * HOUR_MS }) })
      .map(({ tStartMs, durationMs }) => ({ tStartMs, tEndMs: tStartMs + durationMs }));
    fc.assert(
      fc.property(
        speedArb,
        windowArb,
        fc.integer({ min: -DAY_MS, max: DAY_MS + 12 * HOUR_MS }),
        wallStepArb,
        (speed, bounds, startOffsetMs, dWallMs) => {
          const t0Ms = bounds.tStartMs + startOffsetMs;
          const linearMs = t0Ms + speed * dWallMs;
          expect(advanceClock(t0Ms, speed, dWallMs, bounds)).toBe(
            Math.min(bounds.tEndMs, Math.max(bounds.tStartMs, linearMs)),
          );
        },
      ),
      { numRuns: NUM_RUNS },
    );

    // From a start inside the window, the whole fold is the linear value capped at tEndMs.
    fc.assert(
      fc.property(
        speedArb,
        windowWithStartArb(0, 12 * HOUR_MS),
        wallStepsArb,
        (speed, { bounds, t0Ms }, stepsMs) => {
          const tMs = stepsMs.reduce((t, d) => advanceClock(t, speed, d, bounds), t0Ms);
          const linearMs = t0Ms + speed * sum(stepsMs);
          expect(Math.abs(tMs - Math.min(bounds.tEndMs, linearMs))).toBeLessThanOrEqual(
            foldTolMs(stepsMs.length, t0Ms, linearMs),
          );
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });

  it("does not move for negative or NaN wall steps", () => {
    fc.assert(
      fc.property(
        speedArb,
        windowWithStartArb(0, 12 * HOUR_MS),
        fc.array(fc.oneof(wallStepArb, invalidStepArb), { maxLength: MAX_STEPS }),
        (speed, { bounds, t0Ms }, stepsMs) => {
          let tMs = t0Ms;
          for (const dWallMs of stepsMs) {
            const nextMs = advanceClock(tMs, speed, dWallMs, bounds);
            if (isInvalidStep(dWallMs)) {
              expect(nextMs).toBe(tMs);
            }
            tMs = nextMs;
          }
          // Dropping the invalid steps gives the same clock, exactly.
          const validStepsMs = stepsMs.filter((d) => !isInvalidStep(d));
          expect(tMs).toBe(validStepsMs.reduce((t, d) => advanceClock(t, speed, d, bounds), t0Ms));
        },
      ),
      { numRuns: NUM_RUNS },
    );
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

describe("Property 7: useReplayClock on animation frames", () => {
  it("advances by speed × Σ capped frame gaps, monotonically, and pauses at tEndMs", () => {
    fc.assert(
      fc.property(
        speedArb,
        windowWithStartArb(1, 2 * HOUR_MS),
        fc.array(fc.integer({ min: 0, max: 4 * MAX_FRAME_WALL_MS }), { maxLength: 15 }),
        (speed, { bounds, t0Ms }, gapsMs) => {
          const raf = installRaf();
          const { result, unmount } = renderHook(() =>
            useReplayClock({ ...bounds, initialMs: t0Ms, initialSpeed: speed }),
          );
          try {
            act(() => result.current.play());
            let frameMs = 1_000;
            raf.frame(frameMs); // the first frame only sets the baseline
            let wallMs = 0;
            for (const gapMs of gapsMs) {
              const beforeMs = result.current.tMs;
              frameMs += gapMs;
              raf.frame(frameMs);
              wallMs += Math.min(gapMs, MAX_FRAME_WALL_MS);
              // Integer inputs keep this exact.
              expect(result.current.tMs).toBe(Math.min(bounds.tEndMs, t0Ms + speed * wallMs));
              expect(result.current.tMs).toBeGreaterThanOrEqual(beforeMs);
            }
            expect(result.current.playing).toBe(result.current.tMs < bounds.tEndMs);
          } finally {
            unmount();
            vi.unstubAllGlobals();
          }
        },
      ),
      { numRuns: 100 },
    );
  });
});
