"""Build the :class:`~shutin_core.schemas.ToolEnvelope` that every MCP tool returns.

An envelope carries the core result unchanged plus two maps The Medium needs for citations:

* ``values``: the scalar numbers of the result a message may state, **copied** from the result
  (name -> value). ``None``, booleans and non-finite numbers are skipped. Nothing is computed
  here: every number already exists in the core result or in the loaded config.
* ``sources``: where each value (or group of values) came from: dataset credits, the core
  function that produced it, and the config block it was read from. Never empty.

Value names, per tool:

* ``get_replay_state``: ``stage``, ``p_treat_psi``, ``p_line_psi``, ``q_slurry_bpm``, ``temp_f``,
  ``v_inj_bbl``, ``n_visible``, ``window_mw_max``, ``yellow_mw``, ``red_mw``, ``window_minutes``,
  ``clock_offset_h``, and ``recent.{i}.mw`` for the recent events (newest first).
* ``get_seismicity``: ``stage``, ``count``, ``mw_max``, ``mc``, and either ``b``, ``b_std``,
  ``b_ci_low``, ``b_ci_high``, ``n_above_mc`` or, with insufficient data, ``n_above_mc`` and
  ``b_required_n_above_mc``.
* ``get_fault_planes``: ``stage``, ``n_planes``, ``reference_strike_deg``, ``reference_dip_deg``,
  ``plane_tolerance_deg``, and per plane ``{plane_id}.strike_deg``, ``.dip_deg``, ``.n_events``,
  ``.planarity``, ``.centroid_x_ft``, ``.centroid_y_ft``, ``.centroid_depth_tvd_ft``,
  ``.angle_to_reference_deg``.
* ``assess_slip``: every key of ``SlipAssessment.inputs`` (stress inputs at the plane depth),
  then ``stage``, ``p_bh_psi``, ``ts_min``, ``ts_mid``, ``ts_max``, ``dcfs_psi``, ``mu``,
  ``p_ref_psi``.
* ``forecast_seismicity``: ``stage``, ``sigma``, ``b``, ``mc``, ``n_ge_mc``,
  ``v_inj_bbl_to_clock``, ``v_inj_m3_to_clock``, ``v_add_bbl``, ``rate_bpm``, ``duration_min``,
  ``bin_width_mw``; per requested magnitude ``m={m}.m``, ``m={m}.expected_n_ge_m`` and
  ``m={m}.prob_m_ge``, where ``{m}`` is ``repr(row.m)``, Python's shortest round-trip float text
  (``m=1.0.prob_m_ge``, ``m=0.5.expected_n_ge_m``, ``m=-0.25.m``); and after shut-in
  ``omori.K``, ``omori.c``, ``omori.p``, ``omori_rate_now_per_h``, ``omori_expected_remaining``,
  ``omori_horizon_h``, ``omori_t_now_h``. Keys whose number is unavailable (``status`` or
  ``omori_status`` not ``ok``) are absent. The two statuses are text, so they are in ``sources``
  (``status``, ``omori_status``), never in ``values``; so is the shut-in time the forecast used
  (``sources["shut_in_utc"]``, ISO 8601 UTC, absent with ``no_shut_in_yet``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime

from shutin_core.schemas import (
    BValueResult,
    FaultPlane,
    ForecastResult,
    InsufficientData,
    ProvenanceInfo,
    ReplayState,
    SeismicStats,
    SlipAssessment,
    StageManifest,
    ToolEnvelope,
)
from shutin_core.seismic_stats import DEFAULT_BIN_WIDTH_MW

from shutin_mcp.stages import StageChoice

__all__ = [
    "fault_planes_envelope",
    "forecast_envelope",
    "forecast_row_key",
    "replay_state_envelope",
    "seismicity_envelope",
    "slip_envelope",
]

_TL_CONFIG_SOURCE = (
    "config/app.yaml traffic_light: TRAINING / CALIBRATION thresholds, not regulatory limits"
)


def _put(values: dict[str, float], key: str, value: object) -> None:
    """Copy one number into ``values``; skip ``None``, booleans and non-finite numbers."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return
    number = float(value)
    if math.isfinite(number):
        values[key] = number


