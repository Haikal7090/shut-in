# Implementation Plan: SHUT-IN core (P1, with P2/P3 stretch)

## Overview

The plan builds SHUT-IN bottom-up so every layer is tested before the next one depends on it:

1. Data contracts, config and units (`core/shutin_core/schemas.py`, `config/`).
2. Offline ingest from an external raw-data path into small processed demo slices (`data/processed/`, < 20 MB).
3. The pure analytics core: statistics, traffic light, replay, fault planes, slip, alert triggers, stage bundle.
4. Thin adapters over the core: FastAPI (`api/`), the MCP server (`mcp_server/`), and The Medium (`agent/`).
5. The React + TypeScript + Plotly frontend (`web/`) wired to generated types.
6. Deployment files and repository checks, then the P1 final checkpoint.
7. **Stretch only:** P2 FORECAST and P3 DEBRIEF, which start only after the P1 final checkpoint passes.

Conventions for every task:

- Python 3.11+, Pydantic v2, numpy/pandas/scipy. Physics and statistics modules do no I/O and use no globals.
- Variable names carry units (`p_treat_psi`, `q_slurry_bpm`, `v_inj_bbl`, `depth_tvd_ft`). All stored datetimes are timezone-aware UTC.
- Property tests use Hypothesis with `max_examples >= 100` and a tag comment in the form
  `# Feature: shut-in-core, Property {N}: {property text}`. Each property lives in its own test file under
  `core/tests/properties/` (or `agent/tests/properties/`) so property tasks can run in parallel.
- Composite Hypothesis strategies specific to one module live in that module's test file. The shared
  `core/tests/strategies.py` holds only the bounded primitives from `domain-physics.md`.

## Tasks

### Phase P1: complete, demoable product (Requirements 1–10)

- [ ] 1. Set up repository scaffolding and application config
  - [ ] 1.1 Create the core Python package and test harness
    - Create `core/pyproject.toml` for package `shutin_core` (Python >= 3.11; numpy, pandas, scipy, pydantic>=2, pyyaml; extra `ingest` = openpyxl, pyarrow; dev = pytest, hypothesis)
    - Create `core/shutin_core/__init__.py`, `core/shutin_core/ingest/__init__.py`, `core/shutin_core/geomech/__init__.py`
    - Create `core/tests/conftest.py`: register a Hypothesis profile with `max_examples=100`, and a pytest marker `data` that skips tests when `data/processed/` slices are absent
    - Create `core/tests/strategies.py` with bounded primitives: Mw in [-3, 4], pressure in [0, 15000] psi, rate in [0, 120] bpm, depth in [0, 12000] ft, b in [0.3, 3.0], μ in [0.3, 1.0], strike in [0, 360), dip in [0, 90]
    - Create empty `core/tests/properties/`, `core/tests/unit/` and `core/tests/integration/` packages
    - _Requirements: 6.3, 7.2, 8.4 (test harness for all property tests)_

  - [ ] 1.2 Create `config/app.yaml` with every non-stress setting
    - `clock.pumping_clock_offset_h: -5` (timezone offset UTC−5, so `t_utc = t_local - (-5 h) = t_local + 5 h`; minute-level offset not verified yet)
    - `traffic_light`: `yellow_mw 0.5`, `red_mw 1.0`, `window_minutes 30`, `include_low_confidence true`, with a comment that these are training thresholds, not regulatory limits
    - `alignment`: `window_minutes 30`, `pre_start_ratio_max 0.1`, `min_pump_rate_bpm 1.0`, `min_pump_pressure_psi 500.0`
    - `pressure`: `rho_ppg 8.4`, `p_friction_psi 0.0`
    - `medium`: `llm_timeout_s: 4.0`, `slip_alert_fraction_of_mu: 0.8` (training setting: alert when `Ts >= 0.8 * mu`), `llm_provider: none`
    - `demo`: `default_stage 3`, and a per-stage demo start expressed relative to shut-in (minutes, e.g. `-15.0`) so no timestamp is hand-typed
    - `validation.plane_tolerance_deg: 30.0` for the published-plane comparison (verified on FORGE L2 data: main clouds are ~18.6°–19.3° and sub-clusters span 1.1°–27.1° relative to N15°E / 80°)
    - _Requirements: 1.3, 3.2, 5.1, 9.2, 9.4, 10.1_

- [ ] 2. Implement data contracts, units and config loading
  - [ ] 2.1 Implement `core/shutin_core/schemas.py` and `core/shutin_core/errors.py`
    - Write every enum and model from the design's Data Models section exactly as specified (`QualityTier`, `TrafficLightLevel`, `ShminScenario`, `Severity`, `IngestMeta`, `TelemetryFrame`, `FpaIngestResult`, `SeismicEvent`, `CatalogueIngestResult`, `BValueResult`, `InsufficientData`, `SeismicStats`, `StressGradient`, `StressState`, `FaultPlane`, `SlipAssessment`, `TrafficLightConfig`, `TrafficLightState`, `LevelChangeEvent`, `KeyMoment`, `WellTrajectoryPoint`, `StageBundle`, `ReplayState`, `ProvenanceInfo`, `AlignmentResult`, `AlertTrigger`, `MediumQuestionRequest`, `ToolCitation`, `MediumMessage`, `ForecastResult`)
    - Use `AwareDatetime` for every UTC field so naive datetimes are rejected at the schema layer. `IngestMeta.start_local` stays naive because it is the raw source-clock reading
    - Add two additive models needed by later tasks: `AppConfig` (mirrors `config/app.yaml`) and a generic `ToolEnvelope[T]` (`tool`, `t_utc`, `result: T`, `sources: dict[str, str]`, `values: dict[str, float]`) used by MCP tools so The Medium can build `ToolCitation`s
    - In `errors.py`, define `FpaParseError`, `CatalogueParseError`, `StressConfigError` (each carries the offending line or key)
    - _Requirements: 1.1, 1.3, 2.1, 2.2, 5.2, 6.2, 7.1, 8.3, 9.1_

  - [ ] 2.2 Implement `core/shutin_core/units.py`
    - Pure conversions with unit-suffixed names: `bbl_to_m3` (1 bbl = 0.158987 m³), `psi_to_pa`, `ft_to_m`, `psi_per_ft_to_kpa_per_m` (22.6206), degree/radian helpers, `minutes_to_seconds`
    - _Requirements: 1.5, 8.3_

  - [ ] 2.3 Implement `core/shutin_core/config.py`
    - `load_app_config(cfg: dict) -> AppConfig` (pure validation) and a separate `read_yaml(path) -> dict` helper used only by scripts and adapters
    - `traffic_light_config(app_cfg) -> TrafficLightConfig`
    - _Requirements: 1.3, 5.1, 10.1_

  - [ ]* 2.4 Write supplementary Hypothesis tests for units and schemas
    - `core/tests/unit/test_units.py`: round-trip conversions within tolerance (tech.md rule 5; not a numbered design property)
    - `core/tests/unit/test_schemas.py`: naive datetimes are rejected for every UTC field; `load_app_config` round-trips the committed `config/app.yaml`
    - _Requirements: 1.3_

