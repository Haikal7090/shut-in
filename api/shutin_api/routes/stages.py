"""Stage, replay, seismicity and fault-plane routes.

Requirements 4.2, 4.5, 4.6a, 6.1, 6.2, 7.1, 7.5. Every number comes from ``shutin_core`` through
the :class:`~shutin_core.repository.StageRepository`; the handlers only pick inputs and wrap the
results in the response models of ``shutin_core/schemas.py``.

=======================================  ===================================================
Route                                    Returns
=======================================  ===================================================
``GET /stages``                          :class:`StagesResponse`: replay window, demo start,
                                         telemetry and catalogue coverage per stage
``GET /stages/{stage}/bundle``           :class:`StageBundle` (the frontend preloads it once)
``GET /replay/state?stage&t_utc``        :class:`ReplayState` at one replay instant
``GET /seismicity?stage&t_from&t_to``    :class:`SeismicityResponse`: statistics or events
``GET /fault-planes?stage``              :class:`FaultPlanesResponse`: planes + angle to the
                                         published mean plane (Requirement 7.5)
=======================================  ===================================================

Conventions
-----------
* **Stage is required** on ``/replay/state``, ``/seismicity`` and ``/fault-planes``. The stages
  were pumped on different days, and a replay query for any instant is valid (pre-pump or
  post-telemetry state), so a default stage would silently answer with the wrong stage's data.
  ``GET /stages`` gives the stage the app opens on (``default_stage``). An unknown stage is a 404.
* **Times** are ISO 8601 with a timezone (``2022-04-21T16:00:00Z``). A naive time is a 422 that
  names the field. In a query string, write an offset's ``+`` as ``%2B`` (a bare ``+`` decodes
  to a space and fails validation), or use ``Z``. Times are normalised to UTC.
* Handlers are plain ``def``: FastAPI runs them in its worker threads, so the CPU work here
  (bootstrap statistics, the first bundle serialization) never blocks the event loop that serves
  the async copilot routes (tech.md rule 6).

Stage bundle body cache
-----------------------
The Stage 3 bundle is about 3.2 MB of JSON (about 0.3 MB gzipped). Serializing it takes about
50 ms and gzip level 9 about 230 ms on a laptop, so the route serializes and gzips each stage's
bundle **once**, on its first request, and then serves the cached bytes. The repository is
immutable, so the bytes never go stale; the cache is tied to the repository instance it was
built from. A client that sends ``Accept-Encoding: gzip`` gets the pre-gzipped body with
``Content-Encoding: gzip`` (the gzip middleware passes bodies that are already encoded through
untouched); any other client gets the plain JSON. The route returns the bytes directly, while
``response_model=StageBundle`` keeps the OpenAPI schema (and the generated TypeScript type) exact.

Seismicity modes
----------------
* ``mode=stats`` (default): :func:`~shutin_core.seismic_stats.window_stats` with
  :data:`SEISMICITY_N_BOOTSTRAP` resamples and the fixed seed :data:`SEISMICITY_SEED` (the same
  seed as the MCP ``get_seismicity`` tool), so a window always gives the same b uncertainty and
  the UI and The Medium show the same numbers. Fewer than 50 events above Mc gives
  ``insufficient_data`` instead of a b-value (Requirement 6.2).
* ``mode=events``: :func:`~shutin_core.seismic_stats.window_events`, the same selection the
  statistics use, in origin order. At most ``limit`` events are returned (default
  :data:`DEFAULT_EVENTS_LIMIT`, at most :data:`MAX_EVENTS_LIMIT`, which is above the largest stage
  catalogue); ``n_matched`` and ``truncated`` say whether more events matched. Unlocated events
  are included (their coordinates are null); for the 3D cloud use the bundle's ``events_3d``.

``t_from`` after ``t_to``, or an invalid ``min_quality``, is rejected by the core and answered
with a 400 (``invalid_request``) or a 422 (unknown enum value at the query layer).
"""

from __future__ import annotations

