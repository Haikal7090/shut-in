/**
 * Lazy loader for Plotly (`plotly.js-dist-min`, about 4.6 MB minified).
 *
 * Plotly is reached only through this dynamic `import()`, so Vite splits it into its own chunk and
 * the main bundle stays small: the app shell, the clock and the panels render while the chart
 * chunk downloads. Every caller shares one request. A failed load (offline, a cold static host)
 * is not cached, so the next mount tries again.
 *
 * Do not add a static `import Plotly from "plotly.js-dist-min"` anywhere in app code: it would
 * pull the whole library back into the main chunk. Type-only imports are fine.
 */
export type PlotlyApi = typeof import("plotly.js-dist-min");

let pending: Promise<PlotlyApi> | null = null;

/** The Plotly module, loaded on first use. */
export function loadPlotly(): Promise<PlotlyApi> {
  pending ??= import("plotly.js-dist-min").then(
    (mod) => {
      // The package is a UMD bundle: bundlers expose it as the default export of the namespace.
      const ns = mod as unknown as PlotlyApi & { default?: PlotlyApi };
      return ns.default ?? ns;
    },
    (err: unknown) => {
      pending = null;
      throw err;
    },
  );
  return pending;
}
