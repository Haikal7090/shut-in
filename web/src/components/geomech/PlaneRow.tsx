/**
 * One fault plane in the geomechanics panel (Requirements 7.5, 8.2a, 8.5, 8.5a).
 *
 * Header: plane id, strike / dip, event count and the angle to the published reference plane
 * with a within / outside tolerance mark (text, not colour alone). Body: one block per
 * `SlipAssessment` of the plane (two in post-telemetry mode: lower then upper bound), each with
 * the Ts band against μ or the hydraulically-open state, the fluid pressure on the plane, ΔCFS
 * and the inputs with their sources. Every number is a rounded core value.
 */
import { InfoIcon, InfoTooltip } from "../InfoTooltip";
import { InputsDetails } from "./InputsDetails";
import { SlipBand } from "./SlipBand";
import { DASH, fmtBearing, fmtFixed, fmtSigned } from "./fmt";
import {
  inputSource,
  inputValue,
  slipStatus,
  type BandVsMu,
  type BoundKind,
  type PlaneRowData,
  type SlipEntry,
} from "./slipRows";

export const HYDRAULICALLY_OPEN_LABEL = "Hydraulically open";
export const HYDRAULICALLY_OPEN_EXPLANATION =
  "σn′ ≤ 0: fluid pressure exceeds the normal stress on the plane, so slip tendency is undefined at this pressure.";

const BOUND_LABEL: Readonly<Record<BoundKind, string | null>> = {
  current: null,
  lower: "Lower bound · pre-job hydrostatic",
  upper: "Upper bound · last recorded shut-in",
  bounded: "Bounded pressure",
};

const VS_MU_TEXT: Readonly<Record<BandVsMu, string>> = {
  below: "below μ",
  reaches: "reaches μ",
  above: "above μ",
};

// Literal class names so Tailwind can find them.
const VS_MU_TONE: Readonly<Record<BandVsMu, string>> = {
  below: "text-text-muted",
  reaches: "text-tl-yellow",
  above: "text-tl-red",
};

function VsMuIcon({ vsMu }: { vsMu: BandVsMu }) {
  return (
    <svg viewBox="0 0 12 12" aria-hidden="true" data-icon={vsMu} className="size-3 shrink-0">
      {vsMu === "below" ? <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" /> : null}
      {vsMu === "reaches" ? <path d="M6 1 11.2 10.6H.8Z" fill="currentColor" /> : null}
      {vsMu === "above" ? (
        <polygon points="3.8,0.6 8.2,0.6 11.4,3.8 11.4,8.2 8.2,11.4 3.8,11.4 0.6,8.2 0.6,3.8" fill="currentColor" />
      ) : null}
    </svg>
  );
}

/** Two walls pushed apart: a plane held open by fluid pressure. */
function OpenIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" data-icon="hydraulically-open" className="size-3.5 shrink-0 text-ecto">
      <path d="M5.5 2v12M10.5 2v12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M3.5 8H.8m1.4-1.4L.8 8l1.4 1.4M12.5 8h2.7m-1.4-1.4L15.2 8l-1.4 1.4" stroke="currentColor" strokeWidth="1.2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function Unit({ children }: { children: string }) {
  return <span className="num text-text-muted">{children}</span>;
}

