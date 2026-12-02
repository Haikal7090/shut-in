"""FORECAST what-if route (Requirement 11.2; P2).

``POST /forecast`` (:class:`ForecastRequest`) returns a :class:`ForecastResult` from
:meth:`StageRepository.forecast_at <shutin_core.repository.StageRepository.forecast_at>`: the
seismogenic index Σ, b and Mc up to the replay clock, expected ``N(≥m)`` and ``P(M ≥ m)`` for the
added volume, and the post-shut-in Omori decay. Every number comes from ``shutin_core.forecast``;
the handler only passes the request fields on.

Status codes
------------
* 200 for every computed forecast, including the thin-data cases: ``status`` is ``ok``,
  ``insufficient_events`` or ``no_injected_volume``, and ``omori_status`` is ``ok``,
  ``no_shut_in_yet`` or ``insufficient_data``. The unavailable numbers are ``null``.
* 422 for an invalid field: a naive ``t_utc``, ``v_add_bbl`` outside 0–50,000 bbl, ``rate_bpm``
  outside (0, 120] bpm, more than 10 ``m_values`` or one outside −3 to 4, or a missing ``stage``.
* 404 for an unknown stage; 400 for an input the core rejects (``ValueError``).

The handler is a plain ``def`` (run in FastAPI's worker threads), like the slip routes, so the
b-value bootstrap and the Omori fit never block the event loop that serves the copilot routes.
"""

from __future__ import annotations

from fastapi import APIRouter

from shutin_core.schemas import ForecastRequest, ForecastResult

from shutin_api.dependencies import RepositoryDep
from shutin_api.errors import ERROR_RESPONSES

__all__ = ["router"]

router = APIRouter(responses=ERROR_RESPONSES)


@router.post("/forecast", response_model=ForecastResult, tags=["forecast"])
def post_forecast(req: ForecastRequest, repo: RepositoryDep) -> ForecastResult:
    """FORECAST what-if at a replay clock: expected N(≥m) and P(M ≥ m) for an added volume.

    Uses only the stage's events and injected volume at or before ``t_utc``. ``rate_bpm`` does not
    enter the seismogenic-index model; it sets ``duration_min``. Omit ``m_values`` for the default
    magnitudes (``shutin_core.forecast.DEFAULT_FORECAST_M_VALUES``). A thin data window answers
    200 with a non-``ok`` ``status`` or ``omori_status``.
    """
    return repo.forecast_at(req.stage, req.t_utc, req.v_add_bbl, req.rate_bpm, req.m_values)