def _credit(datasets: Sequence[str], gdr_number: str) -> str:
    """The dataset credit for one GDR submission, or all credits when it is not listed."""
    for credit in datasets:
        if f"submission {gdr_number}" in credit or f"GDR {gdr_number}" in credit:
            return credit
    return " | ".join(datasets)


# ---- get_replay_state -----------------------------------------------------------------------------


def replay_state_envelope(
    state: ReplayState,
    *,
    choice: StageChoice,
    manifest: StageManifest,
    provenance: ProvenanceInfo,
) -> ToolEnvelope[ReplayState]:
    """Envelope for ``get_replay_state``: the :class:`ReplayState` at the query instant."""
    frame = state.frame
    tl = state.traffic_light
    values: dict[str, float] = {}
    _put(values, "stage", choice.stage)
    for key in ("p_treat_psi", "p_line_psi", "q_slurry_bpm", "temp_f", "v_inj_bbl"):
        _put(values, key, getattr(frame, key))
    _put(values, "n_visible", state.n_visible)
    _put(values, "window_mw_max", tl.window_mw_max)
    _put(values, "yellow_mw", tl.thresholds.yellow_mw)
    _put(values, "red_mw", tl.thresholds.red_mw)
    _put(values, "window_minutes", tl.thresholds.window_minutes)
    _put(values, "clock_offset_h", provenance.clock_offset_h)
    for i, event in enumerate(state.recent_events):
        _put(values, f"recent.{i}.mw", event.mw)

    telemetry = (
        f"{manifest.ingest_meta.source}: 1 s pumping telemetry, frame at or before t_utc "
        "(shutin_core.replay.ReplayIndex.state_at)"
    )
    if state.post_telemetry:
        telemetry += (
            "; post-telemetry: the .FPA recording has ended, so q_slurry_bpm is 0 and the "
            "pressures and temperature are missing"
        )
    catalogue = _credit(provenance.datasets, "1558")
    alignment = "passed" if provenance.alignment.passed else "did NOT pass"
    sources: dict[str, str] = {
        "stage": choice.how,
        "p_treat_psi": telemetry,
        "p_line_psi": telemetry,
        "q_slurry_bpm": telemetry,
        "temp_f": telemetry,
        "v_inj_bbl": f"cumulative trapezoidal integral of q_slurry_bpm (shutin_core.ingest.fpa); "
        f"{telemetry}",
        "n_visible": f"events with origin_utc <= t_utc, check shots excluded "
        f"(shutin_core.replay); {catalogue}",
        "window_mw_max": "largest Mw in the trailing traffic-light window "
        f"(shutin_core.traffic_light); {catalogue}",
        "yellow_mw": _TL_CONFIG_SOURCE,
        "red_mw": _TL_CONFIG_SOURCE,
        "window_minutes": _TL_CONFIG_SOURCE,
        "traffic_light": f"level from the trailing window (shutin_core.traffic_light); "
        f"{_TL_CONFIG_SOURCE}",
        "clock_offset_h": "pumping-clock offset applied at ingest (t_utc = t_local - offset; "
        f"stage manifest); hour-level clock-alignment check {alignment}; the minute-level "
        "offset is not verified",
        "recent_events": "catalogue events in the recent window, newest first "
        f"(shutin_core.replay); {catalogue}",
        "telemetry_dataset": _credit(provenance.datasets, "1379"),
        "catalogue_dataset": catalogue,
    }
    return ToolEnvelope[ReplayState](
        tool="get_replay_state", t_utc=state.t_utc, result=state, sources=sources, values=values
    )


# ---- get_seismicity -------------------------------------------------------------------------------


