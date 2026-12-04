"""Pydantic v2 data contracts for SHUT-IN: the single source of truth.

Every model the core returns, the API serves, or the MCP server emits is defined here. TypeScript
types in ``web/`` are generated from these models through FastAPI's OpenAPI schema and are never
hand-written (tech.md rule 2).

Conventions:

* **Time.** Every ``*_utc`` field is a :data:`UtcDatetime`: naive datetimes are rejected at the
  schema layer, and aware values are normalised to UTC. The only naive field is
  :attr:`IngestMeta.start_local`, the raw ``.FPA`` source-clock reading before the offset is applied.
* **Units.** Field names carry their unit (``_psi``, ``_bpm``, ``_bbl``, ``_ft``, ``_deg``, ``_f``,
  ``_h``, ``_s``, ``_min``). Coordinates are in the local GES frame: origin at the 16A wellhead
  ground level, X = East, Y = North, depth = TVD positive down, all in feet.
* **Missing values** are ``None``, never a sentinel number.
"""

from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NaiveDatetime,
    model_validator,
)


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_as_utc)]
"""Timezone-aware datetime, normalised to UTC. Naive datetimes fail validation."""


# --------------------------------------------------------------------------------------------
# Enumerations
# --------------------------------------------------------------------------------------------


class QualityTier(str, Enum):
    """Location-quality tier of a catalogue event, mapped from the GES ``Location`` column."""

    verified = "verified"  # L2 msmx: visually checked; used for 3D and plane fitting
    low_confidence = "low_confidence"  # Boot msmx: automatic; shown dimmed, magnitudes approximate
    unlocated = "unlocated"  # Unloc msmx: no location; statistics only, never in 3D
    check_shot = "check_shot"  # L2 Check (Status 4): excluded from all seismic statistics


class TrafficLightLevel(str, Enum):
    green = "green"
    yellow = "yellow"
    red = "red"


ShminScenario = Literal["literature", "isip_upper_bound"]
"""σhmin scenario: ``literature`` (0.752 psi/ft, default) or ``isip_upper_bound`` (0.905 psi/ft)."""


class Severity(str, Enum):
    info = "info"
    warning = "warning"
    critical = "critical"


# --------------------------------------------------------------------------------------------
# Ingest and telemetry
# --------------------------------------------------------------------------------------------


class IngestMeta(BaseModel):
    source: str  # e.g. "GDR 1379 .FPA Stage 3"
    clock_offset_h: float  # applied timezone offset; t_utc = t_local - clock_offset_h (Req 1.3)
    start_local: NaiveDatetime  # raw source-clock start reading, before the offset is applied
    n_rows: int


class TelemetryFrame(BaseModel):
    t_utc: UtcDatetime
    p_treat_psi: float | None  # None when missing / post-telemetry
    p_line_psi: float | None
    q_slurry_bpm: float  # 0 after recording ends
    temp_f: float | None
    v_inj_bbl: float  # cumulative, non-decreasing
    post_telemetry: bool = False


class FpaIngestResult(BaseModel):
    meta: IngestMeta
    frames: list[TelemetryFrame]


# --------------------------------------------------------------------------------------------
# Seismicity
# --------------------------------------------------------------------------------------------


class SeismicEvent(BaseModel):
    origin_utc: UtcDatetime
    x_ft: float | None  # East; None when unlocated
    y_ft: float | None  # North
    depth_tvd_ft: float | None  # positive down
    mw: float | None  # None when the catalogue holds the -20 sentinel
    cluster_id: str | None
    quality: QualityTier
    error_ft: float | None
    location_method: str  # raw Location string


class CatalogueIngestResult(BaseModel):
    events: list[SeismicEvent]  # includes check shots
    n_ingested: int  # raw count before exclusions (Req 2.5)


class BValueResult(BaseModel):
    b: float  # positive, finite
    mc: float
    n_above_mc: int
    b_std: float  # bootstrap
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


# --------------------------------------------------------------------------------------------
# Geomechanics
# --------------------------------------------------------------------------------------------


class StressGradient(BaseModel):
    psi_per_ft: float
    source: str  # required; loading fails if missing
    verification: str


