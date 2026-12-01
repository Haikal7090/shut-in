"""Stage bundle: what the frontend preloads once per stage (Requirements 4.2, 4.3, 4.5, 4.6, 10.1).

:func:`build_stage_bundle` assembles a :class:`~shutin_core.schemas.StageBundle` from one stage's
telemetry, catalogue and well trajectory. The UI scrubs and replays locally from it, so it must
be complete for the whole replay window and small enough to ship (< 2 MB gzipped for Stage 3).

Contents and rules
------------------
* **Telemetry** (Requirement 4.2): the 1 s ``.FPA`` frames are reduced for the full-stage charts
  by extreme-preserving min/max bucketing (:func:`_downsample_telemetry`). The output is a subset
  of the input frames (the same model instances, never synthesized or averaged), sorted by
  ``t_utc``, each input frame at most once, and at most ``max_telemetry_points`` long. Always
  kept: the first and last frame, the global max-pressure frame (the earliest frame with the
  highest finite ``p_treat_psi``, the same frame as
  :func:`~shutin_core.key_moments.find_max_pressure`), the frame at the time of each
  ``breakdown``, ``max_pressure`` and ``shut_in`` key moment, and the frame holding
  ``last_recorded_shutin_p_psi``. The remaining budget is split into equal-count index buckets;
  each bucket keeps the frames with the minimum and maximum finite ``p_treat_psi`` and the minimum
  and maximum finite ``q_slurry_bpm``, so peaks and drops of both charted channels survive. When
  the stage has no more frames than the budget, every frame is kept.
* **3D events** (Requirements 4.2, 4.3): :func:`~shutin_core.filters.events_for_3d` (no check
  shots, no unlocated events, no missing coordinates), sorted by ``origin_utc`` (stable), so the
  UI can binary-search ``origin_utc <= t_utc``. Verified and low-confidence events are both kept
  with their tier; the UI styles them differently. No located event is dropped.
* **Key moments** (Requirement 4.5): :func:`~shutin_core.key_moments.compute_key_moments`, or the
  precomputed list passed in. The stage's shut-in time is taken from the ``shut_in`` key moment,
  so the scrubber marker, the replay end and the demo start all use one shut-in time.
* **Fault planes**: :func:`~shutin_core.geomech.planes.fit_planes` (verified events, >= 30 per
  cluster), or the precomputed list passed in.
* **Well trajectory** (Requirement 4.3): passed through in well order with its
  ``trajectory_source`` label (``"GDR 1283 survey"`` or ``"check_shot_fallback"``).

Replay window
-------------
* ``t_start_utc`` is the first telemetry frame. The replay is anchored to the pumping record;
  catalogue events before it (pre-job background events) are in ``events_3d`` and are already
  visible at ``t_start_utc`` because visibility is ``origin_utc <= t``.
* ``t_end_utc = max(last replay event, shut_in + 4 h, last telemetry frame)`` (Requirement 4.6).
  The last replay event is the latest origin among
  :func:`~shutin_core.filters.events_for_stats` (check shots are calibration shots, not
  earthquakes, and are not replayed). The last telemetry frame is included so the window never
  cuts the pumping record; on the FORGE stages ``shut_in + 4 h`` is always later because the
  ``.FPA`` recording stops 13–34 min after shut-in. Without a detected shut-in, the last telemetry
  frame takes the place of ``shut_in`` in the formula.
* ``t_demo_start_utc = shut_in + demo_start_rel_shut_in_min`` (Requirement 10.1; the offset comes
  from ``config/app.yaml`` ``demo.start_rel_shut_in_min``, -15 min for each stage), clamped to
  ``[t_start_utc, t_end_utc]``. Without a detected shut-in it is ``t_start_utc``.
* ``last_recorded_shutin_p_psi`` is the last finite ``p_treat_psi`` among frames at or after
  shut-in (``None`` without a shut-in or without such a frame). It is the **surface** treating
  pressure in psi, as recorded; the stage repository converts it to bottomhole pressure for the
  post-telemetry slip upper bound (Requirement 8.5a).

Shut-in on the FORGE stages
---------------------------
The shut-in rule (last transition of the slurry rate from > 1 bpm to <= 1 bpm, see
:mod:`shutin_core.key_moments`) gives Stage 1 05:16:37, Stage 2 15:42:35 and Stage 3 16:16:17 UTC.
In Stage 3 the main treatment ends at 15:55:06 UTC; the rate channel then reads about 3.5 bpm from
16:07 to 16:15 UTC, and the rule places shut-in after that period. The rule is kept as is.

Everything here is pure: no I/O, no globals, inputs are never mutated. Returned frames, events,
planes and trajectory points are the input model instances; treat them as read-only.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Final

import numpy as np

from shutin_core.filters import events_for_3d, events_for_stats
from shutin_core.geomech.planes import fit_planes
from shutin_core.key_moments import compute_key_moments
from shutin_core.schemas import (
    FaultPlane,
    KeyMoment,
    SeismicEvent,
    StageBundle,
    TelemetryFrame,
    TrafficLightConfig,
    WellTrajectoryPoint,
)

__all__ = [
    "DEFAULT_MAX_TELEMETRY_POINTS",
    "MIN_TELEMETRY_POINTS",
    "POST_SHUT_IN_REPLAY_H",
    "build_stage_bundle",
]

DEFAULT_MAX_TELEMETRY_POINTS: Final[int] = 4000
"""Default telemetry budget of a bundle. Stage 3 (16,862 frames at 1 s over 4.7 h) keeps 3,175
frames, about one per 5 s, because one frame often holds several bucket extremes. That is more
than one point per pixel of a full-stage chart."""

MIN_TELEMETRY_POINTS: Final[int] = 16
"""Smallest accepted ``max_telemetry_points``: room for the always-kept frames plus two buckets."""

POST_SHUT_IN_REPLAY_H: Final[float] = 4.0
"""Minimum data time the replay runs on after shut-in (Requirement 4.6), hours."""

_FRAMES_PER_BUCKET: Final[int] = 4
"""Frames a bucket may keep: min and max of ``p_treat_psi`` and of ``q_slurry_bpm``."""

_TELEMETRY_MOMENT_KINDS: Final[frozenset[str]] = frozenset({"breakdown", "max_pressure", "shut_in"})
"""Key moments whose time is a telemetry frame time; those frames are always kept."""


# ---- Helpers ------------------------------------------------------------------------------------


def _check_int(name: str, value: object, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, got {value!r}")


def _finite_or_nan(value: float | None) -> float:
    return value if value is not None and math.isfinite(value) else math.nan


def _bucket_extremes(values: np.ndarray, lo: int, hi: int) -> tuple[int, ...]:
    """Indices of the first minimum and first maximum of the finite values in ``[lo, hi)``."""
    chunk = values[lo:hi]
    finite = np.isfinite(chunk)
    if not finite.any():
        return ()
    masked_min = np.where(finite, chunk, np.inf)
    masked_max = np.where(finite, chunk, -np.inf)
    return lo + int(np.argmin(masked_min)), lo + int(np.argmax(masked_max))


def _downsample_telemetry(
    ordered: Sequence[TelemetryFrame],
    max_points: int,
    keep_times_utc: Iterable[datetime],
) -> list[TelemetryFrame]:
    """Extreme-preserving reduction of time-sorted frames (rule in the module docstring).

    Args:
        ordered: Frames sorted by ``t_utc``, not empty.
        max_points: Output budget, >= :data:`MIN_TELEMETRY_POINTS`.
        keep_times_utc: Times whose frame must be kept: for each time equal to a frame time, the
            first frame at that time is kept. Times with no matching frame are ignored.

    Returns:
        A subset of ``ordered`` (same instances) in time order, without repeats, of length at
        most ``max(max_points, number of forced frames)``. ``build_stage_bundle`` forces at most
        seven frames (first, last, max pressure, three key moments, last recorded pressure), so
        its budget always holds.
    """
    n = len(ordered)
    if n <= max_points:
        return list(ordered)

    p_treat_psi = np.array([_finite_or_nan(f.p_treat_psi) for f in ordered], dtype=float)
    q_slurry_bpm = np.array([_finite_or_nan(f.q_slurry_bpm) for f in ordered], dtype=float)
    times_utc = [f.t_utc for f in ordered]

    keep: set[int] = {0, n - 1}
    if np.isfinite(p_treat_psi).any():
        # argmax returns the first maximum: the earliest frame with the highest pressure.
        keep.add(int(np.argmax(np.where(np.isfinite(p_treat_psi), p_treat_psi, -np.inf))))
    for t_utc in keep_times_utc:
        i = bisect_left(times_utc, t_utc)
        if i < n and times_utc[i] == t_utc:
            keep.add(i)

    n_buckets = max(0, (max_points - len(keep)) // _FRAMES_PER_BUCKET)
    if n_buckets > 0:
        edges = np.linspace(0, n, n_buckets + 1).round().astype(int)
        for lo, hi in zip(edges[:-1], edges[1:], strict=True):
            if hi <= lo:
                continue
            keep.update(_bucket_extremes(p_treat_psi, int(lo), int(hi)))
            keep.update(_bucket_extremes(q_slurry_bpm, int(lo), int(hi)))
    return [ordered[i] for i in sorted(keep)]


def _single_shut_in(moments: Sequence[KeyMoment]) -> datetime | None:
    shut_ins = [m.t_utc for m in moments if m.kind == "shut_in"]
    if len(shut_ins) > 1:
        raise ValueError(f"key_moments holds {len(shut_ins)} shut_in moments; expected at most one")
    return shut_ins[0] if shut_ins else None


def _last_recorded_after(
    ordered: Sequence[TelemetryFrame], t_from_utc: datetime
) -> TelemetryFrame | None:
    """The last frame at or after ``t_from_utc`` with a finite ``p_treat_psi``."""
    for frame in reversed(ordered):
        if frame.t_utc < t_from_utc:
            return None
        if frame.p_treat_psi is not None and math.isfinite(frame.p_treat_psi):
            return frame
    return None


# ---- Bundle -------------------------------------------------------------------------------------


def build_stage_bundle(
    stage: int,
    frames: Iterable[TelemetryFrame],
    events: Iterable[SeismicEvent],
    well_trajectory: Iterable[WellTrajectoryPoint],
    trajectory_source: str,
    *,
    tl_cfg: TrafficLightConfig,
    demo_start_rel_shut_in_min: float,
    max_telemetry_points: int = DEFAULT_MAX_TELEMETRY_POINTS,
    fault_planes: Sequence[FaultPlane] | None = None,
    key_moments: Sequence[KeyMoment] | None = None,
) -> StageBundle:
    """Build the preloaded replay bundle of one stage (rules in the module docstring).

    Args:
        stage: Stage number, >= 1.
        frames: The stage's 1 s telemetry frames, in any order (sorted by ``t_utc`` here,
            stably). Must not be empty.
        events: The stage's catalogue events, check shots included, in any order.
        well_trajectory: Well stations in well order.
        trajectory_source: Label of the trajectory (``"GDR 1283 survey"`` or
            ``"check_shot_fallback"``), passed through.
        tl_cfg: Traffic-light settings (training thresholds) for the ``tl_change`` key moments.
            Only used when ``key_moments`` is ``None``.
        demo_start_rel_shut_in_min: Demo start relative to shut-in (minutes, negative = before),
            from ``config/app.yaml`` ``demo.start_rel_shut_in_min[stage]``. Finite.
        max_telemetry_points: Telemetry budget, >= :data:`MIN_TELEMETRY_POINTS`.
        fault_planes: Precomputed :func:`~shutin_core.geomech.planes.fit_planes` result for the
            same events, or ``None`` to fit here.
        key_moments: Precomputed :func:`~shutin_core.key_moments.compute_key_moments` result for
            the same frames and events, or ``None`` to compute here. At most one ``shut_in``.

    Returns:
        The :class:`StageBundle`. ``key_moments`` and ``fault_planes`` are copied as given (or as
        computed); ``events_3d`` is sorted by ``origin_utc``; ``telemetry`` is the downsampled
        subset of ``frames``.

    Raises:
        ValueError: ``frames`` is empty, ``stage`` or ``max_telemetry_points`` is out of range,
            ``demo_start_rel_shut_in_min`` is not finite, ``key_moments`` holds more than one
            ``shut_in``, or a time is naive.
    """
    _check_int("stage", stage, 1)
    _check_int("max_telemetry_points", max_telemetry_points, MIN_TELEMETRY_POINTS)
    if not math.isfinite(demo_start_rel_shut_in_min):
        raise ValueError(
            f"demo_start_rel_shut_in_min must be finite, got {demo_start_rel_shut_in_min!r}"
        )

    ordered = sorted(frames, key=lambda f: f.t_utc)
    if not ordered:
        raise ValueError("build_stage_bundle needs at least one telemetry frame")
    event_list = list(events)

    moments = (
        list(key_moments)
        if key_moments is not None
        else compute_key_moments(ordered, event_list, tl_cfg)
    )
    planes = list(fault_planes) if fault_planes is not None else fit_planes(event_list)
    t_shut_in_utc = _single_shut_in(moments)

    # ---- Replay window ----
    t_start_utc = ordered[0].t_utc
    t_last_frame_utc = ordered[-1].t_utc
    anchor_utc = t_shut_in_utc if t_shut_in_utc is not None else t_last_frame_utc
    candidates_utc = [anchor_utc + timedelta(hours=POST_SHUT_IN_REPLAY_H), t_last_frame_utc]
    replay_origins_utc = [e.origin_utc for e in events_for_stats(event_list)]
    if replay_origins_utc:
        candidates_utc.append(max(replay_origins_utc))
    t_end_utc = max(candidates_utc)

    if t_shut_in_utc is None:
        t_demo_start_utc = t_start_utc
    else:
        t_demo = t_shut_in_utc + timedelta(minutes=demo_start_rel_shut_in_min)
        t_demo_start_utc = min(max(t_demo, t_start_utc), t_end_utc)

    # ---- Last recorded shut-in pressure (surface, psi) ----
    last_frame = (
        _last_recorded_after(ordered, t_shut_in_utc) if t_shut_in_utc is not None else None
    )
    last_recorded_shutin_p_psi = last_frame.p_treat_psi if last_frame is not None else None

    # ---- Telemetry for charts ----
    keep_times_utc = [m.t_utc for m in moments if m.kind in _TELEMETRY_MOMENT_KINDS]
    if last_frame is not None:
        keep_times_utc.append(last_frame.t_utc)
    telemetry = _downsample_telemetry(ordered, max_telemetry_points, keep_times_utc)

    events_3d = sorted(events_for_3d(event_list), key=lambda e: e.origin_utc)

    return StageBundle(
        stage=stage,
        t_start_utc=t_start_utc,
        t_end_utc=t_end_utc,
        t_demo_start_utc=t_demo_start_utc,
        last_recorded_shutin_p_psi=last_recorded_shutin_p_psi,
        telemetry=telemetry,
        events_3d=events_3d,
        key_moments=moments,
        fault_planes=planes,
        well_trajectory=list(well_trajectory),
        trajectory_source=trajectory_source,
    )