def seismicity_envelope(
    stats: SeismicStats,
    *,
    choice: StageChoice,
    t_from: datetime,
    t_to: datetime,
    min_quality: str | None,
    provenance: ProvenanceInfo,
    n_bootstrap: int,
    seed: int,
) -> ToolEnvelope[SeismicStats]:
    """Envelope for ``get_seismicity``: :class:`SeismicStats` over ``[t_from, t_to]``."""
    values: dict[str, float] = {}
    _put(values, "stage", choice.stage)
    _put(values, "count", stats.count)
    _put(values, "mw_max", stats.mw_max)
    _put(values, "mc", stats.mc)

    catalogue = _credit(provenance.datasets, "1558")
    quality = (
        "all non-check-shot tiers"
        if min_quality is None
        else f"quality tier {min_quality} or better (verified > low_confidence > unlocated)"
    )
    selection = (
        f"events with {t_from.isoformat()} <= origin_utc <= {t_to.isoformat()}, check shots "
        f"excluded, {quality} (shutin_core.seismic_stats.window_stats); {catalogue}"
    )
    sources: dict[str, str] = {
        "stage": choice.how,
        "count": selection,
        "mw_max": f"largest finite Mw (MomMag) of the selected events; {selection}",
        "mc": "magnitude of completeness: maximum curvature + 0.2, bin width "
        f"{DEFAULT_BIN_WIDTH_MW} (shutin_core.seismic_stats.completeness_mc)",
        "catalogue_dataset": catalogue,
    }
    b = stats.b
    if isinstance(b, BValueResult):
        _put(values, "b", b.b)
        _put(values, "b_std", b.b_std)
        _put(values, "b_ci_low", b.b_ci_low)
        _put(values, "b_ci_high", b.b_ci_high)
        _put(values, "n_above_mc", b.n_above_mc)
        b_source = (
            "Aki–Utsu maximum-likelihood b-value over events with M >= Mc; uncertainty from "
            f"{n_bootstrap} bootstrap resamples, seed {seed} "
            "(shutin_core.seismic_stats.b_value_aki_utsu)"
        )
        for key in ("b", "b_std", "b_ci_low", "b_ci_high", "n_above_mc"):
            sources[key] = b_source
    elif isinstance(b, InsufficientData):
        _put(values, "n_above_mc", b.n_above_mc)
        _put(values, "b_required_n_above_mc", b.required)
        insufficient = (
            "insufficient data: too few events above Mc, so no b-value is reported "
            "(shutin_core.seismic_stats.b_value_aki_utsu, Requirement 6.2)"
        )
        sources["b"] = insufficient
        sources["n_above_mc"] = insufficient
        sources["b_required_n_above_mc"] = insufficient
    return ToolEnvelope[SeismicStats](
        tool="get_seismicity", t_utc=t_to, result=stats, sources=sources, values=values
    )


# ---- get_fault_planes -----------------------------------------------------------------------------


def fault_planes_envelope(
    planes: Sequence[FaultPlane],
    *,
    choice: StageChoice,
    t_utc: datetime,
    angles_deg: Mapping[str, float],
    within_tolerance: Mapping[str, bool],
    reference_strike_deg: float,
    reference_dip_deg: float,
    plane_tolerance_deg: float,
    provenance: ProvenanceInfo,
) -> ToolEnvelope[list[FaultPlane]]:
    """Envelope for ``get_fault_planes``: the stage's fitted planes and their validation angles."""
    values: dict[str, float] = {}
    _put(values, "stage", choice.stage)
    _put(values, "n_planes", len(planes))
    _put(values, "reference_strike_deg", reference_strike_deg)
    _put(values, "reference_dip_deg", reference_dip_deg)
    _put(values, "plane_tolerance_deg", plane_tolerance_deg)
    for plane in planes:
        pid = plane.plane_id
        _put(values, f"{pid}.strike_deg", plane.strike_deg)
        _put(values, f"{pid}.dip_deg", plane.dip_deg)
        _put(values, f"{pid}.n_events", plane.n_events)
        _put(values, f"{pid}.planarity", plane.planarity)
        _put(values, f"{pid}.centroid_x_ft", plane.centroid_ft[0])
        _put(values, f"{pid}.centroid_y_ft", plane.centroid_ft[1])
        _put(values, f"{pid}.centroid_depth_tvd_ft", plane.centroid_ft[2])
        _put(values, f"{pid}.angle_to_reference_deg", angles_deg.get(pid))

    inside = [pid for pid, ok in within_tolerance.items() if ok]
    outside = [pid for pid, ok in within_tolerance.items() if not ok]
    reference = provenance.stress_sources.get("validation_plane", "config/stress_state.yaml")
    sources: dict[str, str] = {
        "stage": choice.how,
        "planes": "shutin_core.geomech.planes.fit_planes: PCA on verified (L2) events, one plane "
        "per cluster with enough events; normal = smallest-variance eigenvector; strike/dip by "
        "the right-hand rule; planarity = 1 - λ3/λ2",
        "time_basis": f"planes are fitted once on the full stage {choice.stage} catalogue (all "
        "verified events), not only on events visible at the replay clock; t_utc is the end of "
        "the stage replay window",
        "angle_to_reference_deg": "acute angle between the fitted and the published plane "
        f"normals (shutin_core.geomech.planes.angle_to_reference); published plane: {reference}",
        "reference_strike_deg": reference,
        "reference_dip_deg": reference,
        "plane_tolerance_deg": "config/app.yaml validation.plane_tolerance_deg",
        "validation": f"within plane_tolerance_deg: {', '.join(inside) or 'none'}; "
        f"outside: {', '.join(outside) or 'none'}",
        "catalogue_dataset": _credit(provenance.datasets, "1558"),
    }
    return ToolEnvelope[list[FaultPlane]](
        tool="get_fault_planes", t_utc=t_utc, result=list(planes), sources=sources, values=values
    )