class StressState(BaseModel):
    """In-situ stress state loaded from ``config/stress_state.yaml`` by ``geomech.stress``.

    Every ``source`` / ``*_source`` value is a key into the YAML ``sources:`` block (e.g.
    ``"brisson_lecampion_2026"``), and :attr:`source_citations` maps each key used here to its full
    citation text. The ``*_source`` fields and ``source_citations`` are additive provenance for the
    values that are not a :class:`StressGradient`; they default to empty only so hand-built states
    in tests stay short. ``load_stress_state`` always fills them.
    """

    reference_depth_tvd_ft: float
    sv: StressGradient
    shmin_literature: StressGradient
    shmin_isip_upper_bound: StressGradient
    shmax_range_psi_per_ft: tuple[float, float]  # (min, max); no preferred value
    pore_pressure: StressGradient
    shmax_azimuth_deg: float  # clockwise from geographic North (N20°E = 20)
    mu_default: float
    validation_plane_strike_deg: float  # 15 (N15E)
    validation_plane_dip_deg: float  # 80
    reference_depth_source: str | None = None
    shmax_source: str | None = None  # source of shmax_range_psi_per_ft
    shmax_azimuth_source: str | None = None
    mu_source: str | None = None
    validation_plane_source: str | None = None
    source_citations: dict[str, str] = Field(default_factory=dict)  # source key -> citation


class FaultPlane(BaseModel):
    plane_id: str
    cluster_id: str
    strike_deg: float  # 0..360, right-hand rule
    dip_deg: float  # 0..90
    normal: tuple[float, float, float]  # unit vector (East, North, Down)
    centroid_ft: tuple[float, float, float]  # (x_ft, y_ft, depth_tvd_ft)
    n_events: int  # >= 30
    planarity: float  # 0..1


class SlipAssessment(BaseModel):
    plane_id: str
    scenario: ShminScenario
    mu: float
    p_pore_psi: float
    # Ordered band ts_min <= ts_mid <= ts_max over the effective SHmax grid;
    # None when sigma_n' <= 0 at any grid point (see ``reason``).
    ts_min: float | None
    ts_mid: float | None
    ts_max: float | None
    dcfs_psi: float  # relative to p_ref_psi
    p_ref_psi: float
    inputs: dict[str, float]  # stress inputs used
    sources: dict[str, str]  # source per input
    post_telemetry: bool = False  # bounded-pressure mode (Req 8.5a)
    reason: str | None = None  # e.g. "sigma_n_nonpositive" when hydraulically open


# --------------------------------------------------------------------------------------------
# Replay, traffic light, provenance
# --------------------------------------------------------------------------------------------


class TrafficLightConfig(BaseModel):
    """Traffic-light thresholds. TRAINING / CALIBRATION settings, not regulatory limits."""

    yellow_mw: float = 0.5
    red_mw: float = 1.0
    window_minutes: float = 30.0
    include_low_confidence: bool = True


class TrafficLightState(BaseModel):
    level: TrafficLightLevel
    window_mw_max: float | None
    triggering_event_utc: UtcDatetime | None
    triggering_tier: QualityTier | None
    thresholds: TrafficLightConfig


class LevelChangeEvent(BaseModel):
    t_utc: UtcDatetime
    from_level: TrafficLightLevel
    to_level: TrafficLightLevel
    triggering_event_utc: UtcDatetime | None
    triggering_tier: QualityTier | None
    thresholds: TrafficLightConfig


class KeyMoment(BaseModel):
    t_utc: UtcDatetime
    kind: Literal["breakdown", "max_pressure", "shut_in", "largest_event", "tl_change"]
    label: str


class WellTrajectoryPoint(BaseModel):
    x_ft: float
    y_ft: float
    depth_tvd_ft: float
    md_ft: float | None = None


class StageBundle(BaseModel):
    stage: int
    t_start_utc: UtcDatetime
    t_end_utc: UtcDatetime  # >= shut_in + 4 h (Req 4.6)
    t_demo_start_utc: UtcDatetime  # pre-set demo start (Req 10.1)
    last_recorded_shutin_p_psi: float | None
    telemetry: list[TelemetryFrame]  # downsampled for the full-stage chart + scrubbing
    events_3d: list[SeismicEvent]  # located events sorted by origin_utc
    key_moments: list[KeyMoment]
    fault_planes: list[FaultPlane]
    well_trajectory: list[WellTrajectoryPoint]
    trajectory_source: str  # e.g. "GDR 1283 survey" or "check_shot_fallback"


