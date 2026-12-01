import { describe, expect, it } from "vitest";

import { DASH, fmtBearing, fmtFixed, fmtSigned, fmtUtcTime } from "./fmt";

describe("geomech formatters", () => {
  it("rounds with grouping and never writes -0", () => {
    expect(fmtFixed(6817.4, 0)).toBe("6,817");
    expect(fmtFixed(0.7524, 3)).toBe("0.752");
    expect(fmtFixed(-0.0004, 2)).toBe("0.00");
    expect(fmtFixed(Number.NaN, 2)).toBe(DASH);
  });

  it("signs values that do not round to zero", () => {
    expect(fmtSigned(3840.4, 0)).toBe("+3,840");
    expect(fmtSigned(-35.2, 0)).toBe("-35");
    expect(fmtSigned(0.2, 0)).toBe("0");
  });

  it("writes strike azimuths as quadrant bearings", () => {
    expect(fmtBearing(15)).toBe("N15°E");
    expect(fmtBearing(120)).toBe("S60°E");
    expect(fmtBearing(195)).toBe("S15°W");
    expect(fmtBearing(340)).toBe("N20°W");
    expect(fmtBearing(-20)).toBe("N20°W");
    expect(fmtBearing(359.7)).toBe("N0°E");
  });

  it("writes the UTC clock time of an epoch-ms instant", () => {
    expect(fmtUtcTime(Date.UTC(2022, 3, 21, 18, 16, 36))).toBe("18:16:36");
    expect(fmtUtcTime(Number.POSITIVE_INFINITY)).toBe(DASH);
  });
});
