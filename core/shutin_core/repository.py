"""Stage repository: every stage loaded once, then served from memory (Req. 3.3, 8.5, 8.5a, 10.2).

:class:`StageRepository` is the single object the adapters (FastAPI, the MCP server) hold. It
reads the processed demo slices through :mod:`shutin_core.ingest.slices` once, builds the
per-stage indexes with the core functions, and answers every later request from memory. It does
no physics itself: every number comes from a core function (``ReplayIndex``, ``fit_planes``,
``compute_key_moments``, ``build_stage_bundle``, ``bottomhole_pressure_psi``,
``hydrostatic_pore_pressure_psi``, ``assess_slip``, ``assess_slip_post_telemetry``,
``angle_to_reference``, ``forecast``). This module only selects which inputs go into those
functions.

Loading
-------
:meth:`StageRepository.load` is the only method that touches the file system. It loads **every
available stage eagerly** (or the stages it is asked for) and fails at startup, not at the first
request, when a slice or a config value is bad. Loading all three FORGE stages takes about 2–3 s.
After loading, the repository is immutable, so concurrent requests can share it without locks.
:meth:`StageRepository.from_slices` does the same from in-memory
:class:`~shutin_core.ingest.slices.StageSlices` (no I/O), for tests with synthetic stages.

Cached per stage, each computed once and reused:

* the :class:`~shutin_core.ingest.slices.StageSlices` manifest (ingest metadata, alignment
  result, dataset credits, trajectory source);
* the :class:`~shutin_core.replay.ReplayIndex` with the traffic-light settings of
  ``config/app.yaml`` (training thresholds, not regulatory limits);
* the fault planes from :func:`~shutin_core.geomech.planes.fit_planes` (verified events, >= 30 per
  cluster) and the key moments from :func:`~shutin_core.key_moments.compute_key_moments`. Both are
  passed into :func:`~shutin_core.bundle.build_stage_bundle`, so they are computed once;
* the traffic-light level changes from :func:`~shutin_core.key_moments.level_changes` (the sweep
  takes about 1 s on Stage 3). They are passed into ``compute_key_moments`` for the ``tl_change``
  markers and kept for :func:`~shutin_core.alerts.triggers_in_interval`, which reports every
  change inside a replay interval (``POST /alerts/detect``);
* the :class:`~shutin_core.schemas.StageBundle`;
* the angle of every plane to the published mean plane (Requirement 7.5);
* the :class:`~shutin_core.schemas.ProvenanceInfo`.

Returned models are the cached instances (``planes`` returns a new list of them). Treat them as
read-only, like everywhere else in the core.

Slip during the replay (Requirements 8.5, 8.5a)
-----------------------------------------------
:meth:`StageRepository.slip_at` evaluates every fitted plane of a stage at a replay instant. The
fluid pressure on a plane is the **bottomhole pressure at the plane's own centroid depth**
(``centroid_ft[2]``, TVD), so planes at different depths get different pressures. Taking the
bottomhole pressure as the pore pressure on the fault assumes full pressure communication between
the well and the fault: it is an upper-bound assumption, not a measured fault pressure.

The replay frame at ``t_utc`` (:meth:`~shutin_core.replay.ReplayIndex.state_at`) selects the mode:

* **Recorded pressure** (the frame has a finite ``p_treat_psi``; this includes the synthesized
  pre-pump frame before telemetry start, which carries the first frame's pressures): one
  :func:`~shutin_core.geomech.slip.assess_slip` per plane at
  ``bottomhole_pressure_psi(p_treat_psi, depth, rho_ppg, p_friction_psi)``.
* **Bounded pressure** (``frame.post_telemetry`` is set, i.e. the ``.FPA`` recording has ended):
  :func:`~shutin_core.geomech.slip.assess_slip_post_telemetry` per plane with
  lower bound = ``hydrostatic_pore_pressure_psi(depth, stress)`` (pre-job pore pressure) and
  upper bound = ``bottomhole_pressure_psi(StageBundle.last_recorded_shutin_p_psi, depth, rho_ppg)``
  (the last recorded shut-in surface pressure converted at the plane depth).
* **Missing sample inside the recording** (``p_treat_psi`` is ``None`` or not finite while the
  frame is not post-telemetry; this does not occur in the FORGE slices): the bounded mode is used
  too, with the last finite treating pressure recorded at or before ``t_utc`` as the upper bound.
  Using only the hydrostatic pressure would understate the risk, and holding the last sample as a
  single value would hide that the pressure is unknown. The assessments carry
  ``post_telemetry=True`` (the schema flag means "bounded-pressure mode"); ``ReplayState`` keeps
  ``post_telemetry=False`` for such a frame, which tells the two cases apart.

In the bounded mode, when no finite treating pressure exists to bound the value from above (no
shut-in pressure recorded and no finite sample at all; never the case on FORGE data), the upper
bound falls back to the lower bound and the band collapses to the hydrostatic value.

Friction: ``config/app.yaml`` ``pressure.p_friction_psi`` is subtracted only while fluid flows
(``frame.q_slurry_bpm > 0``). At zero rate (pre-pump, recorded shut-in frames, every
post-telemetry frame) friction is 0, as ``domain-physics.md`` states for shut-in. Wellbore fluid
density is ``pressure.rho_ppg``. With the committed config (friction 0) the rule changes nothing.

Order of the returned list: planes in :meth:`StageRepository.planes` order (cluster number:
``Fault-0``, ``Fault-1``, ..., ``Fault-10``). Recorded mode gives one assessment per plane; the
bounded mode gives two per plane, the lower bound first and then the upper bound. A bottomhole
pressure that is negative or not finite is rejected with :class:`ValueError` (never clamped).

Provenance (Requirements 3.3, 10.2, 10.2a, 10.2b)
-------------------------------------------------
:meth:`StageRepository.provenance` returns, for one stage:

* ``datasets``: the dataset credits stored in the stage manifest (GDR 1379 pumping telemetry;
  GDR 1558 catalogue by Dyer, Karvounis & Bethmann, Geo-Energie Suisse; GDR 1283 when the
  survey trajectory is used);
* ``clock_offset_h``: the offset **applied at ingest** (``manifest.ingest_meta.clock_offset_h``).
  If it differs from ``config/app.yaml`` the slices are stale; a warning is logged and the
  applied value is reported, because that is the clock the replay data uses;
* ``stress_sources``: one entry per stress value (:data:`STRESS_SOURCE_KEYS`), each the
  citation from ``config/stress_state.yaml`` with its source key and, for gradients, its
  verification level;
* ``alignment``: the clock-alignment result stored in the manifest (Requirement 3.2).

Forecast (Requirements 11.2, 11.3; P2)
--------------------------------------
:meth:`StageRepository.forecast_at` is the single entry point the REST route and the MCP tool
call. It passes the stage's replay frames and events (check shots removed) to
:func:`~shutin_core.forecast.forecast`, which keeps only the events, the cumulative volume and the
telemetry at or before the clock. The shut-in time of the Omori part is found on those frames
only, and only when the pumps are off at the clock (the causal rule in
:mod:`shutin_core.forecast`); it can be earlier than the bundle's ``shut_in`` key moment, which
uses the whole stage. Without ``m_values`` it reports
:data:`~shutin_core.forecast.DEFAULT_FORECAST_M_VALUES`. It adds the dataset credits (GDR 1379
telemetry, GDR 1558 catalogue, from the stage manifest) and the method to ``sources``.
"""

