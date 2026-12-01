import { describe, expect, it } from "vitest";

import {
  formatClockConversion,
  formatClockOffset,
  parseDatasetCredit,
  parseSourceText,
  stressSourceRows,
} from "./provenanceText";

describe("formatClockOffset / formatClockConversion", () => {
  it("writes the sign with a true minus and the conversion with the opposite sign", () => {
    expect(formatClockOffset(-5)).toBe("UTC\u22125 h");
    expect(formatClockConversion(-5)).toBe("t_UTC = t_local + 5 h");
    expect(formatClockOffset(5.5)).toBe("UTC+5.5 h");
    expect(formatClockConversion(5.5)).toBe("t_UTC = t_local \u2212 5.5 h");
    expect(formatClockOffset(-3.75)).toBe("UTC\u22123.75 h");
  });

  it("handles zero and non-finite offsets", () => {
    expect(formatClockOffset(0)).toBe("UTC±0 h");
    expect(formatClockOffset(-0)).toBe("UTC±0 h");
    expect(formatClockConversion(0)).toBe("t_UTC = t_local");
    expect(formatClockOffset(Number.NaN)).toBe("—");
  });
});

describe("parseSourceText", () => {
  it("splits citation, source key and verification level", () => {
    expect(parseSourceText("Paper (2026). [source key: paper_2026; verification: snippet]")).toEqual({
      citation: "Paper (2026).",
      sourceKey: "paper_2026",
      verification: "snippet",
    });
    expect(parseSourceText("Paper (2026). [source key: paper_2026]")).toEqual({
      citation: "Paper (2026).",
      sourceKey: "paper_2026",
      verification: null,
    });
  });

  it("keeps unrecognised text as the citation", () => {
    const text = "config/stress_state.yaml (source key not recorded)";
    expect(parseSourceText(text)).toEqual({ citation: text, sourceKey: null, verification: null });
  });
});

describe("parseDatasetCredit", () => {
  it("names the GDR submission, detects CC-BY and links only cited submissions", () => {
    expect(parseDatasetCredit("DOE GDR submission 1558: catalogue. CC-BY.")).toMatchObject({
      label: "GDR 1558",
      ccBy: true,
      url: "https://gdr.openei.org/submissions/1558",
    });
    expect(parseDatasetCredit("DOE GDR submission 1283: survey.")).toMatchObject({
      label: "GDR 1283",
      ccBy: false,
      url: null,
    });
    expect(parseDatasetCredit("Some other dataset")).toMatchObject({ label: null, url: null });
  });
});

describe("stressSourceRows", () => {
  it("puts known keys in display order and unknown keys after them, raw", () => {
    const rows = stressSourceRows({ zeta: "z", sv: "s", reference_depth: "d" });
    expect(rows.map((row) => [row.key, row.label, row.known])).toEqual([
      ["reference_depth", "Reference depth (TVD)", true],
      ["sv", "Vertical stress Sv gradient", true],
      ["zeta", "zeta", false],
    ]);
  });
});