import gzip
import threading
from dataclasses import dataclass
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Path, Query, Request, Response
from starlette.datastructures import State

from shutin_core.repository import StageRepository
from shutin_core.schemas import (
    FaultPlanesResponse,
    ReferencePlane,
    ReplayState,
    SeismicityResponse,
    StageBundle,
    StagesResponse,
    StageSummary,
    StatsQualityTier,
    UtcDatetime,
)
from shutin_core.seismic_stats import DEFAULT_N_BOOTSTRAP, window_events, window_stats

from shutin_api.dependencies import RepositoryDep
from shutin_api.errors import ERROR_RESPONSES

__all__ = [
    "DEFAULT_EVENTS_LIMIT",
    "MAX_EVENTS_LIMIT",
    "SEISMICITY_N_BOOTSTRAP",
    "SEISMICITY_SEED",
    "BundleBodyCache",
    "StageQuery",
    "TIME_HINT",
    "default_stage",
    "router",
]

SEISMICITY_SEED: Final[int] = 0
"""Bootstrap seed of ``GET /seismicity`` stats; equal to the MCP ``get_seismicity`` seed."""

SEISMICITY_N_BOOTSTRAP: Final[int] = DEFAULT_N_BOOTSTRAP
"""Bootstrap resamples of ``GET /seismicity`` stats (the core default, 200)."""

DEFAULT_EVENTS_LIMIT: Final[int] = 5_000
"""Default maximum number of events in ``GET /seismicity?mode=events``."""

MAX_EVENTS_LIMIT: Final[int] = 50_000
"""Largest accepted ``limit``. Stage 3, the largest catalogue, has 24,645 rows."""

BUNDLE_GZIP_LEVEL: Final[int] = 9
"""gzip level of the cached bundle body (the gzip middleware's default level)."""

_BUNDLE_CACHE_ATTR: Final[str] = "bundle_body_cache"

router = APIRouter(responses=ERROR_RESPONSES)


# ---- Parameter types ----------------------------------------------------------------------------

StageQuery = Annotated[
    int, Query(description="Stage number (1, 2 or 3); GET /stages lists the loaded stages.")
]
"""Required ``stage`` query parameter (shared with the geomechanics routes)."""
TIME_HINT = (
    "ISO 8601 with a timezone, e.g. 2022-04-21T16:00:00Z; naive times are rejected. "
    "Write an offset's '+' as %2B."
)


# ---- Stage bundle body cache --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _BundleBody:
    json: bytes
    gzip: bytes


class BundleBodyCache:
    """Serialized and gzipped :class:`StageBundle` bodies of one repository, built once per stage.

    Thread-safe: bodies are built under a lock, so concurrent first requests build each stage once.
    """

    __slots__ = ("_bodies", "_lock", "repository")

    def __init__(self, repository: StageRepository) -> None:
        self.repository = repository
        self._bodies: dict[int, _BundleBody] = {}
        self._lock = threading.Lock()

    def get(self, stage: int) -> _BundleBody:
        """The stage's bundle body.

        Raises:
            UnknownStageError: The stage is not loaded (-> 404).
        """
        body = self._bodies.get(stage)
        if body is None:
            with self._lock:
                body = self._bodies.get(stage)
                if body is None:
                    raw = self.repository.bundle(stage).model_dump_json().encode("utf-8")
                    body = _BundleBody(
                        json=raw, gzip=gzip.compress(raw, compresslevel=BUNDLE_GZIP_LEVEL, mtime=0)
                    )
                    self._bodies[stage] = body
        return body


def _bundle_cache(state: State, repository: StageRepository) -> BundleBodyCache:
    """The cache on ``app.state`` for ``repository``; a new one if the repository changed."""
    cache = getattr(state, _BUNDLE_CACHE_ATTR, None)
    if not isinstance(cache, BundleBodyCache) or cache.repository is not repository:
        cache = BundleBodyCache(repository)
        setattr(state, _BUNDLE_CACHE_ATTR, cache)
    return cache


