"""Property 18: slip tendency follows the formula, is an ordered band, and rises with pore pressure.

**Validates: Requirements 8.2a, 8.3, 8.4**

The test recomputes the slip-tendency band independently of ``shutin_core.geomech.slip``. It
resolves the stress on the plane in the principal frame, ``σn = Σ S_i l_i²`` and
``t = Σ S_i l_i e_i`` with direction cosines ``l_i = n·e_i``, and builds the SHmax grid itself.
``assess_slip`` builds the full tensor and multiplies it by the normal instead, so the two paths
only agree when both follow the documented convention.

Generator choice (no filtering): ``σn`` is a weighted mean of the principal stresses with weights
``l_i²`` that sum to 1, so ``σn >= min(S_i)``. With the committed config the smallest principal
stress is the selected ``Shmin·z``: ``Shmin <= Sv`` in both scenarios, and every SHmax grid value
is ``>= Shmin`` because the grid's lower bound is clamped at ``Shmin``. Drawing
``p = f·Shmin·z`` with ``0 <= f < 0.99`` therefore keeps ``σn' = σn − p >= 0.01·Shmin·z > 0`` at
every grid point for every orientation.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from shutin_core.config import read_yaml
from shutin_core.geomech.pressure import hydrostatic_pore_pressure_psi
from shutin_core.geomech.slip import N_SHMAX_GRID, assess_slip
from shutin_core.geomech.stress import load_stress_state
from shutin_core.schemas import FaultPlane, ShminScenario, SlipAssessment
from tests.strategies import depth_tvd_ft, dip_deg, mu, strike_deg

REPO_ROOT = Path(__file__).resolve().parents[3]
STRESS = load_stress_state(read_yaml(REPO_ROOT / "config" / "stress_state.yaml"))

SHMIN_GRADIENT_PSI_PER_FT: dict[str, float] = {
    "literature": STRESS.shmin_literature.psi_per_ft,
    "isip_upper_bound": STRESS.shmin_isip_upper_bound.psi_per_ft,
}
SHMIN_SOURCE_KEY: dict[str, str] = {
    "literature": STRESS.shmin_literature.source,
    "isip_upper_bound": STRESS.shmin_isip_upper_bound.source,
}

F_MAX = 0.99
"""Largest pressure fraction of ``Shmin·z`` (exclusive); keeps ``σn' >= 1 %`` of ``Shmin·z``."""

DEPTH_MIN_FT = 1_000.0
DEPTH_MAX_FT = 12_000.0

# Slip tendency is dimensionless. Rounding in τ and σn' is a few ulps of the largest stress
# (|t| <= Sv·z) divided by σn' >= 0.01·Shmin·z, i.e. about 150·eps, well below TS_ABS.
TS_REL = 1e-9
TS_ABS = 1e-12
PSI_REL = 1e-9
PSI_ABS = 1e-6
MONOTONE_TOL = 1e-12

# Keys that `assess_slip` must report in `inputs` (Requirement 8.3: "the inputs used").
REQUIRED_INPUTS = frozenset(
    {
        "depth_tvd_ft",
        "sv_gradient_psi_per_ft",
        "sv_psi",
        "shmin_gradient_psi_per_ft",
        "shmin_psi",
        "shmax_range_min_psi_per_ft",
        "shmax_range_max_psi_per_ft",
        "shmax_min_psi",
        "shmax_max_psi",
        "shmax_grid_n",
        "shmax_azimuth_deg",
        "p_pore_psi",
        "p_ref_psi",
        "mu",
        "shmax_mid_psi",
        "sigma_n_at_shmax_mid_psi",
        "tau_at_shmax_mid_psi",
        "sigma_n_eff_min_psi",
    }
)


# ---- Independent oracle -------------------------------------------------------------------------


def _upward_normal(strike: float, dip: float) -> tuple[float, float, float]:
    """Upward unit normal (East, North, Down) of a right-hand-rule strike/dip plane."""
    s = math.radians(strike)
    d = math.radians(dip)
    return (math.sin(d) * math.cos(s), -math.sin(d) * math.sin(s), -math.cos(d))


@dataclass(frozen=True)
class _Resolved:
    """Expected stresses on a plane at each SHmax grid point (psi)."""

    sv_psi: float
    shmin_psi: float
    shmax_grid_psi: npt.NDArray[np.float64]
    sigma_n_psi: npt.NDArray[np.float64]
    tau_psi: npt.NDArray[np.float64]


