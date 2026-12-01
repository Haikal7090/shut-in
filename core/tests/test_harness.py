"""Self-checks for the shared test harness: Hypothesis profile, ``data`` marker, strategies."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests import strategies as S

PRIMITIVES = {
    "mw": (S.mw, S.MW_RANGE),
    "pressure_psi": (S.pressure_psi, S.PRESSURE_PSI_RANGE),
    "rate_bpm": (S.rate_bpm, S.RATE_BPM_RANGE),
    "depth_tvd_ft": (S.depth_tvd_ft, S.DEPTH_TVD_FT_RANGE),
    "b_value": (S.b_value, S.B_VALUE_RANGE),
    "mu": (S.mu, S.MU_RANGE),
    "strike_deg": (S.strike_deg, S.STRIKE_DEG_RANGE),
    "dip_deg": (S.dip_deg, S.DIP_DEG_RANGE),
}


def test_shutin_profile_runs_at_least_100_examples() -> None:
    assert settings.get_profile("shutin").max_examples >= 100


def test_data_marker_is_registered(pytestconfig: pytest.Config) -> None:
    assert any(line.startswith("data:") for line in pytestconfig.getini("markers"))


@pytest.mark.data
def test_data_marked_tests_run_only_when_slices_exist(processed_data_dir: Path) -> None:
    assert any(processed_data_dir.glob("stage*/manifest.json"))


@pytest.mark.parametrize("name", sorted(PRIMITIVES))
@given(data=st.data())
def test_primitives_stay_within_valid_range(name: str, data: st.DataObject) -> None:
    factory, (lo, hi) = PRIMITIVES[name]
    value = data.draw(factory())
    assert math.isfinite(value)
    assert lo <= value <= hi
    if name == "strike_deg":
        assert value < 360.0


@pytest.mark.parametrize("name", sorted(PRIMITIVES))
def test_sub_range_outside_valid_range_is_rejected(name: str) -> None:
    factory, (lo, hi) = PRIMITIVES[name]
    with pytest.raises(ValueError):
        factory(lo - 1.0, hi)
    with pytest.raises(ValueError):
        factory(lo, hi + 1.0)
    with pytest.raises(ValueError):
        factory(hi, lo)


@given(value=S.dip_deg(15.0, 80.0))
def test_sub_range_narrows_the_strategy(value: float) -> None:
    assert 15.0 <= value <= 80.0