class ReplayState(BaseModel):
    t_utc: UtcDatetime
    frame: TelemetryFrame
    traffic_light: TrafficLightState
    recent_events: list[SeismicEvent]
    n_visible: int
    post_telemetry: bool


class AlignmentResult(BaseModel):
    offset_h: float
    n_pre_start_30min: int
    n_post_start_30min: int
    pre_start_ratio: float
    passed: bool


class ProvenanceInfo(BaseModel):
    datasets: list[str]  # GDR 1379, GDR 1558 (with authors)
    clock_offset_h: float
    stress_sources: dict[str, str]
    alignment: AlignmentResult


# --------------------------------------------------------------------------------------------
# REST query responses (GET /stages, /seismicity, /fault-planes)
# --------------------------------------------------------------------------------------------

StatsQualityTier = Literal["verified", "low_confidence", "unlocated"]
"""A ``min_quality`` filter: the worst location tier to include. Every :class:`QualityTier` except
``check_shot``, which never enters statistics. ``verified`` = L2 only, ``low_confidence`` = L2 +
Boot, ``unlocated`` = every non-check-shot event (the same as no filter)."""


class StageSummary(BaseModel):
    """One loaded stage in ``GET /stages``: its replay window and the coverage of each data source."""

    stage: int
    t_start_utc: UtcDatetime  # replay window start (= StageBundle.t_start_utc)
    t_end_utc: UtcDatetime  # replay window end, >= shut-in + 4 h (= StageBundle.t_end_utc)
    t_demo_start_utc: UtcDatetime  # pre-set paused demo start (Req 10.1)
    telemetry_start_utc: UtcDatetime  # first .FPA frame
    telemetry_end_utc: UtcDatetime  # last .FPA frame; later replay times are post-telemetry (Req 4.6a)
    catalogue_start_utc: UtcDatetime | None  # first replayed event; None when the stage has none
    catalogue_end_utc: UtcDatetime | None  # last replayed event
    n_ingested: int  # catalogue rows ingested, check shots included (Req 2.5)
    n_replay_events: int  # replayed events: check shots excluded, unlocated included (Req 2.4)


class StagesResponse(BaseModel):
    """``GET /stages``: the loaded stages and the one the app opens on (Req 10.1)."""

    default_stage: int  # config/app.yaml demo.default_stage if loaded, else the lowest loaded stage
    stages: list[StageSummary]  # ascending stage number


class SeismicityResponse(BaseModel):
    """``GET /seismicity``: statistics or the event list of one stage over a closed time window.

    The window holds the events with ``t_from_utc <= origin_utc <= t_to_utc``, check shots
    excluded, at ``min_quality`` or better (``shutin_core.seismic_stats.window_events``).
    ``mode == "stats"`` fills ``stats`` and leaves ``events`` null; ``mode == "events"`` fills
    ``events`` and leaves ``stats`` null.
    """

    stage: int
    t_from_utc: UtcDatetime
    t_to_utc: UtcDatetime
    min_quality: StatsQualityTier | None  # None = every non-check-shot event
    mode: Literal["stats", "events"]
    n_matched: int  # events in the window (= stats.count in stats mode)
    stats: SeismicStats | None  # stats mode only
    events: list[SeismicEvent] | None  # events mode only: origin order, at most the request limit
    truncated: bool  # events mode: n_matched > len(events); always false in stats mode


class ReferencePlane(BaseModel):
    """Published plane the fitted fault planes are compared with (Req 7.5)."""

    strike_deg: float  # right-hand rule; 15 = N15°E
    dip_deg: float
    source: str  # citation from config/stress_state.yaml


class FaultPlanesResponse(BaseModel):
    """``GET /fault-planes``: a stage's fitted planes and their angle to the published plane."""

    stage: int
    planes: list[FaultPlane]  # cluster-number order (Fault-0, Fault-1, ...)
    reference: ReferencePlane
    angle_to_reference_deg: dict[str, float]  # plane_id -> acute angle between normals, 0..90
    within_tolerance: dict[str, bool]  # plane_id -> angle <= plane_tolerance_deg
    plane_tolerance_deg: float  # config/app.yaml validation.plane_tolerance_deg


# --------------------------------------------------------------------------------------------
# REST request bodies (POST /slip, POST /alerts/detect)
# --------------------------------------------------------------------------------------------

