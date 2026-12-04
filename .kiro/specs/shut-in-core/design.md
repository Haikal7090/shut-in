# Design Document

## Overview

SHUT-IN replays the Utah FORGE 16A(78)-32 April 2022 stimulation (3 stages) and turns
1-second pumping telemetry plus a 36,641-event microseismic catalogue into a live control
room. This document designs **P1**: LIVE replay, the geomechanics layer (fault planes, slip
tendency, ΔCFS), the traffic light, seismic statistics, and The Medium copilot. P2 (FORECAST)
and P3 (DEBRIEF) are covered as lighter extension points at the end so they do not put P1 at risk.

The system has one hard rule that shapes every layer: **LLMs never produce physics numbers**.
Every number the user sees is computed by the deterministic, pure Python core (`shutin_core`),
exposed through a FastAPI endpoint or an MCP tool, and carries its source. The Medium only
interprets and recommends, and it cites the tool behind each value.

### Design goals

1. **Deterministic, pure core.** Physics and statistics are pure functions over arrays and
   dataclasses, no I/O and no hidden globals, so every public function can carry a Hypothesis
   property test (per `tech.md`).
2. **One source of truth for contracts.** Pydantic v2 models in `shutin_core/schemas.py`;
   TypeScript types in `web/` are generated from them, never hand-written.
3. **Canonical time is UTC.** Source clocks are converted once, at ingest, with an explicit
   configurable offset recorded in metadata.
4. **Explicit units.** Field units everywhere (psi, bbl, bpm, ft, °F); SI only inside formulas
   that need it, converted at function boundaries. Unit suffixes live in variable names.
5. **Graceful degradation.** The replay loop never blocks on the LLM. Agent calls are async; a
   rule-based fallback produces alerts of the same shape when the LLM is slow or down.
6. **Scientific honesty is a feature.** Traffic-light thresholds are labelled training settings;
   location quality is visible; every stress value shows its source; two σhmin scenarios are both
   exposed, never hidden.

### Scope

| In scope (P1) | Deferred (P2/P3) |
|---|---|
| Ingest `.FPA` telemetry and GES `.xlsx` catalogue | FORECAST: seismogenic index, G–R, Omori (P2) |
| Clock alignment validation | DEBRIEF: annotated timeline, auto report (P3) |
| LIVE replay (clock, synced charts, 3D cloud) | |
| Traffic light | |
| Seismic stats: Mc, b-value with bootstrap | |
| Fault planes (PCA), slip tendency, ΔCFS | |
| The Medium: MCP tools, alerts, rule-based fallback | |
| FastAPI + MCP server + React/Plotly frontend | |

## Architecture

SHUT-IN is a four-layer system: a pure core, two servers over that core (REST and MCP), and a
React frontend. The core is the only place physics is computed; both servers call the same core
functions, and the MCP server is used both by The Medium in the app and by Kiro during development.

```mermaid
flowchart TB
  subgraph raw["Raw data (outside repo)"]
    FPA[".FPA telemetry (GDR 1379)"]
    XLSX["GES catalogue .xlsx (GDR 1558)"]
  end

  subgraph ingest["Offline ingest (scripts)"]
    ING["ingest + clock alignment"]
    SLICE["processed demo slices<br/>(JSON / Parquet, < 20 MB)"]
  end

  subgraph core["shutin_core (pure, deterministic, tested)"]
    SCH["schemas.py (Pydantic, single source of truth)"]
    RPL["replay"]
    STAT["seismic_stats (Mc, b, bootstrap)"]
    GEO["geomech (PCA planes, Ts, ΔCFS)"]
    TL["traffic_light"]
  end

  subgraph servers["Servers"]
    API["FastAPI (REST)"]
    MCP["MCP server (tools)"]
  end

  subgraph app["Frontend + agent"]
    WEB["React + TS + Plotly"]
    MED["The Medium (LLM adapter + rule-based fallback)"]
  end

  KIRO["Kiro IDE (dev-time MCP client)"]

  FPA --> ING
  XLSX --> ING
  ING --> SLICE
  SLICE --> RPL
  SCH --- RPL & STAT & GEO & TL
  RPL & STAT & GEO & TL --> API
  RPL & STAT & GEO & TL --> MCP
  API --> WEB
  MCP --> MED
  MCP --> KIRO
  MED --> WEB
```

### Layering rules

- `shutin_core` imports no web, no MCP, no file formats inside physics/stats modules. Ingest
  parsing lives in `shutin_core/ingest/` and is the only place that touches `.FPA`/`.xlsx`; it
  returns Pydantic models and does no physics.
- FastAPI and the MCP server are thin adapters. They validate inputs, call core functions, and
  serialize Pydantic results. They contain no physics arithmetic.
- The agent layer contains no arithmetic on physics quantities. It composes tool calls and renders
  text; a lint hook guards against hardcoded numbers (see `KIRO-SETUP.md`).

### Data flow at replay time

The frontend preloads a compact stage bundle once on stage selection so 60 fps playback and
scrubber drags update locally in `< 200 ms` without per-tick network latency, while authoritative
state, slip queries, and async copilot calls go through FastAPI.

```mermaid
sequenceDiagram
  participant UI as Frontend (replay clock)
  participant API as FastAPI
  participant Core as shutin_core
  participant Med as The Medium
  participant MCP as MCP server

  UI->>API: GET /stages/3/bundle
  API->>Core: build_stage_bundle(stage=3)
  Core-->>API: StageBundle (telemetry, sorted 3D events, key_moments, planes, well_trajectory)
  API-->>UI: StageBundle JSON (< 2 MB gzipped)
  UI->>UI: scrub / advance UTC clock locally (< 200 ms) + optional GET /replay/state, GET /slip/replay

  Note over UI,Med: alerts and Q&A run async, never block the loop
  UI-)API: POST /alerts/detect (elapsed data-time interval) -> list[AlertTrigger]
  UI-)API: POST /medium/alert (per trigger) or POST /medium/ask (async)
  API->>Med: handle_alert / handle_question
  Med->>MCP: get_replay_state / get_seismicity / assess_slip
  MCP->>Core: core functions
  Core-->>MCP: results with sources
  MCP-->>Med: tool results
  alt LLM responds within timeout
    Med->>Med: compose message from tool results
  else LLM slow or down
    Med->>Med: rule-based fallback (same schema)
  end
  Med-->>API: MediumMessage
  API--)UI: MediumMessage (append to alert feed)
```

The alert path is fire-and-forget from the UI's perspective: the replay loop advances the clock on
its own timer and the message is appended whenever it arrives. This satisfies the
"replay never pauses" requirement (9.4, 6).

## Components and Interfaces

### Core package layout

