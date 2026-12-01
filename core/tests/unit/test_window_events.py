"""Unit tests for ``shutin_core.seismic_stats.window_events``, the selection ``window_stats`` uses."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from shutin_core.schemas import QualityTier, SeismicEvent
from shutin_core.seismic_stats import window_events, window_stats

T0 = datetime(2022, 4, 21, 15, 0, tzinfo=timezone.utc)


def _event(minute: float, quality: QualityTier, mw: float | None = 0.1) -> SeismicEvent:
    located = quality not in (QualityTier.unlocated,)
    return SeismicEvent(
        origin_utc=T0 + timedelta(minutes=minute),
        x_ft=100.0 if located else None,
        y_ft=200.0 if located else None,
        depth_tvd_ft=8500.0 if located else None,
        mw=mw,
        cluster_id="1",
        quality=quality,
        error_ft=10.0,
        location_method=quality.value,
    )


EVENTS = [
    _event(5, QualityTier.verified),
    _event(0, QualityTier.low_confidence),  # out of input order on purpose
    _event(10, QualityTier.unlocated),
    _event(10, QualityTier.check_shot),
    _event(20, QualityTier.verified, mw=None),
    _event(30, QualityTier.verified),  # outside the window below
]
T_FROM = T0
T_TO = T0 + timedelta(minutes=20)


def test_closed_window_drops_check_shots_and_keeps_input_order() -> None:
    selected = window_events(EVENTS, T_FROM, T_TO)
    # Both window ends included; check shot and the event after t_to dropped; mw=None kept.
    assert selected == [EVENTS[0], EVENTS[1], EVENTS[2], EVENTS[4]]


@pytest.mark.parametrize(
    ("min_quality", "expected"),
    [
        (None, {0, 1, 2, 4}),
        (QualityTier.unlocated, {0, 1, 2, 4}),
        ("low_confidence", {0, 1, 4}),
        (QualityTier.verified, {0, 4}),
    ],
)
def test_quality_gate_keeps_the_tier_and_better(
    min_quality: QualityTier | str | None, expected: set[int]
) -> None:
    selected = window_events(EVENTS, T_FROM, T_TO, min_quality)  # type: ignore[arg-type]
    assert {EVENTS.index(e) for e in selected} == expected
    stats = window_stats(EVENTS, T_FROM, T_TO, min_quality, seed=0)  # type: ignore[arg-type]
    assert stats.count == len(selected)


def test_rejects_invalid_arguments() -> None:
    with pytest.raises(ValueError, match="must not be after"):
        window_events(EVENTS, T_TO, T_FROM)
    with pytest.raises(ValueError, match="timezone-aware"):
        window_events(EVENTS, T_FROM.replace(tzinfo=None), T_TO)
    with pytest.raises(ValueError, match="min_quality"):
        window_events(EVENTS, T_FROM, T_TO, QualityTier.check_shot)