- [ ] 3. Implement `.FPA` telemetry ingest
  - [ ] 3.1 Implement `parse_fpa(text, clock_offset_h)` in `core/shutin_core/ingest/fpa.py`
    - Parse the `*Start date and time:` line (format `M/D/YYYY h:mm:ss AM/PM`), the `*Names of Data Channels:` block, and tab-separated rows
    - Select `Time (min)`, `A1: Treating Pressure`, `A2: Line Pressure`, `Slurry Rate`, `A31: Temp` and output `t_utc`, `p_treat_psi`, `p_line_psi`, `q_slurry_bpm`, `temp_f` at 1 s
    - Any value <= `SENTINEL_THRESHOLD` (-1,000) becomes `None`. `TelemetryFrame.q_slurry_bpm` is non-optional in the design, so a row whose `Slurry Rate` is a sentinel is excluded and logged (never coerced to 0, never kept as a number; verified 0 sentinel `Slurry Rate` rows in real Stages 1–3)
    - Convert time with one documented helper `source_to_utc(t_local, clock_offset_h)` using standard timezone convention `t_utc = t_local - timedelta(hours=clock_offset_h)` (so `clock_offset_h = -5` for UTC−5 adds +5 h to reach UTC), and record `clock_offset_h` in `IngestMeta.clock_offset_h`
    - Derive `v_inj_bbl` by cumulative trapezoidal integration of `q_slurry_bpm` over time (bpm × minutes), starting at 0
    - Raise `FpaParseError` naming the line when the start line or channel block is missing
    - _Requirements: 1.1, 1.2, 1.3, 1.5_

  - [ ]* 3.2 Write property test for FPA parsing
    - **Property 1: FPA parse recovers channels and masks sentinels**
    - File `core/tests/properties/test_p01_fpa_parse.py`. Generate synthetic `.FPA` text (start line, channel block, 1 s rows with random sentinels on pressure/temperature channels); assert channel recovery, row count, and sentinel → `None`
    - **Validates: Requirements 1.1, 1.2**

  - [ ]* 3.3 Write property test for clock conversion
    - **Property 2: Clock conversion is offset-exact and reversible**
    - File `core/tests/properties/test_p02_clock_offset.py`
    - **Validates: Requirements 1.3**

  - [ ]* 3.4 Write property test for cumulative volume
    - **Property 3: Cumulative injected volume is a monotonic integral**
    - File `core/tests/properties/test_p03_v_inj.py`
    - **Validates: Requirements 1.5**

  - [ ]* 3.5 Write unit tests for FPA edge cases
    - File `core/tests/unit/test_fpa.py`: a real-format header fragment, a sentinel row, a malformed file raising `FpaParseError` with the line named
    - _Requirements: 1.1, 1.2_

- [ ] 4. Implement microseismic catalogue ingest and quality filters
  - [ ] 4.1 Implement `parse_catalogue(rows)` in `core/shutin_core/ingest/catalogue.py`
    - Scan a bounded number of leading rows for the header whose trimmed cells start with `Source` then `Trig Date`; trim header whitespace; raise `CatalogueParseError` if not found
    - Parse origin time as UTC from `Origin Date` (d/m/yyyy) + `Origin Time`; accept string cells and tolerate `datetime`/number cells produced by the spreadsheet reader
    - Parse X/Y/depth (ft), `MomMag` (−20 → `None`), cluster id (keep `Cluster == 0` as `"Cluster-0"` rather than `None`, since `0` holds the main event cloud in Stages 2–3), error, raw `Location`
    - Map `L2 msmx` → `verified`, `Boot msmx` → `low_confidence`, `Unloc msmx` → `unlocated`, `L2 Check` (Status 4) → `check_shot`; unknown strings raise `CatalogueParseError` naming the value; unlocated events get `None` coordinates
    - Return all events (including check shots) and `n_ingested` before any exclusion
    - _Requirements: 2.1, 2.2, 2.3, 2.5_

  - [ ] 4.2 Implement quality filters in `core/shutin_core/filters.py`
    - `events_for_stats(events)` drops `check_shot`; `events_for_3d(events)` drops `unlocated` and `check_shot`; `verified_located(events)` for plane fitting
    - _Requirements: 2.4_

  - [ ]* 4.3 Write property test for catalogue parsing
    - **Property 4: Catalogue parse recovers fields, maps tiers, and masks the Mw sentinel**
    - File `core/tests/properties/test_p04_catalogue_parse.py`: render synthetic tables with glossary rows and padded headers, parse, compare
    - **Validates: Requirements 2.1, 2.2, 2.3**

  - [ ]* 4.4 Write property test for exclusion filters
    - **Property 5: Statistics and 3D filters enforce exclusions**
    - File `core/tests/properties/test_p05_filters.py`
    - **Validates: Requirements 2.4**

  - [ ]* 4.5 Write unit tests for catalogue edge cases
    - File `core/tests/unit/test_catalogue.py`: glossary rows skipped, a check-shot row, a `-20` magnitude, missing header raising `CatalogueParseError`
    - _Requirements: 2.1, 2.3, 2.4_

- [ ] 5. Implement well trajectory ingest
  - [ ] 5.1 Implement `core/shutin_core/ingest/survey.py`
    - `parse_survey(rows) -> list[WellTrajectoryPoint]` for the GDR 1283 survey: use East/North/TVD columns if present, otherwise compute positions from MD/inclination/azimuth with the minimum-curvature method
    - `trajectory_from_check_shots(events) -> list[WellTrajectoryPoint]` fallback ordered by depth, for use when the survey file is absent
    - Return the trajectory with its source label (`"GDR 1283 survey"` or `"check_shot_fallback"`)
    - _Requirements: 4.3_

  - [ ]* 5.2 Write tests for trajectory building
    - File `core/tests/unit/test_survey.py`: Hypothesis test that the check-shot fallback is depth-ordered and contains only check-shot locations; a minimum-curvature example on a straight vertical section (tech.md rule 5; not a numbered design property)
    - _Requirements: 4.3_

- [ ] 6. Implement clock alignment validation
  - [ ] 6.1 Implement `core/shutin_core/ingest/alignment.py`
    - Helper `find_downhole_pump_start(frames, min_rate_bpm=1.0, min_pressure_psi=500.0)` so surface line-priming at ~0 psi (present in Stage 2 min 0–40) is not mistaken for downhole injection start
    - `measure_onset_lag(pump_start_local, event_times_utc, offset_h) -> AlignmentResult` per the design: apply `source_to_utc(pump_start_local, offset_h)`, count located events in the 30 min before versus after pump start, compute `pre_start_ratio = n_pre / max(1, n_post)`, and set `passed = (n_post > 0) and (pre_start_ratio <= pre_start_ratio_max)`
    - `scan_offsets(pump_start_local, event_times_utc, candidates_h) -> list[AlignmentResult]` plus the passing offset that minimises pre-start ratio
    - _Requirements: 3.1, 3.2_

  - [ ]* 6.2 Write property test for onset-lag measurement
    - **Property 6: Onset-lag measurement responds metamorphically to the offset**
    - File `core/tests/properties/test_p06_alignment.py`: synthetic catalogue with a known onset; shifting the offset moves counts in the expected direction and `scan_offsets` recovers the true offset
    - **Validates: Requirements 3.1**

