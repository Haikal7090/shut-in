import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { Config, Data, Layout, LayoutUpdate, Shape } from "plotly.js-dist-min";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, type ForecastInput, type RequestOptions } from "../api/client";
import type { ForecastResult } from "../api/types";
import type { ForecastClient } from "../forecast/useForecast";
import { ForecastPanel, type ForecastPanelProps } from "./ForecastPanel";
import { FORECAST_HONESTY_TEXT, FORECAST_STATUS_TEXT, OMORI_STATUS_TEXT } from "./forecast/copy";

// Plotly needs WebGL and does not run in jsdom: record the calls instead.
const plotly = vi.hoisted(() => ({
  react: vi.fn<
    (el: HTMLElement, data: Data[], layout?: Partial<Layout>, config?: Partial<Config>) => Promise<HTMLElement>
  >((el) => Promise.resolve(el)),
  relayout: vi.fn<(el: HTMLElement, update: LayoutUpdate) => Promise<HTMLElement>>((el) => Promise.resolve(el)),
  purge: vi.fn<(el: HTMLElement) => void>(),
  Plots: { resize: vi.fn<(el: HTMLElement) => void>() },
}));
vi.mock("plotly.js-dist-min", () => ({ default: plotly }));

const T_CLOCK_MS = Date.UTC(2022, 3, 21, 18, 21, 0);
const EVENT_SELECTION =
  "every non-check-shot event with a magnitude, all location tiers: low-confidence (Boot msmx) " +
  "events are included and their magnitudes are approximate";

function okResult(patch: Partial<ForecastResult> = {}): ForecastResult {
  return {
    status: "ok",
    t_utc: "2022-04-21T18:21:00Z",
    stage: 3,
    sigma: -0.4321,
    b: 1.234,
    mc: -0.85,
    n_ge_mc: 1_234,
    rows: [
      { m: 0.5, expected_n_ge_m: 2.346, prob_m_ge: 0.9043 },
      { m: 1, expected_n_ge_m: 0.04237, prob_m_ge: 0.0415 },
      { m: 2, expected_n_ge_m: 0.0000423, prob_m_ge: 0.0000423 },
    ],
    v_inj_bbl_to_clock: 3_456,
    v_add_bbl: 500,
    rate_bpm: 30,
    duration_min: 16.67,
    omori_status: "ok",
    omori_params: { k: 123.4, c: 0.0567, p: 1.08 },
    omori_rate_now_per_h: 45.6,
    omori_expected_remaining: 321.9,
    omori_horizon_h: 24,
    omori_curve: [
      { t_h_since_shut_in: 0, rate_per_h: 1_000 },
      { t_h_since_shut_in: 2.1, rate_per_h: 45.6 },
      { t_h_since_shut_in: 26.1, rate_per_h: 3 },
    ],
    shut_in_utc: "2022-04-21T16:15:00Z",
    omori_t_now_h: 2.1,
    parameters_used: { v_add_bbl: 500, rate_bpm: 30, sigma: -0.4321, omori_k: 123.4 },
    sources: {
      sigma: "shutin_core.forecast.seismogenic_index (domain-physics.md)",
      b: "shutin_core.seismic_stats.b_value_aki_utsu (Aki-Utsu MLE)",
      event_selection: EVENT_SELECTION,
      shut_in: "shut-in as known at t_utc, from telemetry frames at or before t_utc only",
      telemetry_dataset: "DOE GDR submission 1379: pumping telemetry. CC-BY.",
    },
    ...patch,
  };
}

function stubClient(impl: (input: ForecastInput, options?: RequestOptions) => Promise<ForecastResult>) {
  const postForecast = vi.fn(impl);
  const client: ForecastClient = { postForecast };
  return { client, postForecast };
}

function renderPanel(client: ForecastClient, props: Partial<ForecastPanelProps> = {}) {
  const all: ForecastPanelProps = { stage: 3, tMs: T_CLOCK_MS, playing: false, client, debounceMs: 10, ...props };
  const view = render(<ForecastPanel {...all} />);
  return { ...view, rerenderPanel: (patch: Partial<ForecastPanelProps>) => view.rerender(<ForecastPanel {...all} {...patch} />) };
}

