"""Key moments of a stage: the scrubber markers of the LIVE replay (Requirements 4.5, 5.2).

:func:`compute_key_moments` returns, sorted by time, one marker per kind that the data supports:

* ``breakdown``: the formation breakdown peak of the initial pressure ramp (:func:`find_breakdown`).
* ``max_pressure``: the frame with the highest treating pressure (:func:`find_max_pressure`).
* ``shut_in``: the moment the pumps stopped for the last time (:func:`find_shut_in`).
* ``largest_event``: the catalogue event with the largest Mw (:func:`find_largest_event`).
* ``tl_change``: every traffic-light level change (:func:`level_changes`).

A kind the data does not support (no breakdown signature, no pumping, no event with an Mw) is
omitted, never invented. Labels may carry numbers because every number in them is computed here.

Breakdown rule
--------------
Breakdown is the peak treating pressure of the initial ramp, confirmed by the first significant
pressure drop after it. With the thresholds of :class:`BreakdownRule`:

1. A **pumping frame** has ``q_slurry_bpm > min_rate_bpm`` (1 bpm) and a finite ``p_treat_psi``.
   A **pumping run** is a maximal block of consecutive pumping frames.
2. The search starts at downhole pump start, the first frame with ``q > min_rate_bpm`` **and**
   ``p_treat_psi > min_pump_pressure_psi`` (500 psi), found with
   :func:`~shutin_core.ingest.alignment.find_downhole_pump_start`. Runs that end before it (surface
   line priming at ~0 psi, Stage 2 minutes 0–40) are skipped. The run that contains pump start
   is kept even when it began a few seconds earlier at low pressure.
3. Runs shorter than ``min_run_s`` (60 s) are skipped: rate-sensor blips on a shut-in, pressurised
   well (Stage 1 minute 0) are not injection.
4. In each remaining run, in time order, track the running peak of ``p_treat_psi`` (the earliest
   frame wins a tie). The peak is **confirmed** at the first later frame whose pressure is at
   least ``min_drop_psi`` (300 psi) below it. That frame may lie inside the run (pressure falls
   at steady rate: Stages 1 and 3) or in the non-pumping frames that follow the run, up to the
   next pumping frame (the pumps were stopped right after breakdown: Stage 2). Pressure seen
   while not pumping never raises the peak.
5. A confirmed peak is the breakdown when it rose at least ``min_ramp_psi`` (1,000 psi) above
   the run's first-frame pressure, so a run that starts on an already pressurised well is not
   taken for a breakdown. Otherwise the search moves on to the next run.
6. The peak must lie within ``max_search_min`` (30 min) of downhole pump start; if the first
   confirmed peak is later, or no run qualifies, there is no breakdown moment.

Calibration on the processed FORGE slices (``data/processed``, 1 s telemetry):

=======  ==========================  ===========================  ============================
Stage    Breakdown found             Context                      Job summary
=======  ==========================  ===========================  ============================
1        4,088 psi @ 5.3 bpm,        run starts at 2,840 psi;     no breakdown reported
         2022-04-17 02:58:34 UTC     confirmed 02:59:21 at 5 bpm
2        6,772 psi @ 4.7 bpm,        first ramp from 83 psi;      6,817 psi @ 4.7 bpm
         2022-04-19 13:33:24 UTC     pumps stopped 13:33:50,      (found value 0.7 % lower)
                                     confirmed 13:33:53
3        6,660 psi @ 4.8 bpm,        first ramp from 720 psi;     no breakdown reported
         2022-04-21 13:41:54 UTC     confirmed 13:43:04 at 5 bpm
=======  ==========================  ===========================  ============================

The Stage 2 ``.FPA`` treating-pressure channel never reaches 6,817 psi in the first ramp; the
first value above it is 6,824 psi at 9.2 bpm, 12 minutes later. The rate (4.7 bpm) identifies
the first ramp as the reported breakdown, and the 45 psi gap is a difference between data
sources.

Shut-in rule
------------
Shut-in is the last transition of the slurry rate from ``q > min_rate_bpm`` (1 bpm, the same
pumping threshold) to ``q <= min_rate_bpm``. Its time is the first frame at or below the
threshold. There is no shut-in when the rate never exceeds the threshold, or when the recording
ends while still pumping. Rate readings between 0 and 1 bpm after shut-in are sensor noise and do
not count as pumping.

Found on the processed slices: Stage 1 05:16:37 UTC, Stage 2 15:42:35 UTC, Stage 3 16:16:17 UTC
(the ``.FPA`` recording ends 33.6, 32.9 and 13.1 min later). In Stage 3 the main treatment ends
at 15:55:06 UTC; the rate channel then reads about 3.5 bpm from 16:07 to 16:15 UTC (about 34 bbl
in total) while treating pressure keeps its steady shut-in decline, and the rule places shut-in
after that period.

Traffic-light changes
---------------------
The level depends only on the events inside the trailing window ``(t - W, t]``, so it can change
only when an event enters (at its origin time) or leaves (at ``origin + W``).
:func:`level_changes` samples :meth:`~shutin_core.traffic_light.TrafficLightIndex.level_at` at
exactly those times, starting from the empty (green) window before the first counting event, and
passes consecutive states to :func:`~shutin_core.traffic_light.detect_change`. Drops are therefore
reported at the instant the triggering event leaves the window.

Everything here is pure: no I/O, no globals, inputs are never mutated. Frames are processed in
``t_utc`` order whatever the input order.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from shutin_core.filters import events_for_stats
from shutin_core.ingest.alignment import find_downhole_pump_start
from shutin_core.schemas import (
    KeyMoment,
    LevelChangeEvent,
    QualityTier,
    SeismicEvent,
    TelemetryFrame,
    TrafficLightConfig,
)
from shutin_core.traffic_light import TrafficLightIndex, detect_change

__all__ = [
    "DEFAULT_BREAKDOWN_RULE",
    "DEFAULT_SHUT_IN_RATE_BPM",
    "Breakdown",
    "BreakdownRule",
    "compute_key_moments",
    "find_breakdown",
    "find_largest_event",
    "find_max_pressure",
    "find_shut_in",
    "level_changes",
]

DEFAULT_SHUT_IN_RATE_BPM: Final[float] = 1.0
"""Pumping threshold for shut-in: the rate is "stopped" at or below this value (bpm)."""

_TIER_LABEL: Final[dict[QualityTier, str]] = {
    QualityTier.verified: "verified",
    QualityTier.low_confidence: "low confidence",
    QualityTier.unlocated: "unlocated",
    QualityTier.check_shot: "check shot",
}

_TIER_PREFERENCE: Final[dict[QualityTier, int]] = {
    QualityTier.verified: 0,
    QualityTier.unlocated: 1,
    QualityTier.low_confidence: 2,
    QualityTier.check_shot: 3,
}
"""Last tie-break for the largest event (equal Mw and origin): the more reliable tier wins."""


# ---- Rule settings and results ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BreakdownRule:
    """Thresholds of the breakdown rule (see the module docstring for how each one is used).

    Attributes:
        min_rate_bpm: A frame is pumping when ``q_slurry_bpm`` exceeds this (bpm).
        min_pump_pressure_psi: Downhole pump start also needs ``p_treat_psi`` above this (psi).
        min_run_s: Shortest pumping run that can hold a breakdown (s).
        min_ramp_psi: Smallest rise from the run's first-frame pressure to the peak (psi).
        min_drop_psi: Pressure drop below the running peak that confirms it (psi), > 0.
        max_search_min: The peak must lie within this time of downhole pump start (min), > 0.

    Raises:
        ValueError: A threshold is not finite, is negative, or (``min_drop_psi``,
            ``max_search_min``) is zero.
    """

    min_rate_bpm: float = 1.0
    min_pump_pressure_psi: float = 500.0
    min_run_s: float = 60.0
    min_ramp_psi: float = 1000.0
    min_drop_psi: float = 300.0
    max_search_min: float = 30.0

    def __post_init__(self) -> None:
        for name in ("min_rate_bpm", "min_pump_pressure_psi", "min_run_s", "min_ramp_psi"):
            value = getattr(self, name)
            if not math.isfinite(value) or value < 0.0:
                raise ValueError(f"{name} must be a finite value >= 0, got {value!r}")
        for name in ("min_drop_psi", "max_search_min"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} must be a finite value > 0, got {value!r}")


DEFAULT_BREAKDOWN_RULE: Final[BreakdownRule] = BreakdownRule()
"""The calibrated rule (module docstring table)."""


@dataclass(frozen=True, slots=True)
class Breakdown:
    """A detected breakdown.

    Attributes:
        t_utc: Time of the peak frame.
        p_treat_psi: Treating pressure at the peak (psi).
        q_slurry_bpm: Slurry rate at the peak (bpm).
        p_run_start_psi: Treating pressure at the first frame of the pumping run (psi).
        t_drop_utc: Time of the first frame at least ``min_drop_psi`` below the peak.
    """

    t_utc: datetime
    p_treat_psi: float
    q_slurry_bpm: float
    p_run_start_psi: float
    t_drop_utc: datetime


# ---- Helpers ------------------------------------------------------------------------------------


def _require_aware(t: datetime, what: str) -> None:
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware, got naive {t!r}")


def _ordered_frames(frames: Iterable[TelemetryFrame]) -> list[TelemetryFrame]:
    """Frames sorted by ``t_utc`` (stable), after checking every time is timezone-aware."""
    ordered = list(frames)
    for i, frame in enumerate(ordered):
        _require_aware(frame.t_utc, f"frames[{i}].t_utc")
    ordered.sort(key=lambda f: f.t_utc)
    return ordered


def _finite_p(frame: TelemetryFrame) -> float | None:
    p_treat_psi = frame.p_treat_psi
    if p_treat_psi is None or not math.isfinite(p_treat_psi):
        return None
    return p_treat_psi


def _confirmed_peak(
    ordered: Sequence[TelemetryFrame],
    pumping: Sequence[bool],
    run_start: int,
    run_end: int,
    min_drop_psi: float,
) -> tuple[int, int] | None:
    """Running peak of the run ``[run_start, run_end]`` and the first frame that confirms it.

    The scan covers the run and the non-pumping frames after it, up to the next pumping frame.
    Only pumping frames (inside the run) may raise the peak.

    Returns:
        ``(peak_index, drop_index)``, or ``None`` when no frame falls ``min_drop_psi`` below the
        running peak before the next run starts.
    """
    i_peak = run_start
    p_peak_psi = _finite_p(ordered[run_start])
    assert p_peak_psi is not None  # pumping frames have a finite pressure
    for k in range(run_start + 1, len(ordered)):
        if k > run_end and pumping[k]:
            return None  # the next pumping run starts: this run's peak was never confirmed
        p_psi = _finite_p(ordered[k])
        if p_psi is None:
            continue
        if k <= run_end and p_psi > p_peak_psi:
            i_peak, p_peak_psi = k, p_psi
        elif p_psi <= p_peak_psi - min_drop_psi:
            return i_peak, k
    return None


# ---- Individual moments -------------------------------------------------------------------------


def find_breakdown(
    frames: Iterable[TelemetryFrame],
    rule: BreakdownRule = DEFAULT_BREAKDOWN_RULE,
) -> Breakdown | None:
    """Detect the formation breakdown with the rule in the module docstring.

    Args:
        frames: Telemetry frames of one stage, in any order.
        rule: Thresholds; the default is the rule calibrated on the FORGE stages.

    Returns:
        The breakdown peak, or ``None`` when there is no downhole pump start or no pumping run
        satisfies the rule within ``rule.max_search_min`` of it.

    Raises:
        ValueError: A frame time is naive.
    """
    ordered = _ordered_frames(frames)
    start = find_downhole_pump_start(ordered, rule.min_rate_bpm, rule.min_pump_pressure_psi)
    if start is None:
        return None
    t_limit = start.t_utc + timedelta(minutes=rule.max_search_min)
    pumping = [
        f.q_slurry_bpm > rule.min_rate_bpm and _finite_p(f) is not None for f in ordered
    ]

    n = len(ordered)
    i = 0
    while i < n:
        if not pumping[i]:
            i += 1
            continue
        run_start = i
        while i + 1 < n and pumping[i + 1]:
            i += 1
        run_end = i
        i += 1

        if ordered[run_end].t_utc < start.t_utc:
            continue  # ends before downhole pump start (line priming)
        if ordered[run_start].t_utc > t_limit:
            return None
        if (ordered[run_end].t_utc - ordered[run_start].t_utc).total_seconds() < rule.min_run_s:
            continue  # rate blip, not sustained injection
        confirmed = _confirmed_peak(ordered, pumping, run_start, run_end, rule.min_drop_psi)
        if confirmed is None:
            continue
        i_peak, i_drop = confirmed
        peak = ordered[i_peak]
        if peak.t_utc > t_limit:
            return None
        p_peak_psi = _finite_p(peak)
        p_run_start_psi = _finite_p(ordered[run_start])
        assert p_peak_psi is not None and p_run_start_psi is not None
        if p_peak_psi - p_run_start_psi < rule.min_ramp_psi:
            continue  # started on an already pressurised well: not an initial ramp
        return Breakdown(
            t_utc=peak.t_utc,
            p_treat_psi=p_peak_psi,
            q_slurry_bpm=peak.q_slurry_bpm,
            p_run_start_psi=p_run_start_psi,
            t_drop_utc=ordered[i_drop].t_utc,
        )
    return None


def find_max_pressure(frames: Iterable[TelemetryFrame]) -> TelemetryFrame | None:
    """The frame with the highest finite ``p_treat_psi``; the earliest one on ties.

    Returns:
        That frame, or ``None`` when no frame has a finite treating pressure.

    Raises:
        ValueError: A frame time is naive.
    """
    best: TelemetryFrame | None = None
    best_p_psi = -math.inf
    for frame in _ordered_frames(frames):
        p_psi = _finite_p(frame)
        if p_psi is not None and p_psi > best_p_psi:
            best, best_p_psi = frame, p_psi
    return best


def find_shut_in(
    frames: Iterable[TelemetryFrame],
    min_rate_bpm: float = DEFAULT_SHUT_IN_RATE_BPM,
) -> datetime | None:
    """Time of the last transition from pumping to stopped (rule in the module docstring).

    Args:
        frames: Telemetry frames of one stage, in any order.
        min_rate_bpm: Pumping threshold (bpm): pumping is ``q_slurry_bpm > min_rate_bpm``,
            stopped is ``q_slurry_bpm <= min_rate_bpm``. Finite and >= 0.

    Returns:
        ``t_utc`` of the first stopped frame after the last pumping frame, or ``None`` when no
        frame is pumping or the last frame is still pumping.

    Raises:
        ValueError: A frame time is naive, or ``min_rate_bpm`` is negative or not finite.
    """
    if not math.isfinite(min_rate_bpm) or min_rate_bpm < 0.0:
        raise ValueError(f"min_rate_bpm must be a finite value >= 0, got {min_rate_bpm!r}")
    ordered = _ordered_frames(frames)
    for k in range(len(ordered) - 1, -1, -1):
        if ordered[k].q_slurry_bpm > min_rate_bpm:
            return ordered[k + 1].t_utc if k + 1 < len(ordered) else None
    return None


def find_largest_event(events: Iterable[SeismicEvent]) -> SeismicEvent | None:
    """The event with the largest finite Mw among :func:`~shutin_core.filters.events_for_stats`.

    Check shots never count; low-confidence and unlocated events do (their tier goes in the
    label). Ties on Mw go to the earliest origin time, then to the more reliable tier.

    Returns:
        That event, or ``None`` when no event has a finite Mw.

    Raises:
        ValueError: An origin time is naive.
    """
    best: SeismicEvent | None = None
    best_key: tuple[float, datetime, int] | None = None
    for event in events_for_stats(events):
        if event.mw is None or not math.isfinite(event.mw):
            continue
        _require_aware(event.origin_utc, "event origin_utc")
        key = (-event.mw, event.origin_utc, _TIER_PREFERENCE[event.quality])
        if best_key is None or key < best_key:
            best, best_key = event, key
    return best


def level_changes(
    events: Iterable[SeismicEvent],
    tl_cfg: TrafficLightConfig,
) -> list[LevelChangeEvent]:
    """Every traffic-light level change over the catalogue (Requirement 5.2).

    Samples the level at each distinct counting-event origin time and at each window-expiry time
    ``origin + window``, in time order, starting from the empty-window (green) state before the
    first counting event. Counting events are those of
    :func:`~shutin_core.traffic_light.eligible_events` (no check shots, finite Mw, low-confidence
    gate from ``tl_cfg``).

    Args:
        events: Catalogue events in any order, check shots included.
        tl_cfg: Thresholds, window and low-confidence gate (training settings).

    Returns:
        The :class:`LevelChangeEvent` of each real transition, in time order: the time is the
        instant the level changes, and the triggering event and thresholds come from the new
        state. Empty when no event counts.

    Raises:
        ValueError: ``tl_cfg`` is invalid or an origin time is naive.
    """
    index = TrafficLightIndex(events, tl_cfg)
    counting = index.events
    if not counting:
        return []
    window = timedelta(minutes=tl_cfg.window_minutes)
    candidates_utc = sorted(
        {e.origin_utc for e in counting} | {e.origin_utc + window for e in counting}
    )
    prev = index.level_at(counting[0].origin_utc - window)  # empty window: green
    changes: list[LevelChangeEvent] = []
    for t_utc in candidates_utc:
        curr = index.level_at(t_utc)
        change = detect_change(prev, curr, t_utc)
        if change is not None:
            changes.append(change)
        prev = curr
    return changes


# ---- All moments --------------------------------------------------------------------------------


def _tl_label(change: LevelChangeEvent) -> str:
    return (
        f"Traffic light {change.from_level.value} \u2192 {change.to_level.value} "
        "(training thresholds)"
    )


def compute_key_moments(
    frames: Iterable[TelemetryFrame],
    events: Iterable[SeismicEvent],
    tl_cfg: TrafficLightConfig,
    *,
    breakdown_rule: BreakdownRule = DEFAULT_BREAKDOWN_RULE,
    shut_in_rate_bpm: float = DEFAULT_SHUT_IN_RATE_BPM,
    level_change_events: Iterable[LevelChangeEvent] | None = None,
) -> list[KeyMoment]:
    """Scrubber markers for one stage (Requirement 4.5).

    Args:
        frames: Telemetry frames of the stage, in any order.
        events: Catalogue events of the stage, check shots included, in any order.
        tl_cfg: Traffic-light settings for the ``tl_change`` markers.
        breakdown_rule: Thresholds of :func:`find_breakdown`.
        shut_in_rate_bpm: Pumping threshold of :func:`find_shut_in` (bpm).
        level_change_events: The result of ``level_changes(events, tl_cfg)`` when the caller
            already has it (the stage repository keeps it for alert detection), so the sweep is
            not run twice. ``None`` (default) computes it here. A caller that passes it is
            responsible for it matching ``events`` and ``tl_cfg``.

    Returns:
        ``breakdown``, ``max_pressure``, ``shut_in`` and ``largest_event`` (each at most once,
        omitted when not detectable) and one ``tl_change`` per level change, sorted by time.
        Moments at the same time keep that order.

    Raises:
        ValueError: A time is naive, or a setting is invalid.
    """
    frame_list = _ordered_frames(frames)
    event_list = list(events)
    moments: list[KeyMoment] = []

    breakdown = find_breakdown(frame_list, breakdown_rule)
    if breakdown is not None:
        moments.append(
            KeyMoment(
                t_utc=breakdown.t_utc,
                kind="breakdown",
                label=(
                    f"Breakdown {breakdown.p_treat_psi:,.0f} psi "
                    f"@ {breakdown.q_slurry_bpm:.1f} bpm"
                ),
            )
        )

    peak = find_max_pressure(frame_list)
    if peak is not None and peak.p_treat_psi is not None:
        moments.append(
            KeyMoment(
                t_utc=peak.t_utc,
                kind="max_pressure",
                label=(
                    f"Max treating pressure {peak.p_treat_psi:,.0f} psi "
                    f"@ {peak.q_slurry_bpm:.1f} bpm"
                ),
            )
        )

    t_shut_in = find_shut_in(frame_list, shut_in_rate_bpm)
    if t_shut_in is not None:
        moments.append(KeyMoment(t_utc=t_shut_in, kind="shut_in", label="Shut-in (pumps stopped)"))

    largest = find_largest_event(event_list)
    if largest is not None and largest.mw is not None:
        moments.append(
            KeyMoment(
                t_utc=largest.origin_utc,
                kind="largest_event",
                label=f"Largest event Mw {largest.mw:.2f} ({_TIER_LABEL[largest.quality]})",
            )
        )

    changes = (
        level_changes(event_list, tl_cfg) if level_change_events is None else level_change_events
    )
    for change in changes:
        moments.append(KeyMoment(t_utc=change.t_utc, kind="tl_change", label=_tl_label(change)))

    moments.sort(key=lambda m: m.t_utc)  # stable: equal times keep insertion order
    return moments