```
core/shutin_core/
  schemas.py          # Pydantic v2 models (single source of truth), incl. AppConfig, ToolEnvelope[T]
  errors.py           # FpaParseError, CatalogueParseError, StressConfigError
  config.py           # load_app_config(dict) -> AppConfig, read_yaml(path), traffic_light_config()
  filters.py          # events_for_stats, events_for_3d, verified_located
  ingest/
    fpa.py            # parse .FPA -> list[TelemetryFrame] + IngestMeta; source_to_utc helper
    catalogue.py      # parse GES .xlsx -> list[SeismicEvent] + counts
    alignment.py      # find_downhole_pump_start, measure_onset_lag, scan_offsets
    survey.py         # GDR 1283 survey -> well trajectory; check-shot fallback
    slices.py         # read/write processed per-stage slices (parquet + manifest.json)
  replay.py           # ReplayIndex, state_at, visible-event filtering
  key_moments.py      # compute_key_moments, level_changes
  traffic_light.py    # level from trailing window, change detection
  seismic_stats.py    # Mc (maxc+0.2), Aki-Utsu b-value, bootstrap, window_stats
  alerts.py           # detect_triggers: tl_change and slip_threshold AlertTriggers
  bundle.py           # build_stage_bundle (downsampling, key moments, planes, trajectory)
  repository.py       # StageRepository: cached per-stage index/planes/bundle, slip_at, provenance
  geomech/
    planes.py         # PCA plane fit per cluster -> FaultPlane; angle_to_reference
    slip.py           # slip tendency, DCFS, SHmax band, scenarios, post-telemetry pair
    stress.py         # load + validate stress_state.yaml -> StressState
    pressure.py       # bottomhole_pressure_psi, hydrostatic_pore_pressure_psi
  units.py            # explicit unit conversions (psi<->SI, bbl<->m3, deg)
  forecast.py         # P2: seismogenic index, G-R, Omori (extension point)
core/scripts/build_demo_slices.py   # offline ingest from an external raw-data path
core/tests/           # unit + Hypothesis property tests
```

`config/app.yaml` holds every non-stress setting (clock offset, traffic-light thresholds, alignment
thresholds, pressure constants, Medium timeout and slip-alert fraction, demo start per stage relative
to shut-in, `validation.plane_tolerance_deg`). `config/stress_state.yaml` holds the sourced stress values.
Both are read by scripts and adapters via `read_yaml`; core functions receive plain dicts or models.

### `shutin_core.ingest.fpa`

```python
def parse_fpa(text: str, clock_offset_h: float = -5.0) -> FpaIngestResult: ...
```

- Reads the `*Start date and time:` line, the `*Names of Data Channels:` block, and the
  tab-separated data rows.
- Selects channels `Time (min)`, `A1: Treating Pressure`, `A2: Line Pressure`, `Slurry Rate`,
  `A31: Temp`.
- Any value ≤ `SENTINEL_THRESHOLD` (−1,000) becomes `None` (missing), never a number. Because
  `TelemetryFrame.q_slurry_bpm` is non-optional, a row whose `Slurry Rate` is a sentinel is excluded
  and logged, never coerced to 0 (the real Stages 1–3 contain no such rows).
- A single helper `source_to_utc(t_local, clock_offset_h)` computes
  `t_utc = t_local - timedelta(hours=clock_offset_h)` (where `clock_offset_h = -5.0` denotes the
  UTC−5 source timezone, i.e. adding +5 h to reach UTC), stored timezone-aware; the applied timezone
  offset is recorded in `IngestMeta.clock_offset_h`. The alignment module reuses the same helper.
- Derives `v_inj_bbl` by cumulative trapezoidal integration of `q_slurry_bpm` over time.
- Takes `text` (not a path) so the function is pure and property-testable; a thin script reads the
  file and passes its contents.

### `shutin_core.ingest.catalogue`

```python
def parse_catalogue(rows: list[list[str]]) -> CatalogueIngestResult: ...
```

- Locates the header row whose trimmed leading cells start with `Source` then `Trig Date`,
  skipping the glossary rows above it; trims header whitespace.
- Parses origin time (UTC from `Origin Date` d/m/yyyy + `Origin Time`; string cells and
  `datetime`/number cells from the spreadsheet reader are both accepted), X/Y/depth (ft), Mw
  (`MomMag`, with −20 → missing), cluster id, quality, error, and location method.
- `Cluster == 0` is kept as `"Cluster-0"` (the main event cloud in Stages 2–3), not mapped to `None`.
- Maps `Location` to a `QualityTier`: `L2 msmx`→`verified`, `Boot msmx`→`low_confidence`,
  `Unloc msmx`→`unlocated`, `L2 Check`→`check_shot`. An unknown `Location` string raises
  `CatalogueParseError` naming the value. Unlocated events carry `None` coordinates.
- Returns both the full event list (including check shots) and the raw ingested row count, so
  Requirement 2.5 can assert counts before the exclusions of 2.4.

### `shutin_core.ingest.alignment`

```python
def find_downhole_pump_start(
    frames: Sequence[TelemetryFrame],
    min_rate_bpm: float = 1.0,
    min_pressure_psi: float = 500.0,
) -> datetime: ...   # source-clock (local) pump start

def measure_onset_lag(
    pump_start_local: datetime,
    event_times_utc: Sequence[datetime],
    offset_h: float,
) -> AlignmentResult: ...

def scan_offsets(
    pump_start_local: datetime,
    event_times_utc: Sequence[datetime],
    candidates_h: Sequence[float],
) -> list[AlignmentResult]: ...
```

- `find_downhole_pump_start` requires `q_slurry_bpm > 1.0` and `p_treat_psi > 500 psi`, so zero-pressure
  surface line priming (present in Stage 2, minutes 0–40) is not mistaken for downhole injection start.
- `measure_onset_lag` converts `pump_start_local` with `source_to_utc(pump_start_local, offset_h)`,
  counts located events in the 30 min before versus the first 30 min after that instant, and reports
  `pre_start_ratio = n_pre / max(1, n_post)` plus `passed = n_post > 0 and pre_start_ratio <= PRE_START_RATIO_MAX`
  (default 0.1, from `alignment.pre_start_ratio_max`). Taking the local pump start means the candidate
  offset moves the pump start relative to the events, which is what the property tests vary.
- `scan_offsets` evaluates a list of candidate offsets (the ingest script uses −7, −6, −5, −4, +5, +6)
  and identifies the passing offset with the lowest pre-start ratio.
- The configured offset's result is stored in the slice manifest and surfaced in the provenance panel
  (Requirement 3.3).

### `shutin_core.ingest.survey` and `shutin_core.ingest.slices`

- `parse_survey(rows)` builds the well trajectory from the GDR 1283 survey: East/North/TVD columns when
  present, otherwise minimum-curvature from MD/inclination/azimuth. `trajectory_from_check_shots(events)`
  is the depth-ordered fallback when the survey file is absent. The trajectory carries a source label
  (`"GDR 1283 survey"` or `"check_shot_fallback"`).
- `slices.py` writes and reads per-stage `telemetry.parquet` (full 1 s), `events.parquet` (all events,
  including check shots), `trajectory.parquet`, and `manifest.json` (`IngestMeta`, `n_ingested`,
  `AlignmentResult`, trajectory source, dataset credits). Reading returns Pydantic models with
  timezone-aware UTC datetimes. `core/scripts/build_demo_slices.py` reads raw files from `--raw-dir` or
  `SHUTIN_RAW_DIR`, runs `scan_offsets`, exits non-zero if the configured offset fails Requirement 3.2,
  and fails if `data/processed/` reaches 20 MB.

### `shutin_core.filters`

- `events_for_stats(events)` drops `check_shot`; `events_for_3d(events)` drops `unlocated` and
  `check_shot`; `verified_located(events)` feeds plane fitting (Requirement 2.4, Property 5).

### `shutin_core.replay`

```python
class ReplayIndex:
    def __init__(self, frames: list[TelemetryFrame], events: list[SeismicEvent]): ...
    def state_at(self, t_utc: datetime) -> ReplayState: ...
    def visible_events(self, t_utc: datetime) -> list[SeismicEvent]: ...
```

- `visible_events` returns exactly the events with `origin_utc <= t_utc` (growing cloud).
- `state_at` returns the telemetry frame at or before `t_utc`, the current `v_inj_bbl`, the
  traffic-light level over the trailing window, and a short recent-events summary.
