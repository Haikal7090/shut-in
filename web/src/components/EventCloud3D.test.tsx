import { render, screen, waitFor } from "@testing-library/react";
import type { Layout } from "plotly.js-dist-min";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FaultPlane, SeismicEvent, WellTrajectoryPoint } from "../api/types";
import type { CloudTrace, Mesh3DTrace, Scatter3DTrace } from "../cloud3d/traces";
import { prepareEvents } from "../replay/visible";
import { COLOR_TOKENS } from "../theme/tokens";
import { EventCloud3D } from "./EventCloud3D";

// Plotly needs WebGL and does not run in jsdom: record the calls instead.
const plotly = vi.hoisted(() => ({
  react: vi.fn((...args: unknown[]) => Promise.resolve(args[0])),
  purge: vi.fn(),
  Plots: { resize: vi.fn() },
}));
vi.mock("plotly.js-dist-min", () => ({ default: plotly }));

const T0 = Date.parse("2022-04-21T16:00:00Z");
const MIN = 60_000;

function ev(minute: number, overrides: Partial<SeismicEvent> = {}): SeismicEvent {
  return {
    origin_utc: new Date(T0 + minute * MIN).toISOString(),
    x_ft: 100 + minute,
    y_ft: 200 + minute,
    depth_tvd_ft: 8_000 + 10 * minute,
    mw: 0.2,
    quality: "verified",
    cluster_id: "Cluster-1",
    error_ft: 12,
    location_method: "L2 msmx",
    ...overrides,
  };
}

const LOW = { quality: "low_confidence", location_method: "Boot msmx" } as const;
const EVENTS = prepareEvents([ev(1), ev(2, LOW), ev(3), ev(4, LOW), ev(5, { mw: null })]);
const PLANES: FaultPlane[] = [
  {
    plane_id: "Fault-1",
    cluster_id: "Cluster-1",
    strike_deg: 15,
    dip_deg: 80,
    normal: [0.951, -0.255, -0.174],
    centroid_ft: [103, 203, 8_030],
    n_events: 31,
    planarity: 0.9,
  },
];
const TRAJECTORY: WellTrajectoryPoint[] = [
  { x_ft: 0, y_ft: 0, depth_tvd_ft: 7_900, md_ft: null },
  { x_ft: 60, y_ft: 40, depth_tvd_ft: 8_300, md_ft: null },
  { x_ft: 120, y_ft: 80, depth_tvd_ft: 8_700, md_ft: null },
];

function renderCloud(tMs: number) {
  return render(
    <EventCloud3D
      events={EVENTS}
      tMs={tMs}
      planes={PLANES}
      trajectory={TRAJECTORY}
      trajectorySource="check_shot_fallback"
    />,
  );
}

function lastDraw(): { data: CloudTrace[]; layout: Partial<Layout> } {
  const call = plotly.react.mock.calls.at(-1);
  if (call === undefined) {
    throw new Error("Plotly.react was not called");
  }
  return { data: call[1] as CloudTrace[], layout: call[2] as Partial<Layout> };
}

function eventTraces(data: CloudTrace[]): Scatter3DTrace[] {
  return data.filter((t): t is Scatter3DTrace => t.uid.startsWith("events-"));
}

function drawnEventCount(): number {
  return eventTraces(lastDraw().data).reduce((n, t) => n + t.x.length, 0);
}

function setReducedMotion(matches: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (query: string) =>
      ({
        matches,
        media: query,
        onchange: null,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => true,
      }) as unknown as MediaQueryList,
  });
}

beforeEach(() => {
  plotly.react.mockClear();
  plotly.purge.mockClear();
});

afterEach(() => {
  Reflect.deleteProperty(window, "matchMedia");
});