function SlipEntryView({ entry, scaleMax }: { entry: SlipEntry; scaleMax: number }) {
  const { assessment, bound } = entry;
  const status = slipStatus(assessment);
  const boundLabel = BOUND_LABEL[bound];
  const sigmaNEffMin = inputValue(assessment, "sigma_n_eff_min_psi");
  const pSource = inputSource(assessment, "p_pore_psi");
  const pRefSource = inputSource(assessment, "p_ref_psi");

  return (
    <div
      data-bound={bound}
      data-status={status.kind}
      className={`flex flex-col gap-1.5 ${bound === "upper" ? "border-t border-border pt-1.5" : ""}`}
    >
      {boundLabel !== null ? <p className="text-xs font-medium text-text-muted">{boundLabel}</p> : null}

      {status.kind === "band" ? (
        <>
          <SlipBand
            min={status.min}
            mid={status.mid}
            max={status.max}
            mu={status.mu}
            vsMu={status.vsMu}
            scaleMax={scaleMax}
          />
          <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 text-xs">
            <span>
              <span className="text-text-muted">Ts </span>
              <span className="num text-text" data-role="ts-min">{fmtFixed(status.min, 2)}</span>
              <span className="text-text-muted"> / </span>
              <span className="num font-semibold text-text" data-role="ts-mid">{fmtFixed(status.mid, 2)}</span>
              <span className="text-text-muted"> / </span>
              <span className="num text-text" data-role="ts-max">{fmtFixed(status.max, 2)}</span>
              <span className="text-text-muted"> min / mid / max</span>
            </span>
            <span className={`inline-flex items-center gap-1 ${VS_MU_TONE[status.vsMu]}`} data-role="vs-mu">
              <VsMuIcon vsMu={status.vsMu} />
              {VS_MU_TEXT[status.vsMu]} <span className="num">{fmtFixed(status.mu, 2)}</span>
            </span>
          </div>
        </>
      ) : status.kind === "open" ? (
        <div className="flex flex-col gap-0.5 rounded-md border border-dashed border-text-muted/60 bg-surface-2 px-2 py-1.5 text-xs">
          <span className="inline-flex items-center gap-1.5 font-semibold text-text">
            <OpenIcon />
            {HYDRAULICALLY_OPEN_LABEL}
          </span>
          <span className="leading-relaxed text-text-muted">{HYDRAULICALLY_OPEN_EXPLANATION}</span>
          {sigmaNEffMin !== null ? (
            <span className="text-text-muted">
              Smallest σn′ <span className="num text-text">{fmtSigned(sigmaNEffMin, 0)}</span> <Unit>psi</Unit>
              <span> · μ </span>
              <span className="num text-text">{fmtFixed(assessment.mu, 2)}</span>
            </span>
          ) : null}
        </div>
      ) : (
        <p className="rounded-md border border-border bg-surface-2 px-2 py-1.5 text-xs text-text-muted">
          Slip tendency unavailable{status.reason !== null ? ` (${status.reason})` : ""}.
        </p>
      )}

      <dl className="grid grid-cols-2 gap-x-3 text-xs">
        <div className="flex flex-col">
          <dt className="inline-flex items-center gap-1 text-text-muted">
            Pressure on plane
            {pSource !== null ? (
              <InfoTooltip
                triggerLabel={`Source of the pressure on ${assessment.plane_id}`}
                triggerClassName="text-text-muted hover:text-text"
                trigger={<InfoIcon className="size-3" />}
              >
                Source: {pSource}
              </InfoTooltip>
            ) : null}
          </dt>
          <dd>
            <span className="num text-text" data-role="p-pore">{fmtFixed(assessment.p_pore_psi, 0)}</span> <Unit>psi</Unit>
          </dd>
        </div>
        <div className="flex flex-col">
          <dt className="inline-flex items-center gap-1 text-text-muted">
            ΔCFS
            <InfoTooltip
              align="end"
              triggerLabel={`About ΔCFS on ${assessment.plane_id}`}
              triggerClassName="text-text-muted hover:text-text"
              trigger={<InfoIcon className="size-3" />}
            >
              Change in Coulomb failure stress from the reference pressure{" "}
              <span className="num">{fmtFixed(assessment.p_ref_psi, 0)}</span> psi. Positive moves the
              plane toward failure.
              {pRefSource !== null ? <span className="mt-1 block text-text-muted">Reference: {pRefSource}</span> : null}
            </InfoTooltip>
          </dt>
          <dd>
            <span className="num text-text" data-role="dcfs">{fmtSigned(assessment.dcfs_psi, 0)}</span> <Unit>psi</Unit>
          </dd>
        </div>
      </dl>

      <InputsDetails assessment={assessment} />
    </div>
  );
}

function ReferenceAngle({
  angleDeg,
  withinTolerance,
}: {
  angleDeg: number | null;
  withinTolerance: boolean | null;
}) {
  if (angleDeg === null) {
    return (
      <span className="text-xs text-text-muted" data-role="ref-angle">
        <span className="sr-only">Angle to reference plane: </span>∠ {DASH}
      </span>
    );
  }
  return (
    <span className="inline-flex items-baseline gap-1 text-xs" data-role="ref-angle">
      <span className="sr-only">Angle to reference plane: </span>
      <span aria-hidden="true" className="text-text-muted">∠</span>
      <span className="num text-text">{fmtFixed(angleDeg, 1)}°</span>
      {withinTolerance !== null ? (
        <span className={withinTolerance ? "text-text" : "text-tl-yellow"} data-within={withinTolerance ? "true" : "false"}>
          <span aria-hidden="true">{withinTolerance ? "✓ " : "✗ "}</span>
          {withinTolerance ? "within tolerance" : "outside tolerance"}
        </span>
      ) : null}
    </span>
  );
}

export interface PlaneRowProps {
  row: PlaneRowData;
  scaleMax: number;
}

export function PlaneRow({ row, scaleMax }: PlaneRowProps) {
  const first = row.entries[0]?.assessment;
  const strike = row.plane?.strike_deg ?? (first ? inputValue(first, "plane_strike_deg") : null);
  const dip = row.plane?.dip_deg ?? (first ? inputValue(first, "plane_dip_deg") : null);

  return (
    <li
      data-plane-id={row.planeId}
      aria-label={row.planeId}
      className="flex flex-col gap-2 rounded-md border border-border bg-surface px-3 py-2"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5">
        <span className="flex flex-wrap items-baseline gap-x-2">
          <span className="text-sm font-semibold text-text">{row.planeId}</span>
          {strike !== null && dip !== null ? (
            <span className="num text-xs text-text-muted">
              <span className="sr-only">strike </span>
              {fmtBearing(strike)} / {fmtFixed(dip, 0)}°
            </span>
          ) : null}
          {row.plane !== null ? (
            <span className="num text-xs text-text-muted">n {fmtFixed(row.plane.n_events, 0)}</span>
          ) : null}
        </span>
        <ReferenceAngle angleDeg={row.angleDeg} withinTolerance={row.withinTolerance} />
      </div>

      {row.entries.length === 0 ? (
        <p className="text-xs text-text-muted">Waiting for the slip assessment.</p>
      ) : (
        row.entries.map((entry, i) => (
          <SlipEntryView key={`${entry.bound}-${i}`} entry={entry} scaleMax={scaleMax} />
        ))
      )}
    </li>
  );
}