def _accepts_gzip(request: Request) -> bool:
    # Same test as Starlette's GZipMiddleware, so both paths agree on who gets gzip.
    return "gzip" in request.headers.get("accept-encoding", "")


# ---- Stages -------------------------------------------------------------------------------------


def default_stage(repo: StageRepository) -> int:
    """The stage the app opens on: ``demo.default_stage`` (Stage 3) if loaded, else the lowest."""
    stages = repo.stages()
    configured = repo.app_cfg.demo.default_stage
    return configured if configured in stages else stages[0]


def _stage_summary(repo: StageRepository, stage: int) -> StageSummary:
    bundle = repo.bundle(stage)
    replay = repo.replay(stage)
    events = replay.events  # check shots removed, origin order
    return StageSummary(
        stage=stage,
        t_start_utc=bundle.t_start_utc,
        t_end_utc=bundle.t_end_utc,
        t_demo_start_utc=bundle.t_demo_start_utc,
        telemetry_start_utc=replay.telemetry_start_utc,
        telemetry_end_utc=replay.telemetry_end_utc,
        catalogue_start_utc=events[0].origin_utc if events else None,
        catalogue_end_utc=events[-1].origin_utc if events else None,
        n_ingested=repo.manifest(stage).n_ingested,
        n_replay_events=len(events),
    )


@router.get("/stages", response_model=StagesResponse, tags=["stages"])
def list_stages(repo: RepositoryDep) -> StagesResponse:
    """The loaded stages: replay window, paused demo start, telemetry and catalogue coverage.

    ``default_stage`` is the stage the app opens on: ``demo.default_stage`` from
    ``config/app.yaml`` (Stage 3) when it is loaded, else the lowest loaded stage.
    ``telemetry_end_utc`` is where the ``.FPA`` recording stops; later replay times are
    post-telemetry (rate 0, pressures null; Requirement 4.6a).
    """
    return StagesResponse(
        default_stage=default_stage(repo),
        stages=[_stage_summary(repo, stage) for stage in repo.stages()],
    )


@router.get(
    "/stages/{stage}/bundle",
    response_model=StageBundle,
    tags=["stages"],
    responses={200: {"description": "The stage bundle; gzip-encoded when the client accepts it"}},
)
def get_stage_bundle(
    stage: Annotated[int, Path(description="Stage number (1, 2 or 3).")],
    repo: RepositoryDep,
    request: Request,
) -> Response:
    """Everything the frontend preloads once per stage (Requirements 4.2, 4.5, 4.6).

    Downsampled telemetry for the charts, located events sorted by ``origin_utc`` (binary-search
    ``origin_utc <= t`` for the 3D cloud), key moments for the scrubber markers, fitted fault
    planes, the well trajectory, the replay window (at least 4 h after shut-in) and the demo start.
    The body is built once per stage and cached; see the module docstring.
    """
    body = _bundle_cache(request.app.state, repo).get(stage)
    if _accepts_gzip(request):
        # Already encoded: the gzip middleware passes it through, so add Vary here.
        return Response(
            content=body.gzip,
            media_type="application/json",
            headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"},
        )
    return Response(content=body.json, media_type="application/json")


# ---- Replay -------------------------------------------------------------------------------------


@router.get("/replay/state", response_model=ReplayState, tags=["replay"])
def get_replay_state(
    repo: RepositoryDep,
    stage: StageQuery,
    t_utc: Annotated[UtcDatetime, Query(description=f"Replay clock. {TIME_HINT}")],
) -> ReplayState:
    """Stage state at one replay instant (Requirements 4.2, 4.6a).

    The telemetry frame at or before ``t_utc``; the traffic light over its trailing window
    (training thresholds, not regulatory limits); the recent events, newest first; ``n_visible``,
    the number of events with ``origin_utc <= t_utc``. Before pump start the frame has rate 0;
    after the ``.FPA`` recording ends it has rate 0, null pressures and ``post_telemetry = true``.
    """
    return repo.replay(stage).state_at(t_utc)


