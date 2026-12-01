"""FastAPI app factory for SHUT-IN.

Run locally from the repository root::

    uvicorn shutin_api.main:create_app --factory --reload

Startup (FastAPI lifespan), unless a repository is injected:

1. ``config/app.yaml`` -> :func:`~shutin_core.config.load_app_config`. A missing or invalid file
   stops startup with a logged error: without it nothing can be served.
2. ``config/stress_state.yaml`` -> :func:`~shutin_core.geomech.stress.load_stress_state`. A
   :class:`~shutin_core.errors.StressConfigError` (missing ``source``, ``TODO`` value, unreadable
   file) does **not** stop startup. The app starts **degraded**: ``GET /health`` answers 503
   ``{"status": "degraded", "key": ...}`` and every route that needs stage data answers 400
   ``stress_config_error`` naming the key (Requirement 8.1: block the computation with a clear
   message). No stage data is served in this mode, because the stage repository needs the stress
   state (provenance, plane validation, slip).
3. :meth:`StageRepository.load <shutin_core.repository.StageRepository.load>` from the data
   directory (all stages, eager, about 3-4 s, run in a worker thread). No slices, or a corrupt
   slice, stops startup with a logged error.
4. The MCP server (:func:`shutin_mcp.create_mcp_server`) over that repository and The Medium
   (:class:`~shutin_agent.medium.Medium`, LLM from ``medium.llm_provider``) are built and The
   Medium is started on its own event loop thread (:mod:`shutin_api.medium_host`), so the
   ``/medium`` routes never block the loop that serves the replay. If this fails, startup
   continues without The Medium (its routes answer 503). Shutdown stops that loop.

Locations and CORS come from ``SHUTIN_CONFIG_DIR``, ``SHUTIN_DATA_DIR`` (default
``data/processed``) and ``SHUTIN_CORS_ORIGINS``; see :mod:`shutin_api.settings`.

Middleware, outermost first: CORS (configured origins, GET/POST only, no credentials) ->
request id + last-resort 500 (:mod:`shutin_api.middleware`) -> gzip (responses >= 1000 bytes)
-> FastAPI exception handlers (:mod:`shutin_api.errors`) -> routes (:mod:`shutin_api.routes`).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import yaml
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from shutin_agent.llm import LLMAdapter
from shutin_agent.medium import Medium
from shutin_core.config import load_app_config, read_yaml
from shutin_core.errors import StressConfigError
from shutin_core.geomech.stress import load_stress_state
from shutin_core.repository import StageRepository
from shutin_core.schemas import StressState

from shutin_api import __version__
from shutin_api.dependencies import StressConfigProblem
from shutin_api.errors import install_error_handlers
from shutin_api.medium_host import MediumHost
from shutin_api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from shutin_api.routes import register_routes
from shutin_api.routes.medium import MEDIUM_FALLBACK_REASON_HEADER, MEDIUM_SOURCE_HEADER
from shutin_api.settings import (
    CONFIG_DIR_ENV,
    DATA_DIR_ENV,
    STRESS_CONFIG_FILE,
    ApiSettings,
    resolve_settings,
)

__all__ = ["create_app", "load_state", "start_medium"]

logger = logging.getLogger("shutin_api")

GZIP_MINIMUM_SIZE_BYTES = 1000


def _read_stress_state(settings: ApiSettings) -> StressState:
    """Load the stress config; an unreadable file is reported as a ``StressConfigError`` too."""
    try:
        cfg = read_yaml(settings.stress_config_path)
    except OSError as exc:
        raise StressConfigError(
            f"file cannot be read ({type(exc).__name__})", key=STRESS_CONFIG_FILE
        ) from exc
    except yaml.YAMLError as exc:
        raise StressConfigError("file is not valid YAML", key=STRESS_CONFIG_FILE) from exc
    except ValueError as exc:  # empty file or not a mapping; the message names the file only
        raise StressConfigError(str(exc), key=STRESS_CONFIG_FILE) from exc
    return load_stress_state(cfg)


def load_state(settings: ApiSettings) -> tuple[StageRepository | None, StressConfigProblem | None]:
    """Load config and stage data (blocking I/O). See the module docstring for the failure modes.

    Returns:
        ``(repository, None)`` when healthy, or ``(None, problem)`` in degraded mode.

    Raises:
        Exception: ``app.yaml`` or the stage data cannot be loaded; startup must stop.
    """
    try:
        app_cfg = load_app_config(read_yaml(settings.app_config_path))
    except Exception:
        logger.error(
            "cannot start: %s is missing or invalid (set %s to the config directory)",
            settings.app_config_path,
            CONFIG_DIR_ENV,
        )
        raise

    try:
        stress = _read_stress_state(settings)
    except StressConfigError as exc:
        logger.error(
            "starting DEGRADED: %s blocks every stage computation: %s",
            settings.stress_config_path,
            exc,
        )
        return None, StressConfigProblem.from_error(exc)

    try:
        repository = StageRepository.load(settings.data_dir, app_cfg, stress)
    except StressConfigError as exc:
        logger.error("starting DEGRADED: the stress config is unusable for the stage data: %s", exc)
        return None, StressConfigProblem.from_error(exc)
    except FileNotFoundError:
        logger.error(
            "cannot start: no processed stage slices under %s (set %s, or build them with "
            "core/scripts/build_demo_slices.py)",
            settings.data_dir,
            DATA_DIR_ENV,
        )
        raise
    except Exception:
        logger.error("cannot start: loading stage slices from %s failed", settings.data_dir)
        raise

    logger.info("loaded stages %s from %s", repository.stages(), settings.data_dir)
    return repository, None


def start_medium(
    repository: StageRepository, *, medium: Medium | None = None, llm: LLMAdapter | None = None
) -> MediumHost | None:
    """Build the MCP server and The Medium over ``repository`` and start the Medium's loop.

    Returns ``None`` (logged) if that fails: the replay routes keep working without The Medium,
    whose routes then answer 503 (tech.md rule 6, graceful degradation).
    """
    try:
        host = MediumHost.build(repository, medium=medium, llm=llm)
        host.start()
    except Exception:
        logger.exception("The Medium could not start; the /medium routes will answer 503")
        return None
    return host


def create_app(
    repository: StageRepository | None = None,
    *,
    config_dir: str | os.PathLike[str] | None = None,
    data_dir: str | os.PathLike[str] | None = None,
    medium: Medium | None = None,
    llm: LLMAdapter | None = None,
) -> FastAPI:
    """Build the SHUT-IN API.

    Args:
        repository: A ready repository (tests pass a small synthetic one built with
            ``StageRepository.from_slices``). When given, nothing is loaded at startup and
            ``config_dir`` / ``data_dir`` are not used.
        config_dir: Directory with ``app.yaml`` and ``stress_state.yaml``; overrides
            ``SHUTIN_CONFIG_DIR`` (default: the repository's ``config/``).
        data_dir: Directory with the processed ``stage{N}/`` slices; overrides
            ``SHUTIN_DATA_DIR`` (default: ``data/processed``). Relative paths are resolved
            against the repository root.
        medium: A ready :class:`~shutin_agent.medium.Medium` for the ``/medium`` routes (tests).
        llm: An LLM adapter for The Medium (tests, e.g. a delayed ``ScriptedLLMAdapter``),
            used over the in-process MCP server with ``medium.llm_timeout_s``. Without
            ``medium`` or ``llm`` the adapter comes from ``medium.llm_provider`` in
            ``config/app.yaml`` (``"none"``: rule-based fallback only).

    Returns:
        The app. Config and stage data are loaded by its lifespan, i.e. when the server starts
        (or when a ``TestClient`` is entered as a context manager). The lifespan then builds the
        MCP server over the repository and starts The Medium on its own event loop
        (:mod:`shutin_api.medium_host`), stored as ``app.state.mcp_server``,
        ``app.state.medium`` and ``app.state.medium_host``. Without the lifespan (a
        ``TestClient`` not used as a context manager) the ``/medium`` routes answer 503.

    Raises:
        ValueError: Both ``medium`` and ``llm`` were given.
    """
    if medium is not None and llm is not None:
        raise ValueError("pass either medium or llm, not both")
    settings = resolve_settings(config_dir=config_dir, data_dir=data_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state = app.state
        if state.repository is None and state.stress_config_problem is None:
            state.repository, state.stress_config_problem = await asyncio.to_thread(
                load_state, settings
            )
        host = None
        if state.repository is not None:
            host = await asyncio.to_thread(start_medium, state.repository, medium=medium, llm=llm)
        state.medium_host = host
        state.medium = host.medium if host is not None else None
        state.mcp_server = host.mcp_server if host is not None else None
        try:
            yield
        finally:
            state.medium_host = state.medium = state.mcp_server = None
            if host is not None:
                await asyncio.to_thread(host.close)

    app = FastAPI(
        title="SHUT-IN API",
        version=__version__,
        summary=(
            "Replay, seismicity, fault-plane and slip results from the shutin_core physics core "
            "(Utah FORGE 16A(78)-32, April 2022)."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.repository = repository
    app.state.stress_config_problem = None
    app.state.medium_host = None
    app.state.medium = None
    app.state.mcp_server = None

    install_error_handlers(app)
    register_routes(app)

    # add_middleware puts the last one added outermost.
    app.add_middleware(GZipMiddleware, minimum_size=GZIP_MINIMUM_SIZE_BYTES)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER, MEDIUM_SOURCE_HEADER, MEDIUM_FALLBACK_REASON_HEADER],
    )
    return app
