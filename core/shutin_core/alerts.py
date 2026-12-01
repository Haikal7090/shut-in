"""Alert triggers for The Medium (Requirements 9.2, 5.4).

:func:`detect_triggers` compares two consecutive replay ticks and returns the
:class:`~shutin_core.schemas.AlertTrigger` objects The Medium must turn into alerts. It decides
*when* to alert and carries the core's numbers in ``detail``; it writes no text and sets no
severity (that is The Medium's job, from tool results).

Trigger kinds
-------------
``tl_change``
    The traffic-light level differs between the previous and the current state, exactly as
    :func:`~shutin_core.traffic_light.detect_change` reports it (Requirement 5.2).

``slip_threshold``
    A plane's slip tendency crosses ``threshold = slip_alert_fraction · μ`` **upward**
    (Requirement 9.2). The fraction is a training setting (``medium.slip_alert_fraction_of_mu`` in
    ``config/app.yaml``, 0.8 by default), not a regulatory limit. The upper edge of the SHmax band,
    ``ts_max``, is compared, so the alert fires as soon as any SHmax value in the configured range
    puts the plane at the threshold.

Slip crossing rule
------------------
Each assessment is classified against the threshold:

* **below**: ``ts_max`` is a number and ``ts_max < threshold``;
* **above**: ``ts_max`` is a number and ``ts_max >= threshold``, or ``ts_max is None`` with
  ``reason == "sigma_n_nonpositive"`` (``σn' <= 0``: the plane is hydraulically open, so its slip
  tendency exceeds any finite threshold);
* **unknown**: ``ts_max`` is ``None`` (or NaN) for any other reason.

A ``slip_threshold`` trigger fires exactly when the previous classification is *below* and the
current one is *above*. Consequences:

* A plane needs a previous observation. A plane missing from ``prev_slips`` (including the first
  tick, ``prev_slips=None``) or *unknown* there produces no trigger, so a replay that starts or
  scrubs to a high-pressure moment does not raise an alert storm. A plane already *above* stays
  silent until it drops *below* and crosses again.
* Downward crossings and moves within *above* (for example from a finite ``ts_max`` to
  hydraulically open) produce no trigger.
* Planes are matched on ``(plane_id, scenario)``: a ``ts_max`` from one σhmin scenario is never
  compared with another scenario's value.
* When several assessments share a key (post-telemetry mode supplies one per pressure bound), the
  most severe one represents the plane: hydraulically open first, then the highest ``ts_max``,
  then the higher ``p_pore_psi``. The alert therefore follows the upper pressure bound, the
  conservative choice.

Traffic-light rule
------------------
``prev_tl=None`` (first tick) produces no ``tl_change`` trigger, for the same reason as above.
The ``detail`` flags a trigger whose event is ``low_confidence`` (``Boot msmx``) with
``low_confidence_trigger = "true"`` so the alert can say so (Requirement 5.4).

``detail`` contents
-------------------
Values are ``float`` or ``str`` only (booleans become ``"true"`` / ``"false"``, datetimes become
ISO 8601 UTC strings ending in ``Z``). A key whose value would be ``None`` is omitted.

``tl_change``: ``from_level``, ``to_level``, ``window_mw_max``, ``prev_window_mw_max``,
``triggering_event_utc``, ``triggering_tier``, ``low_confidence_trigger``, ``yellow_mw``,
``red_mw``, ``window_minutes``, ``include_low_confidence``. Levels, thresholds and the trigger come
from the current state (the settings that produced the new level). A drop to green has no
triggering event, so ``window_mw_max``, ``triggering_event_utc`` and ``triggering_tier`` are
omitted and ``low_confidence_trigger`` is ``"false"``.

``slip_threshold``: ``plane_id``, ``scenario``, ``crossing`` (``"ts_max"`` or
``"sigma_n_nonpositive"``), ``ts_min``, ``ts_mid``, ``ts_max`` (omitted when hydraulically open),
``prev_ts_max``, ``threshold``, ``mu``, ``slip_alert_fraction``, ``p_pore_psi``, ``dcfs_psi``,
``p_ref_psi``, ``post_telemetry``, and ``reason`` when the assessment carries one.

Order
-----
The ``tl_change`` trigger (at most one) comes first, then ``slip_threshold`` triggers sorted by
``(plane_id, scenario)``. The result does not depend on the order of the input lists.

Replay intervals
----------------
:func:`detect_triggers` compares two instants only. A replay loop that polls at coarse intervals
(the UI at 600× covers 10 min of data time per wall-clock second) would miss a traffic-light
level that goes up and back down between two polls, and would report two steps (green → yellow
→ red) as one. :func:`triggers_in_interval` closes that gap for the traffic light:

* It takes the stage's precomputed level changes
  (:func:`~shutin_core.key_moments.level_changes`, cached by the stage repository) and emits one
  ``tl_change`` trigger for **every** change with ``t_prev_utc < change.t_utc <= t_utc``, in
  time order. Consecutive half-open intervals ``(t0, t1], (t1, t2], ...`` therefore report each
  change exactly once.
* Each such trigger carries the change instant as its ``t_utc`` and the ``detail`` keys listed
  above. ``window_mw_max`` and the trigger come from the state at the change instant;
  ``prev_window_mw_max`` from the state immediately before it, ``level_at(t - 1 µs)``. That is
  exact: ``datetime`` has microsecond resolution, so no event can enter or leave the window
  between ``t - 1 µs`` and ``t``.
* **Slip tendency is still compared at the two interval ends only**, through
  :func:`detect_triggers`; those triggers carry ``t_utc``. A slip crossing that goes up and back
  down inside the interval is not reported. Slip tendency follows the pumping pressure, which
  changes smoothly, so a caller that needs finer slip resolution should use shorter intervals.

Everything here is pure: no I/O, no globals, inputs are never mutated.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Final

from shutin_core.geomech.slip import MU_MAX, MU_MIN, SIGMA_N_NONPOSITIVE
from shutin_core.schemas import (
    AlertTrigger,
    LevelChangeEvent,
    QualityTier,
    SlipAssessment,
    TrafficLightState,
)
from shutin_core.traffic_light import detect_change

__all__ = ["detect_triggers", "triggers_in_interval"]

_JUST_BEFORE: Final[timedelta] = timedelta(microseconds=1)
"""The smallest ``datetime`` step: ``t - _JUST_BEFORE`` is the last instant before ``t``."""


class _SlipClass(Enum):
    """Position of one assessment relative to the alert threshold (see the module docstring)."""

    below = 0
    above = 1
    unknown = 2


_PlaneKey = tuple[str, str]
"""``(plane_id, scenario)``: the identity under which ticks are compared."""


# ---- Input guards -------------------------------------------------------------------------------


def _as_utc(t_utc: Any) -> datetime:
    if not isinstance(t_utc, datetime):
        raise ValueError(f"t_utc must be a datetime, got {t_utc!r}")
    if t_utc.tzinfo is None or t_utc.utcoffset() is None:
        raise ValueError(f"t_utc must be timezone-aware, got naive {t_utc!r}")
    return t_utc.astimezone(timezone.utc)


def _finite_float(name: str, value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number, got {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return number


def _check_mu(mu: Any) -> float:
    number = _finite_float("mu", mu)
    if not MU_MIN <= number <= MU_MAX:
        raise ValueError(f"mu must be in [{MU_MIN}, {MU_MAX}], got {mu!r}")
    return number


def _check_fraction(fraction: Any) -> float:
    # Same rule as MediumSettings.slip_alert_fraction_of_mu: finite and > 0.
    number = _finite_float("slip_alert_fraction", fraction)
    if number <= 0.0:
        raise ValueError(f"slip_alert_fraction must be > 0, got {fraction!r}")
    return number


def _check_stage(stage: Any) -> int:
    if isinstance(stage, bool) or not isinstance(stage, int) or stage < 1:
        raise ValueError(f"stage must be an int >= 1, got {stage!r}")
    return stage


def _check_slips(name: str, slips: Iterable[SlipAssessment] | None) -> list[SlipAssessment]:
    if slips is None:
        return []
    items = list(slips)
    for item in items:
        if not isinstance(item, SlipAssessment):
            raise ValueError(f"{name} must contain SlipAssessment objects, got {item!r}")
    return items


# ---- Helpers ------------------------------------------------------------------------------------


def _flag(value: bool) -> str:
    return "true" if value else "false"


def _iso_utc(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _is_open(a: SlipAssessment) -> bool:
    """Hydraulically open plane: no slip-tendency value because ``σn' <= 0``."""
    return a.ts_max is None and a.reason == SIGMA_N_NONPOSITIVE


