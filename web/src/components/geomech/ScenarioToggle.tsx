/**
 * σhmin scenario switch and its explanation (Requirement 8.2; domain-physics.md "Two σhmin
 * scenarios (do not hide this)").
 *
 * The copy describes the two scenarios qualitatively. Every number shown (the σhmin gradients)
 * and every citation comes from `SlipAssessment.inputs` / `sources` of the assessments the panel
 * has received (`ScenarioFactsMap`); a scenario that has not been loaded yet says so instead of
 * showing a number.
 */
import { useId } from "react";

import type { Scenario } from "../../api/types";
import { InfoIcon, InfoTooltip } from "../InfoTooltip";
import { fmtFixed } from "./fmt";
import type { ScenarioFacts, ScenarioFactsMap } from "./slipRows";

export const SCENARIOS: readonly Scenario[] = ["literature", "isip_upper_bound"];

export const SCENARIO_LABEL: Readonly<Record<Scenario, string>> = {
  literature: "Literature σhmin",
  isip_upper_bound: "ISIP upper bound",
};

const SCENARIO_SHORT: Readonly<Record<Scenario, string>> = {
  literature: "Literature",
  isip_upper_bound: "ISIP upper bound",
};

const SCENARIO_ABOUT: Readonly<Record<Scenario, string>> = {
  literature:
    "Default. σhmin from closure-pressure tests compiled by Brisson & Lecampion (2026). " +
    "With this lower σhmin, the bottomhole pressure while pumping can exceed the normal stress " +
    "on a plane: the plane is then hydraulically open and slip tendency is undefined.",
  isip_upper_bound:
    "σhmin implied by the instantaneous shut-in pressure (ISIP) in the job reports. The ISIP " +
    "sits well above the literature σhmin at the stimulation depth and the cause is unresolved " +
    "(near-wellbore or perforation effects at shut-in, fractures not normal to σhmin, " +
    "poroelastic or thermal stress changes, or the ISIP pick). Treat it as an upper bound.",
};

export interface ScenarioToggleProps {
  scenario: Scenario;
  onScenarioChange: (scenario: Scenario) => void;
  /** σhmin per scenario as last reported by the core. */
  facts: ScenarioFactsMap;
  className?: string;
}

function GradientValue({ facts, label }: { facts: ScenarioFacts | undefined; label: string }) {
  if (facts === undefined) {
    return <span className="text-text-muted">value shown once loaded</span>;
  }
  return (
    <span className="inline-flex items-baseline gap-1">
      <span className="num text-text">{fmtFixed(facts.gradientPsiPerFt, 3)}</span>
      <span className="num text-text-muted">psi/ft</span>
      {facts.source !== null ? (
        <InfoTooltip
          align="end"
          triggerLabel={`Source of the ${label} gradient`}
          triggerClassName="self-center text-text-muted hover:text-text"
          trigger={<InfoIcon />}
        >
          Source: {facts.source}
        </InfoTooltip>
      ) : null}
    </span>
  );
}

export function ScenarioToggle({ scenario, onScenarioChange, facts, className = "" }: ScenarioToggleProps) {
  const labelId = useId();
  return (
    <div className={`flex flex-col gap-2 ${className}`}>
      <div className="flex items-center justify-between gap-2">
        <span id={labelId} className="text-xs text-text-muted">
          σhmin scenario
        </span>
        <span className="text-xs">
          <span className="sr-only">Selected σhmin gradient: </span>
          <GradientValue facts={facts[scenario]} label={SCENARIO_LABEL[scenario]} />
        </span>
      </div>

      <div
        role="group"
        aria-labelledby={labelId}
        className="grid grid-cols-2 rounded-md border border-border bg-surface-2 p-0.5"
      >
        {SCENARIOS.map((s) => {
          const pressed = s === scenario;
          return (
            <button
              key={s}
              type="button"
              aria-pressed={pressed}
              data-scenario={s}
              onClick={() => {
                if (!pressed) onScenarioChange(s);
              }}
              className={`rounded px-2 py-1 text-xs font-medium ${
                pressed ? "bg-surface text-ecto shadow-sm ring-1 ring-ecto/50" : "text-text-muted hover:text-text"
              }`}
            >
              {SCENARIO_SHORT[s]}
            </button>
          );
        })}
      </div>

      <details className="group rounded-md border border-border bg-surface-2/50 px-2 py-1.5 text-xs">
        <summary className="cursor-pointer text-text-muted hover:text-text">
          Why two σhmin values? Published σhmin and the job-report ISIP disagree.
        </summary>
        <dl className="mt-2 flex flex-col gap-2">
          {SCENARIOS.map((s) => (
            <div key={s} className="flex flex-col gap-0.5">
              <dt className="flex flex-wrap items-baseline justify-between gap-x-2 font-medium text-text">
                <span>{SCENARIO_LABEL[s]}</span>
                <GradientValue facts={facts[s]} label={SCENARIO_LABEL[s]} />
              </dt>
              <dd className="leading-relaxed text-text-muted">
                {SCENARIO_ABOUT[s]}
                {facts[s]?.source != null ? (
                  <span className="mt-0.5 block break-words">Source: {facts[s]?.source}</span>
                ) : null}
              </dd>
            </div>
          ))}
        </dl>
        <p className="mt-2 leading-relaxed text-text-muted">
          The data do not decide between the two, so both stay available. Switch to compare slip
          tendency on the same planes.
        </p>
      </details>
    </div>
  );
}
