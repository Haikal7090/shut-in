# Requirements Document

## Introduction
SHUT-IN replays the Utah FORGE 16A(78)-32 April 2022 hydraulic stimulation (3 stages) from real
pumping telemetry and a microseismic catalogue. It computes seismic statistics and fault slip
tendency with a deterministic core, and uses an AI copilot ("The Medium") to explain risk to operators.
This spec covers **P1 (LIVE mode + geomechanics layer + The Medium)**. P2 (FORECAST) and P3 (DEBRIEF)
are listed at the end as stretch requirements and must not block P1.

Conventions (see steering): canonical time is UTC; field units; LLMs never produce physics numbers.

## Requirements

### Requirement 1: Ingest pumping telemetry
**User Story:** As an engineer, I want the raw Liberty `.FPA` files turned into a clean time series,
so that the replay shows real pressure and rate.

#### Acceptance Criteria
1. WHEN an `.FPA` file is ingested THEN the system SHALL parse the start timestamp, the channel names
   and the data rows, and output `t_utc`, `p_treat_psi`, `p_line_psi`, `q_slurry_bpm`, `temp_f` at 1 s.
2. WHEN a channel value is a sentinel (≤ −1,000) THEN the system SHALL store it as missing, not as a number.
3. WHEN converting the source clock THEN the system SHALL apply a configurable offset
   (default UTC−5) and record that offset in the output metadata.
4. WHEN Stages 1–3 are ingested THEN max treating pressure and max slurry rate SHALL match
   6,135/54.8, 7,077/36.4 and 7,229/35.7 (psi/bpm) within 1 %.
4a. The stage-matching check in criterion 4 SHALL be evaluated independently of the `v_inj_bbl`
   derivation in criterion 5, and `v_inj_bbl` SHALL NOT be required to reconcile with that check.
5. The system SHALL derive cumulative injected volume `v_inj_bbl` by integrating slurry rate over time.

### Requirement 2: Ingest the microseismic catalogue
**User Story:** As a seismologist, I want each event's time, location, magnitude and quality,
so that the 3D cloud and the statistics are trustworthy.

#### Acceptance Criteria
1. WHEN a GES catalogue `.xlsx` is ingested THEN the system SHALL locate the table header row
   whose trimmed cells start with `Source` followed by `Trig Date` (skipping the top glossary rows),
   trim header whitespace, and parse origin time (UTC), X/Y/depth (ft), Mw (`MomMag`), cluster,
   quality, error and location method (`Location`).
2. The system SHALL map location methods to tiers: `L2 msmx` → verified, `Boot msmx` → low_confidence,
   `Unloc msmx` → unlocated, `L2 Check` → check_shot.
3. WHEN Mw equals −20 THEN the system SHALL store magnitude as missing.
4. The system SHALL exclude check shots from all seismic statistics, and exclude unlocated events from 3D views.
5. WHEN all three stages are ingested THEN the total ingested row counts (including check shots,
   prior to the exclusion in criterion 4) SHALL be 5,264, 6,732 and 24,645.

### Requirement 3: Time alignment validation
**User Story:** As a developer, I want to verify that pumping and seismic clocks line up,
so that events never appear at the wrong moment of the replay.

#### Acceptance Criteria
1. The system SHALL provide a function that measures the lag between pump start and seismicity onset
   for a candidate clock offset.
2. WHEN the configured offset is used THEN the number of located events in the 30 min before pump
   start SHALL be small compared with the first 30 min of pumping (threshold defined in design).
3. The validation result SHALL be stored and shown in the app's "data provenance" panel.

### Requirement 4: LIVE replay
**User Story:** As an operator in training, I want to watch a stage unfold in time,
so that I can see how pumping and seismicity interact.

#### Acceptance Criteria
1. WHEN the user selects a stage and presses play THEN the system SHALL advance a UTC replay clock at a
   selectable speed (1×, 10×, 60×, 300×, 600×).
2. WHILE replaying THEN the system SHALL show synced charts of treating pressure, slurry rate and
   event rate, and a 3D cloud showing only events with origin time ≤ the replay clock.
