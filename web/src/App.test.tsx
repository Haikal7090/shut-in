import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  FaultPlanesResponse,
  ProvenanceInfo,
  ReplayState,
  StageBundle,
  StagesResponse,
  StageSummary,
} from "./api/types";
import App from "./App";

// The app shell talks to the API through the shared `api` client: replace it with a stub, so the
// app renders without a network. Everything else in the client module stays real.
const stub = vi.hoisted(() => ({
  baseUrl: "http://api.test",
  listStages: vi.fn(),
  getBundle: vi.fn(),
  getReplayState: vi.fn(),
  getSlipReplay: vi.fn(),
  getFaultPlanes: vi.fn(),
  getProvenance: vi.fn(),
  detectAlerts: vi.fn(),
  postMediumAlert: vi.fn(),
  postMediumAsk: vi.fn(),
}));
vi.mock("./api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./api/client")>()),
  api: stub,
}));

// Plotly needs WebGL and does not run in jsdom: record the calls instead.
const plotly = vi.hoisted(() => ({
  react: vi.fn((...args: unknown[]) => Promise.resolve(args[0])),
  relayout: vi.fn(() => Promise.resolve()),
  purge: vi.fn(),
  Plots: { resize: vi.fn() },
}));
vi.mock("plotly.js-dist-min", () => ({ default: plotly }));

const T_START = "2022-04-21T11:48:22Z";
const T_DEMO = "2022-04-21T16:30:00Z";
const T_SHUT_IN = "2022-04-21T16:45:00Z";
const T_END = "2022-04-21T21:00:00Z";
const DEMO_MS = Date.parse(T_DEMO);

function summary(stage: number): StageSummary {
  return {
    stage,
    t_start_utc: T_START,
    t_end_utc: T_END,
    t_demo_start_utc: T_DEMO,
    telemetry_start_utc: T_START,
    telemetry_end_utc: "2022-04-21T17:00:00Z",
    catalogue_start_utc: "2022-04-21T12:00:00Z",
    catalogue_end_utc: T_END,
    n_ingested: 3,
    n_replay_events: 2,
  };
}

const STAGES: StagesResponse = { default_stage: 3, stages: [summary(1), summary(2), summary(3)] };

const BUNDLE: StageBundle = {
  stage: 3,
  t_start_utc: T_START,
  t_end_utc: T_END,
  t_demo_start_utc: T_DEMO,
  last_recorded_shutin_p_psi: null,
  telemetry: [
    {
      t_utc: T_START,
      p_treat_psi: 100,
      p_line_psi: 90,
      q_slurry_bpm: 0,
      v_inj_bbl: 0,
      temp_f: null,
      post_telemetry: false,
    },
    {
      t_utc: "2022-04-21T16:00:00Z",
      p_treat_psi: 6000,
      p_line_psi: 5900,
      q_slurry_bpm: 30,
      v_inj_bbl: 1000,
      temp_f: null,
      post_telemetry: false,
    },
    {
      t_utc: "2022-04-21T17:00:00Z",
      p_treat_psi: 3000,
      p_line_psi: 2900,
      q_slurry_bpm: 0,
      v_inj_bbl: 2000,
      temp_f: null,
      post_telemetry: false,
    },
  ],
  events_3d: [
    {
      origin_utc: "2022-04-21T15:00:00Z",
      x_ft: 100,
      y_ft: 200,
      depth_tvd_ft: 8000,
      mw: 0.1,
      quality: "verified",
      location_method: "L2 msmx",
      error_ft: 20,
      cluster_id: null,
    },
    {
      origin_utc: "2022-04-21T18:00:00Z",
      x_ft: 110,
      y_ft: 210,
      depth_tvd_ft: 8100,
      mw: 0.4,
      quality: "low_confidence",
      location_method: "Boot msmx",
      error_ft: 50,
      cluster_id: null,
    },
  ],
  key_moments: [{ kind: "shut_in", label: "Shut-in", t_utc: T_SHUT_IN }],
  fault_planes: [],
  well_trajectory: [],
  trajectory_source: "check_shot_fallback",
};

function replayStateAt(tUtc: string): ReplayState {
  return {
    t_utc: tUtc,
    frame: { ...BUNDLE.telemetry[1], t_utc: tUtc },
    traffic_light: {
      level: "green",
      thresholds: { yellow_mw: 0.5, red_mw: 1, window_minutes: 30, include_low_confidence: true },
      triggering_event_utc: null,
      triggering_tier: null,
      window_mw_max: null,
    },
    recent_events: [],
    n_visible: 1,
    post_telemetry: false,
  };
}

