/**
 * Well and stage facts (left column; design-system.md "Layout").
 *
 * Every time and count comes from the stage bundle or the `GET /stages` summary of the stage;
 * none is typed in by hand (the well name is the dataset's identifier). Counts make the event
 * filters explicit: catalogue rows ingested (check shots included), replay events (check shots
 * excluded, unlocated included) and located events (the 3D cloud). Memoised: the props change per
 * stage, not per frame.
 */
import { memo, type ReactNode } from "react";

import type { StageBundle, StageSummary } from "../api/types";
import { trajectoryLabel } from "../cloud3d/traces";
import { formatNumber, formatUtc } from "../util/format";

export interface StageFactsProps {
  readonly bundle: StageBundle;
  /** The stage's entry in `GET /stages`; `null` while that request is pending or failed. */
  readonly summary: StageSummary | null;
  /** Shut-in time (the bundle's `shut_in` key moment), UTC epoch ms. */
  readonly shutInMs: number | null;
}

function utcDate(iso: string): string {
  return iso.slice(0, 10);
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-text-muted">{label}</dt>
      <dd className="min-w-0 text-text">{children}</dd>
    </>
  );
}

function Count({ value }: { value: number }) {
  return <span className="num">{formatNumber(value, 0)}</span>;
}

function StageFactsView({ bundle, summary, shutInMs }: StageFactsProps) {
  return (
    <section aria-label="Well and stage facts" className="flex flex-col gap-2 rounded-md border border-border bg-surface p-3">
      <h2 className="text-sm font-semibold text-text">
        Well 16A(78)-32 · Stage <span className="num">{bundle.stage}</span>
      </h2>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
        <Fact label="Date (UTC)">
          <span className="num">{utcDate(bundle.t_start_utc)}</span>
        </Fact>
        <Fact label="Replay window">
          <span className="num">
            {formatUtc(bundle.t_start_utc)} → {formatUtc(bundle.t_end_utc)}
          </span>
          {utcDate(bundle.t_end_utc) !== utcDate(bundle.t_start_utc) ? (
            <span className="num text-text-muted"> ({utcDate(bundle.t_end_utc)})</span>
          ) : null}
        </Fact>
        {summary !== null ? (
          <Fact label="Pumping record (.FPA)">
            <span className="num">
              {formatUtc(summary.telemetry_start_utc)} → {formatUtc(summary.telemetry_end_utc)}
            </span>
          </Fact>
        ) : null}
        <Fact label="Shut-in">
          <span className="num">{shutInMs === null ? "not detected" : formatUtc(shutInMs)}</span>
        </Fact>
        {summary !== null ? (
          <>
            <Fact label="Catalogue rows ingested">
              <Count value={summary.n_ingested} />
            </Fact>
            <Fact label="Replay events (no check shots)">
              <Count value={summary.n_replay_events} />
            </Fact>
          </>
        ) : null}
        <Fact label="Located events (3D)">
          <Count value={bundle.events_3d.length} />
        </Fact>
        <Fact label="Fault planes fitted">
          <Count value={bundle.fault_planes.length} />
        </Fact>
        <Fact label="Well path">
          <span className="break-words">{trajectoryLabel(bundle.trajectory_source, bundle.well_trajectory.length)}</span>
        </Fact>
      </dl>
      <p className="text-[11px] leading-snug text-text-muted">
        From /stages/<span className="num">{bundle.stage}</span>/bundle and /stages. Datasets and authors: Data
        provenance (top bar).
      </p>
    </section>
  );
}

export const StageFacts = memo(StageFactsView);
