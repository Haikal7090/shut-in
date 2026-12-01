"""Slip assessment and alert-detection routes.

Requirements 8.2, 8.3, 8.5, 8.5a, 9.2. Every number comes from ``shutin_core``: slip from
:func:`~shutin_core.geomech.slip.assess_slip` and
:meth:`StageRepository.slip_at <shutin_core.repository.StageRepository.slip_at>`, alert triggers
from :func:`~shutin_core.alerts.triggers_in_interval`. The handlers only pick inputs.

=====================================================  ==========================================
Route                                                  Returns
=====================================================  ==========================================
``POST /slip`` (:class:`SlipRequest`)                  :class:`SlipAssessment` on one plane at a
                                                       caller-given bottomhole pressure
``GET /slip/replay?stage&t_utc&scenario&mu``           ``list[SlipAssessment]``: every plane of
                                                       the stage at a replay instant
``POST /alerts/detect`` (:class:`AlertDetectRequest`)  ``list[AlertTrigger]`` over a replay
                                                       interval
=====================================================  ==========================================

Conventions (as in :mod:`shutin_api.routes.stages`)
---------------------------------------------------
* **Stage is required** everywhere here. Plane ids (``Fault-0``, ``Fault-1``, ...) repeat across
  stages, so ``POST /slip`` without a stage would be ambiguous. Unknown stage or plane: 404.
* ``scenario`` is the σhmin scenario: ``literature`` (0.752 psi/ft, the default) or
  ``isip_upper_bound`` (0.905 psi/ft, ISIP-implied from the job reports) (Requirement 8.2).
  ``mu`` is the friction coefficient in ``[0.3, 1.0]``; omitted, it is the configured default
  (``stress_state.yaml``, 0.6). Out-of-range values are a 422 naming the field.
* Times are ISO 8601 with a timezone; naive times are a 422.
* Handlers are plain ``def`` (run in FastAPI's worker threads), so the slip and traffic-light
  work never blocks the event loop that serves the async copilot routes.

Slip during the replay (``GET /slip/replay``)
---------------------------------------------
The UI never computes bottomhole pressure: this route returns
``StageRepository.slip_at(stage, t_utc, scenario, mu)``, which converts the recorded treating
pressure to bottomhole pressure at each plane's centroid depth. While telemetry is recorded there
is one assessment per plane, in ``GET /fault-planes`` order. After the ``.FPA`` recording ends
there are two per plane, ``(lower, upper)``, both flagged ``post_telemetry = true``: lower = pre-job
hydrostatic pore pressure, upper = last recorded shut-in pressure (Requirement 8.5a). The pressure
bounds are in each assessment's ``inputs`` (``p_lower_bound_psi``, ``p_upper_bound_psi``).
``ts_min`` / ``ts_mid`` / ``ts_max`` are null with ``reason = "sigma_n_nonpositive"`` when the
plane is hydraulically open at that pressure.

Alert detection (``POST /alerts/detect``)
-----------------------------------------
The replay loop calls this with the data-time interval it advanced since its last call,
``(t_prev_utc, t_utc]``, and forwards each trigger to ``POST /medium/alert``:

* **Traffic light:** one ``tl_change`` trigger for **every** level change inside the interval,
  at the instant it happened, from the stage's cached level changes (the bundle's ``tl_change``
  key moments). A level that goes up and back down between two calls is not missed, and
  consecutive intervals report each change once. ``low_confidence_trigger = "true"`` in
  ``detail`` flags a change driven by a low-confidence (``Boot msmx``) event (Requirement 5.4).
* **Slip:** ``slip_threshold`` triggers when a plane's ``ts_max`` crosses
  ``medium.slip_alert_fraction_of_mu · μ`` (training setting, 0.8 · μ) upward between the slip at
  ``t_prev_utc`` and the slip at ``t_utc``, both computed with the request's ``scenario`` and
  ``mu``. **Limitation:** only the two interval ends are compared, so a slip crossing that goes up
  and back down inside the interval is not reported. Call with short intervals while pumping.
* ``t_prev_utc`` after ``t_utc``, or an interval longer than
  :data:`~shutin_core.schemas.ALERT_DETECT_MAX_INTERVAL_H` (6 h), is a 422: a jump that long is a
  scrub, and the loop should restart from the new clock (``t_prev_utc = t_utc``) instead of
  raising every alert in between. ``t_prev_utc == t_utc`` returns an empty list.

Thresholds (traffic light and slip fraction) are training / calibration settings, not regulatory
limits.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from shutin_core.alerts import triggers_in_interval
from shutin_core.geomech.slip import assess_slip
from shutin_core.schemas import (
    AlertDetectRequest,
    AlertTrigger,
    ShminScenario,
    SlipAssessment,
    SlipRequest,
    UtcDatetime,
)

from shutin_api.dependencies import RepositoryDep
from shutin_api.errors import ERROR_RESPONSES
from shutin_api.routes.stages import TIME_HINT, StageQuery

__all__ = ["router"]

router = APIRouter(responses=ERROR_RESPONSES)

ScenarioQuery = Annotated[
    ShminScenario,
    Query(
        description="σhmin scenario: 'literature' (0.752 psi/ft, default) or 'isip_upper_bound' "
        "(0.905 psi/ft, ISIP-implied from the job reports)."
    ),
]
MuQuery = Annotated[
    float | None,
    Query(
        ge=0.3,
        le=1.0,
        allow_inf_nan=False,
        description="Friction coefficient μ in [0.3, 1.0]; omit for the configured default.",
    ),
]


# ---- Slip ---------------------------------------------------------------------------------------


@router.post("/slip", response_model=SlipAssessment, tags=["geomechanics"])
def post_slip(req: SlipRequest, repo: RepositoryDep) -> SlipAssessment:
    """Slip tendency and ΔCFS on one fitted plane at a given bottomhole pressure (Req. 8.2, 8.3).

    Slip tendency ``Ts = τ / (σn − p)`` as a band (``ts_min`` / ``ts_mid`` / ``ts_max``) over the
    configured SHmax range, ΔCFS relative to the pre-job hydrostatic pore pressure, and every
    stress input used with its source. ``p_bh_psi`` is the fluid pressure on the plane (psi,
    0–15,000). For the pressure of the replay itself use ``GET /slip/replay``.
    """
    plane = repo.plane(req.stage, req.plane_id)
    mu = repo.stress.mu_default if req.mu is None else req.mu
    return assess_slip(plane, req.p_bh_psi, repo.stress, req.scenario, mu)


@router.get("/slip/replay", response_model=list[SlipAssessment], tags=["geomechanics"])
def get_slip_replay(
    repo: RepositoryDep,
    stage: StageQuery,
    t_utc: Annotated[UtcDatetime, Query(description=f"Replay clock. {TIME_HINT}")],
    scenario: ScenarioQuery = "literature",
    mu: MuQuery = None,
) -> list[SlipAssessment]:
    """Slip assessment of every fitted plane of the stage at a replay instant (Req. 8.5, 8.5a).

    One assessment per plane while telemetry is recorded; a ``(lower, upper)`` pair per plane,
    flagged ``post_telemetry``, after the ``.FPA`` recording ends. See the module docstring.
    Empty when the stage has no fitted plane.
    """
    return repo.slip_at(stage, t_utc, scenario, mu)


# ---- Alerts -------------------------------------------------------------------------------------


@router.post("/alerts/detect", response_model=list[AlertTrigger], tags=["alerts"])
def post_alerts_detect(req: AlertDetectRequest, repo: RepositoryDep) -> list[AlertTrigger]:
    """Alert triggers over the replay interval ``(t_prev_utc, t_utc]`` (Req. 9.2, 5.2, 5.4).

    Every traffic-light change inside the interval (``tl_change``, at its own instant), then the
    slip-threshold crossings between the two interval ends (``slip_threshold``, at ``t_utc``).
    See the module docstring for the rules and the slip limitation.
    """
    replay = repo.replay(req.stage)
    mu = repo.stress.mu_default if req.mu is None else req.mu
    prev_slips = repo.slip_at(req.stage, req.t_prev_utc, req.scenario, mu)
    curr_slips = repo.slip_at(req.stage, req.t_utc, req.scenario, mu)
    return triggers_in_interval(
        lambda t: replay.state_at(t).traffic_light,
        repo.level_changes(req.stage),
        prev_slips,
        curr_slips,
        mu=mu,
        slip_alert_fraction=repo.app_cfg.medium.slip_alert_fraction_of_mu,
        stage=req.stage,
        t_prev_utc=req.t_prev_utc,
        t_utc=req.t_utc,
    )
