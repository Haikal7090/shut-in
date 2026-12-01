import { describe, expect, it } from "vitest";

import type { QualityTier, SeismicEvent } from "../api/types";
import { prepareEvents } from "../replay/visible";
import {
  BIN_WIDTHS_MIN,
  binEventRate,
  binRangeLabel,
  chooseBinWidthMs,
  formatBinWidth,
} from "./eventRate";

const MIN = 60_000;
const HOUR = 60 * MIN;
const T0_MS = Date.UTC(2022, 3, 21, 16, 0, 0); // 2022-04-21T16:00:00Z, a multiple of 5 min

function event(originMs: number, quality: QualityTier = "verified"): SeismicEvent {
  return {
    cluster_id: null,
    depth_tvd_ft: 8_500,
    error_ft: null,
    location_method: "test",
    mw: 0.1,
    origin_utc: new Date(originMs).toISOString(),
    quality,
    x_ft: 0,
    y_ft: 0,
  };
}

describe("chooseBinWidthMs", () => {
  it("picks clock-friendly widths that keep about 150 bins in view", () => {
    expect(chooseBinWidthMs(9 * HOUR)).toBe(5 * MIN); // Stage 3 focus view
    expect(chooseBinWidthMs(75 * HOUR)).toBe(30 * MIN); // Stage 3 full window
    expect(chooseBinWidthMs(2 * HOUR)).toBe(1 * MIN);
    expect(chooseBinWidthMs(150 * 5 * MIN)).toBe(5 * MIN); // exactly 150 bins
    expect(chooseBinWidthMs(150 * 5 * MIN + 1)).toBe(10 * MIN);
  });

  it("falls back to the extremes for degenerate and huge spans", () => {
    expect(chooseBinWidthMs(0)).toBe(BIN_WIDTHS_MIN[0] * MIN);
    expect(chooseBinWidthMs(Number.NaN)).toBe(BIN_WIDTHS_MIN[0] * MIN);
    expect(chooseBinWidthMs(10_000 * 24 * HOUR)).toBe(24 * HOUR);
  });
});

describe("binEventRate", () => {
  it("counts each tier per half-open bin aligned to UTC multiples of the width", () => {
    const w = 5 * MIN;
    const prepared = prepareEvents([
      event(T0_MS), // first bin, on its left edge
      event(T0_MS + w - 1, "low_confidence"), // still the first bin
      event(T0_MS + w), // second bin, on its left edge
      event(T0_MS + 2 * w + 30_000, "low_confidence"),
      event(T0_MS + 2 * w + 60_000, "low_confidence"),
    ]);

    const hist = binEventRate(prepared, T0_MS + 2 * MIN, T0_MS + 3 * w - 1, w);

    // The window starts at 16:02, so the first edge is 16:00 and the 16:00:00 event is outside it.
    expect(hist.binStartMs).toEqual([T0_MS, T0_MS + w, T0_MS + 2 * w]);
    expect(hist.binStartMs.every((edge) => edge % w === 0)).toBe(true);
    expect(hist.verified).toEqual([0, 1, 0]);
    expect(hist.lowConfidence).toEqual([1, 0, 2]);
    expect(hist.nCounted).toBe(4);
    expect(hist.binWidthMs).toBe(w);
  });

  it("puts an event at the window end in the last bin and skips tiers outside events_3d", () => {
    const w = 10 * MIN;
    const t1 = T0_MS + 2 * w; // exactly on an edge
    const prepared = prepareEvents([
      event(t1),
      event(T0_MS + MIN, "unlocated"),
      event(T0_MS + MIN, "check_shot"),
    ]);

    const hist = binEventRate(prepared, T0_MS, t1, w);

    expect(hist.binStartMs).toHaveLength(3);
    expect(hist.verified).toEqual([0, 0, 1]);
    expect(hist.lowConfidence).toEqual([0, 0, 0]);
    expect(hist.nCounted).toBe(1);
  });

  it("returns one empty bin for an empty catalogue", () => {
    const hist = binEventRate(prepareEvents([]), T0_MS, T0_MS, MIN);
    expect(hist.binStartMs).toEqual([T0_MS]);
    expect(hist.verified).toEqual([0]);
    expect(hist.nCounted).toBe(0);
  });

  it("rejects invalid windows and widths", () => {
    const prepared = prepareEvents([]);
    expect(() => binEventRate(prepared, T0_MS + 1, T0_MS, MIN)).toThrow(RangeError);
    expect(() => binEventRate(prepared, Number.NaN, T0_MS, MIN)).toThrow(RangeError);
    expect(() => binEventRate(prepared, T0_MS, T0_MS + HOUR, 0)).toThrow(RangeError);
    expect(() => binEventRate(prepared, T0_MS, T0_MS + 1_000 * HOUR, 1)).toThrow(RangeError);
  });
});

describe("labels", () => {
  it("formats bin widths and UTC bin ranges", () => {
    expect(formatBinWidth(5 * MIN)).toBe("5 min");
    expect(formatBinWidth(30 * MIN)).toBe("30 min");
    expect(formatBinWidth(2 * HOUR)).toBe("2 h");
    expect(binRangeLabel(T0_MS + 5 * MIN, 5 * MIN)).toBe("16:05–16:10 UTC");
  });
});
