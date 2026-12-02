"""Unit tests for ``shutin_core.forecast`` (P2 FORECAST what-if).

These are example/edge-case tests. The named property tests (monotonicity, defining relations and
Omori recovery) are tasks 26.2 and 26.3 and live under ``core/tests/properties/``.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from shutin_core.forecast import (
    OmoriFit,
    expected_n_ge_m,
    fit_omori,
    forecast,
    prob_m_ge,
    seismogenic_index,
)
from shutin_core.schemas import QualityTier, SeismicEvent, TelemetryFrame
from shutin_core.units import bbl_to_m3

T0 = datetime(2022, 4, 21, 13, 0, tzinfo=timezone.utc)


def _event(minute: float, mw: float | None) -> SeismicEvent:
    return SeismicEvent(
        origin_utc=T0 + timedelta(minutes=minute),
        x_ft=100.0,
        y_ft=200.0,
        depth_tvd_ft=8500.0,
        mw=mw,
        cluster_id="1",
        quality=QualityTier.verified,
        error_ft=10.0,
        location_method="L2 msmx",
    )


def _frame(minute: float, q_bpm: float, v_inj_bbl: float) -> TelemetryFrame:
    return TelemetryFrame(
        t_utc=T0 + timedelta(minutes=minute),
        p_treat_psi=5000.0 if q_bpm > 0 else 2000.0,
        p_line_psi=None,
        q_slurry_bpm=q_bpm,
        temp_f=None,
        v_inj_bbl=v_inj_bbl,
    )


def _pumping_frames(rate_bpm: float = 30.0, pump_min: int = 60) -> tuple[list[TelemetryFrame], datetime]:
    """1-min frames: pumping ``pump_min`` minutes then five stopped frames. Returns (frames, shut_in)."""
    frames: list[TelemetryFrame] = []
    v = 0.0
    for minute in range(pump_min + 1):
        v = rate_bpm * minute
        frames.append(_frame(minute, rate_bpm, v))
    for minute in range(pump_min + 1, pump_min + 6):
        frames.append(_frame(minute, 0.0, v))
    shut_in = T0 + timedelta(minutes=pump_min + 1)  # first stopped frame
    return frames, shut_in


def _pause_resume_frames() -> tuple[list[TelemetryFrame], datetime, datetime]:
    """1-min frames: pump 0–30 min, pumps off 31–40 (a mid-job pause), pump 41–90, off 91–95.

    Returns ``(frames, pause_start, final_stop)``, the first stopped frame of each stop.
    """
    frames: list[TelemetryFrame] = []
    v = 0.0
    for minute in range(96):
        pumping = minute <= 30 or 41 <= minute <= 90
        if pumping and minute > 0:
            v += 30.0
        frames.append(_frame(minute, 30.0 if pumping else 0.0, v))
    return frames, T0 + timedelta(minutes=31), T0 + timedelta(minutes=91)


def _until(frames: list[TelemetryFrame], t_utc: datetime) -> list[TelemetryFrame]:
    return [f for f in frames if f.t_utc <= t_utc]


def _seismic_events(seed: int = 7, n: int = 500) -> list[SeismicEvent]:
    """Pre-shut-in events with Gutenberg–Richter-like magnitudes spread over the pumping window."""
    rng = np.random.default_rng(seed)
    mags = -0.5 + rng.exponential(scale=0.35, size=n)
    minutes = rng.uniform(1.0, 59.0, size=n)
    return [_event(float(mn), round(float(m), 2)) for mn, m in zip(minutes, mags)]


def _post_shut_in_events(shut_in: datetime) -> list[SeismicEvent]:
    """Decaying post-shut-in events over ~2 h, non-empty in the first twelve 10-min bins."""
    per_bin = [8, 6, 5, 4, 3, 3, 2, 2, 2, 2, 1, 1]
    base_min = (shut_in - T0).total_seconds() / 60.0
    events: list[SeismicEvent] = []
    for bin_index, count in enumerate(per_bin):
        for k in range(count):
            minute = base_min + bin_index * 10.0 + (k + 1) * (9.0 / (count + 1))
            events.append(_event(minute, 0.3))
    return events


# ---- Pure formulas ------------------------------------------------------------------------------


def test_seismogenic_index_matches_formula() -> None:
    sigma = seismogenic_index(n_ge_m=100.0, v_inj_bbl=1800.0, b=1.0, m=0.0)
    expected = math.log10(100.0) - math.log10(bbl_to_m3(1800.0)) + 1.0 * 0.0
    assert sigma == pytest.approx(expected)


def test_expected_count_inverts_the_index_at_the_fit_point() -> None:
    # With V_add = V_inj and m = M used to fit Σ, the G–R count returns N(≥M).
    n_ge_m, v_inj_bbl, b, m = 80.0, 1500.0, 0.9, 0.1
    sigma = seismogenic_index(n_ge_m, v_inj_bbl, b, m)
    assert expected_n_ge_m(sigma, b, v_inj_bbl, m) == pytest.approx(n_ge_m)


def test_expected_count_monotonic_in_volume_and_magnitude() -> None:
    sigma, b = -2.0, 1.1
    assert expected_n_ge_m(sigma, b, 100.0, 0.5) <= expected_n_ge_m(sigma, b, 200.0, 0.5)
    assert expected_n_ge_m(sigma, b, 100.0, 1.0) <= expected_n_ge_m(sigma, b, 100.0, 0.5)
    assert expected_n_ge_m(sigma, b, 0.0, 0.5) == 0.0


def test_prob_m_ge_range_and_monotonic() -> None:
    assert prob_m_ge(0.0) == 0.0
    assert 0.0 < prob_m_ge(0.5) < prob_m_ge(5.0) < 1.0


def test_invalid_formula_inputs_raise() -> None:
    with pytest.raises(ValueError):
        seismogenic_index(0.0, 1800.0, 1.0, 0.0)  # N < 1
    with pytest.raises(ValueError):
        seismogenic_index(10.0, 0.0, 1.0, 0.0)  # V <= 0
    with pytest.raises(ValueError):
        expected_n_ge_m(-2.0, 0.0, 100.0, 0.5)  # b <= 0
    with pytest.raises(ValueError):
        prob_m_ge(-1.0)


# ---- Omori fit ----------------------------------------------------------------------------------


def test_fit_omori_recovers_parameters_from_clean_rates() -> None:
    k_true, c_true, p_true = 20.0, 0.5, 1.2
    t = np.linspace(0.05, 5.0, 40)
    rate = k_true / (c_true + t) ** p_true
    fit = fit_omori(t, rate)
    assert fit is not None
    assert fit.k == pytest.approx(k_true, rel=0.02)
    assert fit.c == pytest.approx(c_true, rel=0.05)
    assert fit.p == pytest.approx(p_true, rel=0.02)


def test_fit_omori_returns_none_on_too_few_bins() -> None:
    assert fit_omori([0.1, 0.2, 0.3], [5.0, 4.0, 3.0]) is None


def test_fit_omori_rejects_mismatched_arrays() -> None:
    with pytest.raises(ValueError):
        fit_omori([0.1, 0.2], [1.0])


# ---- forecast orchestration ---------------------------------------------------------------------


def test_forecast_ok_is_internally_consistent_and_finite() -> None:
    frames, shut_in = _pumping_frames()
    events = _seismic_events() + _post_shut_in_events(shut_in)
    t_utc = shut_in + timedelta(hours=2)

    result = forecast(
        events, frames, v_add_bbl=500.0, rate_bpm=30.0, m_values=[0.0, 0.5, 1.0, 1.5],
        t_utc=t_utc, stage=3,
    )

    assert result.status == "ok"
    assert result.sigma is not None and math.isfinite(result.sigma)
    assert result.b is not None and 0.3 <= result.b <= 3.0
    assert result.mc is not None and result.n_ge_mc is not None
    # Σ is the one implied by the reported count, b, Mc and injected volume.
    assert result.sigma == pytest.approx(
        seismogenic_index(result.n_ge_mc, result.v_inj_bbl_to_clock, result.b, result.mc)
    )
    assert result.v_inj_bbl_to_clock == pytest.approx(1800.0)
    assert result.duration_min == pytest.approx(500.0 / 30.0)

    # Rows: sorted by m, each the G–R count and Poisson probability, all finite and non-increasing.
    assert [row.m for row in result.rows] == [0.0, 0.5, 1.0, 1.5]
    for row in result.rows:
        assert row.expected_n_ge_m == pytest.approx(
            expected_n_ge_m(result.sigma, result.b, result.v_add_bbl, row.m)
        )
        assert row.prob_m_ge == pytest.approx(prob_m_ge(row.expected_n_ge_m))
        assert 0.0 <= row.prob_m_ge <= 1.0  # 1 - exp(-N) saturates to 1.0 for large N in float64
    counts = [row.expected_n_ge_m for row in result.rows]
    assert counts == sorted(counts, reverse=True)

    # Omori fitted after shut-in, everything finite.
    assert result.omori_status == "ok"
    assert result.omori_params is not None
    assert result.omori_rate_now_per_h is not None and math.isfinite(result.omori_rate_now_per_h)
    assert result.omori_expected_remaining is not None
    assert result.omori_expected_remaining >= 0.0
    assert result.omori_horizon_h == pytest.approx(24.0)
    assert result.omori_curve and all(math.isfinite(p.rate_per_h) for p in result.omori_curve)


def test_forecast_filters_strictly_to_the_clock() -> None:
    frames, shut_in = _pumping_frames()
    events = _seismic_events() + _post_shut_in_events(shut_in)
    t_utc = shut_in + timedelta(hours=2)

    # Add future events and future frames that must be ignored.
    future_events = [_event((t_utc - T0).total_seconds() / 60.0 + 30.0 * k, 2.0) for k in range(1, 20)]
    future_frames = [_frame(10_000 + k, 0.0, 9_999.0) for k in range(5)]

    full = forecast(
        events + future_events, frames + future_frames,
        v_add_bbl=500.0, rate_bpm=30.0, m_values=[0.0, 1.0], t_utc=t_utc,
    )
    pre_only = forecast(
        events, frames, v_add_bbl=500.0, rate_bpm=30.0, m_values=[0.0, 1.0], t_utc=t_utc,
    )

    assert full.status == pre_only.status == "ok"
    assert full.sigma == pytest.approx(pre_only.sigma)
    assert full.b == pytest.approx(pre_only.b)
    assert full.n_ge_mc == pre_only.n_ge_mc
    assert full.v_inj_bbl_to_clock == pytest.approx(pre_only.v_inj_bbl_to_clock)
    assert [r.expected_n_ge_m for r in full.rows] == pytest.approx(
        [r.expected_n_ge_m for r in pre_only.rows]
    )


@pytest.mark.parametrize("clock_min", [20.0, 35.0, 60.0, 93.0, 95.0, 91.0 + 120.0])
def test_frames_after_the_clock_never_change_the_result(clock_min: float) -> None:
    # Pause-resume series: the clocks cover pumping, the mid-job pause, resumed pumping, just
    # after the final stop, the last frame and past the end of the recording.
    frames, _, final_stop = _pause_resume_frames()
    events = _seismic_events() + _post_shut_in_events(final_stop)
    t_utc = T0 + timedelta(minutes=clock_min)

    whole = forecast(events, frames, 500.0, 30.0, [0.0, 1.0], t_utc=t_utc)
    causal = forecast(events, _until(frames, t_utc), 500.0, 30.0, [0.0, 1.0], t_utc=t_utc)

    assert whole.model_dump() == causal.model_dump()


def test_post_clock_shut_in_is_not_seen() -> None:
    # The only shut-in (minute 61) lies after the clock: whole stage == clock-filtered frames.
    frames, shut_in = _pumping_frames()
    t_utc = T0 + timedelta(minutes=40)
    events = _seismic_events() + _post_shut_in_events(shut_in)

    whole = forecast(events, frames, 100.0, 20.0, [0.0], t_utc=t_utc)
    causal = forecast(events, _until(frames, t_utc), 100.0, 20.0, [0.0], t_utc=t_utc)

    assert whole.model_dump() == causal.model_dump()
    assert whole.omori_status == "no_shut_in_yet" and whole.shut_in_utc is None


def test_pump_pause_resume_uses_only_the_shut_in_known_at_the_clock() -> None:
    frames, pause_start, final_stop = _pause_resume_frames()
    events = _seismic_events() + _post_shut_in_events(final_stop)

    # During the pause the pumps are off: the pause is the shut-in known at that clock.
    in_pause = forecast(events, frames, 500.0, 30.0, [0.0], t_utc=T0 + timedelta(minutes=35))
    assert in_pause.omori_status == "insufficient_data"
    assert in_pause.shut_in_utc == pause_start

    # Pumping resumed: no shut-in yet, even though the clock-filtered frames hold the pause.
    resumed_clock = T0 + timedelta(minutes=60)
    for frame_set in (frames, _until(frames, resumed_clock)):
        resumed = forecast(events, frame_set, 500.0, 30.0, [0.0], t_utc=resumed_clock)
        assert resumed.omori_status == "no_shut_in_yet"
        assert resumed.shut_in_utc is None and resumed.omori_t_now_h is None
        assert resumed.omori_params is None and resumed.omori_curve == []

    # After the final stop (and past the last frame), shut-in is the final stop.
    after = forecast(events, frames, 500.0, 30.0, [0.0], t_utc=final_stop + timedelta(hours=2))
    assert after.omori_status == "ok"
    assert after.shut_in_utc == final_stop


def test_shut_in_utc_and_omori_t_now_h_are_consistent() -> None:
    frames, shut_in = _pumping_frames()
    events = _seismic_events() + _post_shut_in_events(shut_in)
    t_utc = shut_in + timedelta(hours=2)

    result = forecast(events, frames, 500.0, 30.0, [0.0], t_utc=t_utc)

    assert result.omori_status == "ok" and result.omori_params is not None
    assert result.shut_in_utc == shut_in
    assert result.omori_t_now_h == pytest.approx(2.0)
    assert result.omori_t_now_h == pytest.approx(
        (result.t_utc - result.shut_in_utc).total_seconds() / 3600.0
    )
    # "Now" lies on the curve's time axis, and the reported rate is the curve at "now".
    times = [point.t_h_since_shut_in for point in result.omori_curve]
    assert times[0] <= result.omori_t_now_h <= times[-1]
    fit = OmoriFit(**result.omori_params)
    assert result.omori_rate_now_per_h == pytest.approx(fit.rate_at(result.omori_t_now_h))

    # Shut-in passed but too little to fit: the shut-in is reported, "now" is not.
    thin = forecast(events, frames, 500.0, 30.0, [0.0], t_utc=shut_in + timedelta(minutes=5))
    assert thin.omori_status == "insufficient_data"
    assert thin.shut_in_utc == shut_in and thin.omori_t_now_h is None

    # Clock exactly at the shut-in frame: nothing after shut-in yet, so neither field is set.
    at = forecast(events, frames, 500.0, 30.0, [0.0], t_utc=shut_in)
    assert at.omori_status == "no_shut_in_yet"
    assert at.shut_in_utc is None and at.omori_t_now_h is None


def test_forecast_insufficient_events_is_clean() -> None:
    frames, _ = _pumping_frames()
    events = [_event(5.0, 0.2), _event(10.0, 0.4)]  # far below the b-value minimum
    result = forecast(
        events, frames, v_add_bbl=500.0, rate_bpm=30.0, m_values=[0.0, 1.0],
        t_utc=T0 + timedelta(minutes=30),
    )
    assert result.status == "insufficient_events"
    assert result.sigma is None and result.b is None
    assert result.rows == []
    # No NaN / inf anywhere that matters.
    assert result.omori_status in ("no_shut_in_yet", "insufficient_data")
    assert result.omori_params is None


def test_forecast_before_shut_in_has_no_omori() -> None:
    frames, shut_in = _pumping_frames()
    events = _seismic_events()
    result = forecast(
        events, frames, v_add_bbl=100.0, rate_bpm=20.0, m_values=[0.0],
        t_utc=T0 + timedelta(minutes=40),  # still pumping
    )
    assert result.omori_status == "no_shut_in_yet"
    assert result.omori_params is None
    assert result.omori_curve == []


def test_forecast_rejects_invalid_inputs() -> None:
    frames, _ = _pumping_frames()
    events = _seismic_events()
    t_utc = T0 + timedelta(minutes=40)
    with pytest.raises(ValueError):
        forecast(events, frames, 500.0, 0.0, [0.0], t_utc=t_utc)  # rate out of (0, 120]
    with pytest.raises(ValueError):
        forecast(events, frames, -1.0, 30.0, [0.0], t_utc=t_utc)  # negative volume
    with pytest.raises(ValueError):
        forecast(events, frames, 500.0, 30.0, [9.0], t_utc=t_utc)  # m out of [-3, 4]
    with pytest.raises(ValueError):
        forecast(events, frames, 500.0, 30.0, [], t_utc=t_utc)  # no magnitudes
    with pytest.raises(ValueError):
        forecast(events, frames, 500.0, 30.0, [0.0], t_utc=t_utc.replace(tzinfo=None))  # naive
