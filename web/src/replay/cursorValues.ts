/**
 * Telemetry values at the replay cursor for the left-column metric cards (Requirements 4.2,
 * 4.4, 4.6a).
 *
 * Two sources, both computed by `shutin_core` and served by the API:
 *
 * - **Server replay state** (`GET /replay/state`, 1 s telemetry). Authoritative. Used whenever it
 *   describes exactly the instant on screen, which is the case once the replay is paused: the
 *   poll that follows a pause or a scrub asks for that instant.
 * - **Stage bundle** (`GET /stages/{stage}/bundle`, downsampled telemetry). Used while the clock
 *   moves (playing or dragging the scrubber), because the server state always trails a moving
 *   clock by one poll. The bundle frame at the cursor is the last frame with `t <= tMs`
 *   (`frameIndexAt`); the source names that frame's time. Past the end of the `.FPA` recording the
 *   bundle path follows Requirement 4.6a exactly as the core does: rate `0`, pressures missing
 *   (`null`), cumulative volume held at the last recorded frame.
 *
 * The cards therefore never hold a value from another instant without saying so: each value set
 * carries its source and the time it describes. Pure: no React, no network.
 */
import type { ReplayState, TelemetryFrame } from "../api/types";
import { formatUtc } from "../util/format";
import { frameIndexAt, isPostTelemetry, parseUtcMs, type PreparedFrames } from "./visible";

export type CursorSourceKind = "server" | "bundle" | "none";

export interface CursorValues {
  /** Treating pressure, psi; `null` when missing (post-telemetry, gap, or no frame). */
  readonly pTreatPsi: number | null;
  /** Slurry rate, bpm; `null` only when there is no frame at all. */
  readonly qSlurryBpm: number | null;
  /** Cumulative injected volume, bbl; `null` only when there is no frame at all. */
  readonly vInjBbl: number | null;
  /** The cursor is after the end of the `.FPA` recording. */
  readonly postTelemetry: boolean;
  readonly sourceKind: CursorSourceKind;
  /** Plain-language provenance for the card tooltips. */
  readonly source: string;
}

/**
 * True when `replayState` describes the instant `tMs` (to the millisecond the client sends).
 * Its `t_utc` is the query time, not the frame time (`shutin_core.replay.state_at`).
 */
export function isReplayStateAt(replayState: ReplayState | null, tMs: number): boolean {
  if (replayState === null || !Number.isFinite(tMs)) return false;
  try {
    return Math.abs(parseUtcMs(replayState.t_utc) - tMs) < 1;
  } catch {
    return false;
  }
}

function fromFrame(frame: TelemetryFrame): Pick<CursorValues, "pTreatPsi" | "qSlurryBpm" | "vInjBbl"> {
  return { pTreatPsi: frame.p_treat_psi, qSlurryBpm: frame.q_slurry_bpm, vInjBbl: frame.v_inj_bbl };
}

/**
 * Values to show at `tMs`: the server state when it is for `tMs`, else the bundle frame at the
 * cursor (see the module comment).
 */
export function cursorValues(
  frames: PreparedFrames,
  replayState: ReplayState | null,
  tMs: number,
  stage: number,
): CursorValues {
  if (replayState !== null && isReplayStateAt(replayState, tMs)) {
    return {
      ...fromFrame(replayState.frame),
      postTelemetry: replayState.post_telemetry,
      sourceKind: "server",
      source: `GET /replay/state (shutin_core.replay, 1 s telemetry) @ ${formatUtc(replayState.t_utc)}`,
    };
  }

  const bundleSource = `GET /stages/${stage}/bundle (downsampled telemetry)`;
  const n = frames.frames.length;
  if (n === 0) {
    return {
      pTreatPsi: null,
      qSlurryBpm: null,
      vInjBbl: null,
      postTelemetry: true,
      sourceKind: "none",
      source: `${bundleSource}: no telemetry in this stage`,
    };
  }
  if (isPostTelemetry(frames, tMs)) {
    const last = frames.frames[n - 1];
    return {
      pTreatPsi: null,
      qSlurryBpm: 0,
      vInjBbl: last.v_inj_bbl,
      postTelemetry: true,
      sourceKind: "bundle",
      source: `${bundleSource}, after the .FPA recording ended @ ${formatUtc(last.t_utc)}`,
    };
  }
  const i = frameIndexAt(frames, tMs);
  if (i < 0) {
    return {
      pTreatPsi: null,
      qSlurryBpm: null,
      vInjBbl: null,
      postTelemetry: false,
      sourceKind: "none",
      source: `${bundleSource}: replay time is before the first frame`,
    };
  }
  const frame = frames.frames[i];
  return {
    ...fromFrame(frame),
    postTelemetry: frame.post_telemetry,
    sourceKind: "bundle",
    source: `${bundleSource}, frame @ ${formatUtc(frame.t_utc)}`,
  };
}