- **Past the end of telemetry** (`.FPA` stops 13–34 min after shut-in): returns `q_slurry_bpm = 0`,
  `p_treat_psi = None`, `p_line_psi = None`, flag `post_telemetry = True`, and keeps serving
  seismic state (Requirement 4.6a).
- Before the telemetry start, `state_at` returns the first frame's pre-pump state (rate 0).
- The frontend owns the wall-clock timer and speed (1×–600×); the core is time-agnostic and only
  answers "what is the state at this UTC instant".

### `shutin_core.key_moments`, `alerts`, `bundle`, `repository`

```python
def compute_key_moments(frames, events, tl_cfg) -> list[KeyMoment]: ...
def level_changes(events, tl_cfg) -> list[LevelChangeEvent]: ...
def detect_triggers(prev_tl, curr_tl, prev_slips, curr_slips, mu, slip_alert_fraction,
                    stage, t_utc) -> list[AlertTrigger]: ...
def build_stage_bundle(...) -> StageBundle: ...

class StageRepository:
    @classmethod
    def load(cls, data_dir, app_cfg, stress) -> "StageRepository": ...
    def slip_at(self, stage, t_utc, scenario, mu) -> list[SlipAssessment]: ...
    def provenance(self, stage) -> ProvenanceInfo: ...
```

- `compute_key_moments` yields `breakdown` (rule documented in code, checked against the Stage 2 job
  summary of 6,817 psi @ 4.7 bpm), `max_pressure`, `shut_in` (last transition of rate to zero after
  pumping), `largest_event`, and `tl_change`. `level_changes` sweeps `level_at`/`detect_change` over
  event times and window-expiry times (event time + window) so level drops are captured.
- `detect_triggers` emits a `tl_change` trigger from `detect_change`, and a `slip_threshold` trigger
  when a plane's `ts_max` crosses `slip_alert_fraction · μ` upward (default 0.8). The triggering event
  tier is carried in `detail` so low-confidence triggers can be flagged (Requirement 5.4).
- `build_stage_bundle` downsamples telemetry while preserving extremes (the max-pressure sample stays
  exact), sets `events_3d` from `events_for_3d`, `t_end_utc = max(last event, shut_in + 4 h)`,
  `t_demo_start_utc` from the per-stage demo offset relative to shut-in in `config/app.yaml`, and
  `last_recorded_shutin_p_psi` from the last non-missing treating pressure after shut-in.
- `StageRepository` is the only stateful component: it caches per stage the `ReplayIndex`, fitted
  planes, bundle, alignment result and provenance. It contains no physics. `slip_at` derives bottomhole
  pressure from the frame with `bottomhole_pressure_psi`, or switches to `assess_slip_post_telemetry`
  when the frame is `post_telemetry`, so neither the UI nor the adapters compute bottomhole pressure.

### `shutin_core.traffic_light`

```python
def level_at(
    events: Sequence[SeismicEvent],
    t_utc: datetime,
    cfg: TrafficLightConfig,
) -> TrafficLightState: ...

def detect_change(prev: TrafficLightState, curr: TrafficLightState) -> LevelChangeEvent | None: ...
```