def _classify(a: SlipAssessment, threshold: float) -> _SlipClass:
    if _is_open(a):
        return _SlipClass.above
    if a.ts_max is None or math.isnan(a.ts_max):
        return _SlipClass.unknown
    return _SlipClass.above if a.ts_max >= threshold else _SlipClass.below


def _severity_key(a: SlipAssessment) -> tuple[int, float, float]:
    """Ordering for assessments of the same plane; the maximum is the most severe."""
    if _is_open(a):
        return (2, math.inf, a.p_pore_psi)
    if a.ts_max is None or math.isnan(a.ts_max):
        return (0, -math.inf, a.p_pore_psi)
    return (1, a.ts_max, a.p_pore_psi)


def _most_severe_by_plane(slips: Iterable[SlipAssessment]) -> dict[_PlaneKey, SlipAssessment]:
    by_plane: dict[_PlaneKey, SlipAssessment] = {}
    for a in slips:
        key = (a.plane_id, a.scenario)
        held = by_plane.get(key)
        if held is None or _severity_key(a) > _severity_key(held):
            by_plane[key] = a
    return by_plane


# ---- Trigger builders ---------------------------------------------------------------------------


def _tl_trigger(
    prev: TrafficLightState, curr: TrafficLightState, stage: int, t: datetime
) -> AlertTrigger | None:
    change = detect_change(prev, curr, t)
    if change is None:
        return None
    thresholds = change.thresholds
    detail: dict[str, float | str] = {
        "from_level": change.from_level.value,
        "to_level": change.to_level.value,
        "low_confidence_trigger": _flag(change.triggering_tier == QualityTier.low_confidence),
        "yellow_mw": float(thresholds.yellow_mw),
        "red_mw": float(thresholds.red_mw),
        "window_minutes": float(thresholds.window_minutes),
        "include_low_confidence": _flag(thresholds.include_low_confidence),
    }
    if curr.window_mw_max is not None:
        detail["window_mw_max"] = float(curr.window_mw_max)
    if prev.window_mw_max is not None:
        detail["prev_window_mw_max"] = float(prev.window_mw_max)
    if change.triggering_event_utc is not None:
        detail["triggering_event_utc"] = _iso_utc(change.triggering_event_utc)
    if change.triggering_tier is not None:
        detail["triggering_tier"] = change.triggering_tier.value
    return AlertTrigger(stage=stage, kind="tl_change", t_utc=change.t_utc, detail=detail)