3. The 3D view SHALL show the well trajectory, event size scaled by Mw, color by quality tier,
   and a glow that fades with event age.
4. WHEN the user drags the scrubber THEN all views SHALL update to that time within 200 ms
   (on demo data, on a typical laptop).
5. The scrubber SHALL show key-moment markers: breakdown, max pressure, shut-in, largest event,
   and traffic-light changes.
6. Replay SHALL continue after shut-in for at least 4 h of data time, so that trailing seismicity is visible.
6a. WHEN the replay clock advances past the end of the `.FPA` recording (which stops 13–34 min after
   shut-in) THEN the system SHALL set `q_slurry_bpm` to `0`, store `p_treat_psi` and `p_line_psi` as
   missing (`null`), and continue advancing the seismic replay without error.

### Requirement 5: Traffic light
**User Story:** As an operator, I want a clear risk state, so that I know when to act.

#### Acceptance Criteria
1. The system SHALL compute the traffic-light level from events in a trailing window, with configurable
   Mw thresholds (defaults: yellow ≥ 0.5, red ≥ 1.0).
2. WHEN the level changes THEN the system SHALL emit an event with the time, the triggering event and the
   thresholds used.
3. The UI SHALL show the level as color + icon + text, labeled "training thresholds, not regulatory".
4. Low-confidence events SHALL count toward the light only when a setting allows it (default: allowed,
   but flagged in the alert).

### Requirement 6: Seismic statistics (P1 subset)
**User Story:** As a seismologist, I want basic statistics during the replay,
so that I can judge how the seismicity is evolving.

#### Acceptance Criteria
1. The system SHALL compute Mc (maximum curvature + 0.2) and b-value (Aki–Utsu MLE) with a bootstrap
   uncertainty, over any time window.
2. WHEN fewer than 50 events are above Mc THEN the system SHALL return "insufficient data", not a value.
3. Property: the b-value SHALL be positive and finite whenever it is returned.

### Requirement 7: Fault planes from the event cloud
**User Story:** As a geomechanics engineer, I want fault planes derived from the seismicity,
so that slip analysis is grounded in observed data, not assumed faults.

#### Acceptance Criteria
1. The system SHALL fit a plane to each cluster with ≥ 30 verified events using PCA, and return
   strike, dip (right-hand rule), centroid, n_events and a planarity measure.
2. Property: the returned normal vector SHALL be unit length, and dip SHALL lie in [0°, 90°].
3. Property: for synthetic points sampled on a known plane with dip in [15°, 80°] plus small noise,
   the fitted strike SHALL be within 5° of the known strike (accounting for 360° wrap-around).
3a. Property: for the same synthetic points (dip in [15°, 80°]), the fitted dip SHALL be within 5°
   of the known dip.
3b. The synthetic plane test SHALL pass only WHEN both the fitted strike (criterion 3) and the fitted
   dip (criterion 3a) are within 5° of the known plane; matching only one SHALL fail the test.
4. The 3D view SHALL draw each fitted plane as a translucent patch.
5. The system SHALL report the angular difference between the fitted Stage 2–3 planes and the published
   mean plane (strike N15°E, dip 80°; Brisson & Lecampion 2026) as a validation metric.

### Requirement 8: Slip assessment
**User Story:** As a geomechanics engineer, I want slip tendency and ΔCFS on each plane as pressure
changes, so that I can see how close a fault is to slipping.

#### Acceptance Criteria
1. The system SHALL load the stress state from a config file in which every value has a `source`
   field; missing or `TODO` values SHALL block the computation with a clear message.
2. σhmin SHALL support two scenarios: `literature` (0.752 psi/ft, the default) and `isip_upper_bound`
   (0.905 psi/ft, from the job reports). The UI SHALL let the user toggle between them and SHALL explain
   the difference between the two.
2a. Because SHmax magnitude is poorly constrained, slip tendency SHALL be reported as a band over the
   configured SHmax range (min / mid / max).