- Level is computed from the max Mw among events (from `events_for_stats`) in the trailing window ending at `t_utc`.
- Thresholds are configurable (defaults: yellow ≥ 0.5, red ≥ 1.0).
- Low-confidence (`low_confidence`) events count only when `cfg.include_low_confidence` is true
  (default true, but the triggering event's tier is reported so the alert can flag it).
- `detect_change` emits a `LevelChangeEvent` with time, triggering event, and thresholds used
  exactly when the level differs from the previous state.

### `shutin_core.seismic_stats`

```python
def completeness_mc(magnitudes: Sequence[float], bin_width: float = 0.1) -> float: ...

def b_value_aki_utsu(
    magnitudes: Sequence[float],
    mc: float,
    bin_width: float = 0.1,
    n_bootstrap: int = 200,
    seed: int | None = None,
) -> BValueResult | InsufficientData: ...
```

- `Mc` = magnitude of maximum curvature (mode of the binned frequency–magnitude distribution)
  + 0.2 (the standard robustness correction, Woessner & Wiemer 2005 — see Research notes).
- `b` = Aki–Utsu MLE `log10(e) / (mean(M) − (Mc − ΔM/2))` over events with `M ≥ Mc`.
- Bootstrap (default 200 resamples, seedable for deterministic tests) gives `b_std` and a
  confidence interval.
- With fewer than 50 events above Mc, returns `InsufficientData` rather than a number
  (Requirement 6.2).

### `shutin_core.geomech.planes`

```python
def fit_plane_pca(points_ft: NDArray, cluster_id: str) -> FaultPlane | None: ...
def fit_planes(events: Sequence[SeismicEvent], min_events: int = 30) -> list[FaultPlane]: ...
```

- Uses only `verified` (L2) located events. Fits one plane per cluster with ≥ 30 events (including
  the `Cluster-0` main cloud), with stable `plane_id = "Fault-{cluster}"`; clusters below the
  threshold return `None` / are skipped.
- PCA: the plane normal is the smallest-variance eigenvector of the centred coordinate covariance.
  Reports strike and dip (right-hand rule), centroid, `n_events`, and a planarity measure
  `1 − λ3/λ2` (ratio of the smallest to the middle eigenvalue).
- `angle_to_reference(plane, strike_deg, dip_deg) -> float` returns the acute angle in [0°, 90°]
  between plane normals (invariant to normal sign). It is used to report the angular difference
  between the fitted Stage 2–3 planes and the published mean plane (strike N15°E, dip 80°;
  Brisson & Lecampion 2026) as a validation metric (Requirement 7.5). The acceptance tolerance is
  `validation.plane_tolerance_deg` in `config/app.yaml` (30°, set from FORGE L2 data where the main
  clouds sit ~18.6°–19.3° from the reference and sub-clusters span 1.1°–27.1°).

### `shutin_core.geomech.stress` and `shutin_core.geomech.slip`

```python
def load_stress_state(cfg: dict) -> StressState: ...   # raises StressConfigError on missing source / TODO

def assess_slip(
    plane: FaultPlane,
    p_pore_psi: float,
    stress: StressState,
    scenario: ShminScenario = "literature",
    mu: float = 0.6,
    p_ref_psi: float | None = None,
) -> SlipAssessment: ...
```

- `load_stress_state` rejects any value lacking a `source`, or holding a `TODO`, with a clear
  message that names the offending key (Requirement 8.1).
- σhmin has two scenarios: `literature` (0.752 psi/ft, default) and `isip_upper_bound`
  (0.905 psi/ft). The scenario is an explicit argument.
- SHmax magnitude is poorly constrained, so slip tendency is evaluated across a uniform grid over
  the effective SHmax range `[max(shmin_selected, shmax_min), max(shmin_selected, shmax_max)]`
  (clamping the lower bound at `shmin_selected` so `SHmax ≥ σhmin` holds under `isip_upper_bound`)
  and returned as an ordered **band**: `ts_min`, `ts_mid` (median), `ts_max` (Requirement 8.2a).
  Using the ordered grid summary avoids assuming `Ts` is monotonic in `SHmax` (in normal faulting,
  raising `SHmax` toward `Sv` can lower shear traction on certain fault orientations).
- Resolves normal/shear traction on the plane from the stress tensor, computes
  `Ts = τ / (σn − p)` with `σn' = σn − p`, and `ΔCFS = Δτ − μ·Δσn'` relative to `p_ref_psi`
  (pre-job pore pressure). The sign convention is documented in code.
- When surface treating pressure is missing (post-telemetry shut-in),
  `assess_slip_post_telemetry(plane, p_lower_psi, p_upper_psi, ...)` returns a pair of assessments:
  upper = last recorded shut-in bottomhole pressure, lower = pre-job hydrostatic. Both carry
  `post_telemetry = True` so the UI can label them (Requirement 8.5a).
- `shutin_core.geomech.pressure` provides `bottomhole_pressure_psi(p_surface_psi, depth_tvd_ft,
  rho_ppg=8.4, p_friction_psi=0.0) = p_surface + 0.052·ρ·TVD − p_friction` and
  `hydrostatic_pore_pressure_psi(depth_tvd_ft, stress)`. Constants come from `config/app.yaml`.
- `load_stress_state` treats `shmax.preferred_psi_per_ft: null` as the documented "no preferred value",
  not as a missing source, and resolves each source key to a citation for the provenance panel.

### FastAPI (REST)

Serves pre-processed slices, stage bundles, computed state, and async copilot endpoints. All
responses are Pydantic models.

| Method + path | Returns |
|---|---|
| `GET /stages` | available stages, demo start time, telemetry/catalogue coverage |
| `GET /stages/{stage}/bundle` | `StageBundle` (chart telemetry, sorted 3D events, `key_moments`, `fault_planes`, `well_trajectory`) |
| `GET /replay/state?stage&t_utc` | `ReplayState` |
| `GET /seismicity?stage&t_from&t_to&min_quality` | events or `SeismicStats` |
| `GET /fault-planes?stage` | `list[FaultPlane]` + reference-angle validation metric (vs N15°E / 80°) |
| `POST /slip` (`plane_id`, `p_bh_psi`, `scenario`, `mu`) | `SlipAssessment` |
| `GET /slip/replay?stage&t_utc&scenario&mu` | `list[SlipAssessment]` for all planes via `StageRepository.slip_at` (post-telemetry pairs past the `.FPA` end) |
| `POST /alerts/detect` (`stage`, `t_prev_utc`, `t_utc`, `scenario`, `mu`) | `list[AlertTrigger]` from `detect_triggers` |
| `POST /medium/alert` (`AlertTrigger`) | `MediumMessage` |
| `POST /medium/ask` (`MediumQuestionRequest`) | `MediumMessage` |
| `GET /provenance?stage` (default 3) | `ProvenanceInfo`: datasets with authors, clock offset, stress sources, alignment result |
| `POST /forecast` (P2) | `ForecastResult` |

`GET /slip/replay` and `POST /alerts/detect` are additive to the original contract. They exist so the
frontend never computes bottomhole pressure or trigger logic itself. Config (`app.yaml`,
`stress_state.yaml`) and the `StageRepository` load at startup from `SHUTIN_DATA_DIR` (default
`data/processed`); CORS origins come from an environment variable; responses are gzip-compressed.

### MCP server (tools over the same core)

Built with the official Python MCP SDK; typed Python functions become tools, Pydantic return types
become the tool output schema. The same server backs The Medium and Kiro at dev time.

| Tool | Returns |
|---|---|
| `get_replay_state(t_utc)` | pressures, rate, cumulative volume, traffic-light level, recent events summary |
| `get_seismicity(t_from, t_to, min_quality)` | event list or stats (count, Mw max, b-value, Mc) |
| `get_fault_planes(stage)` | fitted planes (strike, dip, centroid, n_events, planarity) |
| `assess_slip(plane_id, p_bh_psi, scenario, mu)` | slip-tendency band, ΔCFS, stress inputs with sources |
| `forecast_seismicity(v_add_bbl, rate_bpm)` (P2) | expected N(≥M), P(M ≥ m), parameters used |

`get_replay_state(t_utc, stage=None)` resolves the stage from `t_utc` when `stage` is omitted. Every
tool returns a `ToolEnvelope[T]` (`tool`, `t_utc`, `result`, `sources`, flattened numeric `values`), so
The Medium can build `ToolCitation`s without re-reading the result. Tool bodies only call core and
repository functions and contain no arithmetic. The stdio entry point is `python -m shutin_mcp`, registered
for Kiro in `.kiro/settings/mcp.json`; the same FastMCP instance is hosted in the API process.

### The Medium (agent)

```python
class LLMAdapter(Protocol):
    async def complete(self, prompt: str, tools: list[ToolSpec], timeout_s: float) -> LLMResult: ...

class RuleBasedFallback:
    def alert(self, trigger: AlertTrigger, tool_results: ToolResults) -> MediumMessage: ...
    def answer(self, req: MediumQuestionRequest, tool_results: ToolResults) -> MediumMessage: ...
```

- Package layout: `citations.py` (number extraction and `check_message`), `tools.py` (`ToolClient`
  protocol and an MCP-backed in-process client), `llm.py` (`LLMAdapter`, `UnavailableLLMAdapter` as the
  default while no provider is chosen, `ScriptedLLMAdapter` for tests), `prompt.py`, `fallback.py`,
  `medium.py` (async `handle_alert` / `handle_question` orchestrator).
- Triggers: a traffic-light change, slip tendency crossing a configurable fraction of μ
  (`medium.slip_alert_fraction_of_mu`, default 0.8), or a free-text operator question
  (`POST /medium/ask`, Requirement 9.3). The timeout is `medium.llm_timeout_s` (default 4.0 s).
- On a trigger or question, the agent first calls MCP tools to fetch the numbers and their sources,
  then asks the LLM to compose a message **from those tool results only** (or decline plainly if
  the question cannot be answered from available data). The message records which tools it cited.
- If the LLM exceeds `timeout_s` or errors, `RuleBasedFallback` produces a `MediumMessage` with the
  same schema from the tool results (templated text). Either way the replay loop is untouched.
- A transcript check (automated test) verifies every physical/statistical number in a message
  matches a cited tool value within display-rounding tolerance, ignoring UTC clock tokens (e.g.
  `18:16:36 UTC`) and entity identifiers (`Stage 3`, `Fault-2`, `Cluster-1`) (Requirements 9.1, 9.5).

### Frontend (React + TypeScript + Plotly)

- Layout follows `design-system.md`: top bar (wordmark, stage, mode tabs, UTC clock, traffic
  light), left controls (play/pause, speed, scrubber with key-moment markers), centre 3D cloud +
  synced time-series, right The Medium panel.
- Preloads `StageBundle` on stage selection and binary-searches `origin_utc <= t_utc` locally so
  scrubber drags update all views well under 200 ms even over high-latency cloud connections.
- TS types in `web/src/types/` are generated from FastAPI's OpenAPI schema (`schemas.py` →
  `api/scripts/export_openapi.py` → `web/openapi.json` → `openapi-typescript`), never hand-written.
  Helper code lives in `web/src/util/` (the root `.gitignore` ignores `lib/`).
- The replay clock (`web/src/replay/clock.ts`) is a pure `advanceClock(tUtcMs, speed, dWallMs)` clamped
  to the stage range, with speeds 1×, 10×, 60×, 300×, 600×; it is the subject of Property 7.
- The alert loop throttles `POST /alerts/detect` over the elapsed data-time interval and fires
  `POST /medium/alert` per trigger without awaiting; slip bands come from `GET /slip/replay`.
- The geomechanics panel shows each plane's slip-tendency band against μ, the scenario toggle with an
  explanation of the two σhmin values (read from `SlipAssessment.inputs`/`sources`), post-telemetry
  lower/upper bounds, "hydraulically open" when `ts_*` is `null`, and the reference-angle metric.