# ---- assess_slip ----------------------------------------------------------------------------------


def slip_envelope(
    assessment: SlipAssessment,
    *,
    choice: StageChoice,
    t_utc: datetime,
    t_utc_note: str,
) -> ToolEnvelope[SlipAssessment]:
    """Envelope for ``assess_slip``: one :class:`SlipAssessment` at a caller-given pressure."""
    values: dict[str, float] = {}
    for key, value in assessment.inputs.items():
        _put(values, key, value)
    _put(values, "stage", choice.stage)
    _put(values, "p_bh_psi", assessment.p_pore_psi)
    _put(values, "ts_min", assessment.ts_min)
    _put(values, "ts_mid", assessment.ts_mid)
    _put(values, "ts_max", assessment.ts_max)
    _put(values, "dcfs_psi", assessment.dcfs_psi)
    _put(values, "mu", assessment.mu)
    _put(values, "p_ref_psi", assessment.p_ref_psi)

    sources: dict[str, str] = dict(assessment.sources)
    if assessment.ts_min is None:
        ts_source = (
            f"no slip tendency: {assessment.reason or 'not defined'} (effective normal stress "
            "<= 0 somewhere on the SHmax range; the plane is hydraulically open at this "
            "pressure) (shutin_core.geomech.slip.assess_slip)"
        )
    else:
        ts_source = (
            "slip tendency Ts = τ / (σn − p) on the plane, band over the configured SHmax "
            "range: minimum, median and maximum (shutin_core.geomech.slip.assess_slip); compare "
            f"with mu ({assessment.scenario} σhmin scenario)"
        )
    sources.update(
        {
            "stage": choice.how,
            "t_utc": t_utc_note,
            "p_bh_psi": "caller input: bottomhole pressure on the plane (assess_slip argument)",
            "ts_min": ts_source,
            "ts_mid": ts_source,
            "ts_max": ts_source,
            "dcfs_psi": "ΔCFS = Δτ − μ·Δσn' from p_ref_psi to p_bh_psi, positive = toward "
            "failure (shutin_core.geomech.slip.assess_slip)",
            "scenario": f"σhmin scenario '{assessment.scenario}' (literature = default; "
            "isip_upper_bound = ISIP-implied, from the job reports)",
        }
    )
    return ToolEnvelope[SlipAssessment](
        tool="assess_slip", t_utc=t_utc, result=assessment, sources=sources, values=values
    )


# ---- forecast_seismicity --------------------------------------------------------------------------

_FORECAST_STATUS_TEXT: dict[str, str] = {
    "ok": "Σ, b and the per-magnitude forecast are computed from the data up to t_utc",
    "insufficient_events": "too few events with a magnitude up to t_utc for a b-value, so Σ, b "
    "and the per-magnitude forecast are not available",
    "no_injected_volume": "no volume was injected up to t_utc, so Σ (which needs log10 V) and the "
    "per-magnitude forecast are not available",
}
_OMORI_STATUS_TEXT: dict[str, str] = {
    "ok": "modified Omori decay fitted to the post-shut-in event rate up to t_utc; "
    "omori_expected_remaining is the expected event count over the next omori_horizon_h hours",
    "no_shut_in_yet": "no shut-in is known at t_utc (the pumps are running at t_utc, or have not "
    "stopped yet), so there is no post-shut-in decay to fit",
    "insufficient_data": "too few post-shut-in events or rate bins up to t_utc to fit an Omori "
    "decay",
}