- [ ] 7. Build processed demo slices from external raw data
  - [ ] 7.1 Implement processed-slice I/O in `core/shutin_core/ingest/slices.py`
    - Write/read per-stage `telemetry.parquet` (full 1 s), `events.parquet` (all events, including check shots), `trajectory.parquet`, and `manifest.json` (`IngestMeta`, `n_ingested`, `AlignmentResult`, trajectory source, dataset credits)
    - Reading returns Pydantic models with tz-aware UTC datetimes
    - _Requirements: 1.1, 2.5, 3.3_

  - [ ] 7.2 Implement the ingest script `core/scripts/build_demo_slices.py` and `data/README.md`
    - Read raw files from `--raw-dir` or the `SHUTIN_RAW_DIR` environment variable (default fallback check: `../Dataset/_extracted` outside repo, never committed); read `.xlsx` with openpyxl and pass cell rows to `parse_catalogue`; read `.FPA` text and pass it to `parse_fpa`
    - Run `scan_offsets` over `[-7, -6, -5, -4, +5, +6]`, print the results, and exit non-zero if the configured `offset_h = -5` fails the Requirement 3.2 check (`n_post > 0` and `pre_start_ratio <= 0.1`)
    - Write slices to `data/processed/stage{1,2,3}/` and fail if the total size reaches 20 MB
    - Write `data/README.md` naming GDR 1379 (Liberty pumping telemetry) and GDR 1558 (GES catalogue; Dyer, Karvounis & Bethmann, Geo-Energie Suisse; CC-BY) and the script command
    - _Requirements: 1.1, 1.3, 1.5, 2.1, 2.5, 3.2, 3.3_

  - [ ]* 7.3 Write round-trip test for processed slices
    - File `core/tests/unit/test_slices.py`: Hypothesis write→read round-trip of frames and events in a temp dir (tech.md rule 5; not a numbered design property)
    - _Requirements: 1.1, 2.5_

  - [ ]* 7.4 Write real-data integration tests (marker `data`)
    - File `core/tests/integration/test_ingest_real.py`
    - Max treating pressure and slurry rate per stage within 1 % of 6,135/54.8, 7,077/36.4, 7,229/35.7 psi/bpm, computed from pressure and rate only, with no reference to `v_inj_bbl`
    - `n_ingested` equals 5,264 / 6,732 / 24,645
    - The configured offset passes the alignment threshold for each stage
    - Total size of `data/processed/` is < 20 MB
    - _Requirements: 1.4, 1.4a, 2.5, 3.2_

- [ ] 8. Checkpoint: ingest layer
  - Run `pytest core/tests`. Ensure all tests pass, ask the user if questions arise.

- [ ] 9. Implement seismic statistics
  - [ ] 9.1 Implement `core/shutin_core/seismic_stats.py`
    - `completeness_mc(magnitudes, bin_width=0.1)`: mode of the binned frequency–magnitude distribution + 0.2
    - `b_value_aki_utsu(magnitudes, mc, bin_width=0.1, n_bootstrap=200, seed=None)`: Aki–Utsu MLE over M >= Mc, bootstrap `b_std` and CI; return `InsufficientData` when fewer than 50 events are above Mc
    - `window_stats(events, t_from, t_to, min_quality) -> SeismicStats` using `events_for_stats` (no check shots, `None` magnitudes ignored)
    - _Requirements: 6.1, 6.2, 6.3, 2.4_

  - [ ]* 9.2 Write property test for b-value
    - **Property 14: b-value is well-formed and bracketed by its bootstrap interval**
    - File `core/tests/properties/test_p14_b_value.py` (seeded bootstrap)
    - **Validates: Requirements 6.1, 6.3**

  - [ ]* 9.3 Write property test for the insufficient-data rule
    - **Property 15: Below the event threshold, statistics refuse to invent a value**
    - File `core/tests/properties/test_p15_insufficient.py`
    - **Validates: Requirements 6.2**

  - [ ]* 9.4 Write unit tests for Mc and b
    - File `core/tests/unit/test_seismic_stats.py`: a hand-made distribution with a known mode; a sample with a known b
    - _Requirements: 6.1_

- [ ] 10. Implement the traffic light
  - [ ] 10.1 Implement `core/shutin_core/traffic_light.py`
    - `level_at(events, t_utc, cfg)`: max Mw over the trailing window ending at `t_utc`, events from `events_for_stats`; low-confidence events count only when `cfg.include_low_confidence`; record `triggering_event_utc` and `triggering_tier`
    - `detect_change(prev, curr)`: return `LevelChangeEvent` with time, triggering event and thresholds exactly when levels differ
    - _Requirements: 5.1, 5.2, 5.4_

  - [ ]* 10.2 Write property test for level bands
    - **Property 11: Traffic-light level is a monotonic step of window max magnitude**
    - File `core/tests/properties/test_p11_tl_level.py`
    - **Validates: Requirements 5.1**

  - [ ]* 10.3 Write property test for change detection
    - **Property 12: A level-change event is emitted exactly on a transition**
    - File `core/tests/properties/test_p12_tl_change.py`
    - **Validates: Requirements 5.2**

  - [ ]* 10.4 Write property test for the low-confidence gate
    - **Property 13: Low-confidence events affect the light only when the gate is open**
    - File `core/tests/properties/test_p13_tl_gate.py`
    - **Validates: Requirements 5.4**

  - [ ]* 10.5 Write unit tests for threshold boundaries
    - File `core/tests/unit/test_traffic_light.py`: Mw exactly 0.5 → yellow, exactly 1.0 → red; events leaving the window lower the level
    - _Requirements: 5.1_

- [ ] 11. Implement replay state and key moments
  - [ ] 11.1 Implement `ReplayIndex` in `core/shutin_core/replay.py`
    - `visible_events(t_utc)`: binary search over origin-sorted events, returning exactly `origin_utc <= t_utc`
    - `state_at(t_utc) -> ReplayState`: frame at or before `t_utc`; before telemetry start return the first frame's pre-pump state with rate 0; after telemetry end return `q_slurry_bpm = 0`, `p_treat_psi = None`, `p_line_psi = None`, `post_telemetry = True` and keep serving seismic state; include traffic light, recent events, `n_visible`
    - _Requirements: 4.2, 4.6, 4.6a, 5.1_

  - [ ] 11.2 Implement key moments in `core/shutin_core/key_moments.py`
    - `compute_key_moments(frames, events, tl_cfg) -> list[KeyMoment]`: `breakdown` (rule documented in code, checked against the Stage 2 job summary of 6,817 psi @ 4.7 bpm), `max_pressure` (time of max `p_treat_psi`), `shut_in` (last transition of rate to zero after pumping), `largest_event` (time of max Mw), `tl_change`
    - `level_changes(events, tl_cfg)`: sweep `level_at`/`detect_change` over event times and window-expiry times (event time + window) so drops are captured
    - _Requirements: 4.5, 5.2_

  - [ ]* 11.3 Write property test for the visible cloud
    - **Property 8: The visible event cloud is exactly the past cone of the clock**
    - File `core/tests/properties/test_p08_visible_events.py`
    - **Validates: Requirements 4.2**

  - [ ]* 11.4 Write property test for post-telemetry state
    - **Property 9: State past the end of telemetry degrades cleanly**
    - File `core/tests/properties/test_p09_post_telemetry.py`
    - **Validates: Requirements 4.6a**

  - [ ]* 11.5 Write property test for key moments
    - **Property 10: Key-moment markers sit at their defining extrema**
    - File `core/tests/properties/test_p10_key_moments.py`
    - **Validates: Requirements 4.5**

  - [ ]* 11.6 Write unit tests for replay edge cases
    - File `core/tests/unit/test_replay.py`: clock before telemetry start; breakdown detection on a synthetic Stage-2-like ramp
    - _Requirements: 4.5, 4.6a_

