"""FastAPI dependencies that hand the loaded :class:`StageRepository` to route handlers.

``create_app`` stores on ``app.state``:

* ``repository``: the :class:`~shutin_core.repository.StageRepository`, or ``None`` while it is
  still loading or when the app is degraded;
* ``stress_config_problem``: a :class:`StressConfigProblem` when ``config/stress_state.yaml``
  could not be loaded at startup (degraded mode), else ``None``;
* ``settings``: the resolved :class:`~shutin_api.settings.ApiSettings`;
* ``medium_host`` (with ``medium`` and ``mcp_server``): The Medium on its own event loop
  (:class:`~shutin_api.medium_host.MediumHost`), started by the lifespan once the repository is
  loaded, else ``None``.

Routes that need stage data declare ``repo: RepositoryDep``; the Medium routes also declare
``medium: MediumDep``. In degraded mode the dependency
raises a fresh :class:`~shutin_core.errors.StressConfigError`, which the error handlers turn into
a 400 naming the config key (Requirement 8.1). While the stages are still loading it raises a 503.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from starlette.datastructures import State

from shutin_core.errors import StressConfigError
from shutin_core.repository import StageRepository

from shutin_api.medium_host import MediumHost

__all__ = ["MediumDep", "RepositoryDep", "StressConfigProblem", "get_medium", "get_repository"]


@dataclass(frozen=True, slots=True)
class StressConfigProblem:
    """Why the stress config could not be loaded at startup (kept instead of the exception object,
    so each request raises a fresh error with its own traceback)."""

    key: str
    message: str

    @classmethod
    def from_error(cls, exc: StressConfigError) -> StressConfigProblem:
        text = str(exc)
        prefix = f"{exc.key}: "
        return cls(key=exc.key, message=text[len(prefix) :] if text.startswith(prefix) else text)

    def to_error(self) -> StressConfigError:
        return StressConfigError(self.message, key=self.key)


def stress_config_problem(state: State) -> StressConfigProblem | None:
    """The degraded-mode reason stored on ``app.state``, if any."""
    return getattr(state, "stress_config_problem", None)


def loaded_repository(state: State) -> StageRepository | None:
    """The repository stored on ``app.state``, or ``None`` while loading / when degraded."""
    return getattr(state, "repository", None)


async def get_repository(request: Request) -> StageRepository:
    """Dependency: the loaded stage repository.

    Raises:
        StressConfigError: The app is degraded because the stress config is broken (-> 400).
        HTTPException: 503 while the stage data is still loading.
    """
    state = request.app.state
    problem = stress_config_problem(state)
    if problem is not None:
        raise problem.to_error()
    repository = loaded_repository(state)
    if repository is None:
        raise HTTPException(status_code=503, detail="stage data is still loading")
    return repository


RepositoryDep = Annotated[StageRepository, Depends(get_repository)]
"""Annotation for route parameters that need the stage repository."""


def loaded_medium(state: State) -> MediumHost | None:
    """The running Medium host stored on ``app.state``, or ``None``."""
    host = getattr(state, "medium_host", None)
    return host if isinstance(host, MediumHost) and host.running else None


async def get_medium(request: Request, repo: RepositoryDep) -> MediumHost:
    """Dependency: The Medium, hosted on its own event loop (:mod:`shutin_api.medium_host`).

    Needs the stage data first, so it fails like :func:`get_repository` (400 degraded, 503 while
    loading). The host is started by the app's lifespan; without it (e.g. a ``TestClient`` that
    is not entered as a context manager) the Medium routes answer 503.

    Raises:
        StressConfigError: The app is degraded (-> 400).
        HTTPException: 503 while the stage data or The Medium is not running.
    """
    host = loaded_medium(request.app.state)
    if host is None:
        raise HTTPException(status_code=503, detail="The Medium is not running")
    return host


MediumDep = Annotated[MediumHost, Depends(get_medium)]
"""Annotation for route parameters that need The Medium."""