const FAULT_PLANES: FaultPlanesResponse = {
  stage: 3,
  planes: [],
  angle_to_reference_deg: {},
  within_tolerance: {},
  plane_tolerance_deg: 15,
  reference: { strike_deg: 15, dip_deg: 80, source: "Brisson & Lecampion (2026)" },
};

const PROVENANCE: ProvenanceInfo = {
  datasets: ["DOE GDR submission 1379: pumping telemetry. CC-BY.", "DOE GDR submission 1558: catalogue. CC-BY."],
  clock_offset_h: -5,
  stress_sources: {},
  alignment: { offset_h: -5, n_pre_start_30min: 0, n_post_start_30min: 10, pre_start_ratio: 0, passed: true },
};

/** The top bar: the `<header>` around the wordmark (panels have `<header>`s of their own). */
function topBar(): HTMLElement {
  const header = screen.getByRole("heading", { level: 1, name: "SHUT-IN" }).closest("header");
  if (header === null) throw new Error("the wordmark is not inside a <header>");
  return header;
}

function serveDefaults() {
  stub.listStages.mockResolvedValue(STAGES);
  stub.getBundle.mockResolvedValue(BUNDLE);
  stub.getReplayState.mockImplementation((_stage: number, tUtc: number) =>
    Promise.resolve(replayStateAt(new Date(tUtc).toISOString())),
  );
  stub.getSlipReplay.mockResolvedValue([]);
  stub.getFaultPlanes.mockResolvedValue(FAULT_PLANES);
  stub.getProvenance.mockResolvedValue(PROVENANCE);
  stub.detectAlerts.mockResolvedValue([]);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("App", () => {
  // First test on purpose: `useStageBundle` caches a loaded bundle per client for the page's life.
  it("keeps the top bar usable and says the backend is waking up while the bundle loads", () => {
    serveDefaults();
    stub.getBundle.mockImplementationOnce(() => new Promise<never>(() => {}));
    render(<App />);

    expect(screen.getByText("Waking up the backend…")).toBeInTheDocument();
    const banner = topBar();
    expect(within(banner).getByRole("timer", { name: "Replay clock (UTC)" })).toHaveTextContent("--:--:--");
    expect(within(banner).getByRole("button", { name: "Data provenance" })).toBeEnabled();
    expect(stub.getBundle).toHaveBeenCalledWith(3, expect.anything());
    expect(stub.getReplayState).not.toHaveBeenCalled();
  });

  it("renders the wordmark, LIVE as the active tab and FORECAST / DEBRIEF disabled", async () => {
    serveDefaults();
    render(<App />);

    const wordmark = screen.getByRole("heading", { level: 1, name: "SHUT-IN" });
    expect(wordmark).toHaveClass("font-display", "text-ecto");

    const tabs = within(screen.getByRole("tablist", { name: "Mode" }));
    const live = tabs.getByRole("tab", { name: "LIVE" });
    expect(live).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", live.id);
    for (const [name, phase] of [
      ["FORECAST", "P2"],
      ["DEBRIEF", "P3"],
    ] as const) {
      const tab = tabs.getByRole("tab", { name });
      expect(tab).toHaveAttribute("aria-selected", "false");
      expect(tab).toHaveAttribute("aria-disabled", "true");
      expect(tab).toHaveAccessibleDescription(`${phase} — coming soon`);
    }
    await screen.findByRole("button", { name: "Play" });
  });

  it("opens on Stage 3, paused at the bundle's demo start, with the provenance one click away", async () => {
    serveDefaults();
    render(<App />);

    expect(await screen.findByRole("button", { name: "Play" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Pause" })).not.toBeInTheDocument();

    const banner = within(topBar());
    expect(banner.getByRole("timer", { name: "Replay clock (UTC)" })).toHaveTextContent("16:30:00");
    expect(await banner.findByRole("button", { name: "Stage 1" })).toHaveAttribute("aria-pressed", "false");
    expect(banner.getByRole("button", { name: "Stage 3" })).toHaveAttribute("aria-pressed", "true");
    expect(await banner.findByText("GREEN")).toBeInTheDocument();
    expect(stub.getReplayState).toHaveBeenCalledWith(3, DEMO_MS, expect.anything());

    fireEvent.click(banner.getByRole("button", { name: "Data provenance" }));
    const dialog = await screen.findByRole("dialog", { name: "Data provenance" });
    expect(await within(dialog).findByText(/DOE GDR submission 1558/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close data provenance" }));
    expect(dialog).not.toHaveAttribute("open");
  });
});