- [ ] 12. Implement fault-plane fitting
  - [ ] 12.1 Implement `core/shutin_core/geomech/planes.py`
    - `fit_plane_pca(points_ft, cluster_id) -> FaultPlane | None`: normal = smallest-variance eigenvector of the centred covariance; strike/dip by right-hand rule in local `(X=East, Y=North, Depth=TVD down)` coordinates with documented normal-orientation convention; centroid; `n_events`; planarity `1 − λ3/λ2`; degenerate (collinear or zero-variance) input returns `None` with a logged reason
    - `fit_planes(events, min_events=30)`: verified located events only, one plane per cluster (including `"Cluster-0"` main cloud) with >= 30 events, stable `plane_id` (`Fault-{cluster}`)
    - `angle_to_reference(plane, strike_deg, dip_deg) -> float`: acute angle `[0°, 90°]` between plane normals, invariant to normal sign, for the N15°E / 80° comparison
    - _Requirements: 7.1, 7.2, 7.5_

  - [ ]* 12.2 Write property test for plane well-formedness
    - **Property 16: PCA plane fits are well-formed and respect the event threshold**
    - File `core/tests/properties/test_p16_planes_wellformed.py`
    - **Validates: Requirements 7.1, 7.2**

  - [ ]* 12.3 Write property test for orientation recovery
    - **Property 17: PCA recovers the orientation of a known plane**
    - File `core/tests/properties/test_p17_plane_recovery.py`: known strike in [0, 360), dip in [15°, 80°], >= 30 points with small seeded noise; assert strike within 5° with 360° wrap-around **and** dip within 5°; a fit that matches only one of the two must fail
    - **Validates: Requirements 7.3, 7.3a, 7.3b**

  - [ ]* 12.4 Write supplementary test for the reference-angle helper
    - File `core/tests/unit/test_plane_angle.py`: Hypothesis checks that the angle is 0 for identical planes, symmetric, and unchanged when the normal is flipped (tech.md rule 5; not a numbered design property)
    - _Requirements: 7.5_

- [ ] 13. Implement stress loading, pressure helpers and slip assessment
  - [ ] 13.1 Implement `load_stress_state(cfg)` in `core/shutin_core/geomech/stress.py`
    - Map the existing `config/stress_state.yaml` structure (reference depth, gradients, `shmin_scenarios`, SHmax range, pore pressure, azimuth, friction, validation plane) to `StressState`
    - Raise `StressConfigError` naming the key when a used value lacks `source` or holds `TODO`; treat `shmax.preferred_psi_per_ft: null` as the documented "no preferred value", not as missing
    - Resolve source keys to citations from the `sources:` block for provenance
    - _Requirements: 8.1, 8.2, 10.2b_

  - [ ] 13.2 Implement `core/shutin_core/geomech/pressure.py`
    - `bottomhole_pressure_psi(p_surface_psi, depth_tvd_ft, rho_ppg=8.4, p_friction_psi=0.0)` = `p_surface + 0.052·ρ·TVD − p_friction`
    - `hydrostatic_pore_pressure_psi(depth_tvd_ft, stress)` from the configured Pp gradient (pre-job reference)
    - _Requirements: 8.3, 8.5a_

  - [ ] 13.3 Implement `core/shutin_core/geomech/slip.py`
    - `assess_slip(plane, p_pore_psi, stress, scenario="literature", mu=0.6, p_ref_psi=None) -> SlipAssessment`: build the stress tensor (Sv vertical, SHmax at the configured azimuth, Shmin perpendicular) at the plane centroid depth; resolve σn and τ on the plane; `Ts = τ / (σn − p)`
    - Evaluate over a uniform SHmax grid on `[max(shmin_selected, shmax_min), max(shmin_selected, shmax_max)]` and return `ts_min`, `ts_mid` (median), `ts_max`; when σn' <= 0 at any grid point return `ts_* = None` with `reason="sigma_n_nonpositive"`
    - `ΔCFS = Δτ − μ·Δσn'` relative to `p_ref_psi` (default: hydrostatic pre-job pressure), with the sign convention documented in the docstring
    - Populate `inputs` and `sources` for every stress value used; `scenario` selects 0.752 or 0.905 psi/ft
    - `assess_slip_post_telemetry(plane, p_lower_psi, p_upper_psi, ...) -> tuple[SlipAssessment, SlipAssessment]` (hydrostatic lower bound, last recorded shut-in bottomhole upper bound), both flagged `post_telemetry=True`
    - _Requirements: 8.2, 8.2a, 8.3, 8.4, 8.5a_

  - [ ]* 13.4 Write property test for slip tendency
    - **Property 18: Slip tendency follows the formula, is an ordered band, and rises with pore pressure**
    - File `core/tests/properties/test_p18_slip_band.py`
    - **Validates: Requirements 8.2a, 8.3, 8.4**

  - [ ]* 13.5 Write property test for stress-config validation
    - **Property 19: Stress-config loading blocks unsourced or TODO values**
    - File `core/tests/properties/test_p19_stress_config.py`
    - **Validates: Requirements 8.1**

  - [ ]* 13.6 Write property test for the σhmin scenario switch
    - **Property 20: The σhmin scenario selects the configured gradient**
    - File `core/tests/properties/test_p20_shmin_scenario.py`
    - **Validates: Requirements 8.2**

  - [ ]* 13.7 Write property test for post-telemetry slip
    - **Property 21: Post-telemetry slip is a bounded band**
    - File `core/tests/properties/test_p21_post_telemetry_slip.py`
    - **Validates: Requirements 8.5a**

  - [ ]* 13.8 Write unit and supplementary tests for slip and pressure
    - File `core/tests/unit/test_slip.py`: one hand-computed Ts and ΔCFS case; the committed `config/stress_state.yaml` loads; σn' <= 0 returns `None` with a reason
    - File `core/tests/unit/test_pressure.py`: Hypothesis check that bottomhole pressure is linear in surface pressure and equals surface pressure at zero depth and zero friction (tech.md rule 5; not a numbered design property)
    - _Requirements: 8.1, 8.3_