describe("EventCloud3D", () => {
  it("draws only the events with origin <= the replay clock, and more as the clock advances", async () => {
    const { rerender } = renderCloud(T0 + 3 * MIN);
    await waitFor(() => expect(plotly.react).toHaveBeenCalled());
    expect(drawnEventCount()).toBe(3);
    // x_ft = 100 + origin minute: nothing after 16:03 UTC is on screen.
    for (const trace of eventTraces(lastDraw().data)) {
      for (const x of trace.x) {
        expect(x).toBeLessThanOrEqual(103);
      }
    }
    expect(screen.getByRole("figure", { name: "3D microseismic event cloud" })).toHaveAttribute(
      "data-visible-count",
      "3",
    );

    rerender(
      <EventCloud3D
        events={EVENTS}
        tMs={T0 + 5 * MIN}
        planes={PLANES}
        trajectory={TRAJECTORY}
        trajectorySource="check_shot_fallback"
      />,
    );
    await waitFor(() => expect(drawnEventCount()).toBe(5));
  });

  it("colors tiers, draws translucent planes, the labelled well path and a depth-down axis", async () => {
    renderCloud(T0 + 10 * MIN);
    await waitFor(() => expect(plotly.react).toHaveBeenCalled());
    const { data, layout } = lastDraw();

    const byUid = new Map(data.map((t) => [t.uid, t]));
    const verified = byUid.get("events-verified") as Scatter3DTrace;
    const low = byUid.get("events-low_confidence") as Scatter3DTrace;
    expect(verified.marker?.color).toBe(COLOR_TOKENS["--ecto"]);
    expect(low.marker?.color).toBe(COLOR_TOKENS["--ecto-dim"]);
    expect(low.marker?.symbol).not.toBe(verified.marker?.symbol);

    const meshes = data.filter((t): t is Mesh3DTrace => t.type === "mesh3d");
    expect(meshes).toHaveLength(1);
    expect(meshes[0].opacity).toBeGreaterThan(0);
    expect(meshes[0].opacity).toBeLessThan(1);

    const well = byUid.get("well") as Scatter3DTrace;
    expect(well.z).toEqual([7_900, 8_300, 8_700]);
    // The honesty labels are legend entries (the caption no longer repeats them).
    expect(layout.showlegend).toBe(true);
    expect(well.name).toBe("Well path: check-shot fallback (3 points, approximate)");
    expect(well.showlegend).toBe(true);
    expect(low.name).toBe("Low-confidence events (Bootstrap)");
    expect(low.showlegend).toBe(true);
    expect(meshes[0].name).toContain("patch size display only");
    expect(meshes[0].showlegend).toBe(true);
    expect(screen.getByText("Depth TVD positive down.")).toBeInTheDocument();

    expect(layout.scene?.zaxis?.autorange).toBe("reversed");
    expect(layout.scene?.zaxis?.title).toMatchObject({ text: "Depth TVD (ft, down)" });
  });

  it("shows the age glow when motion is allowed, and none under reduced motion", async () => {
    setReducedMotion(false);
    const { unmount } = renderCloud(T0 + 5 * MIN);
    await waitFor(() => expect(plotly.react).toHaveBeenCalled());
    const glow = lastDraw().data.find((t) => t.uid === "glow") as Scatter3DTrace | undefined;
    expect(glow?.x).toHaveLength(5);
    expect(screen.getByRole("figure")).toHaveAttribute("data-glow", "on");
    unmount();

    plotly.react.mockClear();
    setReducedMotion(true);
    renderCloud(T0 + 5 * MIN);
    await waitFor(() => expect(plotly.react).toHaveBeenCalled());
    expect(lastDraw().data.some((t) => t.uid === "glow")).toBe(false);
    expect(screen.getByRole("figure")).toHaveAttribute("data-glow", "off");
    expect(screen.getByText("Event glow off (reduced motion).")).toBeInTheDocument();
  });

  it("purges the plot on unmount", async () => {
    const { unmount } = renderCloud(T0 + 5 * MIN);
    await waitFor(() => expect(plotly.react).toHaveBeenCalled());
    unmount();
    expect(plotly.purge).toHaveBeenCalledTimes(1);
  });
});
