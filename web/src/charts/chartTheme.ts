/**
 * Dark Plotly template for the 2D charts, built from the design tokens (design-system.md).
 *
 * Plotly takes color strings, not CSS variables, so colors come from `COLOR_TOKENS` and fonts
 * from `FONT_TOKENS`. UI text uses Inter; tick labels and hover values use JetBrains Mono.
 * Charts never animate (`transition.duration = 0`), which also satisfies
 * `prefers-reduced-motion` without a separate branch.
 */
import type { Config, Font, Layout, LayoutAxis } from "plotly.js-dist-min";

import { COLOR_TOKENS, FONT_TOKENS } from "../theme/tokens";

/** `rgba(r, g, b, alpha)` for a `#RRGGBB` token (Plotly reads CSS colors). */
export function withAlpha(hex: string, alpha: number): string {
  const match = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
  if (match === null) {
    throw new RangeError(`expected a #RRGGBB color, got "${hex}"`);
  }
  const [r, g, b] = match.slice(1).map((h) => Number.parseInt(h, 16));
  const a = Math.min(1, Math.max(0, alpha));
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

/** Small UI text (axis titles, labels): Inter in `--text-muted`. */
export function mutedFont(size = 10): Partial<Font> {
  return { family: FONT_TOKENS.sans, size, color: COLOR_TOKENS["--text-muted"] };
}

/** Numbers (ticks): JetBrains Mono in `--text-muted`. */
export function numberFont(size = 10): Partial<Font> {
  return { family: FONT_TOKENS.mono, size, color: COLOR_TOKENS["--text-muted"] };
}

/** Axis styling shared by every cartesian axis: `--border` grid and lines, mono ticks. */
export function themedAxis(overrides: Partial<LayoutAxis> = {}): Partial<LayoutAxis> {
  return {
    color: COLOR_TOKENS["--text-muted"],
    gridcolor: COLOR_TOKENS["--border"],
    linecolor: COLOR_TOKENS["--border"],
    zerolinecolor: COLOR_TOKENS["--border"],
    tickfont: numberFont(),
    showline: false,
    zeroline: false,
    automargin: false,
    ...overrides,
  };
}

/**
 * Layout defaults: `--surface` paper, a transparent plot area (so paper-referenced shapes on the
 * lower layer stay visible), muted Inter text, mono hover values, no transitions.
 */
export function themedLayout(): Partial<Layout> {
  return {
    autosize: true,
    paper_bgcolor: COLOR_TOKENS["--surface"],
    plot_bgcolor: "rgba(0, 0, 0, 0)",
    font: mutedFont(11),
    hoverlabel: {
      bgcolor: COLOR_TOKENS["--surface-2"],
      bordercolor: COLOR_TOKENS["--border"],
      font: { family: FONT_TOKENS.mono, size: 11, color: COLOR_TOKENS["--text"] },
    },
    transition: { duration: 0 },
  };
}

/** Plotly config: no logo, no cloud-share button (on by default in Plotly 4), a minimal modebar. */
export const CHART_CONFIG: Partial<Config> = {
  displaylogo: false,
  showSendToCloud: false,
  // PlotlyFigure resizes on ResizeObserver; Plotly's own window listener is not needed.
  responsive: false,
  scrollZoom: false,
  doubleClick: "reset",
  modeBarButtonsToRemove: [
    "select2d",
    "lasso2d",
    "autoScale2d",
    "zoomIn2d",
    "zoomOut2d",
    "toImage",
    "sendChartToCloud",
  ],
};