from __future__ import annotations

import logging
import math
import os
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, get_args

from shutin_core.bundle import build_stage_bundle
from shutin_core.config import traffic_light_config
from shutin_core.errors import UnknownPlaneError, UnknownStageError
from shutin_core.forecast import DEFAULT_FORECAST_M_VALUES, forecast
from shutin_core.geomech.planes import angle_to_reference, fit_planes
from shutin_core.geomech.pressure import bottomhole_pressure_psi, hydrostatic_pore_pressure_psi
from shutin_core.geomech.slip import MU_MAX, MU_MIN, assess_slip, assess_slip_post_telemetry
from shutin_core.ingest.slices import StageSlices, available_stages, read_stage_slices
from shutin_core.key_moments import compute_key_moments, level_changes
from shutin_core.replay import ReplayIndex
from shutin_core.schemas import (
    AlignmentResult,
    AppConfig,
    FaultPlane,
    ForecastResult,
    LevelChangeEvent,
    ProvenanceInfo,
    ShminScenario,
    SlipAssessment,
    StageBundle,
    StageManifest,
    StressGradient,
    StressState,
    TelemetryFrame,
)

__all__ = ["STRESS_SOURCE_KEYS", "StageRepository"]

logger = logging.getLogger(__name__)

STRESS_SOURCE_KEYS: Final[tuple[str, ...]] = (
    "reference_depth",
    "sv",
    "shmin_literature",
    "shmin_isip_upper_bound",
    "shmax_range",
    "pore_pressure",
    "shmax_azimuth",
    "mu_default",
    "validation_plane",
)
"""Keys of ``ProvenanceInfo.stress_sources``, in display order. ``shmin_literature`` is the default
σhmin scenario and ``shmin_isip_upper_bound`` the ISIP-implied alternative (Requirement 8.2)."""

