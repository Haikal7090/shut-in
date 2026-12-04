# SHUT-IN web

React 19 + TypeScript + Vite 8 + Tailwind CSS 4 frontend for the SHUT-IN control room.
It builds to a static site (`dist/`) that needs no login and no external CDN.

## Scripts

| Command | What it does |
|---|---|
| `npm install` | Install dependencies (Node `^20.19.0 \|\| >=22.12.0`, npm) |
| `npm run dev` | Vite dev server |
| `npm run build` | Type-check (`tsc -b`) and build to `dist/` |
| `npm run preview` | Serve the built `dist/` locally |
| `npm run typecheck` | Type-check app, tests and config (`tsc -b`, no emit) |
| `npm run test` | Run Vitest once (`vitest --run`, jsdom) |
| `npm run gen:types` | Regenerate `openapi.json` and `src/types/api.d.ts` from the FastAPI app (needs Python, see below) |
| `npm run check:types` | Regenerate both into a temp dir; exit 1 and name the stale file if either committed copy differs |

## API contract and client

The Pydantic models in `core/shutin_core/schemas.py` are the single source of truth (tech.md rule 2).
`npm run gen:types` (`scripts/gen-types.mjs`) runs `api/scripts/export_openapi.py` to write
`openapi.json`, then openapi-typescript (default options, same bytes as
`openapi-typescript openapi.json -o src/types/api.d.ts`) to write `src/types/api.d.ts`. Commit both
files and never edit them by hand. Both are LF-only (`.gitattributes`), so the byte comparison in
`check:types` also holds on Windows with `core.autocrlf=true`.

Python is resolved in this order: `$SHUTIN_PYTHON`, the repository `.venv`
(`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` elsewhere), then `python3` / `python`.
That interpreter needs `pip install -e core[ingest] -e api`; no config or stage data is required.
Exit code 2 means no usable Python or the API cannot be imported.

- `src/api/types.ts`: aliases of the generated schemas (`StageBundle`, `ReplayState`,
  `SlipAssessment`, ...) and route-level helpers derived from `paths`. Import contract types from
  here.
- `src/api/client.ts`: `createApiClient()` (or the shared `api` instance) with one typed wrapper
  per route: `health`, `listStages`, `getBundle`, `getReplayState`, `getSeismicity`,
  `getFaultPlanes`, `postSlip`, `getSlipReplay`, `detectAlerts`, `postForecast`,
  `getProvenance`, `postMediumAlert`, `postMediumAsk`. The base URL comes from `VITE_API_BASE_URL` (default
  `http://localhost:8000`; an empty string means same origin). Times are epoch ms, `Date`, or
  timezone-aware ISO strings, and numbers and Dates are sent as `Z`-suffixed UTC. Every call
  accepts `{ signal, timeoutMs }`. Medium calls default to a 20 s timeout and also return
  `source` and `fallbackReason` from the `X-Medium-*` headers. Failures reject with `ApiError`
  (`kind`, `status`, `body`, `requestId`). A caller abort rejects with the `AbortError` itself
  (`isAbortError`).
- `src/api/client.test.ts` fails when `openapi.json` has a route the client does not wrap.

## Replay data

- `src/replay/clock.ts`: `useReplayClock` (UTC epoch ms, speeds 1×–600×, one state update per
  animation frame).