ALERT_DETECT_MAX_INTERVAL_H = 6.0
"""Longest ``t_utc - t_prev_utc`` accepted by ``POST /alerts/detect`` (hours). A replay loop
polls every few seconds of wall time; a longer interval would be a scrub, which should not turn
into a burst of alerts."""


class SlipRequest(BaseModel):
    """``POST /slip``: slip tendency and ΔCFS on one fitted plane at a given bottomhole pressure.

    ``stage`` is required because plane ids (``Fault-0``, ``Fault-1``, ...) repeat across stages.
    """

    stage: int  # stage the plane was fitted in; unknown stage -> 404
    plane_id: str  # e.g. "Fault-51", from GET /fault-planes; unknown plane -> 404
    p_bh_psi: float = Field(ge=0.0, le=15000.0, allow_inf_nan=False)  # fluid pressure on the plane
    scenario: ShminScenario = "literature"  # σhmin scenario (Req 8.2)
    mu: float | None = Field(default=None, ge=0.3, le=1.0, allow_inf_nan=False)  # None: config default


class AlertDetectRequest(BaseModel):
    """``POST /alerts/detect``: alert triggers over the replay interval ``(t_prev_utc, t_utc]``.

    Every traffic-light change inside the interval is reported; slip tendency is compared at the
    two interval ends (``shutin_core.alerts.triggers_in_interval``). ``t_prev_utc`` must not be
    after ``t_utc``, and the interval is at most :data:`ALERT_DETECT_MAX_INTERVAL_H` hours.
    """

    stage: int
    t_prev_utc: UtcDatetime  # previous poll of the replay clock (exclusive)
    t_utc: UtcDatetime  # current replay clock (inclusive)
    scenario: ShminScenario = "literature"  # σhmin scenario used at both interval ends
    mu: float | None = Field(default=None, ge=0.3, le=1.0, allow_inf_nan=False)  # None: config default

    @model_validator(mode="after")
    def _check_interval(self) -> "AlertDetectRequest":
        if self.t_prev_utc > self.t_utc:
            raise ValueError("t_prev_utc must not be after t_utc")
        if self.t_utc - self.t_prev_utc > timedelta(hours=ALERT_DETECT_MAX_INTERVAL_H):
            raise ValueError(
                f"t_utc - t_prev_utc must be at most {ALERT_DETECT_MAX_INTERVAL_H:g} h"
            )
        return self


# --------------------------------------------------------------------------------------------
# Processed demo slices
# --------------------------------------------------------------------------------------------


class StageManifest(BaseModel):
    """Contents of ``<data_dir>/stage{N}/manifest.json``, written next to the stage's Parquet slices.

    Written by the offline ingest script and read back by ``shutin_core.ingest.slices``. It holds
    the ingest provenance the app shows in the data-provenance panel (Requirement 3.3).
    """

    format_version: int = Field(default=1, ge=1)  # slice layout version
    stage: int = Field(ge=1)
    ingest_meta: IngestMeta  # .FPA ingest: source, applied clock offset, start reading, n_rows
    n_ingested: int = Field(ge=0)  # catalogue rows before any exclusion (Req 2.5)
    alignment: AlignmentResult  # clock-alignment check for the applied offset (Req 3.2, 3.3)
    trajectory_source: str  # "GDR 1283 survey" or "check_shot_fallback"
    datasets: list[str] = Field(min_length=1)  # dataset credits (GDR 1379, GDR 1558, ...)


# --------------------------------------------------------------------------------------------
# The Medium
# --------------------------------------------------------------------------------------------


class AlertTrigger(BaseModel):
    stage: int = 3
    kind: Literal["tl_change", "slip_threshold"]
    t_utc: UtcDatetime
    detail: dict[str, float | str]


MEDIUM_QUESTION_MAX_CHARS = 2000
"""Longest operator question accepted by ``POST /medium/ask`` (characters)."""


class MediumQuestionRequest(BaseModel):
    stage: int
    t_utc: UtcDatetime
    question: str = Field(min_length=1, max_length=MEDIUM_QUESTION_MAX_CHARS)
    scenario: ShminScenario = "literature"


class ToolCitation(BaseModel):
    tool: str  # e.g. "assess_slip"
    t_utc: UtcDatetime
    values: dict[str, float]  # numbers this tool produced


