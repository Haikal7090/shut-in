/**
 * DEBRIEF data for the panel (Requirements 12.1, 12.2).
 *
 * - **Timeline:** `GET /debrief/timeline` on mount and on a stage change; `retryTimeline()` asks
 *   again. A stage change drops the other stage's timeline and report.
 * - **Report:** `POST /medium/report` only when the operator asks (`draftReport()`): it runs several
 *   tool calls, so it is never started automatically. One request at a time; a stage change
 *   aborts it. A failure keeps the last report of the same stage and sets `reportError`.
 *
 * Errors never throw into render, and nothing here blocks the replay clock.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { api, isAbortError, type ApiClient } from "../api/client";
import type { ReportResponse, TimelineEntry } from "../api/types";

/** The part of the API client this hook uses (inject a stub in tests). */
export type DebriefClient = Pick<ApiClient, "getDebriefTimeline" | "postMediumReport">;

export interface UseDebriefResult {
  readonly timeline: readonly TimelineEntry[] | null;
  readonly timelineLoading: boolean;
  readonly timelineError: Error | null;
  readonly retryTimeline: () => void;
  readonly report: ReportResponse | null;
  readonly reporting: boolean;
  readonly reportError: Error | null;
  readonly draftReport: () => void;
}

function asError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

export function useDebrief(stage: number, client: DebriefClient = api): UseDebriefResult {
  const [timeline, setTimeline] = useState<readonly TimelineEntry[] | null>(null);
  const [timelineLoading, setTimelineLoading] = useState(true);
  const [timelineError, setTimelineError] = useState<Error | null>(null);
  const [timelineTry, setTimelineTry] = useState(0);
  const [report, setReport] = useState<ReportResponse | null>(null);
  const [reporting, setReporting] = useState(false);
  const [reportError, setReportError] = useState<Error | null>(null);
  const reportAbort = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setTimelineLoading(true);
    setTimelineError(null);
    client
      .getDebriefTimeline(stage, { signal: controller.signal })
      .then((entries) => {
        setTimeline(entries);
        setTimelineLoading(false);
      })
      .catch((err: unknown) => {
        if (isAbortError(err)) return;
        setTimelineError(asError(err));
        setTimelineLoading(false);
      });
    return () => controller.abort();
  }, [client, stage, timelineTry]);

  // A stage change drops the other stage's results and aborts a report in flight.
  useEffect(() => {
    setTimeline(null);
    setReport(null);
    setReportError(null);
    setReporting(false);
    return () => reportAbort.current?.abort();
  }, [stage]);

  const retryTimeline = useCallback(() => setTimelineTry((n) => n + 1), []);

  const draftReport = useCallback(() => {
    reportAbort.current?.abort();
    const controller = new AbortController();
    reportAbort.current = controller;
    setReporting(true);
    setReportError(null);
    client
      .postMediumReport(stage, { signal: controller.signal })
      .then((response) => {
        setReport(response);
        setReporting(false);
      })
      .catch((err: unknown) => {
        if (isAbortError(err)) return;
        setReportError(asError(err));
        setReporting(false);
      });
  }, [client, stage]);

  return {
    timeline,
    timelineLoading,
    timelineError,
    retryTimeline,
    report,
    reporting,
    reportError,
    draftReport,
  };
}
