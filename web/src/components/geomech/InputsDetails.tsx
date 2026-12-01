/**
 * Collapsible list of every input of one `SlipAssessment` with its unit and source
 * (product.md: "Show the assumptions behind every stress value, with its source").
 *
 * Values and citations come verbatim from `inputs` / `sources`. The list is only rendered while
 * open, so a panel with many planes stays light while the replay polls.
 */
import { useState } from "react";

import type { SlipAssessment } from "../../api/types";
import { fmtFixed } from "./fmt";

interface InputSpec {
  readonly label: string;
  readonly unit: string;
  readonly decimals: number;
}

/** Known keys of core `geomech/slip.py`, in reading order. Other keys follow, by name. */
const KNOWN_INPUTS: ReadonlyArray<readonly [string, InputSpec]> = [
  ["depth_tvd_ft", { label: "Centroid depth (TVD)", unit: "ft", decimals: 0 }],
  ["plane_strike_deg", { label: "Plane strike (RHR)", unit: "°", decimals: 0 }],
  ["plane_dip_deg", { label: "Plane dip", unit: "°", decimals: 0 }],
  ["sv_gradient_psi_per_ft", { label: "Sv gradient", unit: "psi/ft", decimals: 3 }],
  ["sv_psi", { label: "Sv", unit: "psi", decimals: 0 }],
  ["shmin_gradient_psi_per_ft", { label: "σhmin gradient", unit: "psi/ft", decimals: 3 }],
  ["shmin_psi", { label: "σhmin", unit: "psi", decimals: 0 }],
  ["shmax_range_min_psi_per_ft", { label: "SHmax range, min", unit: "psi/ft", decimals: 3 }],
  ["shmax_range_max_psi_per_ft", { label: "SHmax range, max", unit: "psi/ft", decimals: 3 }],
  ["shmax_min_psi", { label: "SHmax, band low end", unit: "psi", decimals: 0 }],
  ["shmax_mid_psi", { label: "SHmax, band middle", unit: "psi", decimals: 0 }],
  ["shmax_max_psi", { label: "SHmax, band high end", unit: "psi", decimals: 0 }],
  ["shmax_grid_n", { label: "SHmax grid points", unit: "", decimals: 0 }],
  ["shmax_azimuth_deg", { label: "SHmax azimuth", unit: "°", decimals: 0 }],
  ["p_pore_psi", { label: "Fluid pressure on plane", unit: "psi", decimals: 0 }],
  ["p_lower_bound_psi", { label: "Post-telemetry lower bound", unit: "psi", decimals: 0 }],
  ["p_upper_bound_psi", { label: "Post-telemetry upper bound", unit: "psi", decimals: 0 }],
  ["pore_pressure_gradient_psi_per_ft", { label: "Pore-pressure gradient", unit: "psi/ft", decimals: 3 }],
  ["p_ref_psi", { label: "ΔCFS reference pressure", unit: "psi", decimals: 0 }],
  ["sigma_n_at_shmax_mid_psi", { label: "σn at SHmax middle", unit: "psi", decimals: 0 }],
  ["tau_at_shmax_mid_psi", { label: "τ at SHmax middle", unit: "psi", decimals: 0 }],
  ["sigma_n_eff_min_psi", { label: "Smallest σn′ over the band", unit: "psi", decimals: 0 }],
  ["dtau_psi", { label: "Δτ", unit: "psi", decimals: 0 }],
  ["dsigma_n_eff_psi", { label: "Δσn′", unit: "psi", decimals: 0 }],
  ["mu", { label: "Friction coefficient μ", unit: "", decimals: 2 }],
];

const KNOWN = new Map(KNOWN_INPUTS);

/** Unit and decimals from the unit suffix of a key the table above does not list. */
function specFromKey(key: string, value: number): InputSpec {
  if (key.endsWith("_psi_per_ft")) return { label: key, unit: "psi/ft", decimals: 3 };
  if (key.endsWith("_psi")) return { label: key, unit: "psi", decimals: 0 };
  if (key.endsWith("_ft")) return { label: key, unit: "ft", decimals: 0 };
  if (key.endsWith("_deg")) return { label: key, unit: "°", decimals: 1 };
  return { label: key, unit: "", decimals: Number.isInteger(value) ? 0 : 3 };
}

function orderedKeys(inputs: Readonly<Record<string, number>>): string[] {
  const known = KNOWN_INPUTS.map(([key]) => key).filter((key) => Object.hasOwn(inputs, key));
  const rest = Object.keys(inputs)
    .filter((key) => !KNOWN.has(key))
    .sort();
  return [...known, ...rest];
}

export interface InputsDetailsProps {
  assessment: SlipAssessment;
  /** Summary text, e.g. "Inputs and sources". */
  summary?: string;
}

export function InputsDetails({ assessment, summary = "Inputs and sources" }: InputsDetailsProps) {
  const [open, setOpen] = useState(false);
  return (
    <details
      className="text-xs"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="cursor-pointer text-text-muted hover:text-text">{summary}</summary>
      {open ? (
        <dl className="mt-1 flex flex-col gap-1.5">
          {orderedKeys(assessment.inputs).map((key) => {
            const value = assessment.inputs[key];
            const spec = KNOWN.get(key) ?? specFromKey(key, value);
            const source = Object.hasOwn(assessment.sources, key) ? assessment.sources[key] : null;
            return (
              <div key={key} data-input={key} className="flex flex-col">
                <dt className="flex items-baseline justify-between gap-2">
                  <span className="text-text-muted">{spec.label}</span>
                  <span className="whitespace-nowrap">
                    <span className="num text-text">{fmtFixed(value, spec.decimals)}</span>
                    {spec.unit !== "" ? (
                      <span className="num text-text-muted">
                        {spec.unit === "°" ? spec.unit : ` ${spec.unit}`}
                      </span>
                    ) : null}
                  </span>
                </dt>
                <dd className="break-words text-text-muted">{source ?? "source not reported"}</dd>
              </div>
            );
          })}
        </dl>
      ) : null}
    </details>
  );
}