- Pressure cards show "—" with a "no telemetry" label when `p_treat_psi`/`p_line_psi` are `null`.
- The provenance panel (`GET /provenance`) lists GDR 1379 and GDR 1558 with authors (Dyer, Karvounis &
  Bethmann, Geo-Energie Suisse; CC-BY), the clock offset, the stress-value sources, and the alignment
  result (Requirements 3.3, 10.2, 10.2a, 10.2b). It is reachable from the top bar. Criterion 10.2c
  makes 10.2–10.2b conditional on the panel's presence; the panel itself is required by 3.3.
- FORECAST and DEBRIEF tabs are disabled in P1.
- 3D cloud: Plotly `scatter3d`, event size ∝ Mw, colour by quality tier (verified `--ecto` vs
  low-confidence `--ecto-dim`), glow fading with event age; fault planes as translucent surfaces;
  well trajectory as a line (from GDR 1283 survey, or check-shot perforation fallback if absent).
- Traffic light shows colour + icon + text and a "training thresholds" tooltip (never colour alone).
- Honours `prefers-reduced-motion` (no pulsing/glow animation; instant transitions).

## Data Models

All models are Pydantic v2 in `shutin_core/schemas.py`. TypeScript definitions are generated from
FastAPI's OpenAPI 3.1 JSON Schema (`app.openapi()` → `npx openapi-typescript openapi.json -o web/src/types/api.d.ts`);
a save hook regenerates them so Python and TypeScript contracts never drift without Pydantic v2
union-parsing issues. Enumerations are shared the same way.

### Enumerations

```python
class QualityTier(str, Enum):
    verified = "verified"            # L2 msmx
    low_confidence = "low_confidence"  # Boot msmx
    unlocated = "unlocated"          # Unloc msmx
    check_shot = "check_shot"        # L2 Check (Status 4)

class TrafficLightLevel(str, Enum):
    green = "green"
    yellow = "yellow"
    red = "red"

ShminScenario = Literal["literature", "isip_upper_bound"]

class Severity(str, Enum):
    info = "info"
    warning = "warning"
    critical = "critical"
```

### Configuration and tool envelope (additive models)

```python
class AppConfig(BaseModel):          # mirrors config/app.yaml
    clock: ClockConfig               # pumping_clock_offset_h (default -5)
    traffic_light: TrafficLightConfig
    alignment: AlignmentConfig       # window_minutes, pre_start_ratio_max, min_pump_rate_bpm, min_pump_pressure_psi
    pressure: PressureConfig         # rho_ppg, p_friction_psi
    medium: MediumConfig             # llm_timeout_s, slip_alert_fraction_of_mu, llm_provider
    demo: DemoConfig                 # default_stage, per-stage demo start relative to shut-in (min)
    validation: ValidationConfig     # plane_tolerance_deg

class ToolEnvelope(BaseModel, Generic[T]):   # returned by every MCP tool
    tool: str
    t_utc: AwareDatetime
    result: T
    sources: dict[str, str]
    values: dict[str, float]         # flattened numbers The Medium turns into ToolCitations
```

All UTC fields use `AwareDatetime`, so naive datetimes are rejected at the schema layer.
`IngestMeta.start_local` stays naive because it is the raw source-clock reading.

### Ingest and telemetry

```python
class IngestMeta(BaseModel):
    source: str                      # e.g. "GDR 1379 .FPA Stage 3"
    clock_offset_h: float            # applied offset, recorded (Req 1.3)
    start_local: datetime
    n_rows: int

class TelemetryFrame(BaseModel):
    t_utc: datetime                  # tz-aware UTC
    p_treat_psi: float | None        # None when missing / post-telemetry
    p_line_psi: float | None
    q_slurry_bpm: float              # 0 after recording ends
    temp_f: float | None
    v_inj_bbl: float                 # cumulative, non-decreasing
    post_telemetry: bool = False

class FpaIngestResult(BaseModel):
    meta: IngestMeta
    frames: list[TelemetryFrame]
```

### Seismicity

```python
class SeismicEvent(BaseModel):
    origin_utc: datetime
    x_ft: float | None               # East; None when unlocated
    y_ft: float | None               # North
    depth_tvd_ft: float | None       # positive down
    mw: float | None                 # None when sentinel -20
    cluster_id: str | None
    quality: QualityTier
    error_ft: float | None
    location_method: str             # raw Location string

class CatalogueIngestResult(BaseModel):
    events: list[SeismicEvent]       # includes check shots
    n_ingested: int                  # raw count before exclusions (Req 2.5)

class BValueResult(BaseModel):
    b: float                         # positive, finite
    mc: float
    n_above_mc: int
    b_std: float                     # bootstrap
    b_ci_low: float
    b_ci_high: float

class InsufficientData(BaseModel):
    reason: Literal["insufficient_data"] = "insufficient_data"
    n_above_mc: int
    required: int = 50

class SeismicStats(BaseModel):
    count: int
    mw_max: float | None
    mc: float | None
    b: BValueResult | InsufficientData | None
```

### Geomechanics

```python
class StressGradient(BaseModel):
    psi_per_ft: float
    source: str                      # required; load fails if missing
    verification: str

class StressState(BaseModel):
    reference_depth_tvd_ft: float
    sv: StressGradient
    shmin_literature: StressGradient
    shmin_isip_upper_bound: StressGradient
    shmax_range_psi_per_ft: tuple[float, float]   # min, max (no preferred)
    pore_pressure: StressGradient
    shmax_azimuth_deg: float
    mu_default: float
    validation_plane_strike_deg: float            # 15 (N15E)
    validation_plane_dip_deg: float               # 80

class FaultPlane(BaseModel):
    plane_id: str
    cluster_id: str
    strike_deg: float                # 0..360, right-hand rule
    dip_deg: float                   # 0..90
    normal: tuple[float, float, float]  # unit vector
    centroid_ft: tuple[float, float, float]
    n_events: int                    # >= 30
    planarity: float                 # 0..1

class SlipAssessment(BaseModel):
    plane_id: str
    scenario: ShminScenario
    mu: float
    p_pore_psi: float
    ts_min: float | None             # ordered min <= mid <= max over effective SHmax grid; None if sigma_n' <= 0
    ts_mid: float | None
    ts_max: float | None
    dcfs_psi: float                  # relative to p_ref_psi
    p_ref_psi: float
    inputs: dict[str, float]         # stress inputs used
    sources: dict[str, str]          # source per input
    post_telemetry: bool = False     # bounded-pressure mode (Req 8.5a)
    reason: str | None = None        # e.g. "sigma_n_nonpositive" when hydraulically open
```

### Replay, traffic light, provenance

```python
class TrafficLightConfig(BaseModel):
    yellow_mw: float = 0.5
    red_mw: float = 1.0
    window_minutes: float = 30.0
    include_low_confidence: bool = True

class TrafficLightState(BaseModel):
    level: TrafficLightLevel
    window_mw_max: float | None
    triggering_event_utc: datetime | None
    triggering_tier: QualityTier | None
    thresholds: TrafficLightConfig

class LevelChangeEvent(BaseModel):
    t_utc: datetime
    from_level: TrafficLightLevel
    to_level: TrafficLightLevel
    triggering_event_utc: datetime | None
    triggering_tier: QualityTier | None
    thresholds: TrafficLightConfig

class KeyMoment(BaseModel):
    t_utc: datetime
    kind: Literal["breakdown", "max_pressure", "shut_in", "largest_event", "tl_change"]
    label: str

class WellTrajectoryPoint(BaseModel):
    x_ft: float
    y_ft: float
    depth_tvd_ft: float
    md_ft: float | None = None

class StageBundle(BaseModel):
    stage: int
    t_start_utc: datetime
    t_end_utc: datetime              # >= shut_in + 4 h (Req 4.6)
    t_demo_start_utc: datetime       # pre-set demo start (Req 10.1)
    last_recorded_shutin_p_psi: float | None
    telemetry: list[TelemetryFrame]  # downsampled for full-stage chart + scrubbing
    events_3d: list[SeismicEvent]    # located events sorted by origin_utc
    key_moments: list[KeyMoment]
    fault_planes: list[FaultPlane]
    well_trajectory: list[WellTrajectoryPoint]
    trajectory_source: str           # e.g. "GDR 1283 survey" or "check_shot_fallback"

class ReplayState(BaseModel):
    t_utc: datetime
    frame: TelemetryFrame
    traffic_light: TrafficLightState
    recent_events: list[SeismicEvent]
    n_visible: int
    post_telemetry: bool

class ProvenanceInfo(BaseModel):
    datasets: list[str]              # GDR 1379, GDR 1558 (authors)
    clock_offset_h: float
    stress_sources: dict[str, str]
    alignment: "AlignmentResult"

class AlignmentResult(BaseModel):
    offset_h: float
    n_pre_start_30min: int
    n_post_start_30min: int
    pre_start_ratio: float
    passed: bool
```

