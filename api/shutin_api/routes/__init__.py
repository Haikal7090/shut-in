"""HTTP routes, one ``APIRouter`` per module.

To add routes (tasks 16.2, 16.3, 19.1): create ``routes/<name>.py`` with
``router = APIRouter(responses=ERROR_RESPONSES)`` (from ``shutin_api.errors``), take the
repository with a ``repo: RepositoryDep`` parameter (from ``shutin_api.dependencies``; The Medium
with ``medium: MediumDep``), and add the router to :data:`ROUTERS`. ``create_app`` calls
:func:`register_routes` once.

Route handlers stay thin: validate inputs, call ``StageRepository`` / core functions, return the
Pydantic models from ``shutin_core.schemas``. No physics arithmetic here.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from shutin_api.routes import debrief, forecast, geomech, health, medium, provenance, stages

__all__ = ["ROUTERS", "register_routes"]

ROUTERS: tuple[APIRouter, ...] = (
    health.router,
    stages.router,
    geomech.router,
    forecast.router,
    debrief.router,
    provenance.router,
    medium.router,
)
"""Every router of the app, in registration order."""


def register_routes(app: FastAPI) -> None:
    """Include every router in :data:`ROUTERS` on ``app``."""
    for router in ROUTERS:
        app.include_router(router)
