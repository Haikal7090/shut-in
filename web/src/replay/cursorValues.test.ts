import { describe, expect, it } from "vitest";

import type { ReplayState, TelemetryFrame } from "../api/types";
import { cursorValues, isReplayStateAt } from "./cursorValues";
import { prepareFrames } from "./visible";

const T0 = Date.parse("2022-04-21T16:00:00Z");
const MIN = 60_000;

function frame(minutes: number, pTreatPsi: number | null, qSlurryBpm: number, vInjBbl: number): TelemetryFrame {
  return {
    t_utc: new Date(T0 + minutes * MIN).toISOString(),
    p_treat_psi: pTreatPsi,
    p_line_psi: pTreatPsi,
    q_slurry_bpm: qSlurryBpm,
    v_inj_bbl: vInjBbl,
    temp_f: null,
    post_telemetry: false,
  };
}

const FRAMES = prepareFrames([frame(0, 5000, 20, 0), frame(10, 6000, 30, 250), frame(20, 4000, 0, 500)]);

function serverState(tMs: number): ReplayState {
  const tUtc = new Date(tMs).toISOString();
  return {
    t_utc: tUtc,
    frame: { ...frame(0, 6111, 31.5, 260), t_utc: tUtc },
    traffic_light: {
      level: "green",
      thresholds: { yellow_mw: 0.5, red_mw: 1, window_minutes: 30, include_low_confidence: true },
      triggering_event_utc: null,
      triggering_tier: null,
      window_mw_max: null,
    },
    recent_events: [],
    n_visible: 0,
    post_telemetry: false,
  };
}

describe("cursorValues", () => {
  it("uses the server replay state when it describes the instant on screen", () => {
    const tMs = T0 + 12 * MIN + 0.4; // fractional ms: the client sends whole milliseconds
    const state = serverState(Math.floor(tMs));
    expect(isReplayStateAt(state, tMs)).toBe(true);
    const values = cursorValues(FRAMES, state, tMs, 3);
    expect(values).toMatchObject({ pTreatPsi: 6111, qSlurryBpm: 31.5, vInjBbl: 260, sourceKind: "server" });
    expect(values.source).toContain("GET /replay/state");
    expect(values.source).toContain("16:12:00 UTC");
  });

  it("uses the bundle frame at the cursor while the server state is for another instant", () => {
    const tMs = T0 + 15 * MIN;
    const stale = serverState(T0 + 12 * MIN);
    expect(isReplayStateAt(stale, tMs)).toBe(false);
    const values = cursorValues(FRAMES, stale, tMs, 3);
    expect(values).toMatchObject({ pTreatPsi: 6000, qSlurryBpm: 30, vInjBbl: 250, sourceKind: "bundle" });
    expect(values.source).toContain("/stages/3/bundle");
    expect(values.source).toContain("16:10:00 UTC");
  });

  it("after the .FPA recording ends: pressure missing, rate 0, volume held", () => {
    const values = cursorValues(FRAMES, null, T0 + 21 * MIN, 3);
    expect(values).toMatchObject({
      pTreatPsi: null,
      qSlurryBpm: 0,
      vInjBbl: 500,
      postTelemetry: true,
      sourceKind: "bundle",
    });
  });
});
