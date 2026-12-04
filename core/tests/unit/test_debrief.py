"""Tests for :mod:`shutin_core.debrief` (Requirement 12.1)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from shutin_core.debrief import build_timeline
from shutin_core.schemas import (
    KeyMoment,
    LevelChangeEvent,
    StageBundle,
    TrafficLightConfig,
    TrafficLightLevel,
)

T0 = datetime(2022, 4, 21, 12, 0, tzinfo=UTC)
CFG = TrafficLightConfig(
    yellow_mw=0.5, red_mw=1.0, window_minutes=30.0, include_low_confidence=True
)


def _bundle(moments: list[KeyMoment]) -> StageBundle:
    return StageBundle(
        stage=3,
        t_start_utc=T0,
        t_end_utc=T0 + timedelta(hours=10),
        t_demo_start_utc=T0,
        last_recorded_shutin_p_psi=None,
        telemetry=[],
        events_3d=[],
        key_moments=moments,
        fault_planes=[],
        well_trajectory=[],
        trajectory_source="check_shot_fallback",
    )


def _change(minutes: float, frm: TrafficLightLevel, to: TrafficLightLevel) -> LevelChangeEvent:
    return LevelChangeEvent(
        t_utc=T0 + timedelta(minutes=minutes),
        from_level=frm,
        to_level=to,
        triggering_event_utc=None,
        triggering_tier=None,
        thresholds=CFG,
    )


G, Y, R = TrafficLightLevel.green, TrafficLightLevel.yellow, TrafficLightLevel.red


def test_timeline_merges_moments_and_level_changes_in_time_order() -> None:
    moments = [
        KeyMoment(t_utc=T0 + timedelta(minutes=10), kind="breakdown", label="Breakdown"),
        KeyMoment(t_utc=T0 + timedelta(minutes=60), kind="shut_in", label="Shut-in"),
        # a tl_change in the bundle is ignored: level_changes is the source
        KeyMoment(t_utc=T0 + timedelta(minutes=5), kind="tl_change", label="stale"),
    ]
    entries = build_timeline(_bundle(moments), [_change(120, Y, R), _change(90, G, Y)])
    assert [e.kind for e in entries] == ["breakdown", "shut_in", "tl_change", "tl_change"]
    assert [e.t_utc for e in entries] == sorted(e.t_utc for e in entries)
    assert entries[2].label == "Traffic light green \u2192 yellow (training thresholds)"
    assert all(e.label != "stale" for e in entries)


def test_timeline_empty_without_moments_or_changes() -> None:
    assert build_timeline(_bundle([]), []) == []


def test_key_moments_come_before_level_changes_at_the_same_instant() -> None:
    t = T0 + timedelta(minutes=30)
    moments = [KeyMoment(t_utc=t, kind="largest_event", label="Largest event")]
    entries = build_timeline(_bundle(moments), [_change(30, Y, R)])
    assert [e.kind for e in entries] == ["largest_event", "tl_change"]


@given(
    st.lists(st.integers(0, 10_000), max_size=12),
    st.lists(st.integers(0, 10_000), max_size=12),
)
def test_timeline_is_sorted_and_complete(moment_min: list[int], change_min: list[int]) -> None:
    """Every key moment (but tl_change) and every level change appears once, sorted by time."""
    moments = [
        KeyMoment(t_utc=T0 + timedelta(minutes=m), kind="max_pressure", label=f"m{i}")
        for i, m in enumerate(moment_min)
    ]
    changes = [_change(m, G, Y) for m in change_min]
    entries = build_timeline(_bundle(moments), changes)
    assert len(entries) == len(moments) + len(changes)
    assert [e.t_utc for e in entries] == sorted(e.t_utc for e in entries)
    assert sum(e.kind == "tl_change" for e in entries) == len(changes)
