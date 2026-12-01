import { describe, expect, it } from "vitest";

import {
  MISSING_VALUE,
  formatBbl,
  formatBpm,
  formatDelta,
  formatMw,
  formatNumber,
  formatPsi,
  formatUtc,
} from "./format";

describe("formatNumber", () => {
  it("uses fixed decimals and thousands separators", () => {
    expect(formatNumber(6817.4, 0)).toBe("6,817");
    expect(formatNumber(36.42, 1)).toBe("36.4");
    expect(formatNumber(1.2, 2)).toBe("1.20");
    expect(formatNumber(1234567.891, 2)).toBe("1,234,567.89");
    expect(formatNumber(-3800, 0)).toBe("-3,800");
  });

  it("renders missing and non-finite values as the placeholder", () => {
    for (const value of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      expect(formatNumber(value, 1)).toBe(MISSING_VALUE);
    }
  });

  it("never renders negative zero", () => {
    expect(formatNumber(-0, 0)).toBe("0");
    expect(formatNumber(-0.004, 2)).toBe("0.00");
  });

  it("rejects invalid decimals", () => {
    expect(() => formatNumber(1, -1)).toThrow(RangeError);
    expect(() => formatNumber(1, 1.5)).toThrow(RangeError);
  });
});

describe("formatDelta", () => {
  it("shows an explicit sign, and none for zero", () => {
    expect(formatDelta(1234, 0)).toBe("+1,234");
    expect(formatDelta(-3.46, 1)).toBe("-3.5");
    expect(formatDelta(0.04, 1)).toBe("0.0");
    expect(formatDelta(-0.04, 1)).toBe("0.0");
    expect(formatDelta(null, 1)).toBe(MISSING_VALUE);
  });
});

describe("unit formatters", () => {
  it("put the field unit next to the value", () => {
    expect(formatPsi(6817)).toBe("6,817 psi");
    expect(formatBpm(36.4)).toBe("36.4 bpm");
    expect(formatBbl(4261)).toBe("4,261 bbl");
    expect(formatMw(1.26)).toBe("Mw 1.26");
    expect(formatPsi(7229.6, 1)).toBe("7,229.6 psi");
  });

  it("drop the unit when the value is missing", () => {
    expect(formatPsi(null)).toBe(MISSING_VALUE);
    expect(formatBpm(undefined)).toBe(MISSING_VALUE);
    expect(formatBbl(Number.NaN)).toBe(MISSING_VALUE);
    expect(formatMw(null)).toBe(MISSING_VALUE);
  });
});

describe("formatUtc", () => {
  it("formats epoch ms and ISO strings with a timezone as HH:MM:SS UTC", () => {
    expect(formatUtc(Date.UTC(2022, 3, 21, 18, 16, 36, 999))).toBe("18:16:36 UTC");
    expect(formatUtc("2022-04-21T18:16:36.123456Z")).toBe("18:16:36 UTC");
    expect(formatUtc("2022-04-21T13:16:36-05:00")).toBe("18:16:36 UTC");
    expect(formatUtc(Date.UTC(2022, 3, 21, 0, 0, 5))).toBe("00:00:05 UTC");
  });

  it("refuses to guess: missing, invalid or timezone-less input gives the placeholder", () => {
    expect(formatUtc(null)).toBe(MISSING_VALUE);
    expect(formatUtc(Number.NaN)).toBe(MISSING_VALUE);
    expect(formatUtc("not a time")).toBe(MISSING_VALUE);
    expect(formatUtc("2022-04-21T18:16:36")).toBe(MISSING_VALUE);
    expect(formatUtc(9e15)).toBe(MISSING_VALUE);
  });
});