def _slip_trigger(
    prev: SlipAssessment,
    curr: SlipAssessment,
    threshold: float,
    mu: float,
    fraction: float,
    stage: int,
    t: datetime,
) -> AlertTrigger:
    # prev is "below", so prev.ts_max is a finite number.
    detail: dict[str, float | str] = {
        "plane_id": curr.plane_id,
        "scenario": curr.scenario,
        "crossing": SIGMA_N_NONPOSITIVE if _is_open(curr) else "ts_max",
        "prev_ts_max": float(prev.ts_max),  # type: ignore[arg-type]
        "threshold": threshold,
        "mu": mu,
        "slip_alert_fraction": fraction,
        "p_pore_psi": float(curr.p_pore_psi),
        "dcfs_psi": float(curr.dcfs_psi),
        "p_ref_psi": float(curr.p_ref_psi),
        "post_telemetry": _flag(curr.post_telemetry),
    }
    for name in ("ts_min", "ts_mid", "ts_max"):
        value = getattr(curr, name)
        if value is not None:
            detail[name] = float(value)
    if curr.reason is not None:
        detail["reason"] = curr.reason
    return AlertTrigger(stage=stage, kind="slip_threshold", t_utc=t, detail=detail)


# ---- Public API ---------------------------------------------------------------------------------