class MediumMessage(BaseModel):
    t_utc: UtcDatetime
    severity: Severity
    text: str
    citations: list[ToolCitation]  # every number in text traces here
    source: Literal["llm", "fallback"]


ResultT = TypeVar("ResultT")


class ToolEnvelope(BaseModel, Generic[ResultT]):
    """Wrapper every MCP tool returns, so The Medium can turn any tool result into a citation.

    ``values`` flattens the numbers in ``result`` that a message may state (name -> value), and
    ``sources`` names where each input came from (name -> source). ``tool`` and ``t_utc`` are the
    tool name and the replay instant the result refers to, matching :class:`ToolCitation`.
    """

    tool: str
    t_utc: UtcDatetime
    result: ResultT
    sources: dict[str, str]
    values: dict[str, float]


# --------------------------------------------------------------------------------------------
# Forecast (P2 extension point)
# --------------------------------------------------------------------------------------------


ForecastStatus = Literal["ok", "insufficient_events", "no_injected_volume"]
"""Status of the seismogenic-index + Gutenberg–Richter part of a forecast.

``ok``: Σ, b and the per-magnitude rows are populated. ``insufficient_events``: fewer than the
b-value minimum of events with a magnitude up to the clock, so Σ and b are ``None`` and ``rows`` is
empty. ``no_injected_volume``: no cumulative injected volume up to the clock, so Σ (which needs
``log10 V``) is undefined; Σ, b and ``rows`` are empty. The forecast raises ``ValueError`` only for
invalid inputs (bad rate, volume, magnitudes or clock), never for a thin data window."""

OmoriStatus = Literal["ok", "no_shut_in_yet", "insufficient_data"]
"""Status of the post-shut-in Omori part of a forecast.

``ok``: the decay was fitted and ``omori_params`` plus the ``omori_*`` fields are populated.
``no_shut_in_yet``: as known at the clock there is no shut-in yet (the pumps are running at the
clock, they never ran, or the clock is at the shut-in instant), so there is no post-shut-in decay
to fit. ``insufficient_data``: shut-in has passed but too few post-shut-in events or bins to fit."""


class ForecastMagnitudeRow(BaseModel):
    """One requested magnitude and its forecast under the seismogenic-index + G–R model.

    A list of these rows replaces the two ``dict[float, float]`` maps of the original design
    (``expected_n_ge_m`` and ``prob_m_ge``): JSON object keys are strings, so the dicts serialised
    as ``{"1.0": ...}`` and made an awkward TypeScript contract. The design field names are kept as
    the row fields below. Rows are sorted by ``m`` ascending.
    """

    m: float  # magnitude threshold (Mw)
    expected_n_ge_m: float  # E[N(>=m)] for the added volume, >= 0
    prob_m_ge: float  # P(M >= m) = 1 - exp(-E[N(>=m)]); in [0, 1], saturates to 1.0 for large E[N]


class OmoriCurvePoint(BaseModel):
    """One sample of the fitted Omori decay ``n(t) = K / (c + t)^p``, for the UI to draw the curve."""

    t_h_since_shut_in: float  # hours since shut-in
    rate_per_h: float  # modelled event rate at that time (events per hour), >= 0


