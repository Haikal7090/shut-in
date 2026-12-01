"""Unit tests for ``shutin_core.alerts.triggers_in_interval`` (``POST /alerts/detect``).

The Hypothesis test (tiling) is supplementary (tech.md rule 5; not a numbered design property).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from shutin_core.alerts import triggers_in_interval
from shutin_core.key_moments import compute_key_moments, level_changes
from shutin_core.schemas import (
    QualityTier,
    SeismicEvent,
    SlipAssessment,
    TelemetryFrame,
    TrafficLightConfig,
)
from shutin_core.traffic_light import TrafficLightIndex
from tests.strategies import mw

T0 = datetime(2022, 4, 21, 16, 0, tzinfo=timezone.utc)
CFG = TrafficLightConfig()  # training thresholds: yellow 0.5, red 1.0, 30 min window
MU = 0.6
FRACTION = 0.8


def _t(minute: float) -> datetime:
    return T0 + timedelta(minutes=minute)


def _event(
    minute: float, mw_value: float, quality: QualityTier = QualityTier.verified
) -> SeismicEvent:
    return SeismicEvent(
        origin_utc=_t(minute),
        x_ft=0.0,
        y_ft=0.0,
        depth_tvd_ft=8500.0,
        mw=mw_value,
        cluster_id="Cluster-1",
        quality=quality,
        error_ft=10.0,
        location_method="L2 msmx" if quality == QualityTier.verified else "Boot msmx",
    )


def _slip(ts_max: float, plane_id: str = "Fault-1") -> SlipAssessment:
    return SlipAssessment(
        plane_id=plane_id,
        scenario="literature",
        mu=MU,
        p_pore_psi=4000.0,
        ts_min=ts_max - 0.1,
        ts_mid=ts_max - 0.05,
        ts_max=ts_max,
        dcfs_psi=10.0,
        p_ref_psi=3500.0,
        inputs={},
        sources={},
    )


def _run(events, t_prev, t, prev_slips=None, curr_slips=None):
    index = TrafficLightIndex(events, CFG)
    return triggers_in_interval(
        index.level_at,
        level_changes(events, CFG),
        prev_slips,
        curr_slips,
        MU,
        FRACTION,
        3,
        t_prev,
        t,
    )


def test_reports_a_level_that_goes_up_and_back_down_inside_the_interval() -> None:
    events = [_event(5, 0.7)]  # yellow from minute 5 until it leaves the 30 min window at 35
    triggers = _run(events, _t(0), _t(60))
    summary = [(tr.kind, tr.t_utc, tr.detail["from_level"], tr.detail["to_level"]) for tr in triggers]
    assert summary == [
        ("tl_change", _t(5), "green", "yellow"),
        ("tl_change", _t(35), "yellow", "green"),
    ]
    assert triggers[0].detail["window_mw_max"] == 0.7
    assert "prev_window_mw_max" not in triggers[0].detail  # empty window before the event
    assert triggers[1].detail["prev_window_mw_max"] == 0.7
    assert "window_mw_max" not in triggers[1].detail  # drop to green: no triggering event


def test_detail_uses_the_state_just_before_the_change_and_flags_low_confidence() -> None:
    events = [_event(5, 0.6), _event(8, 0.8), _event(10, 1.2, QualityTier.low_confidence)]
    triggers = _run(events, _t(9), _t(11))
    assert len(triggers) == 1
    detail = triggers[0].detail
    assert (detail["from_level"], detail["to_level"]) == ("yellow", "red")
    assert detail["prev_window_mw_max"] == 0.8  # just before minute 10, not the 0.6 at minute 5
    assert detail["window_mw_max"] == 1.2
    assert detail["triggering_tier"] == "low_confidence"
    assert detail["low_confidence_trigger"] == "true"


def test_interval_is_half_open_and_slip_triggers_follow_at_t_utc() -> None:
    events = [_event(5, 0.7)]
    assert _run(events, _t(5), _t(20)) == []  # the change at t_prev belongs to the previous call
    assert _run(events, _t(5), _t(5)) == []
    triggers = _run(events, _t(0), _t(5), [_slip(0.40)], [_slip(0.50)])  # threshold 0.48
    assert [(tr.kind, tr.t_utc) for tr in triggers] == [
        ("tl_change", _t(5)),
        ("slip_threshold", _t(5)),
    ]
    assert triggers[1].detail["plane_id"] == "Fault-1"


def test_rejects_reversed_intervals_and_mismatched_changes() -> None:
    events = [_event(5, 0.7)]
    with pytest.raises(ValueError, match="must not be after"):
        _run(events, _t(10), _t(0))
    with pytest.raises(ValueError, match="disagrees with level_at"):
        triggers_in_interval(
            TrafficLightIndex([], CFG).level_at,  # always green
            level_changes(events, CFG),
            None,
            None,
            MU,
            FRACTION,
            3,
            _t(0),
            _t(60),
        )


def test_key_moments_accept_precomputed_level_changes() -> None:
    events = [_event(5, 0.7), _event(20, 1.1)]
    frames = [
        TelemetryFrame(
            t_utc=_t(0), p_treat_psi=None, p_line_psi=None, q_slurry_bpm=0.0, temp_f=None,
            v_inj_bbl=0.0,
        )
    ]
    changes = level_changes(events, CFG)
    assert compute_key_moments(frames, events, CFG, level_change_events=changes) == (
        compute_key_moments(frames, events, CFG)
    )


@given(
    events=st.lists(
        st.builds(
            _event,
            minute=st.integers(0, 240).map(float),
            mw_value=mw(-1.0, 2.0),
            quality=st.sampled_from([QualityTier.verified, QualityTier.low_confidence]),
        ),
        max_size=25,
    ),
    cuts=st.lists(st.integers(0, 300), max_size=6),
)
def test_consecutive_intervals_report_each_change_exactly_once(
    events: list[SeismicEvent], cuts: list[int]
) -> None:
    """Splitting (t0, t_end] into consecutive intervals yields the same triggers, in order."""
    t_start, t_end = _t(-1), _t(300)
    whole = _run(events, t_start, t_end)
    bounds = [t_start, *sorted(_t(c) for c in cuts), t_end]
    pieces = [tr for a, b in zip(bounds, bounds[1:]) for tr in _run(events, a, b)]
    assert pieces == whole
    assert [tr.t_utc for tr in whole] == [c.t_utc for c in level_changes(events, CFG)]
