import { createRef } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import type { Config, Data, Layout, LayoutUpdate } from "plotly.js-dist-min";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PlotlyFigure, type PlotlyFigureHandle } from "./PlotlyFigure";

// Plotly does not run in jsdom: replace the lazily imported module with spies.
const plotly = vi.hoisted(() => ({
  react: vi.fn<
    (el: HTMLElement, data: Data[], layout?: Partial<Layout>, config?: Partial<Config>) => Promise<HTMLElement>
  >((el) => Promise.resolve(el)),
  relayout: vi.fn<(el: HTMLElement, update: LayoutUpdate) => Promise<HTMLElement>>((el) =>
    Promise.resolve(el),
  ),
  purge: vi.fn<(el: HTMLElement) => void>(),
  Plots: { resize: vi.fn<(el: HTMLElement) => void>() },
}));
vi.mock("plotly.js-dist-min", () => ({ default: plotly }));

const DATA: Data[] = [{ type: "scatter", x: [1, 2], y: [3, 4] }];
const LAYOUT: Partial<Layout> = { title: { text: "a" } };
const CONFIG: Partial<Config> = { displaylogo: false };

beforeEach(() => {
  vi.clearAllMocks();
});

describe("PlotlyFigure", () => {
  it("loads Plotly lazily and draws with Plotly.react", async () => {
    render(<PlotlyFigure data={DATA} layout={LAYOUT} config={CONFIG} className="h-40" />);
    expect(screen.getByText("Loading chart…")).toBeInTheDocument();

    await waitFor(() => expect(plotly.react).toHaveBeenCalledTimes(1));
    const [el, data, layout, config] = plotly.react.mock.calls[0];
    expect(el).toBeInstanceOf(HTMLDivElement);
    expect(data).toBe(DATA);
    expect(layout).toBe(LAYOUT);
    expect(config).toBe(CONFIG);
    await waitFor(() => expect(screen.queryByText("Loading chart…")).toBeNull());
  });

  it("redraws only when data, layout or config change, and purges on unmount", async () => {
    const { rerender, unmount } = render(<PlotlyFigure data={DATA} layout={LAYOUT} />);
    await waitFor(() => expect(plotly.react).toHaveBeenCalledTimes(1));

    rerender(<PlotlyFigure data={DATA} layout={LAYOUT} />);
    const nextLayout: Partial<Layout> = { title: { text: "b" } };
    rerender(<PlotlyFigure data={DATA} layout={nextLayout} />);
    await waitFor(() => expect(plotly.react).toHaveBeenCalledTimes(2));
    expect(plotly.react.mock.calls[1][2]).toBe(nextLayout);

    const el = plotly.react.mock.calls[0][0];
    unmount();
    expect(plotly.purge).toHaveBeenCalledWith(el);
  });

  it("queues relayout after the draw and merges calls made while one is waiting", async () => {
    const ref = createRef<PlotlyFigureHandle>();
    render(<PlotlyFigure ref={ref} data={DATA} layout={LAYOUT} />);

    act(() => {
      ref.current?.relayout({ "shapes[0].x0": 1 });
      ref.current?.relayout({ "shapes[0].x0": 2, "shapes[0].visible": true });
    });

    await waitFor(() => expect(plotly.relayout).toHaveBeenCalledTimes(1));
    expect(plotly.react).toHaveBeenCalledTimes(1);
    expect(plotly.react.mock.invocationCallOrder[0]).toBeLessThan(
      plotly.relayout.mock.invocationCallOrder[0],
    );
    expect(plotly.relayout.mock.calls[0][1]).toEqual({ "shapes[0].x0": 2, "shapes[0].visible": true });
  });
});
