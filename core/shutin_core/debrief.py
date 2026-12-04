"""DEBRIEF: the annotated timeline of one stage (Requirement 12.1; P3).

:func:`build_timeline` turns a stage bundle's key moments and the stage's traffic-light level
changes into one time-ordered list of :class:`~shutin_core.schemas.TimelineEntry`.

* ``breakdown``, ``max_pressure``, ``shut_in`` and ``largest_event`` come from
  ``bundle.key_moments`` (:func:`~shutin_core.key_moments.compute_key_moments`), unchanged.
* ``tl_change`` entries come from ``level_changes`` (the full sweep the repository keeps), not
  from the bundle, so the timeline never depends on how the bundle was assembled. Their labels
  use the same wording as the scrubber markers and say "training thresholds".

A moment the data does not support is absent, never invented. Entries at the same instant list the
key moments (bundle order) before the ``tl_change`` entries (stable sort on time). Pure: no I/O, inputs are not mutated.
"""
from __future__ import annotations

from collections.abc import Iterable

from shutin_core.key_moments import _tl_label
from shutin_core.schemas import LevelChangeEvent, StageBundle, TimelineEntry

__all__ = ["build_timeline"]


def build_timeline(
    bundle: StageBundle, level_changes: Iterable[LevelChangeEvent]
) -> list[TimelineEntry]:
    """The annotated timeline of a stage, sorted by time.

    Args:
        bundle: The stage bundle; only its ``key_moments`` are used.
        level_changes: Traffic-light level changes of the stage, in any order.

    Returns:
        One entry per non-``tl_change`` key moment and one ``tl_change`` entry per level change.
    """
    entries = [
        TimelineEntry(t_utc=m.t_utc, kind=m.kind, label=m.label)
        for m in bundle.key_moments
        if m.kind != "tl_change"
    ]
    entries.extend(
        TimelineEntry(t_utc=c.t_utc, kind="tl_change", label=_tl_label(c))
        for c in sorted(level_changes, key=lambda c: c.t_utc)
    )
    entries.sort(key=lambda e: e.t_utc)
    return entries