### The Medium

```python
class AlertTrigger(BaseModel):
    stage: int = 3
    kind: Literal["tl_change", "slip_threshold"]
    t_utc: datetime
    detail: dict[str, float | str]

class MediumQuestionRequest(BaseModel):
    stage: int
    t_utc: datetime
    question: str
    scenario: ShminScenario = "literature"

class ToolCitation(BaseModel):
    tool: str                        # e.g. "assess_slip"
    t_utc: datetime
    values: dict[str, float]         # numbers this tool produced

class MediumMessage(BaseModel):
    t_utc: datetime
    severity: Severity
    text: str
    citations: list[ToolCitation]    # every number in text traces here
    source: Literal["llm", "fallback"]
```

### DEBRIEF (P3 extension point)

```python
class TimelineEntry(BaseModel):      # P3 only
    t_utc: AwareDatetime
    kind: str
    label: str

class ReportResult(BaseModel):       # P3 only
    report_drafted: bool
    report_format_valid: bool
    every_number_cites_tool: bool
    satisfied: bool                  # conjunction of the three (Req 12.2c)
```

### Forecast (P2 extension point)

```python
class ForecastResult(BaseModel):     # P2 only; not built in P1
    sigma: float                     # seismogenic index
    b: float
    expected_n_ge_m: dict[float, float]   # m -> E[N(>=m)]
    prob_m_ge: dict[float, float]         # m -> P(M>=m)
    omori_params: dict[str, float] | None # K, c, p after shut-in
    parameters_used: dict[str, float]
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a
system — essentially, a formal statement about what the system should do. Properties serve as the
bridge between human-readable specifications and machine-verifiable correctness guarantees.*

These properties cover the pure, input-varying logic of the core (ingest, replay, statistics,
geomechanics) and the agent's provenance/fallback guarantees. Fixed-data checks (calibration maxima,
real row counts, the published-plane comparison) and UI rendering are covered by integration and
example tests in the Testing Strategy, not here. Hypothesis strategies are bounded by the valid
ranges in `domain-physics.md` (pressure 0–15,000 psi; rate 0–120 bpm; Mw −3…4; depth 0–12,000 ft;
b-value 0.3–3.0; μ 0.3–1.0).

### Property 1: FPA parse recovers channels and masks sentinels

*For any* synthetic `.FPA` text built from a start timestamp, a channel-name block, and
tab-separated 1 s rows, parsing recovers the selected channels (`p_treat_psi`, `p_line_psi`,
`q_slurry_bpm`, `temp_f`) with the correct row count, and every channel value ≤ −1,000 is stored as
missing (`None`) while every other value is preserved exactly.

**Validates: Requirements 1.1, 1.2**

### Property 2: Clock conversion is offset-exact and reversible

*For any* naive source timestamp and any timezone offset `clock_offset_h` in hours (e.g. `−5.0` for
UTC−5), the converted `t_utc = t_local − offset` is timezone-aware UTC, adding `clock_offset_h` back
returns the original naive instant, and the recorded `meta.clock_offset_h` equals the applied offset.

**Validates: Requirements 1.3**

### Property 3: Cumulative injected volume is a monotonic integral

*For any* non-negative slurry-rate series sampled at 1 s, the derived `v_inj_bbl` starts at 0, is
non-decreasing, and its final value equals the trapezoidal integral of the rate over time within
tolerance.

**Validates: Requirements 1.5**

### Property 4: Catalogue parse recovers fields, maps tiers, and masks the Mw sentinel

*For any* synthetic GES table with leading glossary rows and whitespace-padded headers, the parser
locates the header row (`Source`, `Trig Date`), and a render→parse round-trip recovers each event's
origin time (UTC), coordinates, cluster, error, and location method; every `Location` string in the
known set maps to exactly one `QualityTier`; and any `MomMag` equal to −20 becomes missing (`None`).

**Validates: Requirements 2.1, 2.2, 2.3**

### Property 5: Statistics and 3D filters enforce exclusions

*For any* list of seismic events, the statistics-input filter contains no `check_shot` events and
the 3D-view filter contains no `unlocated` events.

**Validates: Requirements 2.4**

### Property 6: Onset-lag measurement responds metamorphically to the offset

*For any* synthetic catalogue with a known onset relative to pump start, moving the candidate clock
offset shifts the measured pre-start versus post-start located-event counts (and their ratio) in the
expected direction, so the offset minimising pre-start events is recovered.

**Validates: Requirements 3.1**

### Property 7: Replay clock advances linearly with speed

*For any* replay speed (1×–600×) and any sequence of wall-time steps, the replay clock advances by
`speed × Δwall` and is monotonic non-decreasing in wall time.

**Validates: Requirements 4.1**

### Property 8: The visible event cloud is exactly the past cone of the clock

*For any* event set and any replay clock `t`, `visible_events(t)` equals exactly the events with
`origin_utc ≤ t`, and for `t1 ≤ t2` the visible set at `t1` is a subset of the visible set at `t2`
(the cloud only grows).

**Validates: Requirements 4.2**

### Property 9: State past the end of telemetry degrades cleanly

*For any* replay clock later than the last telemetry timestamp, `state_at` returns a frame with
`q_slurry_bpm == 0`, `p_treat_psi` and `p_line_psi` both `None`, `post_telemetry == True`, and no
error, while still returning the seismic state (visible events) for that instant.

**Validates: Requirements 4.6a**

### Property 10: Key-moment markers sit at their defining extrema

*For any* telemetry series and event set over a stage, the `max_pressure` key-moment time equals the
time of maximum `p_treat_psi`, the `largest_event` key-moment time equals the time of maximum `mw`,
and the `shut_in` marker precedes any trailing post-shut-in events.

**Validates: Requirements 4.5**

### Property 11: Traffic-light level is a monotonic step of window max magnitude

*For any* event window and any thresholds, the level matches the configured bands of the window
maximum Mw (green below yellow, yellow in `[yellow, red)`, red at or above red), and raising the
window maximum Mw never lowers the level.

**Validates: Requirements 5.1**

### Property 12: A level-change event is emitted exactly on a transition

*For any* pair of consecutive traffic-light states, `detect_change` returns a `LevelChangeEvent` if
and only if the levels differ, and the emitted event carries the time, the triggering event, and the
thresholds used.

**Validates: Requirements 5.2**

### Property 13: Low-confidence events affect the light only when the gate is open

*For any* event mix, with `include_low_confidence == False` the computed level depends only on
verified events; with it `True`, low-confidence events may raise the level and the triggering tier is
recorded in the state.

**Validates: Requirements 5.4**

### Property 14: b-value is well-formed and bracketed by its bootstrap interval

*For any* magnitude sample with at least 50 events above Mc, `Mc` equals the maximum-curvature mode
plus 0.2, the returned `b` equals the Aki–Utsu MLE formula within tolerance, `b` is positive and
finite, and `b_ci_low ≤ b ≤ b_ci_high`.

**Validates: Requirements 6.1, 6.3**

### Property 15: Below the event threshold, statistics refuse to invent a value

*For any* magnitude sample with fewer than 50 events above Mc, the b-value function returns
`InsufficientData` (never a numeric b); at 50 or more it returns a `BValueResult`.

**Validates: Requirements 6.2**

### Property 16: PCA plane fits are well-formed and respect the event threshold

*For any* set of clusters of verified events, `fit_planes` returns exactly one plane per cluster with
at least 30 events (and none for smaller clusters); every returned plane has a unit-length normal,
`dip_deg` in `[0, 90]`, and all fields (strike, centroid, `n_events`, planarity) populated.

**Validates: Requirements 7.1, 7.2**

### Property 17: PCA recovers the orientation of a known plane

*For any* known strike and any dip in `[15°, 80°]`, a cloud of at least 30 points sampled on that
plane with small noise yields a fitted strike within 5° (accounting for 360° wrap-around) **and** a
fitted dip within 5° of the known values; the test passes only when both hold.

**Validates: Requirements 7.3, 7.3a, 7.3b**

### Property 18: Slip tendency follows the formula, is an ordered band, and rises with pore pressure

*For any* fault plane and bottomhole pressure where `σn' = σn − p > 0` across the effective SHmax
range `[max(σhmin, SHmax_min), max(σhmin, SHmax_max)]`, the slip tendency at each grid point equals
`τ / (σn − p)` within tolerance, the summary band `(ts_min, ts_mid, ts_max)` (grid min, median, max)
satisfies `ts_min ≤ ts_mid ≤ ts_max` with populated inputs/sources and ΔCFS relative to the pre-job
pressure, and for any `p1 ≤ p2` (both keeping `σn' > 0` across the grid) each band statistic is
non-decreasing from `p1` to `p2`.