function cell(row: HTMLElement, role: "expected-n" | "prob"): HTMLElement {
  const el = row.querySelector<HTMLElement>(`[data-role="${role}"]`);
  if (el === null) throw new Error(`no ${role} cell`);
  return el;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ForecastPanel", () => {
  it("shows Σ, b, the rows with their formatting, the scenario and the honesty copy, all from the result", async () => {
    const { client, postForecast } = stubClient(() => Promise.resolve(okResult()));
    const { rerenderPanel } = renderPanel(client);

    const table = await screen.findByRole("table");
    expect(postForecast).toHaveBeenCalledWith(
      { stage: 3, t_utc: T_CLOCK_MS, v_add_bbl: 500, rate_bpm: 30 },
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    expect(within(screen.getByRole("group", { name: "Seismogenic Σ" })).getByText("-0.43")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "b-value" })).getByText("1.23")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Events ≥ Mc" })).getByText("1,234")).toBeInTheDocument();

    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(3);
    expect(within(rows[0]).getByRole("rowheader")).toHaveTextContent("Mw ≥ 0.50");
    expect(cell(rows[0], "expected-n")).toHaveTextContent("2.35 events");
    expect(cell(rows[0], "prob")).toHaveTextContent("90.4 %");
    expect(cell(rows[1], "expected-n")).toHaveTextContent("0.042 events");
    expect(cell(rows[1], "prob")).toHaveTextContent("4.2 %");
    // A tiny expected count keeps its significant figures instead of rounding to 0.
    expect(cell(rows[2], "expected-n")).toHaveTextContent("4.2 × 10⁻⁵ events");
    expect(cell(rows[2], "prob")).toHaveTextContent("0.0042 %");

    const scenario = screen.getByRole("group", { name: "Injection scenario used" });
    expect(scenario).toHaveTextContent("Injected up to the clock3,456 bbl");
    expect(scenario).toHaveTextContent("Pumping time16.7 min");

    expect(screen.getByText(FORECAST_HONESTY_TEXT)).toBeInTheDocument();
    expect(screen.getByText(`Events used: ${EVENT_SELECTION}.`)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Forecast for 500 bbl more at 30.0 bpm.");
    expect(screen.getByText("18:21:00 UTC", { selector: "span" })).toBeInTheDocument();
    expect(screen.queryByText("Stale · clock moved")).not.toBeInTheDocument();

    rerenderPanel({ tMs: T_CLOCK_MS + 60_000, debounceMs: 60_000 });
    expect(screen.getByText("Stale · clock moved")).toBeInTheDocument();
  });

  it.each([
    ["insufficient_events", { sigma: null, b: null, mc: 0.2, n_ge_mc: 12 }],
    ["no_injected_volume", { sigma: null, b: 1.1, mc: 0.2, n_ge_mc: 80 }],
  ] as const)("explains a %s result with no rows and no fake zeros", async (status, values) => {
    const result = okResult({
      status,
      ...values,
      rows: [],
      omori_status: "no_shut_in_yet",
      omori_params: null,
      omori_curve: [],
      shut_in_utc: null,
      omori_t_now_h: null,
    });
    const { client } = stubClient(() => Promise.resolve(result));
    renderPanel(client);

    expect(await screen.findByText(FORECAST_STATUS_TEXT[status])).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    const sigma = screen.getByRole("group", { name: "Seismogenic Σ" });
    expect(sigma).toHaveAttribute("data-missing", "true");
    expect(sigma).toHaveTextContent("—not estimated");
    expect(screen.getByText(OMORI_STATUS_TEXT.no_shut_in_yet)).toBeInTheDocument();
    expect(plotly.react).not.toHaveBeenCalled();
  });

  it("shows the Omori fit and draws the curve with a now-line at the clock", async () => {
    const { client } = stubClient(() => Promise.resolve(okResult()));
    renderPanel(client);

    const values = await screen.findByRole("group", { name: "Omori decay values" });
    // The shut-in label carries a source tooltip, whose text sits between label and value.
    expect(values).toHaveTextContent(/Shut-in used.*16:15:00 UTC/);
    expect(values).toHaveTextContent("Clock after shut-in2.10 h");
    expect(values).toHaveTextContent("Rate now45.6 events/h");
    expect(values).toHaveTextContent("Expected, next 24 h322 events");
    expect(values).toHaveTextContent("K (productivity)123");
    expect(values).toHaveTextContent("c (time offset)0.0567 h");
    expect(values).toHaveTextContent("p (decay exponent)1.08");

    await waitFor(() => expect(plotly.react).toHaveBeenCalledTimes(1));
    const [, data, layout] = plotly.react.mock.calls[0];
    const trace = data[0] as { x?: number[]; y?: number[] };
    expect(trace.x).toEqual([0, 2.1, 26.1]);
    expect(trace.y).toEqual([1_000, 45.6, 3]);
    expect(layout?.yaxis).toMatchObject({ type: "log" });
    const shapes = (layout?.shapes ?? []) as Partial<Shape>[];
    expect(shapes).toContainEqual(expect.objectContaining({ type: "line", x0: 2.1, x1: 2.1, yref: "paper" }));
  });

  it("sends the new inputs after the debounce and blocks invalid ones", async () => {
    const { client, postForecast } = stubClient(() => Promise.resolve(okResult()));
    const onInputsChange = vi.fn();
    renderPanel(client, { onInputsChange });
    await screen.findByRole("table");
    expect(postForecast).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByRole("spinbutton", { name: "Added volume (bbl)" }), { target: { value: "800" } });
    await waitFor(() => expect(postForecast).toHaveBeenCalledTimes(2));
    expect(postForecast.mock.calls[1][0]).toEqual({ stage: 3, t_utc: T_CLOCK_MS, v_add_bbl: 800, rate_bpm: 30 });
    expect(onInputsChange).toHaveBeenLastCalledWith({ vAddBbl: 800, rateBpm: 30, mValues: null });

    // Leaving the core defaults starts from the thresholds the core reported.
    fireEvent.click(screen.getByRole("checkbox", { name: "Use the core defaults" }));
    const magnitudes = screen.getByRole("textbox", { name: "Magnitude thresholds (Mw, comma-separated)" });
    expect(magnitudes).toHaveValue("0.5, 1, 2");
    fireEvent.change(magnitudes, { target: { value: "1, 1.5" } });
    await waitFor(() => expect(postForecast).toHaveBeenCalledTimes(3));
    expect(postForecast.mock.calls[2][0]).toMatchObject({ v_add_bbl: 800, m_values: [1, 1.5] });

    const volume = screen.getByRole("spinbutton", { name: "Added volume (bbl)" });
    fireEvent.change(volume, { target: { value: "60000" } });
    expect(volume).toHaveAttribute("aria-invalid", "true");
    expect(volume).toHaveAccessibleDescription("Enter an added volume from 0 to 50,000 bbl.");
    expect(screen.getByText(/Fix the highlighted field to update the forecast/)).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 60));
    expect(postForecast).toHaveBeenCalledTimes(3);
  });

  it("shows the API's 422 field messages and keeps the last good result, labelled", async () => {
    let call = 0;
    const { client, postForecast } = stubClient(() => {
      call += 1;
      if (call === 1) return Promise.resolve(okResult());
      return Promise.reject(
        new ApiError({
          kind: "http",
          status: 422,
          message: "POST /forecast failed with HTTP 422 (validation_error): Request validation failed",
          method: "POST",
          path: "/forecast",
          url: "http://api.test/forecast",
          body: {
            error: "validation_error",
            message: "Request validation failed",
            request_id: "req-1",
            fields: [{ field: "body.rate_bpm", message: "Input should be less than or equal to 120" }],
          },
        }),
      );
    });
    renderPanel(client);
    await screen.findByRole("table");

    fireEvent.change(screen.getByRole("spinbutton", { name: "Pump rate (bpm)" }), { target: { value: "40" } });
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("list", { name: "Fields the API rejected" })).toHaveTextContent(
      "Pump rate: Input should be less than or equal to 120",
    );
    expect(alert).toHaveTextContent("Showing the last good result, computed at 18:21:00 UTC.");
    expect(screen.getByText("Last good result, computed at 18:21:00 UTC.")).toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();

    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(postForecast).toHaveBeenCalledTimes(3);
  });
});
