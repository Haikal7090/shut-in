import { describe, expect, it } from "vitest";

import type { SeismicEvent, TelemetryFrame } from "../api/types";
import {
  frameIndexAt,
  isPostTelemetry,
  parseUtcMs,
  prepareEvents,
  prepareFrames,
  upperBound,
  visibleCount,
  visibleEvents,
} from "./visible";

const T0_MS = Date.UTC(2022, 3, 21, 16, 0, 0); // 2022-04-21T16:00:00Z
const iso = (ms: number) => new Date(ms).toISOString();

function event(originMs: number, id: string): SeismicEvent {
  return {
    cluster_id: null,
    depth_tvd_ft: 8_500,
    error_ft: null,
    location_method: id, // tags the event so tests can check order
    mw: 0.1,
    origin_utc: iso(originMs),
    quality: "verified",
    x_ft: 0,
    y_ft: 0,
  };
}

function frame(tMs: number): TelemetryFrame {
  return {
    p_line_psi: 4_000,
    p_treat_psi: 4_100,
    post_telemetry: false,
    q_slurry_bpm: 30,
    t_utc: iso(tMs),
    temp_f: null,
    v_inj_bbl: 0,
  };
}

const ids = (events: readonly SeismicEvent[]) => events.map((e) => e.location_method);

describe("parseUtcMs", () => {
  it("reads Z and offset times, truncating sub-millisecond digits", () => {
    expect(parseUtcMs("2022-04-21T16:00:00Z")).toBe(T0_MS);
    expect(parseUtcMs("2022-04-21T11:00:00-05:00")).toBe(T0_MS);
    expect(parseUtcMs("2022-04-21T16:00:00.123456Z")).toBe(T0_MS + 123);
    expect(parseUtcMs("2022-04-21T16:00:00.999999+00:00")).toBe(T0_MS + 999);
  });

  it("rejects naive and unparseable times", () => {
    expect(() => parseUtcMs("2022-04-21T16:00:00")).toThrow(RangeError);
    expect(() => parseUtcMs("not a time Z")).toThrow(RangeError);
  });
});

describe("upperBound", () => {
  const sorted = Float64Array.from([10, 20, 20, 20, 30]);

  it("counts entries <= t", () => {
    expect(upperBound(new Float64Array(0), 5)).toBe(0); // empty
    expect(upperBound(sorted, 9)).toBe(0); // before first
    expect(upperBound(sorted, 10)).toBe(1); // exactly at the first
    expect(upperBound(sorted, 20)).toBe(4); // ties all included
    expect(upperBound(sorted, 25)).toBe(4);
    expect(upperBound(sorted, 30)).toBe(5);
    expect(upperBound(sorted, 1e15)).toBe(5); // after last
  });

  it("treats NaN as before everything", () => {
    expect(upperBound(sorted, Number.NaN)).toBe(0);
  });
});

describe("prepareEvents and visible lookups", () => {
  it("reuses an already sorted input", () => {
    const events = [event(T0_MS, "a"), event(T0_MS + 1_000, "b")];
    const prepared = prepareEvents(events);
    expect(prepared.events).toBe(events);
    expect(Array.from(prepared.originMs)).toEqual([T0_MS, T0_MS + 1_000]);
  });

  it("sorts an unsorted input stably without mutating it", () => {
    const events = [
      event(T0_MS + 2_000, "late"),
      event(T0_MS, "tie-1"),
      event(T0_MS + 1_000, "mid"),
      event(T0_MS, "tie-2"),
    ];
    const before = ids(events);
    const prepared = prepareEvents(events);
    expect(ids(prepared.events)).toEqual(["tie-1", "tie-2", "mid", "late"]);
    expect(Array.from(prepared.originMs)).toEqual([T0_MS, T0_MS, T0_MS + 1_000, T0_MS + 2_000]);
    expect(ids(events)).toEqual(before);
  });

  it("shows exactly the events with origin <= t", () => {
    const prepared = prepareEvents([
      event(T0_MS, "a"),
      event(T0_MS + 1_000, "b1"),
      event(T0_MS + 1_000, "b2"),
      event(T0_MS + 5_000, "c"),
    ]);
    expect(visibleCount(prepared, T0_MS - 1)).toBe(0);
    expect(ids(visibleEvents(prepared, T0_MS))).toEqual(["a"]);
    expect(ids(visibleEvents(prepared, T0_MS + 1_000))).toEqual(["a", "b1", "b2"]);
    expect(ids(visibleEvents(prepared, T0_MS + 4_999))).toEqual(["a", "b1", "b2"]);
    expect(visibleCount(prepared, T0_MS + 60_000)).toBe(4);
    expect(visibleEvents(prepareEvents([]), T0_MS)).toEqual([]);
  });

  it("rejects an event time without a timezone", () => {
    const bad = { ...event(T0_MS, "x"), origin_utc: "2022-04-21T16:00:00" };
    expect(() => prepareEvents([bad])).toThrow(RangeError);
  });
});

describe("prepareFrames, frameIndexAt and isPostTelemetry", () => {
  const prepared = prepareFrames([frame(T0_MS + 2_000), frame(T0_MS), frame(T0_MS + 1_000)]);

  it("sorts frames and finds the last frame at or before t", () => {
    expect(prepared.frames.map((f) => f.t_utc)).toEqual([
      iso(T0_MS),
      iso(T0_MS + 1_000),
      iso(T0_MS + 2_000),
    ]);
    expect(frameIndexAt(prepared, T0_MS - 1)).toBe(-1);
    expect(frameIndexAt(prepared, T0_MS)).toBe(0);
    expect(frameIndexAt(prepared, T0_MS + 1_500)).toBe(1);
    expect(frameIndexAt(prepared, T0_MS + 9_000)).toBe(2);
  });

  it("flags times after the last frame as post-telemetry", () => {
    expect(isPostTelemetry(prepared, T0_MS + 2_000)).toBe(false);
    expect(isPostTelemetry(prepared, T0_MS + 2_001)).toBe(true);
    expect(isPostTelemetry(prepareFrames([]), T0_MS)).toBe(true);
    expect(frameIndexAt(prepareFrames([]), T0_MS)).toBe(-1);
  });
});