**Validates: Requirements 8.2a, 8.3, 8.4**

### Property 19: Stress-config loading blocks unsourced or TODO values

*For any* stress configuration in which a required value's `source` is missing or set to `TODO`,
`load_stress_state` raises a `StressConfigError` that names the offending key; a fully sourced
configuration loads successfully.

**Validates: Requirements 8.1**

### Property 20: The σhmin scenario selects the configured gradient

*For any* plane and pressure, `assess_slip` with scenario `isip_upper_bound` uses the 0.905 psi/ft
gradient and `literature` uses 0.752 psi/ft, and the resulting effective normal stress and slip
tendency differ consistently with the higher versus lower σhmin.

**Validates: Requirements 8.2**

### Property 21: Post-telemetry slip is a bounded band

*For any* plane evaluated in post-telemetry mode (surface pressure missing), slip tendency is
computed at both the pre-job hydrostatic lower bound and the last-recorded shut-in upper bound, the
two are ordered (lower ≤ upper), and the result is flagged `post_telemetry == True`.

**Validates: Requirements 8.5a**

### Property 22: Every number The Medium states is traceable to a cited tool

*For any* `MediumMessage` assembled from tool results, every physical or statistical numeric token
in the message text (excluding UTC clock tokens such as `18:16:36 UTC` and identifier labels such as
`Stage 3`, `Fault-2`, `Cluster-1`) matches a value in its `citations` within display-rounding
tolerance; a message containing an uncited quantity fails the check.

**Validates: Requirements 9.1, 9.5**

### Property 23: Alerts fire exactly on triggers and the fallback keeps the shape

*For any* sequence of replay states, an alert is produced if and only if a traffic-light change or a
slip-threshold crossing occurs; every alert carries what/why/action text plus citations; and when the
LLM is unavailable the rule-based fallback produces a `MediumMessage` that validates against the same
schema with `source == "fallback"`.

**Validates: Requirements 9.2, 9.4**

### Deferred properties (P2/P3 extension points)

These are recorded now so the extension points are testable later; they are not implemented in P1.

- **P2 — Forecast monotonicity (Requirement 11.4):** *for any* parameters, expected `N(≥M)` is
  non-decreasing in added volume and non-increasing in `M`.
- **P2 — Forecast formulas (Requirements 11.1–11.3):** *for any* data window, the seismogenic index,
  Gutenberg–Richter counts, and post-shut-in Omori fit satisfy their defining relations.
- **P3 — Report provenance (Requirement 12.2b):** *for any* drafted report, every number cites the
  producing tool (reuses the Property 22 checker on the report).

## Error Handling

The core raises typed, explicit errors; adapters translate them into HTTP/MCP error shapes. Nothing
in the core swallows a bad input silently, and nothing in the agent path can block the replay loop.

### Ingest

- **Malformed `.FPA`** (missing start line or channel block): raise `FpaParseError` naming the line.
  The ingest script reports the file and aborts that file only.
- **Sentinel values** (≤ −1,000): expected, not an error — masked to `None` (Property 1). A sentinel
  `Slurry Rate` row is excluded and logged, never coerced to 0.
- **Unknown `Location` string:** raise `CatalogueParseError` naming the value.
- **Clock alignment failure:** the ingest script exits non-zero when the configured offset fails
  Requirement 3.2 (`n_post > 0` and `pre_start_ratio <= 0.1`).
- **Slice size:** the ingest script fails if `data/processed/` reaches 20 MB.
- **Missing `Mw`** (−20) and **unlocated events**: expected — stored as `None` / `unlocated`, kept
  in the catalogue but excluded by the relevant filters (Properties 4, 5).
- **Catalogue header not found:** raise `CatalogueParseError` after scanning a bounded number of
  leading rows, so a wrong sheet fails loudly rather than mis-parsing.

### Statistics and geomechanics

- **Insufficient events** (< 50 above Mc): return `InsufficientData`, never raise and never a number
  (Property 15). The UI shows "insufficient data".
- **Cluster below 30 verified events:** no plane is produced; the cluster is reported as unfitted
  rather than fitted on thin data (Property 16).
- **Degenerate PCA** (collinear points, zero variance): return `None` for that cluster with a reason;
  do not emit a plane with an undefined normal.
- **Non-positive effective normal stress** (`σn' ≤ 0`): slip tendency is undefined (division by a
  non-positive number). Return a flagged result (`ts = None`, reason `"sigma_n_nonpositive"`) rather
  than `inf`; the UI shows the fault as hydraulically open at that pressure.
- **Stress config missing a `source` or holding `TODO`:** raise `StressConfigError` naming the key
  and block the computation (Property 19). This enforces the honesty rule that no stress value is
  used without a source.

### Replay and time

- **Clock before telemetry start:** return the first frame's pre-pump state (rate 0), not an error.
- **Clock after telemetry end:** degrade to the post-telemetry frame (Property 9), not an error.
- **Naive (tz-unaware) datetimes crossing a boundary:** reject at the schema layer; all stored
  datetimes are tz-aware UTC.

### Agent (The Medium)

- **LLM timeout or error:** fall through to `RuleBasedFallback`, which returns a `MediumMessage` of
  the same shape (Property 23). Logged, surfaced as `source == "fallback"`, never fatal.
- **A number without a citation:** the transcript check fails the message in tests (Property 22); at
  runtime, the assembler drops or flags the uncited value rather than presenting it. The agent never
  computes physics arithmetic itself.