# ---- Seismicity ---------------------------------------------------------------------------------


@router.get("/seismicity", response_model=SeismicityResponse, tags=["seismicity"])
def get_seismicity(
    repo: RepositoryDep,
    stage: StageQuery,
    t_from: Annotated[UtcDatetime, Query(description=f"Window start (inclusive). {TIME_HINT}")],
    t_to: Annotated[
        UtcDatetime, Query(description=f"Window end (inclusive), not before t_from. {TIME_HINT}")
    ],
    min_quality: Annotated[
        StatsQualityTier | None,
        Query(
            description="Worst location tier to include: 'verified' (L2 only), 'low_confidence' "
            "(L2 + Boot) or 'unlocated' / omitted (every event except check shots)."
        ),
    ] = None,
    mode: Annotated[
        Literal["stats", "events"],
        Query(description="'stats' (default): count, Mw max, Mc, b-value; 'events': the events."),
    ] = "stats",
    limit: Annotated[
        int,
        Query(ge=1, le=MAX_EVENTS_LIMIT, description="Events mode: most events to return."),
    ] = DEFAULT_EVENTS_LIMIT,
) -> SeismicityResponse:
    """Seismic statistics or events of one stage over ``[t_from, t_to]`` (Requirements 6.1, 6.2).

    Check shots are always excluded. Stats: event count, largest Mw, Mc (maximum curvature + 0.2)
    and the Aki–Utsu b-value with a seeded bootstrap uncertainty, or ``insufficient_data`` when
    fewer than 50 events are above Mc. Events: the same selection in origin order, at most
    ``limit``. See the module docstring.
    """
    events = repo.replay(stage).events
    if mode == "stats":
        stats = window_stats(
            events,
            t_from,
            t_to,
            min_quality,
            n_bootstrap=SEISMICITY_N_BOOTSTRAP,
            seed=SEISMICITY_SEED,
        )
        return SeismicityResponse(
            stage=stage,
            t_from_utc=t_from,
            t_to_utc=t_to,
            min_quality=min_quality,
            mode=mode,
            n_matched=stats.count,
            stats=stats,
            events=None,
            truncated=False,
        )
    selected = window_events(events, t_from, t_to, min_quality)
    return SeismicityResponse(
        stage=stage,
        t_from_utc=t_from,
        t_to_utc=t_to,
        min_quality=min_quality,
        mode=mode,
        n_matched=len(selected),
        stats=None,
        events=selected[:limit],
        truncated=len(selected) > limit,
    )


# ---- Fault planes -------------------------------------------------------------------------------


@router.get("/fault-planes", response_model=FaultPlanesResponse, tags=["geomechanics"])
def get_fault_planes(repo: RepositoryDep, stage: StageQuery) -> FaultPlanesResponse:
    """Fault planes fitted by PCA to verified (L2) clusters of >= 30 events (Requirement 7.1).

    Each plane has strike and dip (right-hand rule), unit normal, centroid, ``n_events`` and
    planarity. ``angle_to_reference_deg`` is each plane's acute angle to the published mean
    microseismic plane of Stages 2–3 (strike N15°E, dip 80°; Brisson & Lecampion 2026), and
    ``within_tolerance`` compares it with ``validation.plane_tolerance_deg`` (Requirement 7.5).
    """
    planes = repo.planes(stage)
    stress = repo.stress
    return FaultPlanesResponse(
        stage=stage,
        planes=planes,
        reference=ReferencePlane(
            strike_deg=stress.validation_plane_strike_deg,
            dip_deg=stress.validation_plane_dip_deg,
            source=repo.provenance(stage).stress_sources["validation_plane"],
        ),
        angle_to_reference_deg=repo.fault_plane_validation(stage),
        within_tolerance=repo.fault_plane_within_tolerance(stage),
        plane_tolerance_deg=repo.app_cfg.validation.plane_tolerance_deg,
    )
