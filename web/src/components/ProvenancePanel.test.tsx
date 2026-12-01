import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import type { ProvenanceInfo } from "../api/types";
import { LOW_CONFIDENCE_NOTE, ProvenancePanel, TRAINING_THRESHOLDS_NOTE } from "./ProvenancePanel";

// Credit strings and source texts in the shape the core returns (ingest/slices.py, repository.py).
const CREDIT_1379 =
  "DOE GDR submission 1379: Utah FORGE well 16A(78)-32 stimulation pumping telemetry, " +
  "April 2022 (Liberty Oilfield Services .FPA files). CC-BY.";
const CREDIT_1558 =
  "DOE GDR submission 1558: Utah FORGE well 16A(78)-32 April 2022 stimulation, final " +
  "microseismic catalogue (Dyer, Karvounis & Bethmann, Geo-Energie Suisse). CC-BY.";
const CREDIT_1283 =
  "DOE GDR submission 1283: Utah FORGE well 16A(78)-32 drilling data (directional survey).";

const BRISSON =
  "Brisson, S., & Lecampion, B. (2026). Modeling Utah FORGE 2022 EGS Hydraulic Stimulations: " +
  "Tensile Hydraulic Fractures versus Fluid-Induced Dilatant Shear Ruptures. arXiv:2604.17990 (CC BY 4.0).";
const JOB_REPORT =
  "StrataGen, '16A (78)-32 Stage 1 of 3 Summary' email, 17 Apr 2022, in DOE GDR submission 1379.";
const keyOnly = (citation: string, key: string) => `${citation} [source key: ${key}]`;
const withLevel = (citation: string, key: string, level: string) =>
  `${citation} [source key: ${key}; verification: ${level}]`;

function stage3(overrides: Partial<ProvenanceInfo> = {}): ProvenanceInfo {
  return {
    datasets: [CREDIT_1379, CREDIT_1558],
    clock_offset_h: -5,
    stress_sources: {
      reference_depth: keyOnly(BRISSON, "brisson_lecampion_2026"),
      sv: withLevel(BRISSON, "brisson_lecampion_2026", "verbatim"),
      shmin_literature: withLevel(BRISSON, "brisson_lecampion_2026", "verbatim"),
      shmin_isip_upper_bound: withLevel(JOB_REPORT, "job_report_stage1", "derived"),
      shmax_range: keyOnly(BRISSON, "brisson_lecampion_2026"),
      pore_pressure: withLevel(BRISSON, "brisson_lecampion_2026", "verbatim"),
      shmax_azimuth: keyOnly(BRISSON, "brisson_lecampion_2026"),
      mu_default: keyOnly(BRISSON, "brisson_lecampion_2026"),
      validation_plane: keyOnly(BRISSON, "brisson_lecampion_2026"),
    },
    alignment: {
      offset_h: -5,
      n_pre_start_30min: 0,
      n_post_start_30min: 488,
      pre_start_ratio: 0,
      passed: true,
    },
    ...overrides,
  };
}