- [ ] 14. Implement alert triggers, the stage bundle and the stage repository
  - [ ] 14.1 Implement `core/shutin_core/alerts.py`
    - `detect_triggers(prev_tl, curr_tl, prev_slips, curr_slips, mu, slip_alert_fraction, stage, t_utc) -> list[AlertTrigger]`: a `tl_change` trigger from `detect_change`, and a `slip_threshold` trigger when a plane's `ts_max` crosses `slip_alert_fraction · μ` upward; `detail` carries the values and the triggering tier
    - _Requirements: 9.2, 5.4_

  - [ ] 14.2 Implement `build_stage_bundle(...)` in `core/shutin_core/bundle.py`
    - Extreme-preserving downsampling of telemetry for charts (keep the max-pressure sample exact); `events_3d` from `events_for_3d`, sorted by origin time; key moments; fault planes; well trajectory with `trajectory_source`
    - `t_end_utc = max(last event, shut_in + 4 h)`; `t_demo_start_utc` from the config offset relative to shut-in; `last_recorded_shutin_p_psi` = last non-missing treating pressure after shut-in
    - _Requirements: 4.2, 4.3, 4.5, 4.6, 10.1_

  - [ ] 14.3 Implement `core/shutin_core/repository.py`
    - `StageRepository.load(data_dir, app_cfg, stress)`: reads slices through `ingest/slices.py`, caches per stage the `ReplayIndex`, fitted planes, bundle, alignment result and provenance; no physics here
    - `slip_at(stage, t_utc, scenario, mu) -> list[SlipAssessment]`: derives bottomhole pressure from the frame with `bottomhole_pressure_psi`, or switches to `assess_slip_post_telemetry` when `post_telemetry` is set
    - `provenance(stage) -> ProvenanceInfo` (datasets with authors, clock offset, stress sources, alignment result)
    - _Requirements: 3.3, 8.5, 8.5a, 10.2, 10.2a, 10.2b_

  - [ ]* 14.4 Write real-data integration tests (marker `data`)
    - File `core/tests/integration/test_core_real.py`
    - Each stage bundle covers >= 4 h after shut-in (4.6); Stage 3 `state_at` past the `.FPA` end returns the post-telemetry frame without error (4.6a)
    - `state_at` + `visible_events` on Stage 3 complete in < 200 ms (4.4); the gzipped Stage 3 bundle is < 2 MB
    - Fitted Stage 2–3 planes report a finite angle to N15°E / 80° and fall within `validation.plane_tolerance_deg` (7.5)
    - _Requirements: 4.4, 4.6, 4.6a, 7.5_

- [ ] 15. Checkpoint: core analytics
  - Run `pytest core/tests`. Ensure all tests pass, ask the user if questions arise.

- [ ] 16. Implement the FastAPI adapter
  - [ ] 16.1 Create the API package and app factory
    - `api/pyproject.toml` (fastapi, uvicorn, depends on `shutin_core`); `api/shutin_api/main.py` with `create_app()`: load `config/app.yaml`, `config/stress_state.yaml` and the `StageRepository` from `SHUTIN_DATA_DIR` (default `data/processed`) at startup; gzip middleware; CORS origins from an environment variable
    - `api/shutin_api/errors.py`: validation → 422 with the field name; `FpaParseError`/`StressConfigError`/other domain errors → 400/500 with a safe message; unexpected errors → generic 500 with a request id; no file paths or raw data in bodies
    - _Requirements: 8.1, 10.1_

  - [ ] 16.2 Implement stage, replay and seismicity routes
    - `api/shutin_api/routes/stages.py`: `GET /stages`, `GET /stages/{stage}/bundle`, `GET /replay/state`, `GET /seismicity`, `GET /fault-planes` (planes plus the reference-angle metric); register the router in `main.py`
    - _Requirements: 4.2, 4.5, 4.6a, 6.1, 6.2, 7.1, 7.5_

  - [ ] 16.3 Implement slip, alert-detection and provenance routes
    - `api/shutin_api/routes/geomech.py`: `POST /slip` (`plane_id`, `p_bh_psi`, `scenario`, `mu`) per the design; additive `GET /slip/replay?stage&t_utc&scenario&mu` returning `list[SlipAssessment]` for all planes via `StageRepository.slip_at`, so the UI never computes bottomhole pressure
    - Additive `POST /alerts/detect` (`stage`, `t_prev_utc`, `t_utc`, `scenario`, `mu`) returning `list[AlertTrigger]` from `detect_triggers`
    - `api/shutin_api/routes/provenance.py`: `GET /provenance?stage` (default 3) returning `ProvenanceInfo`; register both routers in `main.py`
    - _Requirements: 3.3, 8.2, 8.3, 8.5, 8.5a, 9.2, 10.2, 10.2a, 10.2b_

  - [ ] 16.4 Implement OpenAPI export
    - `api/scripts/export_openapi.py` writes `app.openapi()` to `web/openapi.json` deterministically (sorted keys)
    - _Requirements: 10.3 (supports generated TS types, tech.md rule 2)_

  - [ ]* 16.5 Write API tests
    - `api/tests/test_routes.py` with `TestClient` on a small synthetic repository fixture: response models validate; naive datetimes → 422; a broken stress config → 400 without paths; `/slip/replay` returns post-telemetry pairs past the `.FPA` end; `/provenance` lists datasets, clock offset and stress sources
    - _Requirements: 3.3, 8.1, 8.5a, 10.2, 10.2a, 10.2b_

- [ ] 17. Implement the MCP server
  - [ ] 17.1 Implement `mcp_server/shutin_mcp/server.py` with the official Python MCP SDK
    - `mcp_server/pyproject.toml`; a FastMCP server exposing `get_replay_state(t_utc, stage=None)`, `get_seismicity(t_from, t_to, min_quality)`, `get_fault_planes(stage)`, `assess_slip(plane_id, p_bh_psi, scenario, mu)`; each returns a `ToolEnvelope` with `sources` and flattened `values`; the stage is resolved from `t_utc` when omitted
    - Stdio entry point `python -m shutin_mcp` for Kiro, and a factory so the API process can host the same server instance; add `.kiro/settings/mcp.json` registering the stdio server
    - No arithmetic in tool bodies; tools only call core and repository functions
    - _Requirements: 9.1_

  - [ ]* 17.2 Write MCP server tests
    - `mcp_server/tests/test_tools.py` using an in-memory client session: all four tools are listed, each call validates against its output schema and includes non-empty `sources`
    - _Requirements: 9.1_

