"""Clock-alignment validation between pumping telemetry and the seismic catalogue (Requirement 3).

The GES catalogue is in UTC; the Liberty ``.FPA`` clock is local and converted with a configured
timezone offset (``clock.pumping_clock_offset_h``, default −5 for UTC−5). A wrong offset would put
events at the wrong moment of the replay, so the offset is checked against the physics: induced
seismicity starts once fluid reaches the formation, so there should be almost no located events
just before downhole pump start and many just after it.

Method (``config/app.yaml`` ``alignment`` block gives the settings):

1. :func:`find_downhole_pump_start` picks the first frame with ``q_slurry_bpm > min_rate_bpm``
   **and** ``p_treat_psi > min_pressure_psi`` (defaults 1.0 bpm, 500 psi). The pressure condition
   skips surface line priming, which pumps at rate but ~0 psi (Stage 2, minutes 0–40) and does not
   reach the formation.
2. :func:`measure_onset_lag` converts the source-clock pump start to UTC for one candidate offset
   with :func:`~shutin_core.ingest.fpa.source_to_utc`, counts located events in the window before
   pump start, ``[start − W, start)``, and in the first window of pumping, ``[start, start + W)``
   (``W`` = ``window_minutes``, default 30), and reports
   ``pre_start_ratio = n_pre / max(1, n_post)``. The offset passes when ``n_post > 0`` and
   ``pre_start_ratio <= pre_start_ratio_max`` (default 0.1).
3. :func:`scan_offsets` repeats step 2 for a list of candidate offsets, and :func:`best_offset`
   picks the passing candidate with the smallest pre-start ratio.

"Located events" are catalogue events with a usable position (``verified`` or ``low_confidence``
tier and finite coordinates). The caller passes their origin times; :func:`located_event_times`
extracts them from :class:`~shutin_core.schemas.SeismicEvent` models with the same filter as the
3D view.

The pump start is passed as a naive **source-clock** reading, because the offset under test is
what turns it into UTC. ``TelemetryFrame.t_utc`` already carries the ingest offset, so convert a
frame time back with :meth:`PumpStart.t_local` (``IngestMeta.clock_offset_h`` is the offset the
frames were ingested with). Typical use in the ingest script::

    fpa = parse_fpa(text, clock_offset_h=cfg.clock.pumping_clock_offset_h)
    start = find_downhole_pump_start(
        fpa.frames, cfg.alignment.min_pump_rate_bpm, cfg.alignment.min_pump_pressure_psi
    )
    results = scan_offsets(
        start.t_local(fpa.meta.clock_offset_h),
        located_event_times(catalogue.events),
        DEFAULT_CANDIDATE_OFFSETS_H,
        window_minutes=cfg.alignment.window_minutes,
        pre_start_ratio_max=cfg.alignment.pre_start_ratio_max,
    )
    chosen = best_offset(results)

``AlignmentResult.n_pre_start_30min`` / ``n_post_start_30min`` hold the counts for the window
actually used; their names reflect the 30 min default.

Every function here is pure: no I/O, no globals, inputs are never mutated.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Final

from shutin_core.filters import events_for_3d
from shutin_core.ingest.fpa import source_to_utc, utc_to_source
from shutin_core.schemas import AlignmentResult, SeismicEvent, TelemetryFrame

__all__ = [
    "DEFAULT_CANDIDATE_OFFSETS_H",
    "DEFAULT_MIN_PUMP_PRESSURE_PSI",
    "DEFAULT_MIN_PUMP_RATE_BPM",
    "DEFAULT_PRE_START_RATIO_MAX",
    "DEFAULT_WINDOW_MINUTES",
    "PumpStart",
    "best_offset",
    "find_downhole_pump_start",
    "located_event_times",
    "measure_onset_lag",
    "scan_offsets",
]

DEFAULT_WINDOW_MINUTES: Final[float] = 30.0
"""Length of the pre-start and post-start counting windows (``alignment.window_minutes``)."""

DEFAULT_PRE_START_RATIO_MAX: Final[float] = 0.1
"""Pass threshold on ``n_pre / max(1, n_post)`` (``alignment.pre_start_ratio_max``)."""

DEFAULT_MIN_PUMP_RATE_BPM: Final[float] = 1.0
"""Downhole pump start needs ``q_slurry_bpm`` above this (``alignment.min_pump_rate_bpm``)."""

DEFAULT_MIN_PUMP_PRESSURE_PSI: Final[float] = 500.0
"""Downhole pump start needs ``p_treat_psi`` above this (``alignment.min_pump_pressure_psi``)."""

DEFAULT_CANDIDATE_OFFSETS_H: Final[tuple[float, ...]] = (-7.0, -6.0, -5.0, -4.0, 5.0, 6.0)
"""Candidate source-clock offsets scanned by the ingest script: the US zones UTC−7 to UTC−4, plus
+5 and +6 h to catch a sign-convention mistake."""


# ---- Input guards -------------------------------------------------------------------------------


def _check_non_negative(name: str, value: float) -> None:
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{name} must be a finite value >= 0, got {value!r}")


def _check_window(window_minutes: float) -> None:
    if not math.isfinite(window_minutes) or window_minutes <= 0.0:
        raise ValueError(f"window_minutes must be a finite value > 0, got {window_minutes!r}")


def _sorted_utc(event_times_utc: Iterable[datetime]) -> list[datetime]:
    """Validate that every event time is timezone-aware, normalise to UTC and sort."""
    times: list[datetime] = []
    for i, t in enumerate(event_times_utc):
        if t.tzinfo is None or t.utcoffset() is None:
            raise ValueError(f"event_times_utc[{i}] must be timezone-aware, got naive {t!r}")
        times.append(t.astimezone(timezone.utc))
    times.sort()
    return times


# ---- Downhole pump start ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PumpStart:
    """The frame taken as downhole injection start.

    Attributes:
        index: Position of the frame in the sequence passed to :func:`find_downhole_pump_start`.
        t_utc: The frame's ``t_utc`` (converted with the ingest offset).
        p_treat_psi: Treating pressure of that frame (psi).
        q_slurry_bpm: Slurry rate of that frame (bpm).
    """

    index: int
    t_utc: datetime
    p_treat_psi: float
    q_slurry_bpm: float

    def t_local(self, clock_offset_h: float) -> datetime:
        """Naive source-clock reading of the pump start.

        Args:
            clock_offset_h: The offset the frames were ingested with
                (``IngestMeta.clock_offset_h``), not a candidate under test.

        Returns:
            ``utc_to_source(self.t_utc, clock_offset_h)``, the value to pass as
            ``pump_start_local`` to :func:`measure_onset_lag` and :func:`scan_offsets`.
        """
        return utc_to_source(self.t_utc, clock_offset_h)


def find_downhole_pump_start(
    frames: Iterable[TelemetryFrame],
    min_rate_bpm: float = DEFAULT_MIN_PUMP_RATE_BPM,
    min_pressure_psi: float = DEFAULT_MIN_PUMP_PRESSURE_PSI,
) -> PumpStart | None:
    """Find the start of downhole injection in a telemetry series.

    The start is the earliest frame (by ``t_utc``; the lowest index on ties) with
    ``q_slurry_bpm > min_rate_bpm`` **and** ``p_treat_psi > min_pressure_psi``. Both bounds are
    strict. Frames with a missing treating pressure never qualify. Requiring pressure as well as
    rate skips surface line priming, which pumps at rate against ~0 psi (Stage 2, minutes 0–40)
    and would otherwise be mistaken for injection start.

    Args:
        frames: Telemetry frames, normally :attr:`FpaIngestResult.frames` in file order.
        min_rate_bpm: Rate threshold in bpm (``alignment.min_pump_rate_bpm``), finite and >= 0.
        min_pressure_psi: Treating-pressure threshold in psi
            (``alignment.min_pump_pressure_psi``), finite and >= 0.

    Returns:
        The qualifying :class:`PumpStart`, or ``None`` when no frame exceeds both thresholds (no
        injection in the series). The caller decides whether that is an error.

    Raises:
        ValueError: If a threshold is negative or not finite.
    """
    _check_non_negative("min_rate_bpm", min_rate_bpm)
    _check_non_negative("min_pressure_psi", min_pressure_psi)

    start: PumpStart | None = None
    for i, frame in enumerate(frames):
        p_treat_psi = frame.p_treat_psi
        if p_treat_psi is None:
            continue
        if not (frame.q_slurry_bpm > min_rate_bpm and p_treat_psi > min_pressure_psi):
            continue
        if start is None or frame.t_utc < start.t_utc:
            start = PumpStart(
                index=i,
                t_utc=frame.t_utc,
                p_treat_psi=p_treat_psi,
                q_slurry_bpm=frame.q_slurry_bpm,
            )
    return start


# ---- Located-event times ------------------------------------------------------------------------


def located_event_times(events: Iterable[SeismicEvent]) -> list[datetime]:
    """Origin times of the located events, the input the alignment check counts.

    Uses :func:`~shutin_core.filters.events_for_3d`: ``verified`` and ``low_confidence`` events
    with finite coordinates. Unlocated events and check shots are dropped.

    Args:
        events: Catalogue events, check shots included.

    Returns:
        A new list of tz-aware UTC origin times, in input order.
    """
    return [e.origin_utc for e in events_for_3d(events)]


# ---- Onset-lag measurement ----------------------------------------------------------------------


def _count_windows(
    sorted_times_utc: Sequence[datetime], start_utc: datetime, window: timedelta
) -> tuple[int, int]:
    """Counts in ``[start − W, start)`` and ``[start, start + W)`` over sorted UTC times."""
    i_pre = bisect_left(sorted_times_utc, start_utc - window)
    i_start = bisect_left(sorted_times_utc, start_utc)
    i_post = bisect_left(sorted_times_utc, start_utc + window)
    return i_start - i_pre, i_post - i_start


def _measure_sorted(
    pump_start_local: datetime,
    sorted_times_utc: Sequence[datetime],
    offset_h: float,
    window: timedelta,
    pre_start_ratio_max: float,
) -> AlignmentResult:
    start_utc = source_to_utc(pump_start_local, offset_h)
    n_pre, n_post = _count_windows(sorted_times_utc, start_utc, window)
    pre_start_ratio = n_pre / max(1, n_post)
    return AlignmentResult(
        offset_h=float(offset_h),
        n_pre_start_30min=n_pre,
        n_post_start_30min=n_post,
        pre_start_ratio=pre_start_ratio,
        passed=(n_post > 0) and (pre_start_ratio <= pre_start_ratio_max),
    )


def measure_onset_lag(
    pump_start_local: datetime,
    event_times_utc: Iterable[datetime],
    offset_h: float,
    *,
    window_minutes: float = DEFAULT_WINDOW_MINUTES,
    pre_start_ratio_max: float = DEFAULT_PRE_START_RATIO_MAX,
) -> AlignmentResult:
    """Measure seismicity onset around pump start for one candidate clock offset.

    Converts the pump start to UTC with ``source_to_utc(pump_start_local, offset_h)``, then counts
    located events in ``[start − W, start)`` (``n_pre``) and ``[start, start + W)`` (``n_post``),
    with ``W = window_minutes``. An event exactly at pump start counts as post-start.

    Args:
        pump_start_local: Naive source-clock reading of downhole pump start (see
            :meth:`PumpStart.t_local`).
        event_times_utc: Origin times of located events, tz-aware (any zone, compared as
            instants); see :func:`located_event_times`. Order does not matter.
        offset_h: Candidate source-clock timezone offset from UTC in hours (``-5.0`` = UTC−5),
            finite and within ±24 h.
        window_minutes: Window length ``W`` in minutes, finite and > 0
            (``alignment.window_minutes``).
        pre_start_ratio_max: Pass threshold on the ratio, finite and >= 0
            (``alignment.pre_start_ratio_max``).

    Returns:
        :class:`AlignmentResult` with ``offset_h``, ``n_pre_start_30min = n_pre``,
        ``n_post_start_30min = n_post``, ``pre_start_ratio = n_pre / max(1, n_post)`` and
        ``passed = (n_post > 0) and (pre_start_ratio <= pre_start_ratio_max)``.

    Raises:
        ValueError: If ``pump_start_local`` is timezone-aware, an event time is naive,
            ``offset_h`` is not a finite offset within ±24 h, or a setting is out of range.
    """
    _check_window(window_minutes)
    _check_non_negative("pre_start_ratio_max", pre_start_ratio_max)
    return _measure_sorted(
        pump_start_local,
        _sorted_utc(event_times_utc),
        offset_h,
        timedelta(minutes=window_minutes),
        pre_start_ratio_max,
    )


def scan_offsets(
    pump_start_local: datetime,
    event_times_utc: Iterable[datetime],
    candidates_h: Iterable[float],
    *,
    window_minutes: float = DEFAULT_WINDOW_MINUTES,
    pre_start_ratio_max: float = DEFAULT_PRE_START_RATIO_MAX,
) -> list[AlignmentResult]:
    """Run :func:`measure_onset_lag` for each candidate offset.

    The event times are validated and sorted once and shared by every candidate. Pick the winner
    with :func:`best_offset`.

    Args:
        pump_start_local: Naive source-clock reading of downhole pump start.
        event_times_utc: Origin times of located events, tz-aware.
        candidates_h: Candidate offsets in hours, e.g. :data:`DEFAULT_CANDIDATE_OFFSETS_H`.
        window_minutes: Window length in minutes, finite and > 0.
        pre_start_ratio_max: Pass threshold on the ratio, finite and >= 0.

    Returns:
        One :class:`AlignmentResult` per candidate, in candidate order (duplicates kept). Empty
        when there are no candidates.

    Raises:
        ValueError: As :func:`measure_onset_lag`, for any candidate.
    """
    _check_window(window_minutes)
    _check_non_negative("pre_start_ratio_max", pre_start_ratio_max)
    sorted_times_utc = _sorted_utc(event_times_utc)
    window = timedelta(minutes=window_minutes)
    return [
        _measure_sorted(pump_start_local, sorted_times_utc, offset_h, window, pre_start_ratio_max)
        for offset_h in candidates_h
    ]


def best_offset(results: Iterable[AlignmentResult]) -> AlignmentResult | None:
    """Pick the passing candidate that minimises the pre-start ratio.

    Ties on the ratio go to the larger ``n_post_start_30min`` (more evidence of onset), then to
    the earlier candidate in ``results``.

    Args:
        results: Output of :func:`scan_offsets`.

    Returns:
        The chosen :class:`AlignmentResult`, or ``None`` when no candidate passed.
    """
    passing = [(i, r) for i, r in enumerate(results) if r.passed]
    if not passing:
        return None
    _, chosen = min(
        passing, key=lambda ir: (ir[1].pre_start_ratio, -ir[1].n_post_start_30min, ir[0])
    )
    return chosen