describe("ProvenancePanel", () => {
  it("lists every dataset credit with its authors, the CC-BY tag and the cited GDR links", () => {
    render(
      <ProvenancePanel provenance={stage3({ datasets: [CREDIT_1379, CREDIT_1558, CREDIT_1283] })} stage={3} />,
    );

    const datasets = screen.getByRole("region", { name: "Datasets" });
    expect(within(datasets).getAllByRole("listitem")).toHaveLength(3);
    expect(within(datasets).getByText(CREDIT_1558)).toHaveTextContent(
      "Dyer, Karvounis & Bethmann, Geo-Energie Suisse",
    );
    expect(within(datasets).getByText(CREDIT_1379)).toBeInTheDocument();
    expect(within(datasets).getByText("GDR 1379")).toBeInTheDocument();
    expect(within(datasets).getByText("GDR 1558")).toBeInTheDocument();

    // CC-BY is tagged only where the credit states it; GDR 1283 is not cited in data/README.md.
    expect(datasets.querySelectorAll('[data-role="license"]')).toHaveLength(2);
    const links = within(datasets).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "https://gdr.openei.org/submissions/1379",
      "https://gdr.openei.org/submissions/1558",
    ]);
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("shows the pumping clock offset with its conversion and the minute-level caveat", () => {
    render(<ProvenancePanel provenance={stage3()} stage={3} />);

    const clock = screen.getByRole("region", { name: "Clock" });
    expect(within(clock).getByText("UTC\u22125 h")).toHaveClass("num");
    expect(clock).toHaveTextContent("(t_UTC = t_local + 5 h)");
    expect(clock).toHaveTextContent("the minute-level offset is not verified");
  });

  it("shows a passing alignment check with its counts, ratio, icon and label", () => {
    render(<ProvenancePanel provenance={stage3()} stage={3} />);

    const alignment = screen.getByRole("region", { name: "Clock alignment check" });
    const result = alignment.querySelector('[data-role="alignment-result"]');
    expect(result).toHaveTextContent("PASS");
    expect(result).toHaveAttribute("data-passed", "true");
    expect(result?.querySelector('svg[data-icon="pass"]')).not.toBeNull();
    expect(alignment.querySelector('[data-role="n-pre"]')).toHaveTextContent("0");
    expect(alignment.querySelector('[data-role="n-post"]')).toHaveTextContent("488");
    expect(alignment.querySelector('[data-role="ratio"]')).toHaveTextContent("0.00");
    expect(alignment).toHaveTextContent("Offset tested" + "UTC\u22125 h");
    expect(alignment.querySelector('[data-role="offset-mismatch"]')).toBeNull();
  });

  it("shows a failing check as FAIL and flags an offset that differs from the applied one", () => {
    const provenance = stage3({
      alignment: { offset_h: -6, n_pre_start_30min: 120, n_post_start_30min: 40, pre_start_ratio: 3, passed: false },
    });
    render(<ProvenancePanel provenance={provenance} stage={3} />);

    const alignment = screen.getByRole("region", { name: "Clock alignment check" });
    const result = alignment.querySelector('[data-role="alignment-result"]');
    expect(result).toHaveTextContent("FAIL");
    expect(result?.querySelector('svg[data-icon="fail"]')).not.toBeNull();
    expect(alignment.querySelector('[data-role="ratio"]')).toHaveTextContent("3.00");
    expect(within(alignment).getByRole("note")).toHaveTextContent(
      "The check was run for UTC\u22126 h, but the replay uses UTC\u22125 h.",
    );
  });

  it("lists every stress source in a table, with labels, citations, keys and verification", () => {
    const provenance = stage3();
    provenance.stress_sources = { ...provenance.stress_sources, extra_value: "Some new source" };
    render(<ProvenancePanel provenance={provenance} stage={3} />);

    const table = screen.getByRole("table", { name: "Stress values and their sources" });
    const columns = within(table).getAllByRole("columnheader");
    expect(columns.map((th) => th.textContent)).toEqual(["Quantity", "Source", "Verification"]);
    expect(columns.every((th) => th.getAttribute("scope") === "col")).toBe(true);

    const rowHeaders = within(table).getAllByRole("rowheader");
    expect(rowHeaders.map((th) => th.textContent)).toEqual([
      "Reference depth (TVD)",
      "Vertical stress Sv gradient",
      "σhmin gradient, literature scenario (default)",
      "σhmin gradient, ISIP-implied upper bound",
      "SHmax gradient range (no preferred value)",
      "Pore-pressure gradient (hydrostatic)",
      "SHmax azimuth",
      "Friction coefficient μ (default)",
      "Validation plane (published mean microseismic plane)",
      "extra_value",
    ]);
    expect(rowHeaders.every((th) => th.getAttribute("scope") === "row")).toBe(true);

    const isip = table.querySelector('tr[data-key="shmin_isip_upper_bound"]') as HTMLElement;
    expect(within(isip).getByText(JOB_REPORT)).toBeInTheDocument();
    expect(within(isip).getByText("key: job_report_stage1")).toBeInTheDocument();
    expect(within(isip).getByText("derived")).toBeInTheDocument();

    const depth = table.querySelector('tr[data-key="reference_depth"]') as HTMLElement;
    expect(within(depth).getByText(BRISSON)).toBeInTheDocument();
    expect(within(depth).getByText("—")).toBeInTheDocument();

    const extra = table.querySelector('tr[data-key="extra_value"]') as HTMLElement;
    expect(within(extra).getByText("Some new source")).toBeInTheDocument();
  });

  it("always shows the honesty notes", () => {
    render(<ProvenancePanel provenance={stage3()} stage={3} />);
    const notes = screen.getByRole("region", { name: "Notes" });
    expect(notes).toHaveTextContent(TRAINING_THRESHOLDS_NOTE);
    expect(notes).toHaveTextContent(LOW_CONFIDENCE_NOTE);
  });

  it("shows a loading state before the first answer", () => {
    render(<ProvenancePanel provenance={null} stage={3} loading />);

    const panel = screen.getByRole("region", { name: "Data provenance" });
    expect(panel).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("status")).toHaveTextContent("Loading the data provenance of Stage 3.");
    expect(screen.queryByRole("region", { name: "Datasets" })).toBeNull();
    expect(screen.getByRole("region", { name: "Notes" })).toBeInTheDocument();
  });

  it("shows a failure with a Retry button", () => {
    const onRetry = vi.fn();
    const failure = new ApiError({
      kind: "network",
      message: "GET /provenance failed: no response from http://localhost:8000",
      method: "GET",
      path: "/provenance",
      url: "http://localhost:8000/provenance?stage=3",
    });
    render(<ProvenancePanel provenance={null} stage={3} error={failure} onRetry={onRetry} />);

    const panel = screen.getByRole("region", { name: "Data provenance" });
    expect(panel).toHaveAttribute("aria-busy", "false");
    expect(panel).toHaveTextContent(
      "Provenance unavailable: GET /provenance failed: no response from http://localhost:8000.",
    );
    expect(screen.queryByRole("table")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("labels the panel with the given title id", () => {
    render(<ProvenancePanel provenance={stage3()} stage={3} titleId="provenance-title" />);
    expect(screen.getByRole("heading", { level: 2, name: "Data provenance" })).toHaveAttribute(
      "id",
      "provenance-title",
    );
  });
});