- [ ] 18. Implement The Medium (agent)
  - [ ] 18.1 Create the agent package and the citation checker
    - `agent/pyproject.toml`; `agent/shutin_agent/citations.py`: `extract_numbers(text)` (handles thousands separators like `6,817`, signs, decimals) that skips UTC clock tokens (`18:16:36 UTC`) and identifier labels (`Stage 3`, `Fault-2`, `Cluster-1`); `check_message(msg) -> list[UncitedNumber]` matching each number to a citation value within display-rounding tolerance derived from the printed decimals
    - _Requirements: 9.1, 9.5_

  - [ ]* 18.2 Write property test for citation traceability
    - **Property 22: Every number The Medium states is traceable to a cited tool**
    - File `agent/tests/properties/test_p22_citations.py`: generated messages built from cited values pass; injecting any uncited quantity fails
    - **Validates: Requirements 9.1, 9.5**

  - [ ] 18.3 Implement the tool client, LLM adapter and prompt
    - `agent/shutin_agent/tools.py`: `ToolClient` protocol and an MCP-backed implementation (in-process session to the same FastMCP instance) that turns `ToolEnvelope`s into `ToolCitation`s
    - `agent/shutin_agent/llm.py`: `LLMAdapter` protocol (`async complete(prompt, tools, timeout_s)`), `UnavailableLLMAdapter` (default while the provider is undecided), `ScriptedLLMAdapter` for tests (fixed replies and optional delay); selection from `medium.llm_provider`
    - `agent/shutin_agent/prompt.py`: system prompt stating that LLMs never produce physics numbers, every number must come from the provided tool results and be cited, decline plainly when data cannot answer, and the persona rules (calm, brief, at most one eerie phrase, never theatrical on safety)
    - _Requirements: 9.1, 9.3, 9.4_

  - [ ] 18.4 Implement the rule-based fallback
    - `agent/shutin_agent/fallback.py`: `RuleBasedFallback.alert(trigger, tool_results)` with what / why (numbers + sources) / recommended action templates for `tl_change` and `slip_threshold`, flagging low-confidence triggering events; `answer(req, tool_results)` for keyword-routed question intents, with a plain decline otherwise; severity mapping; every number formatted from tool values and listed in `citations`; `source="fallback"`
    - _Requirements: 9.2, 9.3, 9.4, 5.4_

  - [ ] 18.5 Implement the Medium orchestrator
    - `agent/shutin_agent/medium.py`: async `handle_alert(trigger)` and `handle_question(req)`: fetch tool results first; call the LLM with `asyncio.wait_for(timeout)`; run `check_message` on LLM output and drop/flag uncited values or fall back; on LLM timeout or error return the fallback message; on tool failure state plainly that the value is unavailable
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5_

  - [ ]* 18.6 Write property test for alerts and fallback shape
    - **Property 23: Alerts fire exactly on triggers and the fallback keeps the shape**
    - File `agent/tests/properties/test_p23_alerts_fallback.py`: generated sequences of replay snapshots through `detect_triggers` and `handle_alert` with `UnavailableLLMAdapter` and a fake `ToolClient`; an alert exists if and only if a trigger exists; each has what/why/action and citations; `source == "fallback"` and the schema validates
    - **Validates: Requirements 9.2, 9.4**

  - [ ]* 18.7 Write unit tests for questions, timeouts and tool failures
    - File `agent/tests/test_medium.py`: an answerable question and an unanswerable one that is declined; a slow `ScriptedLLMAdapter` returns the fallback within the timeout; a failing tool yields an "unavailable" statement
    - _Requirements: 9.3, 9.4_

  - [ ]* 18.8 Write the recorded-transcript test
    - Store captured messages from fallback and scripted-LLM runs in `agent/tests/transcripts/*.json`; `agent/tests/test_transcripts.py` runs `check_message` over all of them
    - _Requirements: 9.5_

- [ ] 19. Wire The Medium into the API
  - [ ] 19.1 Implement Medium routes
    - `api/shutin_api/routes/medium.py`: `POST /medium/alert` (`AlertTrigger`) and `POST /medium/ask` (`MediumQuestionRequest`) returning `MediumMessage`; async handlers so a slow LLM never blocks other requests; register the router in `main.py` and host the MCP server instance in the API process
    - _Requirements: 9.1, 9.2, 9.3, 9.4_

  - [ ]* 19.2 Write non-blocking API tests
    - `api/tests/test_medium_routes.py`: with the LLM unavailable both routes return `source="fallback"`; with a delayed `ScriptedLLMAdapter`, concurrent `GET /replay/state` calls still return promptly
    - _Requirements: 9.4_

- [ ] 20. Checkpoint: backend
  - Run `pytest core/tests api/tests mcp_server/tests agent/tests`. Ensure all tests pass, ask the user if questions arise.

- [ ] 21. Set up the frontend
  - [ ] 21.1 Scaffold `web/` with Vite, React, TypeScript, Tailwind and the design tokens
    - Tailwind theme and CSS variables for every token in `design-system.md`; Inter for UI and JetBrains Mono with tabular figures for numbers; a `usePrefersReducedMotion` hook; vitest + @testing-library/react + fast-check with a `test` script that runs `vitest --run`
    - The root `.gitignore` ignores `lib/`, so do not create `web/src/lib/` (use `web/src/util/` or add a `!web/src/lib/` negation)
    - _Requirements: 10.3_

  - [ ] 21.2 Generate TypeScript types and the API client
    - `npm run gen:types` runs `api/scripts/export_openapi.py` then `openapi-typescript openapi.json -o src/types/api.d.ts`; commit the generated file and never hand-write contract types
    - `npm run check:types` regenerates and fails on any diff
    - `web/src/api/client.ts`: typed fetch wrappers for every route, base URL from `VITE_API_BASE_URL`
    - _Requirements: 10.3 (tech.md rule 2)_

- [ ] 22. Implement the frontend replay clock and data hooks
  - [ ] 22.1 Implement `web/src/replay/clock.ts`
    - Pure `advanceClock(tUtcMs, speed, dWallMs)` clamped to `[t_start, t_end]`; allowed speeds 1×, 10×, 60×, 300×, 600×; `useReplayClock` hook with play/pause on `requestAnimationFrame`
    - _Requirements: 4.1_

  - [ ]* 22.2 Write property test for the replay clock
    - **Property 7: Replay clock advances linearly with speed**
    - File `web/src/replay/clock.prop.test.ts` with fast-check (`numRuns >= 100`). The design assigns the clock to the frontend, so this one property uses fast-check rather than Hypothesis
    - **Validates: Requirements 4.1**

  - [ ] 22.3 Implement bundle loading and visible-event lookup
    - `web/src/replay/visible.ts`: parse origin times to epoch ms once, upper-bound binary search for `origin <= t`
    - `web/src/replay/useStageBundle.ts` loads `GET /stages/{stage}/bundle` once per stage; `useReplayState.ts` polls `GET /replay/state` and `GET /slip/replay` throttled and non-blocking
    - _Requirements: 4.2, 4.4, 8.5_

  - [ ]* 22.4 Write frontend lookup tests
    - File `web/src/replay/visible.test.ts`: fast-check mirror of Property 8 (visible set equals the filter, and grows monotonically); a scrub over a synthetic Stage-3-sized bundle completes in < 200 ms
    - _Requirements: 4.2, 4.4_