class ForecastResult(BaseModel):  # P2 only; not built in P1
    """FORECAST what-if result (Requirement 11), every number computed in ``shutin_core.forecast``.

    The seismogenic-index + Gutenberg–Richter part (``sigma``, ``b``, ``rows``) and the post-shut-in
    Omori part (``omori_params`` and the ``omori_*`` fields) each carry their own status so the UI
    can show whichever part the data supports. Both parts avoid ``NaN``/``inf``: an unavailable
    value is ``None`` with a machine-readable status, never a sentinel number. ``sigma`` and ``b``
    are widened from the original design to ``float | None`` for the unavailable case.
    """

    status: ForecastStatus
    t_utc: UtcDatetime  # replay clock the forecast was computed at
    stage: int | None = None

    # Seismogenic index + Gutenberg–Richter (estimated at M = Mc, from data up to the clock).
    sigma: float | None  # seismogenic index Σ at Mc; None unless status == "ok"
    b: float | None  # Aki–Utsu b-value up to the clock; None unless status == "ok"
    mc: float | None = None  # magnitude of completeness used for Σ and b
    n_ge_mc: int | None = None  # events with M >= Mc up to the clock (the N in Σ)
    rows: list[ForecastMagnitudeRow] = Field(default_factory=list)  # per-requested-m forecast

    # Injection scenario.
    v_inj_bbl_to_clock: float = 0.0  # cumulative injected volume up to the clock (bbl)
    v_add_bbl: float = 0.0  # additional volume in the what-if (bbl)
    rate_bpm: float = 0.0  # injection rate in the what-if (bbl/min)
    duration_min: float | None = None  # v_add_bbl / rate_bpm (minutes); None when v_add_bbl == 0

    # Post-shut-in Omori decay.
    omori_status: OmoriStatus = "no_shut_in_yet"
    omori_params: dict[str, float] | None = None  # {"k", "c", "p"} after shut-in; None otherwise
    omori_rate_now_per_h: float | None = None  # modelled rate at the clock (events/h)
    omori_expected_remaining: float | None = None  # expected events over omori_horizon_h
    omori_horizon_h: float | None = None  # forecast horizon the remaining count is integrated over
    omori_curve: list[OmoriCurvePoint] = Field(default_factory=list)  # decay samples for the UI
    # Shut-in time the forecast used, as known at the clock (only telemetry at or before t_utc,
    # and only when the pumps are off at t_utc); None when omori_status == "no_shut_in_yet".
    shut_in_utc: UtcDatetime | None = None
    # Hours from shut_in_utc to t_utc, the "now" position on omori_curve (t_h_since_shut_in);
    # filled only when omori_status == "ok".
    omori_t_now_h: float | None = None

    parameters_used: dict[str, float] = Field(default_factory=dict)  # flat numeric parameters
    sources: dict[str, str] = Field(default_factory=dict)  # where each input/number came from


FORECAST_MAX_V_ADD_BBL = 50_000.0
"""Largest added volume ``POST /forecast`` and ``forecast_seismicity`` accept (bbl)."""

FORECAST_MAX_M_VALUES = 10
"""Most magnitudes one forecast request may ask for."""

ForecastMagnitude = Annotated[float, Field(ge=-3.0, le=4.0, allow_inf_nan=False)]
"""A magnitude threshold (Mw) a forecast reports, in the valid range −3 to 4."""


class ForecastRequest(BaseModel):
    """``POST /forecast``: FORECAST what-if for one stage at a replay clock (Requirement 11.2).

    Only data at or before ``t_utc`` is used. ``m_values`` omitted (or ``null``) reports
    ``shutin_core.forecast.DEFAULT_FORECAST_M_VALUES``. A thin data window is a 200 response with
    a non-``ok`` ``status``; invalid fields are a 422.
    """

    stage: int  # unknown stage -> 404
    t_utc: UtcDatetime  # replay clock; naive -> 422
    v_add_bbl: float = Field(ge=0.0, le=FORECAST_MAX_V_ADD_BBL, allow_inf_nan=False)
    rate_bpm: float = Field(gt=0.0, le=120.0, allow_inf_nan=False)  # bbl/min of the added volume
    m_values: list[ForecastMagnitude] | None = Field(
        default=None, min_length=1, max_length=FORECAST_MAX_M_VALUES
    )


# --------------------------------------------------------------------------------------------
# DEBRIEF (P3 extension point)
# --------------------------------------------------------------------------------------------
TimelineKind = Literal[
    "breakdown", "max_pressure", "shut_in", "largest_event", "tl_change"
]
"""Kinds of :class:`TimelineEntry`: the :class:`KeyMoment` kinds."""


class TimelineEntry(BaseModel):
    """One annotated moment of a stage's DEBRIEF timeline (Requirement 12.1).

    ``label`` is computed by the core (it may carry numbers such as a breakdown pressure), so the
    UI shows it as is.
    """

    t_utc: UtcDatetime
    kind: TimelineKind
    label: str


