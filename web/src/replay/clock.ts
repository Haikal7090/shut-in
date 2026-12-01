/**
 * Replay clock (Requirement 4.1).
 *
 * The frontend owns the wall-clock timer and the replay speed; the core only answers "what is the
 * state at this UTC instant" (design.md, `shutin_core.replay`). Replay time is UTC epoch
 * milliseconds. Nothing in this module touches the network, so the replay never waits for an API
 * or LLM call (Requirement 9.4).
 */
import { useEffect, useMemo, useReducer } from "react";

/** Selectable replay speeds (Requirement 4.1): data-time milliseconds per wall-clock millisecond. */
export const SPEEDS = [1, 10, 60, 300, 600] as const;

export type Speed = (typeof SPEEDS)[number];

export const DEFAULT_SPEED: Speed = 60;

/**
 * Largest wall-clock step a single animation frame may contribute, in ms.
 *
 * Browsers stop firing `requestAnimationFrame` in background tabs. Without this cap the first frame
 * after the tab comes back would advance the replay by `speed × time away` (hours at 600×). With
 * it, one frame adds at most 250 ms of wall time, i.e. 150 s of data time at 600×.
 */
export const MAX_FRAME_WALL_MS = 250;

/** Inclusive replay window, UTC epoch milliseconds. */
export interface ClockBounds {
  readonly tStartMs: number;
  readonly tEndMs: number;
}

export function isSpeed(x: unknown): x is Speed {
  return typeof x === "number" && (SPEEDS as readonly number[]).includes(x);
}

function assertSpeed(speed: unknown): asserts speed is Speed {
  if (!isSpeed(speed)) {
    throw new RangeError(`replay speed must be one of ${SPEEDS.join(", ")}; got ${String(speed)}`);
  }
}

function assertBounds({ tStartMs, tEndMs }: ClockBounds): void {
  if (!Number.isFinite(tStartMs) || !Number.isFinite(tEndMs) || tStartMs > tEndMs) {
    throw new RangeError(
      `replay bounds must be finite with tStartMs <= tEndMs; got [${tStartMs}, ${tEndMs}]`,
    );
  }
}

function assertTime(tUtcMs: number): void {
  if (Number.isNaN(tUtcMs)) {
    throw new RangeError("replay time must be a number; got NaN");
  }
}

/** Clamp a UTC instant (epoch ms) into `[tStartMs, tEndMs]`. Throws `RangeError` on NaN or bad bounds. */
export function clampTime(tUtcMs: number, bounds: ClockBounds): number {
  assertBounds(bounds);
  assertTime(tUtcMs);
  return Math.min(Math.max(tUtcMs, bounds.tStartMs), bounds.tEndMs);
}

/**
 * Advance the replay clock by one wall-clock step. Pure.
 *
 * Returns `clamp(tUtcMs + speed × dWallMs)` within `bounds`, so data time moves linearly with
 * speed and never runs backwards (Property 7). A negative or NaN `dWallMs` counts as 0 (no
 * movement). Throws `RangeError` for a speed outside `SPEEDS`, a NaN `tUtcMs`, or bounds that are
 * not finite with `tStartMs <= tEndMs`.
 *
 * @param tUtcMs current replay time, UTC epoch ms
 * @param speed replay speed (1, 10, 60, 300 or 600)
 * @param dWallMs elapsed wall-clock time, ms
 * @param bounds replay window to clamp the result into
 */
export function advanceClock(
  tUtcMs: number,
  speed: Speed,
  dWallMs: number,
  bounds: ClockBounds,
): number {
  assertSpeed(speed);
  const stepWallMs = Number.isNaN(dWallMs) || dWallMs < 0 ? 0 : dWallMs;
  return clampTime(tUtcMs + speed * stepWallMs, bounds);
}

interface ClockState {
  readonly bounds: ClockBounds;
  readonly tMs: number;
  readonly speed: Speed;
  readonly playing: boolean;
}

type ClockAction =
  | { readonly type: "play" }
  | { readonly type: "pause" }
  | { readonly type: "toggle" }
  | { readonly type: "setSpeed"; readonly speed: Speed }
  | { readonly type: "seek"; readonly tMs: number }
  | { readonly type: "tick"; readonly dWallMs: number }
  | { readonly type: "reset"; readonly bounds: ClockBounds; readonly tMs: number };

function startPlaying(state: ClockState): ClockState {
  const { tStartMs, tEndMs } = state.bounds;
  if (state.playing || tStartMs === tEndMs) {
    return state;
  }
  // Like an HTML <video>: pressing play at the end restarts from the beginning.
  const tMs = state.tMs >= tEndMs ? tStartMs : state.tMs;
  return { ...state, tMs, playing: true };
}

function stopPlaying(state: ClockState): ClockState {
  return state.playing ? { ...state, playing: false } : state;
}