- [ ] 23. Implement the LIVE control-room UI
  - [ ] 23.1 Implement `TrafficLight` and `MetricCard`
    - `web/src/components/TrafficLight.tsx`: color + icon + text label, visible "training thresholds, not regulatory" label and tooltip, a flag when the triggering event is low-confidence
    - `web/src/components/MetricCard.tsx`: label, monospace value, muted unit, delta, source tooltip; shows "—" with a "no telemetry" label for `null` pressures
    - _Requirements: 5.3, 5.4, 4.6a, 10.3_

  - [ ] 23.2 Implement replay controls, scrubber and key-moment markers
    - `web/src/components/ReplayControls.tsx`, `Scrubber.tsx`, `KeyMomentMarker.tsx`: play/pause, speed selector, scrubber whose drag updates the shared clock, markers for breakdown, max pressure, shut-in, largest event and traffic-light changes
    - _Requirements: 4.1, 4.4, 4.5_

  - [ ] 23.3 Implement synced time-series charts
    - `web/src/components/TimeSeriesCharts.tsx` (Plotly): treating pressure (`--pressure`), slurry rate (`--rate`), event-rate histogram from bundle events, a shared cursor at the replay clock, and a labelled post-telemetry region
    - _Requirements: 4.2, 4.6a_

  - [ ] 23.4 Implement the 3D event cloud
    - `web/src/components/EventCloud3D.tsx` (Plotly `scatter3d`): only events with origin <= clock; size ∝ Mw (minimum size when Mw is missing); verified `--ecto` vs low-confidence `--ecto-dim`; age-based glow that is disabled under reduced motion; well trajectory line with its source label; fault planes as translucent display patches built from normal and centroid; depth axis positive down
    - _Requirements: 4.2, 4.3, 7.4, 2.4, 10.3_

  - [ ] 23.5 Implement the geomechanics panel
    - `web/src/components/GeomechPanel.tsx`: per-plane slip-tendency band (min / mid / max) against μ from `/slip/replay`; `literature` / `isip_upper_bound` toggle with an explanation of the two σhmin scenarios whose numbers come from `SlipAssessment.inputs` and `sources`; post-telemetry label showing lower/upper bounds; "hydraulically open" when `ts_*` is `null`; the reference-angle metric vs N15°E / 80°
    - _Requirements: 8.2, 8.2a, 8.5, 8.5a, 7.5_

  - [ ] 23.6 Implement The Medium panel and the alert loop
    - `web/src/components/MediumPanel.tsx` and `MediumMessage.tsx`: alert feed, latest message, ask input (`POST /medium/ask`), severity, UTC timestamp, `llm`/`fallback` badge, collapsible tool-citation chips
    - `web/src/medium/useAlertLoop.ts`: throttled `POST /alerts/detect` over the elapsed data-time interval, then fire-and-forget `POST /medium/alert` per trigger; the replay clock never awaits these calls
    - _Requirements: 9.1, 9.2, 9.3, 9.4_

  - [ ] 23.7 Implement the data provenance panel
    - `web/src/components/ProvenancePanel.tsx` from `GET /provenance`: GDR 1379 and GDR 1558 (Dyer, Karvounis & Bethmann, Geo-Energie Suisse; CC-BY), the clock offset, the stress-value sources, and the alignment result
    - _Requirements: 3.3, 10.2, 10.2a, 10.2b, 10.2c_

  - [ ] 23.8 Wire the application layout
    - `web/src/App.tsx` and `web/src/components/TopBar.tsx`: wordmark, stage selector, mode tabs (LIVE active; FORECAST and DEBRIEF disabled in P1), UTC clock, traffic light; left controls (~25 %), centre 3D cloud + charts (~50 %), right Medium panel (~25 %); provenance panel reachable from the top bar
    - Open on Stage 3, paused at `t_demo_start_utc` from the bundle
    - _Requirements: 4.1, 4.2, 10.1, 10.3_

  - [ ]* 23.9 Write component tests
    - `web/src/components/__tests__/`: `TrafficLight` shows color + icon + text and the training label; `MetricCard` units and null handling; `MediumMessage` citation chips; `KeyMomentMarker` kinds; provenance content; reduced motion disables glow and transitions; the scenario toggle explanation; the post-telemetry label; the app opens on Stage 3 paused at the demo start
    - _Requirements: 5.3, 8.2, 8.5a, 9.1, 10.1, 10.2, 10.2a, 10.2b, 10.3_

  - [ ]* 23.10 Write 3D trace tests
    - `web/src/components/__tests__/EventCloud3D.test.tsx`: from a fixture bundle, assert tier colors, Mw sizing, no unlocated events, plane opacity < 1, and a trajectory trace
    - _Requirements: 4.3, 7.4, 2.4_

- [ ] 24. Add deployment files and repository checks
  - [ ] 24.1 Add deployment configuration (files only; deploying is outside this plan)
    - `api/Dockerfile` (python:3.11-slim; installs core, api, mcp_server and agent; copies `config/` and `data/processed/`; runs uvicorn on `$PORT`); `web/.env.example` with `VITE_API_BASE_URL`; SPA fallback config for the static host; no login anywhere
    - _Requirements: 10.1_

  - [ ] 24.2 Update `README.md` and add a repository-structure test
    - README sections: what SHUT-IN is, run backend, run frontend, rebuild demo slices from an external raw-data path, run tests, register the MCP server in Kiro, dataset credits
    - `core/tests/unit/test_repo_structure.py`: `.kiro/` exists, `LICENSE` is MIT, README contains the run instructions section
    - _Requirements: 10.4_

- [ ] 25. Final P1 checkpoint
  - Run all Python tests and `npm --prefix web run test` and `npm --prefix web run check:types`. Ensure all tests pass, ask the user if questions arise. P2/P3 work starts only after this checkpoint passes.

### Phase P2: FORECAST (stretch, optional; must not block P1)

- [ ] 26. (Stretch P2) Implement the FORECAST what-if
  - [ ] 26.1 Implement `core/shutin_core/forecast.py`
    - `seismogenic_index(n_ge_m, v_inj_bbl, b, m)` with `Σ = log10 N(≥M) − log10 V[m³] + b·M` (convert bbl → m³ at the boundary); `expected_n_ge_m(sigma, b, v_bbl, m)`; `prob_m_ge(n)` = `1 − exp(−N)`; `fit_omori(t_since_shut_in, rate)` for `n(t) = K/(c + t)^p`; `forecast(events_until_clock, frames_until_clock, v_add_bbl, rate_bpm, m_values) -> ForecastResult` using only data up to the replay clock
    - _Requirements: 11.1, 11.2, 11.3_

  - [ ]* 26.2 Write property test for forecast monotonicity
    - **Deferred property P2 — Forecast monotonicity**
    - File `core/tests/properties/test_p2_forecast_monotonic.py`: expected N(≥M) non-decreasing in added volume and non-increasing in M
    - **Validates: Requirements 11.4**

  - [ ]* 26.3 Write property test for forecast formulas
    - **Deferred property P2 — Forecast formulas**
    - File `core/tests/properties/test_p2_forecast_formulas.py`: Σ and G–R counts satisfy their defining relations; the Omori fit recovers K, c, p from seeded synthetic rates within tolerance
    - **Validates: Requirements 11.1, 11.2, 11.3**

  - [ ] 26.4 Expose the forecast through MCP and the API
    - Add the `forecast_seismicity(v_add_bbl, rate_bpm)` tool to `mcp_server/shutin_mcp/server.py`; add `api/shutin_api/routes/forecast.py` (`POST /forecast`) and register it in `main.py`; regenerate `web/openapi.json` and `web/src/types/api.d.ts`
    - _Requirements: 11.2_

  - [ ] 26.5 Implement the FORECAST tab
    - `web/src/components/ForecastPanel.tsx`: inputs for added volume (bbl), rate (bpm) and magnitude m; shows expected N(≥M), P(M ≥ m) and the parameters used, all from the API; enable the FORECAST tab in `App.tsx`
    - _Requirements: 11.2, 11.3_

