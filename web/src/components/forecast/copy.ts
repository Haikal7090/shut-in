/**
 * Fixed copy of the FORECAST panel (product.md "Honesty rules"). No numbers: every value the panel
 * shows comes from the `POST /forecast` result.
 */
import type { ForecastResult } from "../../api/types";

/** Always visible at the top of the panel. */
export const FORECAST_HONESTY_TEXT =
  "Model estimate (seismogenic index + Gutenberg–Richter, Omori after shut-in), computed by " +
  "shutin_core from data up to the replay clock. Not a regulatory forecast.";

/** Explanation of a seismogenic-index status without rows. */
export const FORECAST_STATUS_TEXT: Readonly<Record<Exclude<ForecastResult["status"], "ok">, string>> = {
  insufficient_events:
    "Too few events with a magnitude have been recorded up to the replay clock to estimate the " +
    "b-value, so Σ and the expected counts are not computed. Move the replay clock later, once " +
    "more events have been recorded.",
  no_injected_volume:
    "No fluid had been injected by the replay clock, so the seismogenic index (events per " +
    "injected volume) is undefined. Move the replay clock past the start of pumping.",
};

/** Explanation of an Omori status without a fitted decay. */
export const OMORI_STATUS_TEXT: Readonly<Record<Exclude<ForecastResult["omori_status"], "ok">, string>> = {
  no_shut_in_yet:
    "The pumps are running at the replay clock (or have not started), so there is no " +
    "post-shut-in decay to fit yet. Move the replay clock past shut-in.",
  insufficient_data:
    "Shut-in has passed, but too few events at or above Mc have been recorded since then to fit " +
    "an Omori decay. Move the replay clock later.",
};

/** Labels of the request fields named in a 422 `ErrorBody.fields[].field` (`body.v_add_bbl`). */
export const REQUEST_FIELD_LABEL: Readonly<Record<string, string>> = {
  v_add_bbl: "Added volume",
  rate_bpm: "Pump rate",
  m_values: "Magnitude thresholds",
  t_utc: "Replay clock",
  stage: "Stage",
};

/** "Added volume" for `body.v_add_bbl`, "Magnitude thresholds" for `body.m_values.2`. */
export function requestFieldLabel(field: string): string {
  const parts = field.split(".");
  const name = parts[0] === "body" ? parts[1] : parts[0];
  return name !== undefined && Object.hasOwn(REQUEST_FIELD_LABEL, name) ? REQUEST_FIELD_LABEL[name] : field;
}