- **Tool failure:** the agent states plainly that the value is unavailable (per the persona rules),
  rather than guessing.

### API / MCP adapters

- Validation errors → HTTP 422 / MCP tool error with the field name; core domain errors
  (`FpaParseError`, `StressConfigError`, …) → 400/500 with a safe message; unexpected errors are
  logged with a request id and returned as a generic 500. Error bodies never include file-system
  paths or raw data.

## Testing Strategy

The core is pure and deterministic, so the primary tool is **property-based testing with Hypothesis**
(per `tech.md`: every public core function gets at least one property test). Property tests cover
universal behaviour across the valid input ranges; example, integration, and smoke tests cover fixed
real-data calibration, UI rendering, and deployment.

### Property-based tests (Hypothesis)

- Library: **Hypothesis** (do not hand-roll generators for randomised coverage).
- Each of Properties 1–23 is implemented by a **single** property-based test, configured to run **at
  least 100 iterations** (`@settings(max_examples=100)` or higher). Properties 1–6 and 8–21 live in
  `core/tests/properties/` (one file per property, e.g. `test_p17_plane_recovery.py`) and use
  Hypothesis; Properties 22–23 live in `agent/tests/properties/` and use Hypothesis. Property 7 (replay
  clock) lives in the frontend (`web/src/replay/clock.prop.test.ts`) and uses **fast-check** with
  `numRuns >= 100`, because the design places the clock in the frontend. Property 8 is also mirrored
  in fast-check against the frontend lookup in `web/src/replay/visible.ts`.
- Shared primitives live in `core/tests/strategies.py`; composite strategies specific to one module
  stay in that module's test file. A `data` pytest marker skips tests when `data/processed/` is absent.
- Public helpers without a numbered property (units, config, survey, slices, pressure,
  `angle_to_reference`) get supplementary Hypothesis tests under `core/tests/unit/` per `tech.md`.
- Each test is tagged with a comment referencing its design property, in the format:
  **Feature: shut-in-core, Property {number}: {property text}**.
- Strategies are bounded by the `domain-physics.md` valid ranges and reused across tests (shared
  `strategies.py`): magnitudes in `[-3, 4]`, pressures in `[0, 15000]` psi, rates in `[0, 120]` bpm,
  depths in `[0, 12000]` ft, μ in `[0.3, 1.0]`, strike in `[0, 360)`, dip in `[0, 90]`.
- Stochastic functions (bootstrap, PCA noise) take an explicit `seed` so property tests are
  reproducible; Hypothesis shrinks failing cases to a minimal counterexample.
- Tolerances: floating-point comparisons use explicit absolute/relative tolerances; angular
  comparisons account for 360° wrap-around.

### Example-based unit tests

Focused cases that complement the properties:

- Specific `.FPA` and catalogue fragments (one header variant each, a sentinel row, a check-shot row).
- Traffic-light boundary values exactly at `yellow_mw` and `red_mw`.
- Mc on a hand-made frequency–magnitude distribution with a known mode.
- A single slip assessment with hand-computed `Ts` and ΔCFS for one plane and pressure.
- The Medium: a question the data can answer and one it cannot (must decline) (Requirement 9.3).

### Integration tests (fixed real data, 1–3 cases each)

These assert against the real demo slices and do not vary with generated input:

- **Calibration maxima (Requirements 1.4, 1.4a):** per stage, max treating pressure and slurry rate
  within 1% of 6,135/54.8, 7,077/36.4, 7,229/35.7 — asserted from pressure/rate only, with no
  reference to `v_inj_bbl` (1.4a: the check is independent of the volume derivation in 1.5).
- **Ingested counts (Requirement 2.5):** `n_ingested` equals 5,264 / 6,732 / 24,645.
- **Clock alignment (Requirement 3.2):** with the configured offset, the pre-start located-event
  ratio is below threshold on the demo slice.
- **Published-plane validation (Requirement 7.5):** the fitted Stage 2–3 planes report a finite angle
  to N15°E / 80° and fall within `validation.plane_tolerance_deg` (30°).
- **Bundle size and post-telemetry (Requirements 4.6a, 4.6):** the gzipped Stage 3 bundle is < 2 MB, and
  `state_at` past the `.FPA` end returns the post-telemetry frame without error.
- **Processed-slice size:** the total size of `data/processed/` is < 20 MB.
- **Replay coverage (Requirement 4.6):** the demo slice covers ≥ 4 h after shut-in.
- **Scrub latency (Requirement 4.4):** a scrub + state fetch completes under 200 ms on demo data.

### Frontend tests (example / visual)

- Component tests for `TrafficLight` (colour + icon + text, training-thresholds tooltip, no
  colour-only state — Requirement 5.3), `MetricCard`, `MediumMessage`, and `KeyMomentMarker`.
- 3D scene snapshot: well trajectory, Mw-scaled sizes, tier colours, translucent planes
  (Requirements 4.3, 7.4).
- `prefers-reduced-motion`: animations disabled, instant transitions (Requirement 10.3).
- Provenance panel lists datasets with authors, clock offset, and stress sources (Requirements
  10.2, 10.2a, 10.2b; conditional on the panel per 10.2c, whose existence is required by 3.3).
- Geomechanics panel: scenario toggle explanation (8.2), post-telemetry label (8.5a), null pressures
  shown as "—" (4.6a). The app opens on Stage 3 paused at `t_demo_start_utc` (10.1).
- Generated-types check: a CI step regenerates TS types from `schemas.py` and fails if they differ
  from the committed `web/src/types/` (enforces the single-source-of-truth rule).

### Smoke tests (deployment / setup)

- The deployed public URL serves the app with no login and opens on Stage 3 paused at the demo start
  (Requirement 10.1).
- The repo contains `/.kiro`, an MIT `LICENSE`, and a README with run instructions (Requirement 10.4).

### Agent transcript test

- A recorded-transcript test runs the Property 22 checker over captured The Medium messages (both LLM
  and fallback paths): every number in each message is present in a cited tool result. This is the
  automated guard behind Requirement 9.5 and is also wired into the units / no-LLM-math hook.

---

### Research notes (informing this design)

- **MCP server:** the official Python MCP SDK exposes typed functions as tools (type hints become the
  input schema, the Pydantic return type becomes the output schema) and serves stdio or Streamable
  HTTP; the same server instance can back both the in-app agent and the Kiro dev client. Source:
  [modelcontextprotocol/python-sdk README](https://github.com/modelcontextprotocol/python-sdk).
  Content was rephrased for compliance with licensing restrictions.
- **TypeScript type generation:** FastAPI natively exports an OpenAPI 3.1 JSON Schema from Pydantic
  v2 models (`app.openapi()`), and `openapi-typescript` (`npx openapi-typescript openapi.json -o web/src/types/api.d.ts`)
  converts that schema into pure TypeScript definitions cleanly without Pydantic v2 union (`anyOf`)
  parser issues, preserving a single source of truth for contracts. Source:
  [openapi-ts/openapi-typescript](https://github.com/openapi-ts/openapi-typescript).
  Content was rephrased for compliance with licensing restrictions.
- **Magnitude of completeness:** the maximum-curvature estimate is commonly corrected by about +0.2
  magnitude units for a more robust b-value, consistent with the `domain-physics.md` convention
  (`Mc = maxc + 0.2`). Source: Woessner & Wiemer (2005), *Assessing the Quality of Earthquake
  Catalogues*, BSSA 95(2),
  [abstract](https://pubs.geoscienceworld.org/ssa/bssa/article-abstract/95/2/684/146883).
  Content was rephrased for compliance with licensing restrictions.
