/**
 * 3D microseismic event cloud (Requirements 4.2, 4.3, 7.4, 2.4, 10.3).
 *
 * Shows the events with origin `<=` the replay clock (`tMs`), sized by Mw and styled by location
 * tier (verified `--ecto` filled circles, low-confidence `--ecto-dim` open circles), a fading glow
 * on recent events, the well path with its source label, and the fitted fault planes as
 * translucent patches. Depth is positive down. The traces are built in `src/cloud3d/`.
 *
 * - **Plotly** is loaded with a dynamic `import()`, so it stays out of the main bundle. Until it
 *   arrives the view says "Loading 3D view…"; if it fails, the rest of the app keeps running.
 * - **Updates are cheap and throttled.** Everything that depends only on the bundle (tier columns,
 *   planes, well, extent) is built once per bundle: memoize `events`, `planes` and `trajectory` in
 *   the parent. Per clock change the component compares a draw signature (visible counts and glow
 *   state) and calls `Plotly.react` only when the picture changes, at most every
 *   `MIN_DRAW_INTERVAL_MS`; the latest clock wins. Event traces are reused while their counts
 *   are unchanged. The replay clock never waits for a draw.
 * - **Camera** survives updates (`uirevision`); the axes span the whole stage from the first
 *   frame, so they do not rescale while events appear.
 * - **Reduced motion** (`usePrefersReducedMotion`): no glow trace at all, so nothing fades or
 *   changes size frame to frame; the caption says the glow is off.
 * - **Labels:** the Plotly legend (top left) names the well-path source, the location tiers and
 *   the plane caveat; the one-line caption below keeps the depth convention and the glow note.
 * - **Size:** fills its parent; give the component a definite height through `className`.
 *   A `ResizeObserver` resizes the plot; unmount purges it.
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Config, Data, Layout } from "plotly.js-dist-min";

import type { FaultPlane, WellTrajectoryPoint } from "../api/types";
import {
  CLOUD_TIERS,
  type CloudTier,
  type FixedCloud,
  GLOW_WINDOW_DEFAULT_MS,
  type GlowOptions,
  type Scatter3DTrace,
  buildFixedCloud,
  cloudLayout,
  cloudTraces,
  createEventTraceMemo,
  drawSignature,
  visibleInTier,
} from "../cloud3d/traces";
import { usePrefersReducedMotion } from "../hooks/usePrefersReducedMotion";
import type { PreparedEvents } from "../replay/visible";

type PlotlyModule = typeof import("plotly.js-dist-min");

/** Minimum time between two `Plotly.react` calls (at most 10 redraws per second). */
export const MIN_DRAW_INTERVAL_MS = 100;

export const CLOUD_CONFIG: Partial<Config> = {
  displaylogo: false,
  showSendToCloud: false,
  // The ResizeObserver below resizes the plot; Plotly's window listener is not needed.
  responsive: false,
  modeBarButtonsToRemove: ["toImage"],
};

function loadPlotlyModule(): Promise<PlotlyModule> {
  return import("plotly.js-dist-min").then((mod) => {
    // A UMD bundle: bundlers expose it as the default export of the namespace.
    const ns = mod as unknown as PlotlyModule & { default?: PlotlyModule };
    return ns.default ?? ns;
  });
}

export interface EventCloud3DProps {
  /** The bundle's `events_3d`, prepared once with `prepareEvents` (memoize it). */
  events: PreparedEvents;
  /** Replay clock (UTC epoch ms). */
  tMs: number;
  /** The bundle's fitted fault planes. */
  planes: readonly FaultPlane[];
  /** The bundle's well path, in well order. */
  trajectory: readonly WellTrajectoryPoint[];
  /** `StageBundle.trajectory_source` ("GDR 1283 survey" or "check_shot_fallback"). */
  trajectorySource: string;
  /** Events younger than this glow (default 30 min). Display only. */
  glowWindowMs?: number;
  /** Classes of the outer element; it needs a definite height. */
  className?: string;
}

type LoadStatus = "loading" | "ready" | "error";

/** What a draw needs, refreshed on every render. */
interface DrawInputs {
  readonly fixed: FixedCloud;
  readonly eventTraceFor: (tier: CloudTier, count: number) => Scatter3DTrace;
  readonly tMs: number;
  readonly glow: GlowOptions;
  readonly layout: Partial<Layout>;
}

/** State of one mount (StrictMode mounts twice; each mount gets its own session). */
interface Session {
  plotly: PlotlyModule | null;
  disposed: boolean;
  drawing: boolean;
  /** A change arrived while a draw was in flight. */
  dirty: boolean;
  plotted: boolean;
  timer: ReturnType<typeof setTimeout> | null;
  lastDrawAt: number;
  lastSignature: string | null;
  lastFixed: FixedCloud | null;
  schedule: () => void;
}

function resizeQuietly(plotly: PlotlyModule, el: HTMLElement): void {
  // `Plots.resize` rejects for a hidden element; that is not worth reporting.
  const result: unknown = plotly.Plots.resize(el);
  if (result instanceof Promise) {
    result.catch(() => undefined);
  }
}

