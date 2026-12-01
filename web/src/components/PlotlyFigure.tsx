/**
 * Thin React wrapper around Plotly (no `react-plotly.js`, see web/README.md "Dependency choices").
 *
 * - **Lazy Plotly.** The library comes from `loadPlotly()` (a dynamic `import()`), so it is a
 *   separate chunk and never part of the main bundle. Until it arrives the figure shows a muted
 *   "Loading chart…" line; if it fails to load, "Chart unavailable". The rest of the app keeps
 *   working either way.
 * - **Updates.** Every change of `data`, `layout` or `config` (by identity) calls `Plotly.react`,
 *   which diffs against the current plot. Memoize the three props so a parent that re-renders per
 *   animation frame does not redraw.
 * - **Cheap layout-only updates.** The `ref` handle has `relayout(update)`: a `Plotly.relayout`
 *   queued after any pending draw, with calls coalesced while one is waiting. Use it for things
 *   that move often, such as a cursor shape. Dotted paths are allowed (`"shapes[1].x0"`). Plotly
 *   writes the update into the current layout object, and the next `Plotly.react` with a new
 *   `layout` replaces it, so re-apply after you pass a new layout.
 * - **Size.** Plotly fills the element (`autosize`); give the figure a definite height through
 *   `className`. A `ResizeObserver` calls `Plotly.Plots.resize` when the element changes size.
 * - **Cleanup.** Unmount calls `Plotly.purge`, which drops the plot and its listeners.
 * - `onRelayout` receives every `plotly_relayout` event: user zoom and pan, and also updates made
 *   through `relayout()`.
 *
 * Generic: it knows nothing about the charts it draws. Plotly does not run in jsdom; tests mock
 * `plotly.js-dist-min` with `vi.mock`.
 */
import { useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type Ref } from "react";
import type {
  Config,
  Data,
  Layout,
  LayoutUpdate,
  PlotlyHTMLElement,
  PlotRelayoutEvent,
} from "plotly.js-dist-min";

import { loadPlotly, type PlotlyApi } from "../charts/loadPlotly";

export interface PlotlyFigureHandle {
  /** Queue a layout-only update after pending draws. A no-op before the first draw. */
  relayout(update: LayoutUpdate): void;
}

export interface PlotlyFigureProps {
  data: Data[];
  layout: Partial<Layout>;
  config?: Partial<Config>;
  /** Classes of the outer element. It needs a definite height. */
  className?: string;
  onRelayout?: (event: PlotRelayoutEvent) => void;
  ref?: Ref<PlotlyFigureHandle>;
}

type LoadStatus = "loading" | "ready" | "error";

/** State of one mount (StrictMode mounts twice; each mount gets its own session). */
interface Session {
  readonly el: HTMLDivElement;
  plotly: PlotlyApi | null;
  /** Tail of the operation queue: draws and relayouts run in call order. */
  tail: Promise<void>;
  disposed: boolean;
  plotted: boolean;
  listening: boolean;
  pendingRelayout: LayoutUpdate | null;
}

function enqueue(session: Session, op: (plotly: PlotlyApi) => unknown): void {
  session.tail = session.tail.then(async () => {
    if (session.disposed || session.plotly === null) {
      return;
    }
    try {
      await op(session.plotly);
    } catch (err) {
      console.error("[PlotlyFigure] Plotly call failed", err);
    }
  });
}

/** `Plots.resize` rejects for a hidden element; that is not an error worth reporting. */
function resizeQuietly(plotly: PlotlyApi, el: HTMLElement): void {
  const result: unknown = plotly.Plots.resize(el);
  if (result instanceof Promise) {
    result.catch(() => undefined);
  }
}

export function PlotlyFigure({
  data,
  layout,
  config,
  className = "",
  onRelayout,
  ref,
}: PlotlyFigureProps) {
  const elRef = useRef<HTMLDivElement>(null);
  const sessionRef = useRef<Session | null>(null);
  const onRelayoutRef = useRef(onRelayout);
  const [status, setStatus] = useState<LoadStatus>("loading");

  useLayoutEffect(() => {
    onRelayoutRef.current = onRelayout;
  });

  // Mount: load Plotly, observe the size; unmount: purge. Declared before the draw effect so the
  // session exists when the first draw is queued.
  useEffect(() => {
    const el = elRef.current;
    if (el === null) {
      return undefined;
    }
    const session: Session = {
      el,
      plotly: null,
      tail: Promise.resolve(),
      disposed: false,
      plotted: false,
      listening: false,
      pendingRelayout: null,
    };
    session.tail = loadPlotly().then(
      (plotly) => {
        session.plotly = plotly;
        if (!session.disposed) {
          setStatus("ready");
        }
      },
      (err: unknown) => {
        console.error("[PlotlyFigure] Plotly failed to load", err);
        if (!session.disposed) {
          setStatus("error");
        }
      },
    );
    sessionRef.current = session;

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
      observer?.disconnect();
      if (sessionRef.current === session) {
        sessionRef.current = null;
      }
      // Synchronous, so a StrictMode remount on the same element draws after this purge.
      session.plotly?.purge(el);
    };
  }, []);

  useEffect(() => {
    const session = sessionRef.current;
    if (session === null) {
      return;
    }
    enqueue(session, async (plotly) => {
      // `Plotly.react` resolves with the graph div, which now has Plotly's `on()`.
      const gd: PlotlyHTMLElement | undefined = await plotly.react(session.el, data, layout, config);
      session.plotted = true;
      if (!session.listening && typeof gd?.on === "function") {
        gd.on("plotly_relayout", (event) => onRelayoutRef.current?.(event));
        session.listening = true;
      }
    });
  }, [data, layout, config]);

  useImperativeHandle(
    ref,
    () => ({
      relayout(update: LayoutUpdate) {
        const session = sessionRef.current;
        if (session === null || session.disposed) {
          return;
        }
        if (session.pendingRelayout !== null) {
          Object.assign(session.pendingRelayout, update);
          return;
        }
        session.pendingRelayout = { ...update };
        enqueue(session, async (plotly) => {
          const patch = session.pendingRelayout;
          session.pendingRelayout = null;
          if (patch !== null && session.plotted) {
            await plotly.relayout(session.el, patch);
          }
        });
      },
    }),
    [],
  );

  return (
    <div className={`relative ${className}`} aria-busy={status === "loading"}>
      <div ref={elRef} className="h-full w-full" />
      {status === "ready" ? null : (
        <p className="pointer-events-none absolute inset-0 flex items-center justify-center text-xs text-text-muted">
          {status === "loading" ? "Loading chart…" : "Chart unavailable (Plotly failed to load)"}
        </p>
      )}
    </div>
  );
}
