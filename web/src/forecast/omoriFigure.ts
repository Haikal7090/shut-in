/**
 * Plotly figure of the post-shut-in Omori decay (Requirement 11.3).
 *
 * Every point comes from `ForecastResult.omori_curve` (`n(t) = K / (c + t)^p` sampled by the
 * core); the "now" line sits at `omori_t_now_h` and the shaded forecast window runs from there to
 * the last curve point. Nothing is evaluated here. The y axis is logarithmic because the rate
 * falls by orders of magnitude after shut-in. Colors and fonts come from the design tokens.
 */
import type { Annotation, Data, Layout, Shape } from "plotly.js-dist-min";

import type { OmoriCurvePoint } from "../api/types";
import { mutedFont, themedAxis, themedLayout } from "../charts/chartTheme";
import { COLOR_TOKENS } from "../theme/tokens";

/** The decay curve, straight from the core's samples. */
export function buildOmoriData(curve: readonly OmoriCurvePoint[]): Data[] {
  return [
    {
      type: "scatter",
      mode: "lines",
      name: "Omori decay (shutin_core)",
      x: curve.map((point) => point.t_h_since_shut_in),
      y: curve.map((point) => point.rate_per_h),
      line: { color: COLOR_TOKENS["--ecto"], width: 2 },
      showlegend: false,
      hovertemplate: "%{x:.2f} h after shut-in<br>%{y:.3~g} events/h<extra></extra>",
    },
  ];
}

export interface OmoriLayoutInput {
  /** Hours from shut-in to the replay clock (`omori_t_now_h`); `null` draws no "now" line. */
  readonly tNowH: number | null;
  /** Hours since shut-in of the last curve point, the end of the forecast window. */
  readonly tEndH: number | null;
  /** Label of the forecast window, e.g. "next 24 h"; `null` for none. */
  readonly windowLabel: string | null;
}

export function buildOmoriLayout({ tNowH, tEndH, windowLabel }: OmoriLayoutInput): Partial<Layout> {
  const shapes: Partial<Shape>[] = [];
  const annotations: Partial<Annotation>[] = [];
  if (tNowH !== null && Number.isFinite(tNowH)) {
    if (tEndH !== null && Number.isFinite(tEndH) && tEndH > tNowH) {
      shapes.push({
        type: "rect",
        xref: "x",
        yref: "paper",
        x0: tNowH,
        x1: tEndH,
        y0: 0,
        y1: 1,
        fillcolor: COLOR_TOKENS["--surface-2"],
        line: { width: 0 },
        layer: "below",
      });
      if (windowLabel !== null) {
        annotations.push({
          x: tEndH,
          xref: "x",
          xanchor: "right",
          y: 1,
          yref: "paper",
          yanchor: "bottom",
          text: windowLabel,
          showarrow: false,
          font: mutedFont(10),
        });
      }
    }
    shapes.push({
      type: "line",
      xref: "x",
      yref: "paper",
      x0: tNowH,
      x1: tNowH,
      y0: 0,
      y1: 1,
      line: { color: COLOR_TOKENS["--text"], width: 1.25 },
      layer: "above",
    });
    annotations.push({
      x: tNowH,
      xref: "x",
      xanchor: "left",
      xshift: 3,
      y: 1,
      yref: "paper",
      yanchor: "bottom",
      text: "now",
      showarrow: false,
      font: { ...mutedFont(10), color: COLOR_TOKENS["--text"] },
    });
  }

  return {
    ...themedLayout(),
    margin: { l: 56, r: 12, t: 20, b: 40, pad: 0 },
    showlegend: false,
    hovermode: "closest",
    xaxis: themedAxis({
      title: { text: "Hours since shut-in", font: mutedFont(10), standoff: 4 },
      rangemode: "tozero",
    }),
    yaxis: themedAxis({
      type: "log",
      exponentformat: "power",
      title: { text: "Events ≥ Mc per hour", font: mutedFont(10), standoff: 6 },
    }),
    shapes,
    annotations,
  };
}