class ReportResult(BaseModel):
    """Outcome of drafting and checking a post-job report (Requirements 12.2, 12.2a-12.2c).

    ``satisfied`` is the conjunction of the three checks: citing tools alone is not enough.
    A value that disagrees with that conjunction is rejected at construction.
    """

    report_drafted: bool
    report_format_valid: bool
    every_number_cites_tool: bool
    satisfied: bool

    @model_validator(mode="after")
    def _satisfied_is_conjunction(self) -> "ReportResult":
        expected = self.report_drafted and self.report_format_valid and self.every_number_cites_tool
        if self.satisfied != expected:
            raise ValueError(
                "satisfied must equal report_drafted AND report_format_valid AND "
                "every_number_cites_tool"
            )
        return self

    @classmethod
    def from_checks(
        cls, *, drafted: bool, format_valid: bool, every_number_cites_tool: bool
    ) -> "ReportResult":
        """Build a result whose ``satisfied`` is the conjunction of the three checks."""
        return cls(
            report_drafted=drafted,
            report_format_valid=format_valid,
            every_number_cites_tool=every_number_cites_tool,
            satisfied=drafted and format_valid and every_number_cites_tool,
        )


class ReportRequest(BaseModel):
    """``POST /medium/report``: draft the post-job report of one stage."""

    stage: int  # unknown stage -> 404


class ReportResponse(BaseModel):
    """A drafted report with its checks.

    ``markdown`` is the report text; ``citations`` are the tool results behind every number in
    it. ``format_problems`` lists what the format check found and ``uncited_numbers`` the printed
    numbers no citation supports; both are empty when the report is satisfied.
    """

    stage: int
    t_utc: UtcDatetime  # end of the stage replay window: the report covers the whole stage
    markdown: str
    citations: list[ToolCitation]
    result: ReportResult
    format_problems: list[str]
    uncited_numbers: list[str]
    unavailable_tools: list[str]  # tool calls that failed; their sections say "unavailable"


# --------------------------------------------------------------------------------------------
# Application config (mirrors config/app.yaml)
# --------------------------------------------------------------------------------------------


class _ConfigBlock(BaseModel):
    """Base for ``config/app.yaml`` blocks: every key is required and unknown keys are rejected,
    so a typo or a missing setting fails loudly instead of falling back to a silent default."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ClockSettings(_ConfigBlock):
    # Timezone offset of the .FPA clock in hours (-5.0 = UTC-5); t_utc = t_local - offset.
    pumping_clock_offset_h: float = Field(ge=-14.0, le=14.0)


class TrafficLightSettings(_ConfigBlock):
    """Training thresholds, not regulatory limits. Converted to :class:`TrafficLightConfig`."""

    yellow_mw: float
    red_mw: float
    window_minutes: float = Field(gt=0.0)
    include_low_confidence: bool

    @model_validator(mode="after")
    def _yellow_below_red(self) -> "TrafficLightSettings":
        if not self.yellow_mw < self.red_mw:
            raise ValueError(
                f"yellow_mw ({self.yellow_mw}) must be below red_mw ({self.red_mw})"
            )
        return self


class AlignmentSettings(_ConfigBlock):
    window_minutes: float = Field(gt=0.0)
    pre_start_ratio_max: float = Field(ge=0.0)
    min_pump_rate_bpm: float = Field(ge=0.0)
    min_pump_pressure_psi: float = Field(ge=0.0)


class PressureSettings(_ConfigBlock):
    rho_ppg: float = Field(gt=0.0)
    p_friction_psi: float = Field(ge=0.0)


class MediumSettings(_ConfigBlock):
    llm_timeout_s: float = Field(gt=0.0)
    # Training setting: a slip_threshold alert fires when Ts >= fraction * mu.
    slip_alert_fraction_of_mu: float = Field(gt=0.0)
    llm_provider: str  # "none" = rule-based fallback only


class DemoSettings(_ConfigBlock):
    default_stage: int = Field(ge=1)
    # Paused demo start per stage, minutes relative to that stage's shut-in (negative = before).
    start_rel_shut_in_min: dict[int, float]

    @model_validator(mode="after")
    def _default_stage_has_start(self) -> "DemoSettings":
        if self.default_stage not in self.start_rel_shut_in_min:
            raise ValueError(
                f"default_stage {self.default_stage} has no entry in start_rel_shut_in_min"
            )
        return self


class ValidationSettings(_ConfigBlock):
    # Max acute angle between fitted and published plane normals (Req 7.5).
    plane_tolerance_deg: float = Field(ge=0.0, le=90.0)


class AppConfig(_ConfigBlock):
    """Every non-stress application setting, mirroring ``config/app.yaml`` block by block."""

    clock: ClockSettings
    traffic_light: TrafficLightSettings
    alignment: AlignmentSettings
    pressure: PressureSettings
    medium: MediumSettings
    demo: DemoSettings
    validation: ValidationSettings
