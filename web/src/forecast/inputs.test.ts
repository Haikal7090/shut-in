import { describe, expect, it } from "vitest";

import openapiText from "../../openapi.json?raw";

import {
  DEFAULT_FORECAST_INPUTS,
  FORECAST_BOUNDS,
  checkDraft,
  draftFromInputs,
  parseMagnitudes,
  parseRate,
  parseVolume,
} from "./inputs";

interface NumberSchema {
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
}

const spec = JSON.parse(openapiText) as {
  components: {
    schemas: {
      ForecastRequest: {
        properties: {
          v_add_bbl: NumberSchema;
          rate_bpm: NumberSchema;
          m_values: { anyOf: Array<{ type: string; items?: NumberSchema; maxItems?: number; minItems?: number }> };
        };
      };
    };
  };
};

describe("forecast inputs", () => {
  it("mirrors the ForecastRequest bounds of openapi.json", () => {
    const props = spec.components.schemas.ForecastRequest.properties;
    expect(props.v_add_bbl).toMatchObject({
      minimum: FORECAST_BOUNDS.vAddBbl.min,
      maximum: FORECAST_BOUNDS.vAddBbl.max,
    });
    expect(props.rate_bpm).toMatchObject({
      exclusiveMinimum: FORECAST_BOUNDS.rateBpm.exclusiveMin,
      maximum: FORECAST_BOUNDS.rateBpm.max,
    });
    const list = props.m_values.anyOf.find((s) => s.type === "array");
    expect(list).toMatchObject({
      minItems: 1,
      maxItems: FORECAST_BOUNDS.maxMValues,
      items: { minimum: FORECAST_BOUNDS.mw.min, maximum: FORECAST_BOUNDS.mw.max },
    });
  });

  it("parses valid fields and rejects out-of-range or malformed ones", () => {
    expect(parseVolume("0")).toEqual({ ok: true, value: 0 });
    expect(parseVolume("50001").ok).toBe(false);
    expect(parseVolume("").ok).toBe(false);
    expect(parseRate("0").ok).toBe(false);
    expect(parseRate("120")).toEqual({ ok: true, value: 120 });
    expect(parseMagnitudes("0.5, 1  1.5;2")).toEqual({ ok: true, value: [0.5, 1, 1.5, 2] });
    expect(parseMagnitudes("\u22123, 4")).toEqual({ ok: true, value: [-3, 4] });
    expect(parseMagnitudes("4.5").ok).toBe(false);
    expect(parseMagnitudes("1, x").ok).toBe(false);
    expect(parseMagnitudes("1 2 3 4 5 6 7 8 9 10 11").ok).toBe(false);
  });

  it("round-trips the defaults and ignores the magnitude text while the core defaults are on", () => {
    expect(checkDraft(draftFromInputs(DEFAULT_FORECAST_INPUTS)).inputs).toEqual(DEFAULT_FORECAST_INPUTS);
    const draft = { ...draftFromInputs(DEFAULT_FORECAST_INPUTS), magnitudes: "not a number" };
    expect(checkDraft(draft).errors.magnitudes).toBeNull();
    expect(checkDraft({ ...draft, useDefaultM: false }).inputs).toBeNull();
  });
});