- `src/replay/useStageBundle.ts`: `useStageBundle(stage)` loads `GET /stages/{stage}/bundle` once
  per stage (cached for the page's life, aborted on stage change) and returns
  `{ status, bundle, prepared, error, retry }`. `prepared` holds the clock bounds
  (`tStartMs`, `tEndMs`, `tDemoStartMs`) and the parsed events and frames.
- `src/replay/visible.ts`: pure lookups on the prepared bundle. `visibleCount(events, t)` is the
  number of events with `origin <= t` (binary search, no allocation), `frameIndexAt(frames, t)`
  the frame at the cursor, `isPostTelemetry(frames, t)` true after the `.FPA` recording ends.
- `src/replay/useReplayState.ts`: `useReplayState({ stage, tMs, scenario, mu })` polls
  `GET /replay/state` and `GET /slip/replay`, throttled to one poll per 500 ms with one request
  in flight per endpoint. It never blocks the clock and keeps the last good values on error.

## App shell (LIVE, FORECAST and DEBRIEF modes)

- `src/App.tsx` owns the page state: the stage (user choice, else `default_stage` from
  `GET /stages` via `src/replay/useStages.ts`, else 3 while that is pending), the mode (`live` |
  `forecast` | `debrief`), the σhmin scenario, the last valid FORECAST inputs, one `useStageBundle`, the
  `useReplayClock` (opens paused at the bundle's `t_demo_start_utc`; a stage switch resets it
  there), `useReplayState`, and The Medium (`useMediumFeed` + `useAlertLoop`). Until a bundle is
  loaded, `useReplayState` gets an idle client, so nothing polls a placeholder time. Loading and
  errors replace only the body; the top bar stays usable.
- Layout: `src/components/TopBar.tsx` (wordmark, stage toggles, `role="tablist"` mode tabs,
  `role="timer"` UTC clock, compact traffic light, "Data provenance" button opening
  `ProvenanceDialog`, a native `<dialog>`). Below it a CSS grid: left ≈ 25 % (replay controls,
  scrubber, `LiveMetrics`, geomechanics, `StageFacts`), centre ≈ 50 %, right ≈ 25 % (The Medium).
  The three columns sit side by side and scroll independently from 1024 px (`lg`), so standard
  laptop and screen-recording viewports show all three; below that the page scrolls and The
  Medium moves under the other two.
- **Mode tabs** are a controlled tablist (`mode`, `onModeChange`, a tab and panel id per enabled
  mode). LIVE, FORECAST and DEBRIEF are selectable (`aria-selected`, `aria-controls`, roving
  `tabIndex`); ←/→, Home and End move focus over all tabs and select the enabled one they land
  on. A mode that is not built would stay focusable with `aria-disabled="true"` and a "coming
  soon" description. One `role="tabpanel"` element holds the body and takes the selected mode's
  ids; the other modes get empty `hidden` panels so `aria-controls` always resolves.
- **A mode switch swaps only the centre column**: LIVE shows the 3D cloud over the charts,
  FORECAST shows `ForecastPanel`, DEBRIEF shows `DebriefPanel`. The left column (geomechanics in every mode) and The Medium
  stay mounted, and the clock, the alert loop and the Medium feed live in the shell, so a switch
  never resets or pauses them. The cloud and the charts unmount in FORECAST and DEBRIEF (Plotly
  purged) and redraw on return.

## DEBRIEF mode

- `src/components/DebriefPanel.tsx` and `src/debrief/` (`useDebrief.ts`, `markdown.ts`): the
  stage's annotated timeline from `GET /debrief/timeline` (key moments and traffic-light
  changes, UTC; labels come from the core, thresholds are training settings) and a "Draft
  report" button that calls `POST /medium/report`.
- The report is Markdown drafted by The Medium from MCP tool results. The panel shows the three
  checks (`report_drafted`, `report_format_valid`, `every_number_cites_tool`) and `satisfied`
  with an icon and a text label each, any uncited numbers, the rendered report, the tools it
  cites and a Markdown download. A report that is not `satisfied` is labelled and still shown.
- No physics in the browser: every number is text the server produced.

## FORECAST mode

- `src/components/ForecastPanel.tsx` (parts in `src/components/forecast/`): operator inputs for
  added volume (bbl), pump rate (bpm) and magnitude thresholds (Mw, comma-separated, up to 10, or
  "Use the core defaults", which omits `m_values`). It shows what `POST /forecast` returned: Σ,
  b, Mc and N(≥Mc) as metric cards with source tooltips; a table of expected N(≥m) and
  P(M ≥ m) per threshold; the injection scenario used (volume to the clock, added volume, rate,
  pumping time); after shut-in, the Omori K, c, p, rate now, expected count over the horizon,
  the shut-in used (exactly as the result gives it) and a decay chart; and a collapsible
  "Parameters and sources" list of `parameters_used` and `sources`. No physics runs in the
  browser: every number is a result field, only rounded for display.
