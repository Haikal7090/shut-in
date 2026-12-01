import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { FaultPlane, FaultPlanesResponse, Scenario, SlipAssessment } from "../api/types";
import { GeomechPanel, POST_TELEMETRY_LABEL, type GeomechPanelProps } from "./GeomechPanel";
import { HYDRAULICALLY_OPEN_EXPLANATION, HYDRAULICALLY_OPEN_LABEL } from "./geomech/PlaneRow";

// Fixtures shaped like core `geomech/slip.py` output (keys of `inputs` / `sources`).
const BRISSON =
  "Brisson, S., & Lecampion, B. (2026). Modeling Utah FORGE 2022 EGS Hydraulic Stimulations. " +
  "arXiv:2604.17990 (CC BY 4.0). [source key: brisson_lecampion_2026; verification: verbatim]";
const JOB_REPORT =
  "StrataGen, '16A (78)-32 Stage 1 of 3 Summary' email, 17 Apr 2022, in DOE GDR submission 1379. " +
  "[source key: job_report_stage1; verification: derived]";

const GRADIENT: Record<Scenario, number> = { literature: 0.752, isip_upper_bound: 0.905 };
const GRADIENT_SOURCE: Record<Scenario, string> = {
  literature: `σhmin scenario 'literature': ${BRISSON}`,
  isip_upper_bound: `σhmin scenario 'isip_upper_bound': ${JOB_REPORT}`,
};

const SLIPS_T_MS = Date.UTC(2022, 3, 21, 18, 16, 36);

interface SlipSpec {
  planeId?: string;
  scenario?: Scenario;
  ts?: readonly [number, number, number] | null;
  pPorePsi?: number;
  dcfsPsi?: number;
  sigmaNEffMinPsi?: number;
  postTelemetry?: boolean;
}

function makeSlip({
  planeId = "Fault-0",
  scenario = "literature",
  ts = null,
  pPorePsi = 9_850,
  dcfsPsi = 3_840,
  sigmaNEffMinPsi = -2_950,
  postTelemetry = false,
}: SlipSpec = {}): SlipAssessment {
  const inputs: Record<string, number> = {
    depth_tvd_ft: 8_400,
    plane_strike_deg: 12,
    plane_dip_deg: 78,
    shmin_gradient_psi_per_ft: GRADIENT[scenario],
    shmin_psi: GRADIENT[scenario] * 8_400,
    p_pore_psi: pPorePsi,
    p_ref_psi: 3_452,
    sigma_n_eff_min_psi: sigmaNEffMinPsi,
    mu: 0.6,
  };
  const sources: Record<string, string> = {
    depth_tvd_ft: `centroid depth of ${planeId}`,
    plane_strike_deg: `strike of ${planeId}`,
    plane_dip_deg: `dip of ${planeId}`,
    shmin_gradient_psi_per_ft: GRADIENT_SOURCE[scenario],
    shmin_psi: "shmin_gradient_psi_per_ft × depth_tvd_ft",
    p_pore_psi: "caller input: fluid (bottomhole) pressure on the plane",
    p_ref_psi: "pre-job hydrostatic pore pressure: pore_pressure_gradient_psi_per_ft × depth_tvd_ft",
    sigma_n_eff_min_psi: "smallest effective normal stress σn − p_pore_psi over the SHmax grid",
    mu: `friction.mu_default: ${BRISSON}`,
  };
  return {
    plane_id: planeId,
    scenario,
    mu: 0.6,
    p_pore_psi: pPorePsi,
    ts_min: ts === null ? null : ts[0],
    ts_mid: ts === null ? null : ts[1],
    ts_max: ts === null ? null : ts[2],
    dcfs_psi: dcfsPsi,
    p_ref_psi: 3_452,
    inputs,
    sources,
    post_telemetry: postTelemetry,
    reason: ts === null ? "sigma_n_nonpositive" : null,
  };
}

function makePlane(planeId: string, strikeDeg: number, dipDeg: number, nEvents: number): FaultPlane {
  return {
    plane_id: planeId,
    cluster_id: `Cluster-${planeId.slice(-1)}`,
    strike_deg: strikeDeg,
    dip_deg: dipDeg,
    normal: [1, 0, 0],
    centroid_ft: [0, 0, 8_400],
    n_events: nEvents,
    planarity: 0.8,
  };
}

