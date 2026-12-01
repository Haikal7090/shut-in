"""``GET /health``: is the stage data loaded? No physics values."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from shutin_api.dependencies import loaded_repository, stress_config_problem
from shutin_api.errors import safe_message
from shutin_api.models import ErrorBody, HealthResponse

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    response_model_exclude_none=True,
    responses={
        503: {"model": HealthResponse, "description": "Stage data is loading, or the app is degraded"},
        500: {"model": ErrorBody, "description": "Unexpected server error"},
    },
)
async def health(request: Request, response: Response) -> HealthResponse:
    """``ok`` (200) with the loaded stages; ``starting`` or ``degraded`` (503) otherwise.

    ``degraded`` means ``config/stress_state.yaml`` blocked startup; ``key`` names the offending
    config key, and every route that needs stage data answers with a 400 until it is fixed.
    """
    state = request.app.state
    problem = stress_config_problem(state)
    if problem is not None:
        response.status_code = 503
        return HealthResponse(
            status="degraded",
            stages=[],
            error="stress_config_error",
            key=safe_message(problem.key),
            message=safe_message(problem.message),
        )
    repository = loaded_repository(state)
    if repository is None:
        response.status_code = 503
        return HealthResponse(status="starting", stages=[])
    return HealthResponse(status="ok", stages=repository.stages())
