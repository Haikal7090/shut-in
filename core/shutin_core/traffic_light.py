"""Traffic light: a risk level from the largest recent event (Requirement 5).

The thresholds are **training / calibration settings, not regulatory limits** (product.md). They
come from ``config/app.yaml`` (``traffic_light`` block) through
:func:`shutin_core.config.traffic_light_config`.

Rules implemented here:

* **Bands** (:func:`classify_mw`), on the maximum Mw in the window: ``green`` when
  ``Mw < yellow_mw``, ``yellow`` when ``yellow_mw <= Mw < red_mw``, ``red`` when ``Mw >= red_mw``
  (defaults 0.5 and 1.0). A window with no counting event is ``green`` with
  ``window_mw_max = None`` and no triggering event.
* **Trailing window**: an event counts at clock time ``t_utc`` when
  ``t_utc - window < origin_utc <= t_utc`` (``window = cfg.window_minutes``, default 30 min).
  The right end is closed so an event counts from the instant it appears in the replay (the
  replay shows events with ``origin_utc <= clock``). The left end is open so an event stops
  counting exactly at ``origin_utc + window``; a sweep that samples the level at window-expiry
  times (task 11.2) sees the drop at that instant.
* **Counting events** (:func:`eligible_events`): the input goes through
  :func:`~shutin_core.filters.events_for_stats` (check shots never count), then events without a
  finite Mw are skipped. ``low_confidence`` (``Boot msmx``) events count only when
  ``cfg.include_low_confidence`` is true (Requirement 5.4); the state records the triggering
  event's tier so an alert can flag a low-confidence trigger.
* **Unlocated events** (``Unloc msmx``) are statistics-only events, not check shots, so an
  unlocated event that carries an Mw counts like a verified one; only ``low_confidence`` is gated.
  In the FORGE GES catalogue every unlocated event has the ``-20`` Mw sentinel (Stages 1–3), so
  this rule changes nothing on the demo data.
* **Triggering event**: the event with the window maximum Mw. Ties on Mw go to the **latest**
  origin time, the event that holds the level longest; remaining ties go to the more reliable
  tier (``verified`` > ``unlocated`` > ``low_confidence``). The result does not depend on input
  order.
* **Change detection** (:func:`detect_change`): a :class:`~shutin_core.schemas.LevelChangeEvent`
  is returned exactly when the two levels differ. ``TrafficLightState`` carries no time, so the
  caller passes the clock time of ``curr``. The triggering event and thresholds come from
  ``curr``: the event and settings that produced the new level. A drop to green has no
  triggering event.

Performance: :func:`level_at` is one O(n) pass over its input. For repeated queries over the same
catalogue (replay state, key-moment sweep), build a :class:`TrafficLightIndex` once
(O(n log n)); each query then costs two binary searches plus a scan of the events inside the
window. Both give identical results.

Everything here is pure: no I/O, no globals, inputs are never mutated, and returned states hold
their own copy of the thresholds.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Final

from shutin_core.filters import events_for_stats
from shutin_core.schemas import (
    LevelChangeEvent,
    QualityTier,
    SeismicEvent,
    TrafficLightConfig,
    TrafficLightLevel,
    TrafficLightState,
)

__all__ = [
    "TrafficLightIndex",
    "classify_mw",
    "detect_change",
    "eligible_events",
    "level_at",
]

_TIER_RANK: Final[dict[QualityTier, int]] = {
    QualityTier.verified: 2,
    QualityTier.unlocated: 1,
    QualityTier.low_confidence: 0,
}
"""Tie-break rank among events with equal Mw and origin time: higher is more reliable."""

_TriggerKey = tuple[float, datetime, int]
"""Ordering key of a counting event: ``(mw, origin_utc, tier rank)``; the maximum is the trigger."""


# ---- Input guards -------------------------------------------------------------------------------


def _check_config(cfg: TrafficLightConfig) -> None:
    """Reject thresholds and windows that cannot define the bands."""
    if not (math.isfinite(cfg.yellow_mw) and math.isfinite(cfg.red_mw)):
        raise ValueError(
            f"yellow_mw and red_mw must be finite, got {cfg.yellow_mw!r} and {cfg.red_mw!r}"
        )
    if cfg.yellow_mw > cfg.red_mw:
        raise ValueError(f"yellow_mw ({cfg.yellow_mw}) must not exceed red_mw ({cfg.red_mw})")
    if not math.isfinite(cfg.window_minutes) or cfg.window_minutes <= 0.0:
        raise ValueError(f"window_minutes must be a finite value > 0, got {cfg.window_minutes!r}")


def _as_utc(t_utc: datetime) -> datetime:
    """Require a timezone-aware datetime and normalise it to UTC."""
    if t_utc.tzinfo is None or t_utc.utcoffset() is None:
        raise ValueError(f"t_utc must be timezone-aware, got naive {t_utc!r}")
    return t_utc.astimezone(timezone.utc)


# ---- Building blocks ----------------------------------------------------------------------------


def _window(cfg: TrafficLightConfig) -> timedelta:
    return timedelta(minutes=cfg.window_minutes)


def _trigger_key(event: SeismicEvent) -> _TriggerKey:
    # Only called on eligible events, whose mw is a finite float.
    return (event.mw, event.origin_utc, _TIER_RANK[event.quality])  # type: ignore[return-value]


def _state(trigger: SeismicEvent | None, cfg: TrafficLightConfig) -> TrafficLightState:
    """Build the state for a window whose maximum-Mw event is ``trigger`` (``None``: empty)."""
    if trigger is None:
        return TrafficLightState(
            level=TrafficLightLevel.green,
            window_mw_max=None,
            triggering_event_utc=None,
            triggering_tier=None,
            thresholds=cfg.model_copy(),
        )
    return TrafficLightState(
        level=classify_mw(trigger.mw, cfg),
        window_mw_max=trigger.mw,
        triggering_event_utc=trigger.origin_utc,
        triggering_tier=trigger.quality,
        thresholds=cfg.model_copy(),
    )


def classify_mw(mw_max: float | None, cfg: TrafficLightConfig) -> TrafficLightLevel:
    """Map a window maximum magnitude to its traffic-light band.

    Args:
        mw_max: Largest Mw in the window, or ``None`` when the window has no counting event.
        cfg: Thresholds (training settings, not regulatory limits).

    Returns:
        ``red`` when ``mw_max >= cfg.red_mw``; ``yellow`` when
        ``cfg.yellow_mw <= mw_max < cfg.red_mw``; ``green`` otherwise, including ``None``.

    Raises:
        ValueError: The thresholds are not finite, ``yellow_mw > red_mw``, or the window is not a
            finite positive length.
    """
    _check_config(cfg)
    if mw_max is None or not math.isfinite(mw_max):
        return TrafficLightLevel.green
    if mw_max >= cfg.red_mw:
        return TrafficLightLevel.red
    if mw_max >= cfg.yellow_mw:
        return TrafficLightLevel.yellow
    return TrafficLightLevel.green


def eligible_events(
    events: Iterable[SeismicEvent], cfg: TrafficLightConfig
) -> list[SeismicEvent]:
    """Select the events that may drive the traffic light, ignoring time.

    Args:
        events: Catalogue events in any order, check shots included.
        cfg: Supplies the low-confidence gate ``include_low_confidence``.

    Returns:
        A new list, in input order, of the events kept by
        :func:`~shutin_core.filters.events_for_stats` that have a finite Mw. ``low_confidence``
        events are dropped when ``cfg.include_low_confidence`` is false. Verified and unlocated
        events with an Mw are always kept.
    """
    return [
        e
        for e in events_for_stats(events)
        if e.mw is not None
        and math.isfinite(e.mw)
        and (cfg.include_low_confidence or e.quality != QualityTier.low_confidence)
    ]


# ---- Public API ---------------------------------------------------------------------------------


def level_at(
    events: Iterable[SeismicEvent],
    t_utc: datetime,
    cfg: TrafficLightConfig,
) -> TrafficLightState:
    """Traffic-light state at clock time ``t_utc`` (Requirements 5.1, 5.4).

    Args:
        events: Catalogue events in any order. Check shots, events without Mw and (when the gate
            is closed) low-confidence events are ignored; see :func:`eligible_events`.
        t_utc: Replay clock, timezone-aware.
        cfg: Thresholds, trailing window length and low-confidence gate.

    Returns:
        The level of the largest counting event with
        ``t_utc - window < origin_utc <= t_utc``, its Mw, origin time and tier, and a copy of
        ``cfg``. With no counting event in the window: ``green``, ``window_mw_max = None`` and no
        triggering event.

    Raises:
        ValueError: ``t_utc`` is naive, or ``cfg`` is invalid (see :func:`classify_mw`).
    """
    _check_config(cfg)
    t_end = _as_utc(t_utc)
    t_start = t_end - _window(cfg)
    best: SeismicEvent | None = None
    best_key: _TriggerKey | None = None
    for event in eligible_events(events, cfg):
        if t_start < event.origin_utc <= t_end:
            key = _trigger_key(event)
            if best_key is None or key > best_key:
                best, best_key = event, key
    return _state(best, cfg)


def detect_change(
    prev: TrafficLightState,
    curr: TrafficLightState,
    t_utc: datetime,
) -> LevelChangeEvent | None:
    """Emit a level-change event exactly when the level differs (Requirement 5.2).

    Args:
        prev: State at the previous clock time.
        curr: State at clock time ``t_utc``.
        t_utc: Clock time of ``curr``, timezone-aware. ``TrafficLightState`` carries no time, and
            a drop to green has no triggering event to take one from, so the caller supplies it.

    Returns:
        ``None`` when ``prev.level == curr.level`` (threshold or trigger differences alone are not
        a change). Otherwise a :class:`LevelChangeEvent` with ``t_utc``, both levels, the
        triggering event time and tier from ``curr`` (``None`` on a drop to green) and a copy of
        ``curr.thresholds``, the settings that produced the new level.

    Raises:
        ValueError: ``t_utc`` is naive.
    """
    t_change = _as_utc(t_utc)
    if prev.level == curr.level:
        return None
    return LevelChangeEvent(
        t_utc=t_change,
        from_level=prev.level,
        to_level=curr.level,
        triggering_event_utc=curr.triggering_event_utc,
        triggering_tier=curr.triggering_tier,
        thresholds=curr.thresholds.model_copy(),
    )


class TrafficLightIndex:
    """Pre-sorted counting events for fast repeated :func:`level_at` queries.

    Construction filters the events once with :func:`eligible_events` and sorts them by origin
    time. :meth:`level_at` then locates the window ``(t_utc - window, t_utc]`` by binary search
    and scans only the events inside it, returning exactly what the module-level
    :func:`level_at` returns for the same events and config. The index is immutable after
    construction.

    Args:
        events: Catalogue events in any order, check shots included.
        cfg: Thresholds, window length and low-confidence gate; copied at construction.

    Raises:
        ValueError: ``cfg`` is invalid (see :func:`classify_mw`).
    """

    __slots__ = ("_cfg", "_events", "_keys", "_origins", "_window")

    def __init__(self, events: Iterable[SeismicEvent], cfg: TrafficLightConfig) -> None:
        _check_config(cfg)
        self._cfg = cfg.model_copy()
        self._window = _window(cfg)
        ordered = sorted(eligible_events(events, cfg), key=lambda e: e.origin_utc)
        self._events: tuple[SeismicEvent, ...] = tuple(ordered)
        self._origins: list[datetime] = [e.origin_utc for e in ordered]
        # The trailing index makes every key unique, so ``max`` over a slice needs no key function.
        self._keys: list[tuple[float, datetime, int, int]] = [
            (*_trigger_key(e), i) for i, e in enumerate(ordered)
        ]

    @property
    def cfg(self) -> TrafficLightConfig:
        """A copy of the config the index was built with."""
        return self._cfg.model_copy()

    @property
    def events(self) -> tuple[SeismicEvent, ...]:
        """The counting events, sorted by origin time."""
        return self._events

    def level_at(self, t_utc: datetime) -> TrafficLightState:
        """Traffic-light state at ``t_utc``; same contract as the module-level :func:`level_at`.

        Raises:
            ValueError: ``t_utc`` is naive.
        """
        t_end = _as_utc(t_utc)
        lo = bisect_right(self._origins, t_end - self._window)  # first origin > t - window
        hi = bisect_right(self._origins, t_end)  # first origin > t
        if lo >= hi:
            return _state(None, self._cfg)
        best = max(self._keys[lo:hi])
        return _state(self._events[best[-1]], self._cfg)