- `src/forecast/useForecast.ts`: one request in flight; at once on mount and on a stage change;
  400 ms after the last input change or paused clock move (aborting the request in flight);
  at most every 5 s of wall time while playing (waiting for a slow request instead of aborting
  it). Errors never throw into render and the last good result stays, labelled; `retry()`.
  It reports the clock and inputs the result was computed for, so the panel can show "Computed
  at HH:MM:SS UTC" and a "Stale · clock moved" badge.
- `src/forecast/inputs.ts`: the default inputs (500 bbl, 30 bpm, core-default magnitudes; operator
  inputs, not results), the client-side bounds (mirroring `ForecastRequest`; `inputs.test.ts`
  checks them against `openapi.json`) and the field parsing. Invalid fields block the request
  and say why; the API's 422 field messages are shown as well.
- `src/forecast/format.ts`: display rules that keep significant figures, so a tiny expected count
  never reads as 0: exactly 0 → "0"; ≥ 10^sig → integer; 0.001 ≤ |v| < 10^sig → `sig`
  significant figures; below 0.001 → "4.2 × 10⁻⁵". Expected counts use 3 significant figures
  from 1 up and 2 below; probabilities are percentages, "> 99.9" from 99.95 %, one decimal from
  10 %, else 2 significant figures.
- `src/forecast/omoriFigure.ts`: the decay chart from `omori_curve` (log y axis, events ≥ Mc per
  hour against hours since shut-in), a "now" line at `omori_t_now_h` and the forecast window
  shaded up to the last curve point. Token colors, no animation.
- Honesty copy is always visible: a model estimate (seismogenic index + Gutenberg–Richter, Omori
  after shut-in) computed by shutin_core from data up to the replay clock, not a regulatory
  forecast, plus the core's `sources.event_selection` note that low-confidence events count with
  approximate magnitudes. `insufficient_events`, `no_injected_volume` and the Omori statuses get a
  plain explanation and no numbers.
- Metric values at the cursor (`src/replay/cursorValues.ts`): the server replay state when it is
  for the exact instant on screen (i.e. paused), otherwise the downsampled bundle frame at the
  cursor (playing or scrubbing), with the source and instant in each card's tooltip. Window max
  Mw comes only from the server state.

## Charts (Plotly)

- **Plotly is lazy-loaded.** `src/charts/loadPlotly.ts` is the only place that imports
  `plotly.js-dist-min`, with a dynamic `import()`, so Vite emits it as its own chunk (about
  4.6 MB, 1.4 MB gzipped) and the main bundle stays small. Never add a static value import of
  it; type-only imports are fine. The build warns that this one chunk is over 500 kB; that is
  expected.
- `src/components/PlotlyFigure.tsx`: generic wrapper. `Plotly.react` when `data`, `layout` or
  `config` change (memoize them), `Plotly.purge` on unmount, `ResizeObserver` →
  `Plotly.Plots.resize`, and a `ref` handle whose `relayout(update)` queues a layout-only update
  (coalesced) for things that move often, such as a cursor.
- `src/components/TimeSeriesCharts.tsx` with `src/charts/timeSeriesFigure.ts`: treating
  pressure, slurry rate and event rate on one UTC axis. The cursor moves by shapes-only relayout
  at 12.5 Hz; traces are rebuilt only when the stage or the view range changes. Default view:
  first frame to 4 h after the last telemetry frame, widening to the full window once the clock
  passes it. The future is dimmed by a veil, and the region after the `.FPA` recording ends is
  shaded and labelled "no telemetry (.FPA ended)".
- `src/charts/eventRate.ts`: pure binning of the bundle's located events (verified and
  low-confidence counted separately), UTC-aligned bins whose width follows the visible span
  (5 min for a ~9 h view, 30 min for 75 h).