export function EventCloud3D({
  events,
  tMs,
  planes,
  trajectory,
  trajectorySource,
  glowWindowMs = GLOW_WINDOW_DEFAULT_MS,
  className = "h-full w-full",
}: EventCloud3DProps) {
  const reducedMotion = usePrefersReducedMotion();
  const glowEnabled = !reducedMotion && glowWindowMs > 0;

  const fixed = useMemo(
    () => buildFixedCloud(events, planes, trajectory, trajectorySource),
    [events, planes, trajectory, trajectorySource],
  );
  const eventTraceFor = useMemo(() => createEventTraceMemo(fixed.columns), [fixed]);
  // One layout object per mount: Plotly writes the user's camera into it.
  const layout = useMemo(() => cloudLayout(), []);

  const elRef = useRef<HTMLDivElement>(null);
  const sessionRef = useRef<Session | null>(null);
  const inputsRef = useRef<DrawInputs | null>(null);
  const [status, setStatus] = useState<LoadStatus>("loading");

  useLayoutEffect(() => {
    inputsRef.current = {
      fixed,
      eventTraceFor,
      tMs,
      glow: { enabled: glowEnabled, windowMs: glowWindowMs },
      layout,
    };
  });

  // Mount: load Plotly and observe the size; unmount: purge. Declared before the draw trigger so
  // the session exists when the first draw is requested.
  useEffect(() => {
    const el = elRef.current;
    if (el === null) {
      return undefined;
    }
    const session: Session = {
      plotly: null,
      disposed: false,
      drawing: false,
      dirty: false,
      plotted: false,
      timer: null,
      lastDrawAt: Number.NEGATIVE_INFINITY,
      lastSignature: null,
      lastFixed: null,
      schedule: () => undefined,
    };

    const run = () => {
      session.timer = null;
      const plotly = session.plotly;
      const inputs = inputsRef.current;
      if (session.disposed || plotly === null || inputs === null) {
        return;
      }
      const signature = drawSignature(inputs.fixed, inputs.tMs, inputs.glow);
      if (session.plotted && inputs.fixed === session.lastFixed && signature === session.lastSignature) {
        return; // same picture as on screen
      }
      session.lastFixed = inputs.fixed;
      session.lastSignature = signature;
      session.lastDrawAt = performance.now();
      session.drawing = true;
      session.dirty = false;
      const data = cloudTraces(inputs.fixed, inputs.eventTraceFor, inputs.tMs, inputs.glow);
      Promise.resolve()
        .then(() => plotly.react(el, data as unknown as Data[], inputs.layout, CLOUD_CONFIG))
        .then(
          () => {
            session.plotted = true;
          },
          (err: unknown) => {
            session.lastSignature = null; // retry on the next change
            console.error("[EventCloud3D] Plotly.react failed", err);
          },
        )
        .finally(() => {
          session.drawing = false;
          if (session.dirty) {
            session.schedule();
          }
        });
    };

    session.schedule = () => {
      if (session.disposed || session.plotly === null) {
        return; // the load callback schedules the first draw
      }
      if (session.drawing) {
        session.dirty = true;
        return;
      }
      if (session.timer !== null) {
        return; // the pending draw reads the latest inputs
      }
      const wait = session.lastDrawAt + MIN_DRAW_INTERVAL_MS - performance.now();
      if (wait <= 0) {
        run();
      } else {
        session.timer = setTimeout(run, wait);
      }
    };
    sessionRef.current = session;

    loadPlotlyModule().then(
      (plotly) => {
        if (session.disposed) {
          return;
        }
        session.plotly = plotly;
        setStatus("ready");
        session.schedule();
      },
      (err: unknown) => {
        console.error("[EventCloud3D] Plotly failed to load", err);
        if (!session.disposed) {
          setStatus("error");
        }
      },
    );

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => {
        if (!session.disposed && session.plotted && session.plotly !== null) {
          resizeQuietly(session.plotly, el);
        }
      });
      observer.observe(el);
    }

    return () => {
      session.disposed = true;
      if (session.timer !== null) {
        clearTimeout(session.timer);
        session.timer = null;
      }
      observer?.disconnect();
      if (sessionRef.current === session) {
        sessionRef.current = null;
      }
      session.plotly?.purge(el);
    };
  }, []);

  useEffect(() => {
    sessionRef.current?.schedule();
  }, [fixed, tMs, glowEnabled, glowWindowMs]);

  let visible = 0;
  for (const tier of CLOUD_TIERS) {
    visible += visibleInTier(fixed.columns[tier], tMs);
  }

  return (
    <figure
      className={`flex min-h-0 flex-col ${className}`}
      aria-label="3D microseismic event cloud"
      data-glow={glowEnabled ? "on" : "off"}
      data-visible-count={visible}
    >
      <div className="relative min-h-0 flex-1" aria-busy={status === "loading"}>
        <div ref={elRef} className="absolute inset-0" />
        {status === "ready" ? null : (
          <p className="pointer-events-none absolute inset-0 flex items-center justify-center text-xs text-text-muted">
            {status === "loading" ? "Loading 3D view…" : "3D view unavailable (Plotly failed to load)"}
          </p>
        )}
      </div>
      {/* One line. The well-path source, the low-confidence tier and the plane caveat are the
          legend's trace names (top left of the plot), so they are not repeated here. */}
      <figcaption className="flex gap-x-4 overflow-hidden whitespace-nowrap px-2 py-1 text-xs text-text-muted">
        <span>Depth TVD positive down.</span>
        {reducedMotion ? <span>Event glow off (reduced motion).</span> : null}
      </figcaption>
    </figure>
  );
}