_SCENARIOS: Final[tuple[str, ...]] = get_args(ShminScenario)

_FORECAST_SOURCES: Final[dict[str, str]] = {
    "method": (
        "seismogenic index Σ = log10 N(≥Mc) − log10 V_inj[m³] + b·Mc from the events and the "
        "injected volume up to the clock; Gutenberg–Richter N(≥m) = V_add[m³]·10^(Σ − b·m) for "
        "the added volume; P(M ≥ m) = 1 − exp(−N) (Poisson); modified Omori n(t) = K/(c + t)^p "
        "fitted to the post-shut-in rate of events at or above Mc (shutin_core.forecast)"
    ),
    "clock_filter": (
        "only data at or before t_utc: events with origin_utc <= t_utc (check shots excluded), "
        "the cumulative volume of the last telemetry frame at or before t_utc, and a shut-in time "
        "detected on the telemetry frames at or before t_utc only, and only when the pumps are "
        "off at t_utc (see sources.shut_in); frames after t_utc never change the result, so the "
        "shut-in used can be earlier than the bundle's shut_in key moment"
    ),
    "rate_bpm": (
        "caller input; it does not enter Σ or the Gutenberg–Richter count (the model depends on "
        "volume only) and sets duration_min = v_add_bbl / rate_bpm"
    ),
    "event_selection": (
        "every non-check-shot event with a magnitude, all location tiers: low-confidence "
        "(Boot msmx) events are included and their magnitudes are approximate"
    ),
}
"""Forecast sources added by :meth:`StageRepository.forecast_at`, next to the dataset credits."""


def _dataset_credit(datasets: Sequence[str], gdr_number: str) -> str:
    """The manifest credit of one GDR submission, or every credit when it is not listed."""
    for credit in datasets:
        if f"submission {gdr_number}" in credit or f"GDR {gdr_number}" in credit:
            return credit
    return " | ".join(datasets)


# ---- Per-stage cache ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _StageData:
    """Everything the repository holds for one stage; built once by :func:`_build_stage`."""

    manifest: StageManifest
    replay: ReplayIndex
    planes: tuple[FaultPlane, ...]
    planes_by_id: Mapping[str, FaultPlane]
    level_changes: tuple[LevelChangeEvent, ...]
    """Every traffic-light level change of the stage, in time order."""
    bundle: StageBundle
    plane_angles_deg: Mapping[str, float]
    provenance: ProvenanceInfo
    frame_times_utc: tuple[datetime, ...]
    """``replay.frames`` times, for the missing-sample lookup."""
    held_p_treat_psi: tuple[float | None, ...]
    """Entry ``i``: the last finite ``p_treat_psi`` among ``replay.frames[: i + 1]``."""