const FAULT_PLANES: FaultPlanesResponse = {
  stage: 3,
  planes: [makePlane("Fault-0", 12, 78, 412), makePlane("Fault-1", 200, 65, 95)],
  reference: {
    strike_deg: 15,
    dip_deg: 80,
    source: "Brisson & Lecampion (2026): mean microseismic plane of Stages 2–3",
  },
  angle_to_reference_deg: { "Fault-0": 18.6, "Fault-1": 41.24 },
  within_tolerance: { "Fault-0": true, "Fault-1": false },
  plane_tolerance_deg: 30,
};

function renderPanel(props: Partial<GeomechPanelProps> = {}) {
  const onScenarioChange = vi.fn<(scenario: Scenario) => void>();
  const all: GeomechPanelProps = {
    slips: null,
    slipsTMs: SLIPS_T_MS,
    faultPlanes: FAULT_PLANES,
    scenario: "literature",
    onScenarioChange,
    ...props,
  };
  const view = render(<GeomechPanel {...all} />);
  return { ...view, onScenarioChange, props: all };
}

const plane = (planeId: string) => screen.getByRole("listitem", { name: planeId });

describe("GeomechPanel", () => {
  it("shows hydraulically open planes as an explained state and points to the ISIP scenario", () => {
    const { onScenarioChange } = renderPanel({
      slips: [makeSlip({ planeId: "Fault-0" }), makeSlip({ planeId: "Fault-1", sigmaNEffMinPsi: -1_204 })],
    });

    for (const id of ["Fault-0", "Fault-1"]) {
      const row = plane(id);
      expect(within(row).getByText(HYDRAULICALLY_OPEN_LABEL)).toBeInTheDocument();
      expect(within(row).getByText(HYDRAULICALLY_OPEN_EXPLANATION)).toBeInTheDocument();
      expect(within(row).queryByRole("img")).toBeNull();
    }
    expect(within(plane("Fault-0")).getByText("-2,950")).toHaveClass("num");
    expect(within(plane("Fault-1")).getByText("-1,204")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show the ISIP upper bound" }));
    expect(onScenarioChange).toHaveBeenCalledWith("isip_upper_bound");
  });

  it("draws the Ts band (min / mid / max) against μ with pressure and ΔCFS", () => {
    renderPanel({
      scenario: "isip_upper_bound",
      slips: [
        makeSlip({ planeId: "Fault-0", scenario: "isip_upper_bound", ts: [0.78, 0.85, 0.93], dcfsPsi: 3_840.4 }),
        makeSlip({ planeId: "Fault-1", scenario: "isip_upper_bound", ts: [0.41, 0.47, 0.52] }),
      ],
    });

    const row = plane("Fault-0");
    const band = within(row).getByRole("img", {
      name: "Slip tendency 0.78 to 0.93, median 0.85; friction coefficient μ 0.60",
    });
    const bar = band.querySelector<HTMLElement>("[data-role='band']");
    expect(Number.parseFloat(bar?.style.left ?? "")).toBeCloseTo((0.78 / 1.2) * 100, 6);
    expect(Number.parseFloat(bar?.style.width ?? "")).toBeCloseTo(((0.93 - 0.78) / 1.2) * 100, 6);
    expect(within(row).getByText("0.85")).toHaveClass("num");
    expect(within(row).getByText("0.78")).toBeInTheDocument();
    expect(within(row).getByText("0.93")).toBeInTheDocument();
    expect(row.querySelector("[data-role='vs-mu']")).toHaveTextContent("above μ 0.60");
    expect(row.querySelector("[data-role='p-pore']")).toHaveTextContent("9,850");
    expect(row.querySelector("[data-role='dcfs']")).toHaveTextContent("+3,840");
    expect(within(row).queryByText(HYDRAULICALLY_OPEN_LABEL)).toBeNull();

    expect(plane("Fault-1").querySelector("[data-role='vs-mu']")).toHaveTextContent("below μ 0.60");
    expect(screen.queryByRole("button", { name: "Show the ISIP upper bound" })).toBeNull();
  });

  it("labels post-telemetry and shows the lower and upper bound of each plane", () => {
    renderPanel({
      slips: [
        // Upper bound first: the panel orders by pressure, lower first.
        makeSlip({ ts: [0.62, 0.7, 0.81], pPorePsi: 7_650, dcfsPsi: 2_519, postTelemetry: true }),
        makeSlip({ ts: [0.31, 0.35, 0.4], pPorePsi: 3_452, dcfsPsi: 0, postTelemetry: true }),
      ],
    });

    expect(screen.getByText(POST_TELEMETRY_LABEL)).toBeInTheDocument();
    const row = plane("Fault-0");
    const blocks = row.querySelectorAll<HTMLElement>("[data-bound]");
    expect([...blocks].map((b) => b.dataset.bound)).toEqual(["lower", "upper"]);
    const [lower, upper] = blocks;
    expect(within(lower).getByText("Lower bound · pre-job hydrostatic")).toBeInTheDocument();
    expect(lower.querySelector("[data-role='p-pore']")).toHaveTextContent("3,452");
    expect(lower.querySelector("[data-role='dcfs']")).toHaveTextContent("0");
    expect(within(upper).getByText("Upper bound · last recorded shut-in")).toBeInTheDocument();
    expect(upper.querySelector("[data-role='p-pore']")).toHaveTextContent("7,650");
    expect(within(upper).getByRole("img", { name: /^Slip tendency 0\.62 to 0\.81/ })).toBeInTheDocument();
  });

  it("switches the σhmin scenario and shows each gradient with its source from the assessments", () => {
    const { onScenarioChange, rerender, props } = renderPanel({ slips: [makeSlip()] });

    const literature = screen.getByRole("button", { name: "Literature" });
    const isip = screen.getByRole("button", { name: "ISIP upper bound" });
    expect(literature).toHaveAttribute("aria-pressed", "true");
    expect(isip).toHaveAttribute("aria-pressed", "false");
    expect(screen.getAllByText("0.752").length).toBeGreaterThan(0);
    expect(screen.getAllByRole("tooltip").some((t) => t.textContent === `Source: ${GRADIENT_SOURCE.literature}`)).toBe(
      true,
    );
    expect(screen.queryByText("0.905")).toBeNull();

    fireEvent.click(literature);
    expect(onScenarioChange).not.toHaveBeenCalled();
    fireEvent.click(isip);
    expect(onScenarioChange).toHaveBeenCalledExactlyOnceWith("isip_upper_bound");

    // After the switch the panel keeps the literature value and adds the ISIP one.
    rerender(
      <GeomechPanel
        {...props}
        scenario="isip_upper_bound"
        slips={[makeSlip({ scenario: "isip_upper_bound", ts: [0.78, 0.85, 0.93] })]}
      />,
    );
    expect(screen.getByRole("button", { name: "ISIP upper bound" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getAllByText("0.905").length).toBeGreaterThan(0);
    expect(screen.getAllByText("0.752").length).toBeGreaterThan(0);
    expect(screen.getAllByText(`Source: ${GRADIENT_SOURCE.isip_upper_bound}`).length).toBeGreaterThan(0);
    expect(screen.getAllByText(`Source: ${GRADIENT_SOURCE.literature}`).length).toBeGreaterThan(0);
  });

  it("reports each plane's angle to the reference plane from the response", () => {
    renderPanel({ slips: [makeSlip({ planeId: "Fault-0" }), makeSlip({ planeId: "Fault-1" })] });

    const note = document.querySelector<HTMLElement>("[data-role='reference-plane']");
    expect(note).toHaveTextContent("strike N15°E (15°), dip 80°. Tolerance 30°.");
    expect(note).toHaveTextContent(`Reference: ${FAULT_PLANES.reference.source}`);

    const first = plane("Fault-0").querySelector("[data-role='ref-angle']");
    expect(first).toHaveTextContent("18.6°");
    expect(first).toHaveTextContent("within tolerance");
    const second = plane("Fault-1").querySelector("[data-role='ref-angle']");
    expect(second).toHaveTextContent("41.2°");
    expect(second).toHaveTextContent("outside tolerance");
    expect(plane("Fault-1")).toHaveTextContent("S20°W / 65°");
  });

  it("labels stale values with their own scenario and cites /slip/replay with the UTC time", () => {
    renderPanel({ scenario: "isip_upper_bound", slips: [makeSlip()] });

    expect(screen.getByRole("status")).toHaveTextContent(
      "Updating to ISIP upper bound. Showing Literature σhmin values until then.",
    );
    expect(screen.getByRole("list", { name: "Fault planes" })).toHaveAttribute("data-stale", "true");
    expect(document.querySelector("[data-role='slip-provenance']")).toHaveTextContent(
      "Values from shutin_core via /slip/replay @ 18:16:36 UTC · Literature σhmin, μ 0.60",
    );
    // A stale literature answer must not offer to switch again.
    expect(screen.queryByRole("button", { name: "Show the ISIP upper bound" })).toBeNull();
  });
});