def _resolve(plane: FaultPlane, scenario: str) -> _Resolved:
    """Resolve the principal stresses on ``plane`` over the effective SHmax range."""
    z = plane.centroid_ft[2]
    n = np.asarray(plane.normal, dtype=float)
    n = n / np.linalg.norm(n)

    theta = math.radians(STRESS.shmax_azimuth_deg)
    e_shmax = np.array([math.sin(theta), math.cos(theta), 0.0])
    e_shmin = np.array([math.cos(theta), -math.sin(theta), 0.0])
    e_sv = np.array([0.0, 0.0, 1.0])

    shmin_g = SHMIN_GRADIENT_PSI_PER_FT[scenario]
    range_min_g, range_max_g = STRESS.shmax_range_psi_per_ft
    lo_g = max(shmin_g, range_min_g)
    hi_g = max(shmin_g, range_max_g)
    n_grid = N_SHMAX_GRID
    grid_psi = np.array([(lo_g + k * (hi_g - lo_g) / (n_grid - 1)) * z for k in range(n_grid)])

    sv_psi = STRESS.sv.psi_per_ft * z
    shmin_psi = shmin_g * z
    l_shmax = float(n @ e_shmax)
    l_shmin = float(n @ e_shmin)
    l_sv = float(n @ e_sv)

    sigma_n = np.empty(n_grid)
    tau = np.empty(n_grid)
    for k, shmax_psi in enumerate(grid_psi):
        sigma_n[k] = shmax_psi * l_shmax**2 + shmin_psi * l_shmin**2 + sv_psi * l_sv**2
        traction = (
            shmax_psi * l_shmax * e_shmax + shmin_psi * l_shmin * e_shmin + sv_psi * l_sv * e_sv
        )
        tau[k] = float(np.linalg.norm(traction - sigma_n[k] * n))
    return _Resolved(sv_psi, shmin_psi, grid_psi, sigma_n, tau)


# ---- Strategies ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Case:
    plane: FaultPlane
    scenario: ShminScenario
    mu: float
    f_low: float
    f_high: float


@st.composite
def slip_cases(draw: st.DrawFn) -> _Case:
    """A fitted plane at depth, a σhmin scenario, μ, and two ordered pressure fractions."""
    strike = draw(strike_deg())
    dip = draw(dip_deg())
    depth = draw(depth_tvd_ft(DEPTH_MIN_FT, DEPTH_MAX_FT))
    x_ft = draw(st.floats(-5_000.0, 5_000.0, allow_nan=False, allow_infinity=False))
    y_ft = draw(st.floats(-5_000.0, 5_000.0, allow_nan=False, allow_infinity=False))
    plane = FaultPlane(
        plane_id="Fault-1",
        cluster_id="Cluster-1",
        strike_deg=strike,
        dip_deg=dip,
        normal=_upward_normal(strike, dip),
        centroid_ft=(x_ft, y_ft, depth),
        n_events=draw(st.integers(30, 5_000)),
        planarity=draw(st.floats(0.0, 1.0, allow_nan=False, allow_infinity=False)),
    )
    fraction = st.floats(0.0, F_MAX, exclude_max=True, allow_nan=False, allow_infinity=False)
    f_low, f_high = sorted((draw(fraction), draw(fraction)))
    return _Case(
        plane=plane,
        scenario=draw(st.sampled_from(("literature", "isip_upper_bound"))),
        mu=draw(mu()),
        f_low=f_low,
        f_high=f_high,
    )


# ---- Checks -------------------------------------------------------------------------------------


def _approx_psi(expected: float) -> object:
    return pytest.approx(expected, rel=PSI_REL, abs=PSI_ABS)


def _approx_ts(expected: float) -> object:
    return pytest.approx(expected, rel=TS_REL, abs=TS_ABS)