3. WHEN given a plane and a bottomhole pressure THEN the system SHALL return slip tendency
   `τ / (σn − p)`, ΔCFS relative to the pre-job pressure, and the inputs used.
4. Property: slip tendency SHALL be non-decreasing as pore pressure increases (fixed stresses, σn' > 0).
5. WHILE replaying THEN the UI SHALL show the current slip tendency of each plane versus μ.
5a. WHEN surface treating pressure is missing after `.FPA` recording ends during shut-in THEN the
   system SHALL evaluate slip tendency using the last recorded shut-in pressure as an upper bound
   (and pre-job hydrostatic pore pressure as a lower bound) and label the post-telemetry state in the UI.

### Requirement 9: The Medium (AI copilot)
**User Story:** As an operator, I want a copilot that explains what is happening and what to do,
so that I can act without being a seismologist.

#### Acceptance Criteria
1. The Medium SHALL obtain every number it states from MCP tools (`get_replay_state`, `get_seismicity`,
   `get_fault_planes`, `assess_slip`), and SHALL show the tools it cited with each message.
2. WHEN the traffic light changes or slip tendency crosses a configurable fraction of μ THEN
   The Medium SHALL post an alert with: what happened, why (numbers + sources), and a recommended action.
3. WHEN the user asks a free-text question THEN The Medium SHALL answer using tools, or say that it
   cannot answer from the available data.
4. IF the LLM is unavailable or exceeds a timeout THEN the system SHALL post a rule-based fallback alert
   of the same shape, and the replay SHALL not pause.
5. The Medium SHALL never present a computed value that did not come from a tool response
   (checked by an automated test on recorded transcripts).

### Requirement 10: Product quality and submission
**User Story:** As a judge, I want to open the app and understand it in a minute,
so that I can evaluate it end to end.

#### Acceptance Criteria
1. The app SHALL load at a public URL with no login and open on Stage 3, paused at a pre-set demo start.
2. WHERE the "data provenance" panel is present, the panel SHALL list the datasets (GDR 1379, GDR 1558
   with authors).
2a. WHERE the "data provenance" panel is present, the panel SHALL list the clock offset.
2b. WHERE the "data provenance" panel is present, the panel SHALL list the stress-value sources.
2c. Criteria 2, 2a and 2b are conditional on the panel's presence and SHALL NOT by themselves require
   the panel to exist (the panel itself is required by Requirement 3, criterion 3).
3. The UI SHALL follow `design-system.md` (tokens, components, reduced motion, no color-only states).
4. The repository SHALL contain `/.kiro`, an MIT `LICENSE`, and a README with run instructions.

## Stretch requirements (P2 / P3)

### Requirement 11: FORECAST what-if (P2)
**User Story:** As an engineer, I want to ask what happens if I pump more, so that I can judge
the seismic risk before acting.

#### Acceptance Criteria
1. The system SHALL estimate the seismogenic index Σ and b from data up to the replay clock.
2. WHEN given an additional volume and rate THEN the system SHALL return the expected N(≥M) and
   P(M ≥ m) for user-selected m, plus the parameters used.
3. After shut-in, the system SHALL fit an Omori decay and forecast the remaining event rate.
4. Property: expected N(≥M) SHALL be non-decreasing in added volume, and non-increasing in M.

### Requirement 12: DEBRIEF (P3)
**User Story:** As a regulator or stakeholder, I want an annotated timeline and a post-job report,
so that I get a clear account of the job.

#### Acceptance Criteria
1. The system SHALL build an annotated timeline of key moments per stage.
2. The Medium SHALL draft a post-job report in Markdown or PDF (`report_drafted`).
2a. WHEN a report has been drafted, THEN the system SHALL validate that the report format is valid
   (`report_format_valid`).
2b. The system SHALL cite the producing tool for every number in the drafted report
   (`every_number_cites_tool`).
2c. Requirement 12 criterion 2 SHALL be satisfied only WHEN `report_drafted` AND `report_format_valid`
   AND `every_number_cites_tool` are all true; citing tools alone SHALL NOT be sufficient.