/** Inputs are validated before dispatch, so the reducer never throws. */
function clockReducer(state: ClockState, action: ClockAction): ClockState {
  switch (action.type) {
    case "play":
      return startPlaying(state);
    case "pause":
      return stopPlaying(state);
    case "toggle":
      return state.playing ? stopPlaying(state) : startPlaying(state);
    case "setSpeed":
      return action.speed === state.speed ? state : { ...state, speed: action.speed };
    case "seek": {
      const tMs = clampTime(action.tMs, state.bounds);
      return tMs === state.tMs ? state : { ...state, tMs };
    }
    case "tick": {
      if (!state.playing) {
        return state;
      }
      const tMs = advanceClock(state.tMs, state.speed, action.dWallMs, state.bounds);
      const playing = tMs < state.bounds.tEndMs; // auto-pause at the end of the window
      return tMs === state.tMs && playing ? state : { ...state, tMs, playing };
    }
    case "reset":
      return { ...state, bounds: action.bounds, tMs: action.tMs, playing: false };
    default: {
      const unhandled: never = action;
      return unhandled;
    }
  }
}

export interface UseReplayClockOptions extends ClockBounds {
  /** Opening replay time, UTC epoch ms (e.g. the bundle's demo start). Defaults to `tStartMs`; clamped. */
  readonly initialMs?: number;
  /** Opening speed. Defaults to 60×. */
  readonly initialSpeed?: Speed;
}

export interface ReplayClock {
  /** Current replay time, UTC epoch ms, always within `[tStartMs, tEndMs]`. */
  readonly tMs: number;
  readonly playing: boolean;
  readonly speed: Speed;
  /** Start advancing. At the end of the window this restarts from `tStartMs`. */
  play(): void;
  pause(): void;
  toggle(): void;
  /** Throws `RangeError` for a speed outside `SPEEDS`. */
  setSpeed(speed: Speed): void;
  /** Jump to a UTC instant (epoch ms), clamped to the window. Keeps playing if playing. Throws on NaN. */
  seek(tUtcMs: number): void;
}

interface InitArgs {
  readonly bounds: ClockBounds;
  readonly initialMs: number | undefined;
  readonly initialSpeed: Speed;
}

function initClockState({ bounds, initialMs, initialSpeed }: InitArgs): ClockState {
  assertSpeed(initialSpeed);
  return {
    bounds,
    tMs: clampTime(initialMs ?? bounds.tStartMs, bounds),
    speed: initialSpeed,
    playing: false,
  };
}

/**
 * React hook that drives the replay clock on `requestAnimationFrame`.
 *
 * - Opens paused at `initialMs` (Requirement 10.1 opens the app paused at the demo start).
 * - While playing, each frame advances data time by `speed × Δwall`, where `Δwall` is the gap
 *   between consecutive rAF timestamps capped at `MAX_FRAME_WALL_MS`. The first frame after
 *   `play()` only sets the baseline.
 * - Pauses itself when it reaches `tEndMs`.
 * - When `tStartMs` or `tEndMs` change (stage switch), it pauses and moves to `initialMs` clamped
 *   to the new window.
 * - React state updates once per frame. Heavy consumers (Plotly) should throttle their own redraws.
 *
 * Throws `RangeError` during render for invalid bounds, a NaN `initialMs`, or an unknown speed.
 */
export function useReplayClock({
  tStartMs,
  tEndMs,
  initialMs,
  initialSpeed = DEFAULT_SPEED,
}: UseReplayClockOptions): ReplayClock {
  const [state, dispatch] = useReducer(
    clockReducer,
    { bounds: { tStartMs, tEndMs }, initialMs, initialSpeed },
    initClockState,
  );

  if (state.bounds.tStartMs !== tStartMs || state.bounds.tEndMs !== tEndMs) {
    // Adjust state while rendering (not in an effect) so no frame renders the old stage's time
    // against the new stage's window.
    const bounds: ClockBounds = { tStartMs, tEndMs };
    dispatch({ type: "reset", bounds, tMs: clampTime(initialMs ?? tStartMs, bounds) });
  }

  const { playing } = state;
  useEffect(() => {
    if (!playing) {
      return undefined;
    }
    let rafId = 0;
    let lastFrameMs: number | null = null;
    const onFrame = (frameMs: number) => {
      if (lastFrameMs !== null) {
        dispatch({ type: "tick", dWallMs: Math.min(frameMs - lastFrameMs, MAX_FRAME_WALL_MS) });
      }
      lastFrameMs = frameMs;
      rafId = requestAnimationFrame(onFrame);
    };
    rafId = requestAnimationFrame(onFrame);
    return () => cancelAnimationFrame(rafId);
  }, [playing]);

  const controls = useMemo(
    () => ({
      play: () => dispatch({ type: "play" }),
      pause: () => dispatch({ type: "pause" }),
      toggle: () => dispatch({ type: "toggle" }),
      setSpeed: (speed: Speed) => {
        assertSpeed(speed);
        dispatch({ type: "setSpeed", speed });
      },
      seek: (tUtcMs: number) => {
        assertTime(tUtcMs);
        dispatch({ type: "seek", tMs: tUtcMs });
      },
    }),
    [],
  );

  return { tMs: state.tMs, playing: state.playing, speed: state.speed, ...controls };
}