def _check_assessment(
    got: SlipAssessment, case: _Case, p_psi: float, expected: _Resolved
) -> tuple[float, float, float]:
    """Assert formula, ordered band, inputs/sources and ΔCFS; return the band."""
    plane = case.plane
    depth = plane.centroid_ft[2]

    assert got.reason is None
    assert got.plane_id == plane.plane_id
    assert got.scenario == case.scenario
    assert got.mu == case.mu
    assert got.p_pore_psi == p_psi
    assert got.post_telemetry is False

    # Formula at every grid point: Ts_k = τ_k / (σn_k − p), with σn' > 0 everywhere.
    sigma_n_eff = expected.sigma_n_psi - p_psi
    assert bool(np.all(sigma_n_eff > 0.0))
    ts_grid = [float(t) for t in expected.tau_psi / sigma_n_eff]

    assert got.ts_min is not None and got.ts_mid is not None and got.ts_max is not None
    assert got.ts_min == _approx_ts(min(ts_grid))
    assert got.ts_mid == _approx_ts(statistics.median(ts_grid))
    assert got.ts_max == _approx_ts(max(ts_grid))
    assert 0.0 <= got.ts_min <= got.ts_mid <= got.ts_max

    # Inputs used (Requirement 8.3) agree with the independent resolution.
    inputs = got.inputs
    assert REQUIRED_INPUTS <= inputs.keys()
    mid = N_SHMAX_GRID // 2
    assert inputs["depth_tvd_ft"] == depth
    assert inputs["shmin_gradient_psi_per_ft"] == SHMIN_GRADIENT_PSI_PER_FT[case.scenario]
    assert inputs["shmax_grid_n"] == N_SHMAX_GRID
    assert inputs["p_pore_psi"] == p_psi
    assert inputs["mu"] == case.mu
    assert inputs["sv_psi"] == _approx_psi(expected.sv_psi)
    assert inputs["shmin_psi"] == _approx_psi(expected.shmin_psi)
    assert inputs["shmax_min_psi"] == _approx_psi(float(expected.shmax_grid_psi[0]))
    assert inputs["shmax_max_psi"] == _approx_psi(float(expected.shmax_grid_psi[-1]))
    assert inputs["shmax_mid_psi"] == _approx_psi(float(expected.shmax_grid_psi[mid]))
    assert inputs["sigma_n_at_shmax_mid_psi"] == _approx_psi(float(expected.sigma_n_psi[mid]))
    assert inputs["tau_at_shmax_mid_psi"] == _approx_psi(float(expected.tau_psi[mid]))
    assert inputs["sigma_n_eff_min_psi"] == _approx_psi(float(np.min(sigma_n_eff)))

    # Every input has a non-empty source; configured stresses cite their config source key.
    sources = got.sources
    for key in inputs:
        assert key in sources, key
        assert sources[key].strip(), key
    assert STRESS.sv.source in sources["sv_gradient_psi_per_ft"]
    assert SHMIN_SOURCE_KEY[case.scenario] in sources["shmin_gradient_psi_per_ft"]
    assert STRESS.shmax_source is not None
    assert STRESS.shmax_source in sources["shmax_range_min_psi_per_ft"]
    assert STRESS.shmax_source in sources["shmax_range_max_psi_per_ft"]

    # ΔCFS relative to the pre-job (hydrostatic) pressure at the centroid depth.
    p_ref_expected = STRESS.pore_pressure.psi_per_ft * depth
    assert got.p_ref_psi == _approx_psi(p_ref_expected)
    assert got.p_ref_psi == _approx_psi(float(hydrostatic_pore_pressure_psi(depth, STRESS)))
    assert inputs["p_ref_psi"] == got.p_ref_psi
    assert got.dcfs_psi == _approx_psi(case.mu * (p_psi - p_ref_expected))

    return got.ts_min, got.ts_mid, got.ts_max


# ---- Property -----------------------------------------------------------------------------------


# Feature: shut-in-core, Property 18: Slip tendency follows the formula, is an ordered band, and rises with pore pressure
@settings(max_examples=200)
@given(case=slip_cases())
def test_p18_slip_tendency_band_formula_order_and_pressure_monotonicity(case: _Case) -> None:
    shmin_g = SHMIN_GRADIENT_PSI_PER_FT[case.scenario]
    # Generator precondition: Shmin·z is the smallest principal stress (see module docstring).
    assert shmin_g <= STRESS.sv.psi_per_ft
    assert shmin_g > 0.0

    depth = case.plane.centroid_ft[2]
    p_low_psi = case.f_low * shmin_g * depth
    p_high_psi = case.f_high * shmin_g * depth
    assert p_low_psi <= p_high_psi

    expected = _resolve(case.plane, case.scenario)
    assert bool(np.all(expected.sigma_n_psi >= expected.shmin_psi * (1.0 - 1e-12)))

    band_low = _check_assessment(
        assess_slip(case.plane, p_low_psi, STRESS, scenario=case.scenario, mu=case.mu),
        case,
        p_low_psi,
        expected,
    )
    band_high = _check_assessment(
        assess_slip(case.plane, p_high_psi, STRESS, scenario=case.scenario, mu=case.mu),
        case,
        p_high_psi,
        expected,
    )

    # Requirement 8.4: each band statistic is non-decreasing from p_low to p_high.
    for name, low, high in zip(("ts_min", "ts_mid", "ts_max"), band_low, band_high):
        assert high >= low - MONOTONE_TOL * max(1.0, abs(low)), (name, low, high)