- `src/charts/chartTheme.ts`: dark template from the design tokens, `CHART_CONFIG` (no logo, no
  cloud-share button, minimal modebar). Charts never animate (`transition.duration = 0`).
- Plotly does not run in jsdom: tests `vi.mock("plotly.js-dist-min", ...)` with a `default`
  export holding `react`, `relayout`, `purge` and `Plots.resize` spies.

## Design tokens

Values come from `.kiro/steering/design-system.md`. They exist in two places, and
`src/theme/tokens.test.ts` fails if either one drifts from the steering table:

- `src/index.css`: CSS variables on `:root` (`--bg`, `--surface`, `--surface-2`, `--border`, `--text`,
  `--text-muted`, `--ecto`, `--ecto-dim`, `--tl-green`, `--tl-yellow`, `--tl-red`, `--pressure`, `--rate`).
  `@theme inline` maps each one to a Tailwind color with the same name, so classes read
  `bg-surface`, `text-text-muted`, `border-border`, `text-ecto`, `bg-tl-red/20`. The v4 arbitrary
  form `bg-(--ecto)` also works.
- `src/theme/tokens.ts`: the same values as literals (`COLOR_TOKENS["--ecto"]`) for Plotly, which
  takes color strings rather than CSS variables.

Tailwind's default palette is removed (`--color-*: initial`), so only design-system colors exist.
To allow a one-off color, add a token to the steering file first.

Fonts are self-hosted with `@fontsource` (imported in `src/main.tsx`):

- `font-sans`: Inter (400/500/600), the UI default.
- `font-mono`: JetBrains Mono (400/500). Use the `num` utility for numbers: monospace plus
  `font-variant-numeric: tabular-nums`. Units go next to values in `text-text-muted`.
- `font-display`: Cinzel 700 (Latin subset). Use it only for the "SHUT-IN" wordmark and title
  cards. The steering file does not name a display font, so this is a placeholder that can be
  changed in one place.

## Reduced motion

`src/index.css` turns off all CSS animations and transitions under
`prefers-reduced-motion: reduce`. For JavaScript-driven motion (the event glow in the 3D cloud),
use `usePrefersReducedMotion()` from `src/hooks/usePrefersReducedMotion.ts`. It follows OS
changes and returns `false` during SSR or when `matchMedia` is missing.

## Dependency choices

- **TypeScript is pinned to 5.x** (`^5.9.3`). `openapi-typescript` 7 declares a `typescript ^5.x`
  peer dependency, so the current TypeScript 7 release would break `npm install`.
- **Plotly:** `plotly.js-dist-min`. Since 4.x the package ships its own TypeScript types
  (`"types": "lib/index.d.ts"`), and TypeScript uses those, not `@types/plotly.js-dist-min`.
  Names differ from the DefinitelyTyped ones in places (`Annotation`, not `Annotations`; modebar
  button `sendChartToCloud`, not `sendDataToCloud`), and they include `LayoutUpdate` for
  dotted-path `relayout` keys. Charts use the thin wrapper `PlotlyFigure` (see "Charts"). `react-plotly.js` is not used because it peer-depends on the full `plotly.js`
  package, which npm would install alongside the minified bundle.
- **Tests:** Vitest + jsdom + Testing Library (`@testing-library/jest-dom/vitest` matchers) +
  fast-check for property tests. Vitest globals are off, so import `describe`/`it`/`expect`
  from `vitest`. Test files are `src/**/*.test.ts(x)`. They are type-checked through
  `tsconfig.test.json`, which adds Node types; app code (`tsconfig.app.json`) does not get them.
- `openapi-typescript` is used through its Node API by `npm run gen:types` (see
  "API contract and client"). The client uses plain `fetch`, so it adds no runtime dependency.

## Repository `.gitignore` gotchas

The root `.gitignore` comes from the Python template. It ignores any directory named `lib/`,
`env/`, `build/`, `dist/`, `var/`, `parts/` or `downloads/`, so do not use those names under
`src/`. Use `src/util/` instead of `src/lib/`.
