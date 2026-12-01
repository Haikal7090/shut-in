"""Replay index: the stage state at any UTC instant (Requirements 4.2, 4.6, 4.6a, 5.1).

The frontend owns the wall-clock timer and the replay speed. The core is time-agnostic and only
answers "what is the state at this UTC instant". :class:`ReplayIndex` sorts the telemetry and the
catalogue once, then answers each query with binary searches, so scrubbing stays far below the
200 ms budget of Requirement 4.4.

Design decisions:

* **Replay events.** The index keeps the events passed in minus check shots
  (:func:`~shutin_core.filters.events_for_stats`). Check shots (``L2 Check``, Status 4) are
  calibration shots, not earthquakes, so they never appear in the replay, in ``n_visible`` or in
  the traffic light (Requirement 2.4). Unlocated and low-confidence events stay in: they are real
  events and count for statistics. The index can therefore be built straight from the processed
  slice events, which include check shots. :attr:`ReplayIndex.events` exposes the kept events,
  sorted by origin time (stable for equal times).
* **Visible events** (Property 8). :meth:`ReplayIndex.visible_events` returns exactly the replay
  events with ``origin_utc <= t_utc``, in origin order. The set only grows as the clock advances.
  :meth:`ReplayIndex.visible_events_3d` applies the same rule to the located subset
  (:func:`~shutin_core.filters.events_for_3d`), the events the 3D cloud may draw.
* **Frame selection.** :meth:`ReplayIndex.state_at` uses the telemetry frame at or before
  ``t_utc`` (the last one when several frames share a timestamp). Three regimes:

  - ``first <= t_utc <= last``: the recorded frame itself, unchanged. Its ``t_utc`` is the sample
    time (at most one sample step before the query); ``ReplayState.t_utc`` holds the query time.
  - ``t_utc < first``: a synthesized pre-pump frame at the query time with the first frame's
    pressures and temperature, ``q_slurry_bpm = 0`` and ``v_inj_bbl = 0``.
  - ``t_utc > last`` (the ``.FPA`` recording stops 13–34 min after shut-in): a synthesized
    post-telemetry frame at the query time with ``q_slurry_bpm = 0``, ``p_treat_psi``,
    ``p_line_psi`` and ``temp_f`` set to ``None``, ``v_inj_bbl`` held at the last recorded
    cumulative volume, and ``post_telemetry = True`` (Requirement 4.6a, Property 9). Seismic
    state keeps being served, so the replay runs on for the 4 h of trailing seismicity
    (Requirement 4.6).
* **Traffic light.** Delegated to :class:`~shutin_core.traffic_light.TrafficLightIndex`: trailing
  window ``(t_utc - W, t_utc]`` over counting events (Requirement 5.1).
* **Recent events.** The replay events in the trailing window
  ``(t_utc - recent_window_minutes, t_utc]``, newest first, capped at ``recent_limit``.
  Defaults: :data:`RECENT_WINDOW_MINUTES` (10 min) and :data:`RECENT_LIMIT` (20), which keeps the
  ``/replay/state`` and ``get_replay_state`` payload small. They are always a prefix of
  ``reversed(visible_events(t_utc))``.

Everything here is pure: no I/O, no globals. Inputs are never mutated. Returned frames and events
are the stored model instances (the core shares models and never mutates them); treat them as
read-only.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Final

from shutin_core.filters import events_for_3d, events_for_stats
from shutin_core.schemas import (
    ReplayState,
    SeismicEvent,
    TelemetryFrame,
    TrafficLightConfig,
)
from shutin_core.traffic_light import TrafficLightIndex

__all__ = [
    "RECENT_LIMIT",
    "RECENT_WINDOW_MINUTES",
    "ReplayIndex",
]

RECENT_WINDOW_MINUTES: Final[float] = 10.0
"""Default trailing window (minutes) for ``ReplayState.recent_events``."""

RECENT_LIMIT: Final[int] = 20
"""Default maximum number of ``ReplayState.recent_events`` (newest first)."""


def _as_utc(t_utc: datetime) -> datetime:
    """Require a timezone-aware datetime and normalise it to UTC."""
    if t_utc.tzinfo is None or t_utc.utcoffset() is None:
        raise ValueError(f"t_utc must be timezone-aware, got naive {t_utc!r}")
    return t_utc.astimezone(timezone.utc)


class ReplayIndex:
    """Sorted telemetry and catalogue for fast replay-state queries.

    Construction is O(n log n); every query is a few binary searches plus the size of its output
    (the traffic light also scans the events inside its window). The index is immutable after
    construction.

    Args:
        frames: Telemetry frames of one stage in any order (sorted by ``t_utc`` here, stably).
            Must not be empty.
        events: Catalogue events of the same stage in any order, check shots included or not.
            Check shots are dropped; see the module docstring.
        tl_cfg: Traffic-light thresholds, window and low-confidence gate. ``None`` uses the
            schema defaults (training thresholds, not regulatory limits).
        recent_window_minutes: Trailing window for ``recent_events``; finite and > 0.
        recent_limit: Maximum number of ``recent_events``; >= 0.

    Raises:
        ValueError: ``frames`` is empty, ``tl_cfg`` is invalid, or a recent-events setting is out
            of range.
    """

    __slots__ = (
        "_events",
        "_events_3d",
        "_frame_times",
        "_frames",
        "_origins",
        "_origins_3d",
        "_recent_limit",
        "_recent_window",
        "_tl_index",
    )

    def __init__(
        self,
        frames: Iterable[TelemetryFrame],
        events: Iterable[SeismicEvent],
        tl_cfg: TrafficLightConfig | None = None,
        *,
        recent_window_minutes: float = RECENT_WINDOW_MINUTES,
        recent_limit: int = RECENT_LIMIT,
    ) -> None:
        ordered_frames = sorted(frames, key=lambda f: f.t_utc)
        if not ordered_frames:
            raise ValueError("ReplayIndex needs at least one telemetry frame")
        if not math.isfinite(recent_window_minutes) or recent_window_minutes <= 0.0:
            raise ValueError(
                f"recent_window_minutes must be a finite value > 0, got {recent_window_minutes!r}"
            )
        if isinstance(recent_limit, bool) or not isinstance(recent_limit, int) or recent_limit < 0:
            raise ValueError(f"recent_limit must be an int >= 0, got {recent_limit!r}")

        self._frames: tuple[TelemetryFrame, ...] = tuple(ordered_frames)
        self._frame_times: list[datetime] = [f.t_utc for f in ordered_frames]

        ordered_events = sorted(events_for_stats(events), key=lambda e: e.origin_utc)
        self._events: tuple[SeismicEvent, ...] = tuple(ordered_events)
        self._origins: list[datetime] = [e.origin_utc for e in ordered_events]

        # events_for_3d preserves order, so the located subset is sorted too.
        located = events_for_3d(ordered_events)
        self._events_3d: tuple[SeismicEvent, ...] = tuple(located)
        self._origins_3d: list[datetime] = [e.origin_utc for e in located]

        self._tl_index = TrafficLightIndex(
            ordered_events, tl_cfg if tl_cfg is not None else TrafficLightConfig()
        )
        self._recent_window = timedelta(minutes=recent_window_minutes)
        self._recent_limit = recent_limit

    # ---- Read-only views ------------------------------------------------------------------------

    @property
    def frames(self) -> tuple[TelemetryFrame, ...]:
        """Telemetry frames sorted by ``t_utc``."""
        return self._frames

    @property
    def events(self) -> tuple[SeismicEvent, ...]:
        """Replay events (check shots removed), sorted by ``origin_utc``."""
        return self._events

    @property
    def telemetry_start_utc(self) -> datetime:
        """Time of the first telemetry frame."""
        return self._frame_times[0]

    @property
    def telemetry_end_utc(self) -> datetime:
        """Time of the last telemetry frame; later clocks are post-telemetry."""
        return self._frame_times[-1]

    @property
    def tl_cfg(self) -> TrafficLightConfig:
        """A copy of the traffic-light config in use."""
        return self._tl_index.cfg

    # ---- Queries --------------------------------------------------------------------------------

    def visible_events(self, t_utc: datetime) -> list[SeismicEvent]:
        """Replay events with ``origin_utc <= t_utc``, in origin order (Requirement 4.2).

        Args:
            t_utc: Replay clock, timezone-aware.

        Returns:
            A new list: exactly the events of :attr:`events` whose origin is at or before
            ``t_utc``. For ``t1 <= t2`` the result at ``t1`` is a prefix of the result at ``t2``.

        Raises:
            ValueError: ``t_utc`` is naive.
        """
        hi = bisect_right(self._origins, _as_utc(t_utc))
        return list(self._events[:hi])

    def visible_events_3d(self, t_utc: datetime) -> list[SeismicEvent]:
        """Located replay events with ``origin_utc <= t_utc``: the 3D cloud at ``t_utc``.

        Same rule as :meth:`visible_events`, restricted to
        :func:`~shutin_core.filters.events_for_3d` (no unlocated events, no missing coordinates).
        Verified and low-confidence events both remain; the UI styles them differently.

        Raises:
            ValueError: ``t_utc`` is naive.
        """
        hi = bisect_right(self._origins_3d, _as_utc(t_utc))
        return list(self._events_3d[:hi])

    def state_at(self, t_utc: datetime) -> ReplayState:
        """Replay state at clock time ``t_utc`` (Requirements 4.2, 4.6, 4.6a, 5.1).

        Args:
            t_utc: Replay clock, timezone-aware. Any instant is valid: before, during or after
                the telemetry recording.

        Returns:
            A :class:`ReplayState` with ``t_utc`` = the query time, the frame chosen as described
            in the module docstring, the traffic-light state over its trailing window, the recent
            events (newest first), ``n_visible = len(visible_events(t_utc))`` and
            ``post_telemetry`` copied from the frame.

        Raises:
            ValueError: ``t_utc`` is naive.
        """
        t = _as_utc(t_utc)
        frame = self._frame_at(t)
        hi = bisect_right(self._origins, t)
        lo = max(bisect_right(self._origins, t - self._recent_window), hi - self._recent_limit)
        recent = list(reversed(self._events[lo:hi]))
        return ReplayState(
            t_utc=t,
            frame=frame,
            traffic_light=self._tl_index.level_at(t),
            recent_events=recent,
            n_visible=hi,
            post_telemetry=frame.post_telemetry,
        )

    # ---- Internals ------------------------------------------------------------------------------

    def _frame_at(self, t: datetime) -> TelemetryFrame:
        """Recorded frame at or before ``t``, or a synthesized pre-pump / post-telemetry frame."""
        if t > self._frame_times[-1]:
            last = self._frames[-1]
            return TelemetryFrame(
                t_utc=t,
                p_treat_psi=None,
                p_line_psi=None,
                q_slurry_bpm=0.0,
                temp_f=None,
                v_inj_bbl=last.v_inj_bbl,
                post_telemetry=True,
            )
        i = bisect_right(self._frame_times, t) - 1
        if i < 0:
            first = self._frames[0]
            return TelemetryFrame(
                t_utc=t,
                p_treat_psi=first.p_treat_psi,
                p_line_psi=first.p_line_psi,
                q_slurry_bpm=0.0,
                temp_f=first.temp_f,
                v_inj_bbl=0.0,
                post_telemetry=False,
            )
        return self._frames[i]
