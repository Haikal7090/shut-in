"""Quality filters that enforce the catalogue exclusion rules (Requirement 2.4).

The GES catalogue is ingested whole, check shots included, so Requirement 2.5 can check the raw
row counts. Every consumer then selects its input through one of these filters instead of
re-implementing the rules:

* :func:`events_for_stats`: input to every seismic statistic (Mc, b-value, traffic light, counts).
  Drops ``check_shot`` events (``L2 Check``, Status 4), which are calibration shots, not
  earthquakes. Unlocated events stay in: they have a magnitude and count for statistics.
* :func:`events_for_3d`: input to the 3D event cloud. Drops ``unlocated`` and ``check_shot``
  events, and defensively drops any event whose ``x_ft``, ``y_ft`` or ``depth_tvd_ft`` is missing
  or non-finite, so nothing without a real position reaches the scene.
* :func:`verified_located`: input to PCA plane fitting. Keeps only ``verified`` (``L2 msmx``)
  events with a complete, finite location. Low-confidence (``Boot msmx``) locations are too
  uncertain to define fault geometry.

All functions are pure: they accept any iterable of :class:`SeismicEvent`, preserve input order,
never mutate the events, and return a new list.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from shutin_core.schemas import QualityTier, SeismicEvent

__all__ = [
    "events_for_3d",
    "events_for_stats",
    "verified_located",
]

# A tuple, so membership uses ``==`` and matches both enum members and their string values.
_EXCLUDED_FROM_3D: tuple[QualityTier, ...] = (QualityTier.unlocated, QualityTier.check_shot)


def _has_finite_location(event: SeismicEvent) -> bool:
    """True when X, Y and TVD are all present and finite."""
    coords_ft = (event.x_ft, event.y_ft, event.depth_tvd_ft)
    return all(c is not None and math.isfinite(c) for c in coords_ft)


def events_for_stats(events: Iterable[SeismicEvent]) -> list[SeismicEvent]:
    """Select the events that feed seismic statistics.

    Args:
        events: Catalogue events in any order, check shots included.

    Returns:
        A new list, in input order, with every ``check_shot`` event removed. Verified,
        low-confidence and unlocated events are kept; events with a missing ``mw`` are kept too,
        and each statistic decides how to treat them.
    """
    return [e for e in events if e.quality != QualityTier.check_shot]


def events_for_3d(events: Iterable[SeismicEvent]) -> list[SeismicEvent]:
    """Select the events that may be drawn in the 3D event cloud.

    Args:
        events: Catalogue events in any order.

    Returns:
        A new list, in input order, without ``unlocated`` or ``check_shot`` events and without
        any event lacking a finite ``x_ft``, ``y_ft`` and ``depth_tvd_ft``. Both ``verified`` and
        ``low_confidence`` events remain; the UI styles them differently.
    """
    return [
        e for e in events if e.quality not in _EXCLUDED_FROM_3D and _has_finite_location(e)
    ]


def verified_located(events: Iterable[SeismicEvent]) -> list[SeismicEvent]:
    """Select the events used for fault-plane fitting.

    Args:
        events: Catalogue events in any order.

    Returns:
        A new list, in input order, containing only ``verified`` events whose ``x_ft``,
        ``y_ft`` and ``depth_tvd_ft`` are all present and finite.
    """
    return [
        e for e in events if e.quality == QualityTier.verified and _has_finite_location(e)
    ]