def detect_triggers(
    prev_tl: TrafficLightState | None,
    curr_tl: TrafficLightState,
    prev_slips: Iterable[SlipAssessment] | None,
    curr_slips: Iterable[SlipAssessment] | None,
    mu: float,
    slip_alert_fraction: float,
    stage: int,
    t_utc: datetime,
) -> list[AlertTrigger]:
    """Alert triggers between the previous replay tick and the tick at ``t_utc`` (Req. 9.2, 5.4).

    See the module docstring for the crossing rules, the ``detail`` keys and the output order.

    Args:
        prev_tl: Traffic-light state at the previous tick, or ``None`` on the first tick (no
            ``tl_change`` trigger is possible then).
        curr_tl: Traffic-light state at ``t_utc``.
        prev_slips: Slip assessments at the previous tick, or ``None`` on the first tick.
        curr_slips: Slip assessments at ``t_utc``. Each must have been computed with ``mu``.
        mu: Friction coefficient in ``[0.3, 1.0]``; the slip threshold is
            ``slip_alert_fraction · mu``.
        slip_alert_fraction: Training setting ``medium.slip_alert_fraction_of_mu``; finite, > 0.
        stage: Stage number, an int >= 1, copied into every trigger.
        t_utc: Clock time of the current tick, timezone-aware; every trigger carries it (in UTC).

    Returns:
        At most one ``tl_change`` trigger, followed by one ``slip_threshold`` trigger per plane
        whose ``ts_max`` crossed the threshold upward, sorted by ``(plane_id, scenario)``. An empty
        list when nothing crossed.

    Raises:
        ValueError: ``t_utc`` is naive, ``mu`` is outside ``[0.3, 1.0]``, ``slip_alert_fraction``
            is not a finite value > 0, ``stage`` is not an int >= 1, a slip list holds something
            other than :class:`SlipAssessment`, or a current assessment was computed with a
            different ``mu``.
    """
    t = _as_utc(t_utc)
    mu_value = _check_mu(mu)
    fraction = _check_fraction(slip_alert_fraction)
    stage_no = _check_stage(stage)
    prev_list = _check_slips("prev_slips", prev_slips)
    curr_list = _check_slips("curr_slips", curr_slips)
    for a in curr_list:
        if not math.isclose(a.mu, mu_value, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError(
                f"curr_slips assessment for {a.plane_id} uses mu={a.mu!r}, "
                f"but detect_triggers was called with mu={mu_value!r}"
            )

    triggers: list[AlertTrigger] = []
    if prev_tl is not None:
        tl = _tl_trigger(prev_tl, curr_tl, stage_no, t)
        if tl is not None:
            triggers.append(tl)

    threshold = fraction * mu_value
    prev_by_plane = _most_severe_by_plane(prev_list)
    curr_by_plane = _most_severe_by_plane(curr_list)
    for key in sorted(curr_by_plane):
        prev = prev_by_plane.get(key)
        if prev is None or _classify(prev, threshold) is not _SlipClass.below:
            continue
        curr = curr_by_plane[key]
        if _classify(curr, threshold) is _SlipClass.above:
            triggers.append(
                _slip_trigger(prev, curr, threshold, mu_value, fraction, stage_no, t)
            )
    return triggers


def triggers_in_interval(
    level_at: Callable[[datetime], TrafficLightState],
    level_changes: Iterable[LevelChangeEvent],
    prev_slips: Iterable[SlipAssessment] | None,
    curr_slips: Iterable[SlipAssessment] | None,
    mu: float,
    slip_alert_fraction: float,
    stage: int,
    t_prev_utc: datetime,
    t_utc: datetime,
) -> list[AlertTrigger]:
    """Alert triggers over the replay interval ``(t_prev_utc, t_utc]`` (Req. 9.2, 5.2, 5.4).

    See "Replay intervals" in the module docstring: every traffic-light change inside the
    interval, then the slip crossings between the two interval ends.

    Args:
        level_at: Traffic-light state of the stage at an instant, e.g.
            ``lambda t: replay.state_at(t).traffic_light``. Must be the function that
            ``level_changes`` was swept from (same events and settings).
        level_changes: The stage's level changes from
            :func:`~shutin_core.key_moments.level_changes`, in any order.
        prev_slips: Slip assessments at ``t_prev_utc``, or ``None`` (no slip trigger then).
        curr_slips: Slip assessments at ``t_utc``. Each must have been computed with ``mu``, and
            with the same σhmin scenario as ``prev_slips`` to be compared.
        mu: Friction coefficient in ``[0.3, 1.0]``.
        slip_alert_fraction: Training setting ``medium.slip_alert_fraction_of_mu``; finite, > 0.
        stage: Stage number, an int >= 1, copied into every trigger.
        t_prev_utc: Interval start (exclusive), timezone-aware.
        t_utc: Interval end (inclusive), timezone-aware, not before ``t_prev_utc``.

    Returns:
        One ``tl_change`` trigger per level change in ``(t_prev_utc, t_utc]``, in time order,
        each at its change instant; then the ``slip_threshold`` triggers of
        :func:`detect_triggers` between the interval ends, at ``t_utc``, sorted by
        ``(plane_id, scenario)``. Empty when ``t_prev_utc == t_utc`` or nothing changed.

    Raises:
        ValueError: A time is naive, ``t_prev_utc`` is after ``t_utc``, ``level_changes`` holds
            something other than :class:`LevelChangeEvent`, a change disagrees with ``level_at``
            (the two come from different events or settings), or an argument fails the checks
            of :func:`detect_triggers`.
    """
    t_prev = _as_utc(t_prev_utc)
    t = _as_utc(t_utc)
    if t_prev > t:
        raise ValueError(
            f"t_prev_utc ({_iso_utc(t_prev)}) must not be after t_utc ({_iso_utc(t)})"
        )
    stage_no = _check_stage(stage)
    in_interval: list[LevelChangeEvent] = []
    for change in level_changes:
        if not isinstance(change, LevelChangeEvent):
            raise ValueError(f"level_changes must contain LevelChangeEvent objects, got {change!r}")
        if t_prev < change.t_utc <= t:
            in_interval.append(change)
    in_interval.sort(key=lambda c: c.t_utc)

    # Slip crossings between the interval ends; detect_triggers also validates mu, the fraction
    # and the slip lists. prev_tl=None: the traffic light is handled per change below.
    slip_triggers = detect_triggers(
        None, level_at(t), prev_slips, curr_slips, mu, slip_alert_fraction, stage_no, t
    )

    tl_triggers: list[AlertTrigger] = []
    for change in in_interval:
        before = level_at(change.t_utc - _JUST_BEFORE)
        after = level_at(change.t_utc)
        if before.level != change.from_level or after.level != change.to_level:
            raise ValueError(
                f"level change at {_iso_utc(change.t_utc)} ({change.from_level.value} -> "
                f"{change.to_level.value}) disagrees with level_at ({before.level.value} -> "
                f"{after.level.value}); pass the changes swept from the same events and settings"
            )
        trigger = _tl_trigger(before, after, stage_no, change.t_utc)
        assert trigger is not None  # the levels differ, checked above
        tl_triggers.append(trigger)
    return tl_triggers + slip_triggers