def _finite_or_none(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def _held_pressures(frames: Sequence[TelemetryFrame]) -> tuple[float | None, ...]:
    held: list[float | None] = []
    last: float | None = None
    for frame in frames:
        p = _finite_or_none(frame.p_treat_psi)
        if p is not None:
            last = p
        held.append(last)
    return tuple(held)


def _source_text(stress: StressState, source_key: str | None) -> str:
    """Citation for a source key, with the key itself for traceability."""
    if source_key is None:
        return "config/stress_state.yaml (source key not recorded)"
    citation = stress.source_citations.get(source_key)
    head = f"{citation} " if citation is not None else ""
    return f"{head}[source key: {source_key}]"


def _gradient_text(stress: StressState, gradient: StressGradient) -> str:
    citation = stress.source_citations.get(gradient.source)
    head = f"{citation} " if citation is not None else ""
    return f"{head}[source key: {gradient.source}; verification: {gradient.verification}]"


def _stress_sources(stress: StressState) -> dict[str, str]:
    """``ProvenanceInfo.stress_sources``: one citation per stress value (Requirement 10.2b)."""
    sources = {
        "reference_depth": _source_text(stress, stress.reference_depth_source),
        "sv": _gradient_text(stress, stress.sv),
        "shmin_literature": _gradient_text(stress, stress.shmin_literature),
        "shmin_isip_upper_bound": _gradient_text(stress, stress.shmin_isip_upper_bound),
        "shmax_range": _source_text(stress, stress.shmax_source),
        "pore_pressure": _gradient_text(stress, stress.pore_pressure),
        "shmax_azimuth": _source_text(stress, stress.shmax_azimuth_source),
        "mu_default": _source_text(stress, stress.mu_source),
        "validation_plane": _source_text(stress, stress.validation_plane_source),
    }
    assert tuple(sources) == STRESS_SOURCE_KEYS
    return sources


def _build_stage(
    slices: StageSlices,
    app_cfg: AppConfig,
    stress: StressState,
    stress_sources: Mapping[str, str],
) -> _StageData:
    """Build one stage's cache from its slices with the core functions (no physics here)."""
    stage = slices.stage
    manifest = slices.manifest

    demo_start_rel_shut_in_min = app_cfg.demo.start_rel_shut_in_min.get(stage)
    if demo_start_rel_shut_in_min is None:
        raise ValueError(
            f"config/app.yaml demo.start_rel_shut_in_min has no entry for stage {stage}"
        )

    applied_offset_h = manifest.ingest_meta.clock_offset_h
    if applied_offset_h != app_cfg.clock.pumping_clock_offset_h:
        logger.warning(
            "stage %d slices were built with clock offset %+.2f h, config/app.yaml has %+.2f h; "
            "provenance reports the applied offset; rebuild the slices to apply the config",
            stage,
            applied_offset_h,
            app_cfg.clock.pumping_clock_offset_h,
        )
    if not manifest.alignment.passed:
        logger.warning("stage %d clock-alignment check did not pass: %s", stage, manifest.alignment)

    tl_cfg = traffic_light_config(app_cfg)
    replay = ReplayIndex(slices.frames, slices.events, tl_cfg)
    frames = replay.frames  # sorted by t_utc
    events = slices.events  # check shots included; each core function filters as it needs

    planes = tuple(fit_planes(events))
    changes = tuple(level_changes(events, tl_cfg))
    moments = compute_key_moments(frames, events, tl_cfg, level_change_events=changes)
    bundle = build_stage_bundle(
        stage,
        frames,
        events,
        slices.well_trajectory,
        slices.trajectory_source,
        tl_cfg=tl_cfg,
        demo_start_rel_shut_in_min=demo_start_rel_shut_in_min,
        fault_planes=planes,
        key_moments=moments,
    )

    plane_angles_deg = {
        p.plane_id: angle_to_reference(
            p, stress.validation_plane_strike_deg, stress.validation_plane_dip_deg
        )
        for p in planes
    }
    provenance = ProvenanceInfo(
        datasets=list(manifest.datasets),
        clock_offset_h=applied_offset_h,
        stress_sources=dict(stress_sources),
        alignment=manifest.alignment,
    )
    return _StageData(
        manifest=manifest,
        replay=replay,
        planes=planes,
        planes_by_id={p.plane_id: p for p in planes},
        level_changes=changes,
        bundle=bundle,
        plane_angles_deg=plane_angles_deg,
        provenance=provenance,
        frame_times_utc=tuple(f.t_utc for f in frames),
        held_p_treat_psi=_held_pressures(frames),
    )


# ---- Repository ---------------------------------------------------------------------------------


class StageRepository:
    """All loaded stages, their replay indexes, planes, bundles and provenance.

    Build it with :meth:`load` (reads the processed slices) or :meth:`from_slices` (in-memory
    slices). The constructor is internal. See the module docstring for what is cached and for the
    pressure rules of :meth:`slip_at`.
    """

    __slots__ = ("_app_cfg", "_stages", "_stress")

    def __init__(
        self, stages: Mapping[int, _StageData], app_cfg: AppConfig, stress: StressState
    ) -> None:
        self._stages: dict[int, _StageData] = dict(sorted(stages.items()))
        self._app_cfg = app_cfg
        self._stress = stress

    # ---- Construction ---------------------------------------------------------------------------

    @classmethod
    def load(
        cls,
        data_dir: str | os.PathLike[str],
        app_cfg: AppConfig,
        stress: StressState,
        *,
        stages: Iterable[int] | None = None,
    ) -> StageRepository:
        """Read the processed slices under ``data_dir`` and build every stage (I/O happens here).

        Args:
            data_dir: Root of the processed slices, e.g. ``data/processed`` (``stage{N}/`` inside).
            app_cfg: Validated ``config/app.yaml``.
            stress: Loaded ``config/stress_state.yaml``.
            stages: Stage numbers to load. ``None`` (default) loads every stage with a
                ``manifest.json`` (:func:`~shutin_core.ingest.slices.available_stages`).

        Returns:
            The repository.

        Raises:
            FileNotFoundError: No stage is available, or a requested stage has no manifest.
            SliceFormatError: A slice file is corrupt or disagrees with its manifest.
            ValueError: A stage has no demo start in ``config/app.yaml``, or a core function
                rejects the stage data.
        """
        numbers = available_stages(data_dir) if stages is None else sorted(set(stages))
        if not numbers:
            raise FileNotFoundError(
                "no processed stage slices found (no stage*/manifest.json); build them with "
                "core/scripts/build_demo_slices.py"
            )
        return cls.from_slices(
            (read_stage_slices(data_dir, stage) for stage in numbers), app_cfg, stress
        )

    @classmethod
    def from_slices(
        cls, slices: Iterable[StageSlices], app_cfg: AppConfig, stress: StressState
    ) -> StageRepository:
        """Build the repository from in-memory stage slices (no I/O).

        Raises:
            ValueError: ``slices`` is empty or holds the same stage twice, a stage has no demo
                start in ``config/app.yaml``, or a core function rejects the stage data.
        """
        stress_sources = _stress_sources(stress)
        built: dict[int, _StageData] = {}
        for stage_slices in slices:
            stage = stage_slices.stage
            if stage in built:
                raise ValueError(f"stage {stage} is given more than once")
            built[stage] = _build_stage(stage_slices, app_cfg, stress, stress_sources)
        if not built:
            raise ValueError("StageRepository needs at least one stage")
        return cls(built, app_cfg, stress)

    # ---- Accessors ------------------------------------------------------------------------------

    @property
    def app_cfg(self) -> AppConfig:
        """The application config the repository was built with."""
        return self._app_cfg

    @property
    def stress(self) -> StressState:
        """The stress state used for slip and provenance."""
        return self._stress

    def stages(self) -> list[int]:
        """Loaded stage numbers, ascending."""
        return list(self._stages)

    def _stage(self, stage: int) -> _StageData:
        is_int = isinstance(stage, int) and not isinstance(stage, bool)
        data = self._stages.get(stage) if is_int else None
        if data is None:
            raise UnknownStageError(stage, available=self._stages)
        return data

    def manifest(self, stage: int) -> StageManifest:
        """The stage's slice manifest (ingest metadata, alignment, credits)."""
        return self._stage(stage).manifest

    def replay(self, stage: int) -> ReplayIndex:
        """The stage's replay index (check shots removed; traffic light from ``config/app.yaml``)."""
        return self._stage(stage).replay

    def bundle(self, stage: int) -> StageBundle:
        """The stage's preloaded replay bundle."""
        return self._stage(stage).bundle

    def planes(self, stage: int) -> list[FaultPlane]:
        """The stage's fitted fault planes in cluster-number order (``Fault-0``, ``Fault-1``, ...)."""
        return list(self._stage(stage).planes)

    def plane(self, stage: int, plane_id: str) -> FaultPlane:
        """One fitted plane by id.

        Raises:
            UnknownStageError: The stage is not loaded.
            UnknownPlaneError: No plane with this id was fitted for the stage.
        """
        data = self._stage(stage)
        plane = data.planes_by_id.get(plane_id)
        if plane is None:
            raise UnknownPlaneError(stage, plane_id, available=data.planes_by_id)
        return plane

    def level_changes(self, stage: int) -> list[LevelChangeEvent]:
        """Every traffic-light level change of the stage, in time order (Requirement 5.2).

        The cached result of :func:`~shutin_core.key_moments.level_changes` over the stage
        catalogue with the ``config/app.yaml`` traffic-light settings (training thresholds, not
        regulatory limits): the same changes as the bundle's ``tl_change`` key moments, and the
        same levels as ``replay(stage).state_at(t).traffic_light``.
        """
        return list(self._stage(stage).level_changes)

    def alignment(self, stage: int) -> AlignmentResult:
        """The clock-alignment result stored at ingest (Requirements 3.2, 3.3)."""
        return self._stage(stage).manifest.alignment

    def provenance(self, stage: int) -> ProvenanceInfo:
        """Datasets, applied clock offset, stress sources and alignment result of one stage.

        See the module docstring (Requirements 3.3, 10.2, 10.2a, 10.2b).
        """
        return self._stage(stage).provenance

    def fault_plane_validation(self, stage: int) -> dict[str, float]:
        """Angle of each fitted plane to the published mean plane (Requirement 7.5).

        The reference is ``stress.validation_plane_strike_deg`` / ``_dip_deg`` (strike N15°E,
        dip 80°; Brisson & Lecampion 2026, published for Stages 2–3). Angles come from
        :func:`~shutin_core.geomech.planes.angle_to_reference`: the acute angle between the plane
        normals, in ``[0°, 90°]``.

        Returns:
            ``plane_id -> angle_deg`` in plane order.
        """
        return dict(self._stage(stage).plane_angles_deg)

    def fault_plane_within_tolerance(self, stage: int) -> dict[str, bool]:
        """Whether each plane's validation angle is at most ``validation.plane_tolerance_deg``.

        Returns:
            ``plane_id -> angle_deg <= tolerance`` in plane order.
        """
        tolerance_deg = self._app_cfg.validation.plane_tolerance_deg
        return {
            plane_id: angle_deg <= tolerance_deg
            for plane_id, angle_deg in self._stage(stage).plane_angles_deg.items()
        }

    # ---- Slip -----------------------------------------------------------------------------------

    def slip_at(
        self,
        stage: int,
        t_utc: datetime,
        scenario: ShminScenario = "literature",
        mu: float | None = None,
    ) -> list[SlipAssessment]:
        """Slip assessment of every fitted plane of ``stage`` at replay time ``t_utc``.

        The pressure rules, the friction rule and the order of the result are described in the
        module docstring.

        Args:
            stage: A loaded stage number.
            t_utc: Replay clock, timezone-aware. Any instant: before, during or after telemetry.
            scenario: σhmin scenario, ``"literature"`` (default) or ``"isip_upper_bound"``.
            mu: Friction coefficient in ``[0.3, 1.0]``; ``None`` uses ``stress.mu_default``.

        Returns:
            One assessment per plane (recorded pressure), or a ``(lower, upper)`` pair per plane
            flagged ``post_telemetry=True`` (bounded pressure). Empty when the stage has no
            fitted plane.

        Raises:
            UnknownStageError: The stage is not loaded.
            ValueError: ``t_utc`` is naive, ``scenario`` or ``mu`` is invalid, or a bottomhole
                pressure is negative or not finite (for example, configured friction larger than
                the pressure it is subtracted from).
        """
        data = self._stage(stage)
        if scenario not in _SCENARIOS:
            raise ValueError(f"scenario must be one of {_SCENARIOS}, got {scenario!r}")
        mu_value = self._stress.mu_default if mu is None else _check_mu(mu)

        state = data.replay.state_at(t_utc)
        frame = state.frame
        rho_ppg = self._app_cfg.pressure.rho_ppg
        p_friction_psi = self._app_cfg.pressure.p_friction_psi if frame.q_slurry_bpm > 0 else 0.0

        p_surface_psi = _finite_or_none(frame.p_treat_psi)
        if p_surface_psi is not None and not frame.post_telemetry:
            results: list[SlipAssessment] = []
            for plane in data.planes:
                p_bh_psi = bottomhole_pressure_psi(
                    p_surface_psi, plane.centroid_ft[2], rho_ppg, p_friction_psi
                )
                _check_bottomhole(p_bh_psi, stage, plane, state.t_utc)
                results.append(assess_slip(plane, p_bh_psi, self._stress, scenario, mu_value))
            return results

        # Bounded-pressure mode: post-telemetry, or a missing sample inside the recording.
        if frame.post_telemetry:
            p_upper_surface_psi = _finite_or_none(data.bundle.last_recorded_shutin_p_psi)
            if p_upper_surface_psi is None:
                p_upper_surface_psi = data.held_p_treat_psi[-1]
        else:
            i = max(0, bisect_right(data.frame_times_utc, frame.t_utc) - 1)
            p_upper_surface_psi = data.held_p_treat_psi[i]

        results = []
        for plane in data.planes:
            depth_tvd_ft = plane.centroid_ft[2]
            p_lower_psi = hydrostatic_pore_pressure_psi(depth_tvd_ft, self._stress)
            if p_upper_surface_psi is None:
                p_upper_psi = p_lower_psi  # nothing recorded to bound from above
            else:
                p_upper_psi = bottomhole_pressure_psi(
                    p_upper_surface_psi, depth_tvd_ft, rho_ppg, p_friction_psi
                )
                _check_bottomhole(p_upper_psi, stage, plane, state.t_utc)
            lower, upper = assess_slip_post_telemetry(
                plane, p_lower_psi, p_upper_psi, self._stress, scenario, mu_value
            )
            results.extend((lower, upper))
        return results

    # ---- Forecast (P2) --------------------------------------------------------------------------

    def forecast_at(
        self,
        stage: int,
        t_utc: datetime,
        v_add_bbl: float,
        rate_bpm: float,
        m_values: Sequence[float] | None = None,
    ) -> ForecastResult:
        """FORECAST what-if for ``stage`` at the replay clock ``t_utc`` (Requirements 11.2, 11.3).

        Calls :func:`~shutin_core.forecast.forecast` with the stage's replay frames and events;
        only the data at or before ``t_utc`` is used, including for the shut-in time (known only
        when the pumps are off at ``t_utc``; ``shut_in_utc`` on the result). A thin data window is
        not an error: the result carries ``status`` and ``omori_status`` instead. ``sources``
        gets the dataset credits (``telemetry_dataset``, ``catalogue_dataset``), ``method``,
        ``clock_filter``, ``event_selection``, ``rate_bpm`` and ``m_values`` on top of the keys
        ``forecast`` sets (among them ``shut_in``, the causal shut-in rule).

        Args:
            stage: A loaded stage number.
            t_utc: Replay clock, timezone-aware.
            v_add_bbl: Added volume of the what-if (bbl), >= 0.
            rate_bpm: Injection rate of the added volume (bbl/min), in ``(0, 120]``.
            m_values: Magnitudes to report; ``None`` uses
                :data:`~shutin_core.forecast.DEFAULT_FORECAST_M_VALUES`.

        Returns:
            The :class:`~shutin_core.schemas.ForecastResult` with ``stage`` set.

        Raises:
            UnknownStageError: The stage is not loaded.
            ValueError: ``t_utc`` is naive, or ``v_add_bbl``, ``rate_bpm`` or ``m_values`` is
                invalid (see :func:`~shutin_core.forecast.forecast`).
        """
        data = self._stage(stage)
        m_list = DEFAULT_FORECAST_M_VALUES if m_values is None else tuple(m_values)
        result = forecast(
            data.replay.events,
            data.replay.frames,
            v_add_bbl,
            rate_bpm,
            m_list,
            t_utc=t_utc,
            stage=stage,
        )
        datasets = data.manifest.datasets
        m_note = (
            "default magnitudes (shutin_core.forecast.DEFAULT_FORECAST_M_VALUES)"
            if m_values is None
            else "caller input"
        )
        sources = {
            **result.sources,
            **_FORECAST_SOURCES,
            "m_values": m_note,
            "telemetry_dataset": _dataset_credit(datasets, "1379"),
            "catalogue_dataset": _dataset_credit(datasets, "1558"),
        }
        return result.model_copy(update={"sources": sources})


def _check_mu(mu: Any) -> float:
    if isinstance(mu, bool) or not isinstance(mu, (int, float)):
        raise ValueError(f"mu must be a number, got {mu!r}")
    value = float(mu)
    if not (math.isfinite(value) and MU_MIN <= value <= MU_MAX):
        raise ValueError(f"mu must be in [{MU_MIN}, {MU_MAX}], got {mu!r}")
    return value


def _check_bottomhole(p_bh_psi: float, stage: int, plane: FaultPlane, t_utc: datetime) -> None:
    if not (math.isfinite(p_bh_psi) and p_bh_psi >= 0.0):
        raise ValueError(
            f"bottomhole pressure {p_bh_psi!r} psi on {plane.plane_id} (stage {stage}, "
            f"{t_utc.isoformat()}) must be finite and >= 0; check pressure.rho_ppg and "
            "pressure.p_friction_psi in config/app.yaml"
        )