- [ ] 27. Checkpoint: P2
  - Ensure all tests pass, ask the user if questions arise.

### Phase P3: DEBRIEF (stretch, optional; must not block P1)

- [ ] 28. (Stretch P3) Implement DEBRIEF
  - [ ] 28.1 Implement the annotated timeline
    - `core/shutin_core/debrief.py`: `build_timeline(bundle, level_changes) -> list[TimelineEntry]`; add the additive `TimelineEntry` and `ReportResult` (`report_drafted`, `report_format_valid`, `every_number_cites_tool`, `satisfied`) models to `schemas.py`
    - _Requirements: 12.1_

  - [ ] 28.2 Implement report drafting and validation
    - `agent/shutin_agent/report.py`: draft a Markdown post-job report from tool results (`report_drafted`); validate the required sections and Markdown structure (`report_format_valid`); run `check_message`-style citation checking over the whole report (`every_number_cites_tool`); `satisfied` is the conjunction of all three
    - _Requirements: 12.2, 12.2a, 12.2b, 12.2c_

  - [ ]* 28.3 Write property test for report provenance
    - **Deferred property P3 — Report provenance**
    - File `agent/tests/properties/test_p3_report_provenance.py`: every number in drafted reports cites a tool; a report that cites tools but fails format validation is not `satisfied`
    - **Validates: Requirements 12.2b, 12.2c**

  - [ ] 28.4 Expose DEBRIEF through the API and UI
    - `api/shutin_api/routes/debrief.py` (`GET /debrief/timeline`, `POST /medium/report`) registered in `main.py`; regenerate TS types; `web/src/components/DebriefPanel.tsx` with the timeline and rendered report plus a Markdown download; enable the DEBRIEF tab in `App.tsx`
    - _Requirements: 12.1, 12.2_

- [ ] 29. Final checkpoint: stretch
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional test tasks and can be skipped for a faster MVP. Top-level tasks 26–29 are stretch work (P2/P3) and must not start before task 25 passes.
- Property numbering follows the design's Correctness Properties (1–23). Property 7 uses fast-check because the design places the replay clock in the frontend; all other properties use Hypothesis.
- Some public helpers have no numbered design property (units, config, survey, slices, pressure, reference angle). Their supplementary Hypothesis tests satisfy tech.md rule 5.
- Verified dataset parameters (resolved upfront so tasks run without blocking):
  - **Clock-offset sign:** `.FPA` timestamps are in `UTC−5`, so `source_to_utc(t_local, -5.0)` computes `t_local - (-5 h) = t_local + 5 h`. Downhole pump start (`q > 1 bpm` and `p_treat > 500 psi`) yields `0` pre-start events (`ratio = 0.0`) across all three stages.
  - **Slurry-rate sentinels:** real Stages 1–3 contain `0` sentinel rows on `Slurry Rate`; task 3.1 still guards against sentinels on synthetic inputs.
  - **Config defaults locked in task 1.2:** `llm_timeout_s = 4.0`, `slip_alert_fraction_of_mu = 0.8`, `validation.plane_tolerance_deg = 30.0`, and `Cluster == 0` preserved as `"Cluster-0"` (main cloud).
  - **LLM & trajectory fallbacks:** `UnavailableLLMAdapter` + `RuleBasedFallback` keep the demo working without an external API key, and `trajectory_from_check_shots` covers the absent GDR 1283 survey file.
- Additive items not listed in the design (kept thin and consistent with it): `AppConfig` and `ToolEnvelope` models, `GET /slip/replay`, `POST /alerts/detect`, the `stage` query parameter on `/provenance`, and `assess_slip_post_telemetry`. They exist so the frontend never computes physics values itself.
- Deployment to the hosts and the live-URL smoke check are manual and outside this plan.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2"] },
    { "id": 1, "tasks": ["2.1", "2.2"] },
    { "id": 2, "tasks": ["2.3", "3.1", "4.1", "4.2", "5.1", "6.1"] },
    { "id": 3, "tasks": ["2.4", "3.2", "3.3", "3.4", "3.5", "4.3", "4.4", "4.5", "5.2", "6.2", "7.1"] },
    { "id": 4, "tasks": ["7.2", "7.3"] },
    { "id": 5, "tasks": ["7.4"] },
    { "id": 6, "tasks": ["8"] },
    { "id": 7, "tasks": ["9.1", "10.1", "12.1", "13.1", "13.2"] },
    { "id": 8, "tasks": ["9.2", "9.3", "9.4", "10.2", "10.3", "10.4", "10.5", "11.1", "11.2", "12.2", "12.3", "12.4", "13.3", "13.5"] },
    { "id": 9, "tasks": ["11.3", "11.4", "11.5", "11.6", "13.4", "13.6", "13.7", "13.8", "14.1", "14.2"] },
    { "id": 10, "tasks": ["14.3"] },
    { "id": 11, "tasks": ["14.4"] },
    { "id": 12, "tasks": ["15"] },
    { "id": 13, "tasks": ["16.1", "17.1", "18.1"] },
    { "id": 14, "tasks": ["16.2", "17.2", "18.2", "18.3"] },
    { "id": 15, "tasks": ["16.3", "18.4"] },
    { "id": 16, "tasks": ["16.4", "16.5", "18.5"] },
    { "id": 17, "tasks": ["18.6", "18.7", "18.8", "19.1"] },
    { "id": 18, "tasks": ["19.2"] },
    { "id": 19, "tasks": ["20"] },
    { "id": 20, "tasks": ["21.1"] },
    { "id": 21, "tasks": ["21.2", "22.1"] },
    { "id": 22, "tasks": ["22.2", "22.3"] },
    { "id": 23, "tasks": ["22.4", "23.1", "23.2", "23.3", "23.4", "23.5", "23.6", "23.7"] },
    { "id": 24, "tasks": ["23.8", "23.10", "24.1", "24.2"] },
    { "id": 25, "tasks": ["23.9"] },
    { "id": 26, "tasks": ["25"] },
    { "id": 27, "tasks": ["26.1"] },
    { "id": 28, "tasks": ["26.2", "26.3", "26.4"] },
    { "id": 29, "tasks": ["26.5"] },
    { "id": 30, "tasks": ["27"] },
    { "id": 31, "tasks": ["28.1"] },
    { "id": 32, "tasks": ["28.2"] },
    { "id": 33, "tasks": ["28.3", "28.4"] },
    { "id": 34, "tasks": ["29"] }
  ]
}
```
