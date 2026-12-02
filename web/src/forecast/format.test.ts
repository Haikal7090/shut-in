import { describe, expect, it } from "vitest";

import { formatCount, formatPercent, formatSig } from "./format";

describe("forecast display formatting", () => {
  it("keeps significant figures so tiny expected counts never read as 0", () => {
    expect(formatCount(0)).toBe("0");
    expect(formatCount(1234.4)).toBe("1,234");
    expect(formatCount(12.345)).toBe("12.3");
    expect(formatCount(0.04237)).toBe("0.042");
    expect(formatCount(0.0012)).toBe("0.0012");
    expect(formatCount(0.0000423)).toBe("4.2 × 10⁻⁵");
    expect(formatCount(0.0001)).toBe("1 × 10⁻⁴");
    expect(formatCount(null)).toBe("—");
    expect(formatCount(Number.NaN)).toBe("—");
  });

  it("writes probabilities as percentages with a saturation cap", () => {
    expect(formatPercent(0)).toBe("0");
    expect(formatPercent(1)).toBe("> 99.9");
    expect(formatPercent(0.9996)).toBe("> 99.9");
    expect(formatPercent(0.2554)).toBe("25.5");
    expect(formatPercent(0.0321)).toBe("3.2");
    expect(formatPercent(0.00045)).toBe("0.045");
    expect(formatPercent(1.2e-7)).toBe("1.2 × 10⁻⁵");
    expect(formatPercent(undefined)).toBe("—");
  });

  it("rejects an invalid significant-figure count", () => {
    expect(() => formatSig(1, 0)).toThrow(RangeError);
    expect(formatSig(-0.5, 2)).toBe("-0.5");
  });
});