def forecast_row_key(m: float) -> str:
    """Key prefix of one requested magnitude in ``values``: ``m=`` + ``repr(m)``, e.g. ``m=1.0``."""
    return f"m={float(m)!r}"


def forecast_envelope(
    result: ForecastResult,
    *,
    choice: StageChoice,
    t_utc_note: str,
) -> ToolEnvelope[ForecastResult]:
    """Envelope for ``forecast_seismicity``: one :class:`ForecastResult` at the replay clock."""
    values: dict[str, float] = {}
    params = result.parameters_used
    _put(values, "stage", choice.stage)
    _put(values, "sigma", result.sigma)
    _put(values, "b", result.b)
    _put(values, "mc", result.mc)
    _put(values, "n_ge_mc", result.n_ge_mc)
    _put(values, "v_inj_bbl_to_clock", result.v_inj_bbl_to_clock)
    _put(values, "v_inj_m3_to_clock", params.get("v_inj_m3_to_clock"))
    _put(values, "v_add_bbl", result.v_add_bbl)
    _put(values, "rate_bpm", result.rate_bpm)
    _put(values, "duration_min", result.duration_min)
    _put(values, "bin_width_mw", params.get("bin_width_mw"))
    for row in result.rows:
        prefix = forecast_row_key(row.m)
        _put(values, f"{prefix}.m", row.m)
        _put(values, f"{prefix}.expected_n_ge_m", row.expected_n_ge_m)
        _put(values, f"{prefix}.prob_m_ge", row.prob_m_ge)
    omori = result.omori_params or {}
    _put(values, "omori.K", omori.get("k"))
    _put(values, "omori.c", omori.get("c"))
    _put(values, "omori.p", omori.get("p"))
    _put(values, "omori_rate_now_per_h", result.omori_rate_now_per_h)
    _put(values, "omori_expected_remaining", result.omori_expected_remaining)
    _put(values, "omori_horizon_h", result.omori_horizon_h)
    _put(values, "omori_t_now_h", result.omori_t_now_h)

    status_text = _FORECAST_STATUS_TEXT.get(result.status, "see the result")
    omori_text = _OMORI_STATUS_TEXT.get(result.omori_status, "see the result")
    sources: dict[str, str] = dict(result.sources)
    sources.update(
        {
            "stage": choice.how,
            "time_basis": t_utc_note,
            "status": f"{result.status}: {status_text}",
            "omori_status": f"{result.omori_status}: {omori_text}",
            "values_format": "per requested magnitude: m={m}.m, m={m}.expected_n_ge_m and "
            "m={m}.prob_m_ge, with {m} as in result.rows[].m (e.g. m=1.0.prob_m_ge); "
            "unavailable numbers are absent",
            "v_add_bbl": "caller input: added volume of the what-if (forecast_seismicity argument)",
            "duration_min": "v_add_bbl / rate_bpm (shutin_core.forecast.forecast)",
            "n_ge_mc": "events with M >= Mc up to t_utc, the N in Σ "
            "(shutin_core.seismic_stats.b_value_aki_utsu)",
            "omori_rate_now_per_h": "modelled Omori rate at t_utc, events per hour "
            "(shutin_core.forecast.OmoriFit.rate_at)",
            "omori_expected_remaining": "integral of the Omori rate from t_utc over "
            "omori_horizon_h hours (shutin_core.forecast.OmoriFit.expected_over)",
            "omori_t_now_h": "hours from shut_in_utc to t_utc, the 'now' point on the Omori "
            "curve (shutin_core.forecast.forecast)",
        }
    )
    if result.shut_in_utc is not None:
        sources["shut_in_utc"] = result.shut_in_utc.isoformat()
    return ToolEnvelope[ForecastResult](
        tool="forecast_seismicity",
        t_utc=result.t_utc,
        result=result,
        sources=sources,
        values=values,
    )
