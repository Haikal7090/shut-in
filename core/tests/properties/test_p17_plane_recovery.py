"""Property 17: PCA recovers the orientation of a known plane.

**Validates: Requirements 7.3, 7.3a, 7.3b**

Synthetic clouds are built from first principles in the ``(East, North, Down)`` frame of
``shutin_core.geomech.planes``, without using that module's own strike/dip helpers:

* strike unit vector ``s = (sin θ, cos θ, 0)`` for a right-hand-rule strike ``θ`` (clockwise
  from North);
* down-dip unit vector ``d = (cos δ·sin(θ+90°), cos δ·cos(θ+90°), sin δ)`` for a dip ``δ`` toward
  the dip direction ``θ + 90°`` (looking along the strike, the plane dips to the right);
* points ``= centroid + u·s + v·d + ε·n`` with ``u, v ~ U(−500, 500)`` ft, ``n = s × d`` the unit
  normal and ``ε ~ N(0, noise_sd_ft)``, drawn from ``numpy.random.default_rng(seed)`` so every
  example is reproducible from its Hypothesis-drawn seed.

The verdict is :func:`orientation_matches`: strike within 5° on the circle **and** dip within 5°.
Requirement 7.3b (a fit that matches only one of the two must fail) is checked inside the property
against the actual fit, and by the example tests at the end of this file.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pytest
from hypothesis import given, settings, target
from hypothesis import strategies as st

from shutin_core.geomech.planes import MIN_EVENTS_PER_PLANE, fit_plane_pca
from tests.strategies import depth_tvd_ft, dip_deg, strike_deg

TOL_DEG = 5.0
"""Angular tolerance for both strike and dip (Requirements 7.3, 7.3a)."""

HALF_EXTENT_FT = 500.0
"""In-plane coordinates ``u, v`` are uniform in ``[−HALF_EXTENT_FT, HALF_EXTENT_FT]``."""

MAX_NOISE_SD_FT = 5.0
"""Largest standard deviation of the noise along the normal ("small noise", a few ft)."""

MAX_POINTS = 300


# ---- Helpers ------------------------------------------------------------------------------------


def wrap_360(angle_deg: float) -> float:
    """Wrap an angle to ``[0, 360)``."""
    wrapped = angle_deg % 360.0
    return 0.0 if wrapped >= 360.0 else wrapped


def strike_difference_deg(a_deg: float, b_deg: float) -> float:
    """Smallest angle between two azimuths on the circle, in ``[0, 180]`` (359° vs 2° -> 3°)."""
    diff = abs(a_deg - b_deg) % 360.0
    return min(diff, 360.0 - diff)


def orientation_matches(
    fit_strike_deg: float,
    fit_dip_deg: float,
    true_strike_deg: float,
    true_dip_deg: float,
    tol: float = TOL_DEG,
) -> bool:
    """True only when the strike (with wrap-around) **and** the dip are both within ``tol``."""
    strike_ok = strike_difference_deg(fit_strike_deg, true_strike_deg) <= tol
    dip_ok = abs(fit_dip_deg - true_dip_deg) <= tol
    return strike_ok and dip_ok


def plane_basis(
    strike_deg_: float, dip_deg_: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Strike vector ``s``, down-dip vector ``d`` and unit normal ``s × d`` in (E, N, Down)."""
    theta = math.radians(strike_deg_)
    delta = math.radians(dip_deg_)
    dip_direction = theta + math.pi / 2.0
    s = np.array([math.sin(theta), math.cos(theta), 0.0])
    d = np.array(
        [
            math.cos(delta) * math.sin(dip_direction),
            math.cos(delta) * math.cos(dip_direction),
            math.sin(delta),
        ]
    )
    return s, d, np.cross(s, d)


@dataclass(frozen=True)
class PlaneCloudSpec:
    """Parameters of one synthetic cloud. Points are rebuilt from these by ``sample_cloud_ft``."""

    strike_deg: float
    dip_deg: float
    n_points: int
    noise_sd_ft: float
    centroid_ft: tuple[float, float, float]
    seed: int


def sample_cloud_ft(spec: PlaneCloudSpec) -> np.ndarray:
    """``(n, 3)`` points ``(x_ft East, y_ft North, depth_tvd_ft Down)`` on the known plane."""
    rng = np.random.default_rng(spec.seed)
    s, d, n = plane_basis(spec.strike_deg, spec.dip_deg)
    u_ft = rng.uniform(-HALF_EXTENT_FT, HALF_EXTENT_FT, size=spec.n_points)
    v_ft = rng.uniform(-HALF_EXTENT_FT, HALF_EXTENT_FT, size=spec.n_points)
    eps_ft = rng.normal(0.0, spec.noise_sd_ft, size=spec.n_points)
    return (
        np.asarray(spec.centroid_ft, dtype=float)
        + np.outer(u_ft, s)
        + np.outer(v_ft, d)
        + np.outer(eps_ft, n)
    )


@st.composite
def plane_cloud_specs(draw: st.DrawFn) -> PlaneCloudSpec:
    """Known strike in [0, 360), dip in [15°, 80°], 30–300 points, noise sd 0–5 ft.

    The centroid depth lies in [2,000, 10,000] ft, so every point (at most ~505 ft from the
    centroid vertically) stays inside the valid depth range [0, 12,000] ft.
    """
    return PlaneCloudSpec(
        strike_deg=draw(strike_deg()),
        dip_deg=draw(dip_deg(15.0, 80.0)),
        n_points=draw(st.integers(MIN_EVENTS_PER_PLANE, MAX_POINTS)),
        noise_sd_ft=draw(st.floats(0.0, MAX_NOISE_SD_FT)),
        centroid_ft=(
            draw(st.floats(-2_000.0, 2_000.0)),
            draw(st.floats(-2_000.0, 2_000.0)),
            draw(depth_tvd_ft(2_000.0, 10_000.0)),
        ),
        seed=draw(st.integers(0, 2**32 - 1)),
    )


# ---- Property 17 --------------------------------------------------------------------------------


# Feature: shut-in-core, Property 17: PCA recovers the orientation of a known plane
@settings(max_examples=200)
@given(
    spec=plane_cloud_specs(),
    strike_offset_deg=st.floats(TOL_DEG + 0.5, 360.0 - TOL_DEG - 0.5),
    dip_offset_deg=st.floats(TOL_DEG + 0.5, 30.0),
)
def test_pca_recovers_orientation_of_known_plane(
    spec: PlaneCloudSpec, strike_offset_deg: float, dip_offset_deg: float
) -> None:
    plane = fit_plane_pca(sample_cloud_ft(spec), "Cluster-1")
    assert plane is not None, f"no plane fitted for {spec}"

    strike_err_deg = strike_difference_deg(plane.strike_deg, spec.strike_deg)
    dip_err_deg = abs(plane.dip_deg - spec.dip_deg)
    target(strike_err_deg, label="strike error (deg)")
    target(dip_err_deg, label="dip error (deg)")

    # Requirements 7.3 + 7.3a: both strike and dip must be recovered.
    assert orientation_matches(plane.strike_deg, plane.dip_deg, spec.strike_deg, spec.dip_deg), (
        f"fitted strike {plane.strike_deg:.3f}° / dip {plane.dip_deg:.3f}° vs known "
        f"{spec.strike_deg:.3f}° / {spec.dip_deg:.3f}° (errors {strike_err_deg:.3f}°, "
        f"{dip_err_deg:.3f}°)"
    )

    # Requirement 7.3b: a fit matching only one of the two must fail the verdict.
    # Right dip, opposite dip direction (the classic normal-sign error).
    assert not orientation_matches(
        wrap_360(plane.strike_deg + 180.0), plane.dip_deg, spec.strike_deg, spec.dip_deg
    )
    # Right dip, strike off by more than the tolerance (either way round the circle).
    assert not orientation_matches(
        wrap_360(spec.strike_deg + strike_offset_deg), plane.dip_deg, spec.strike_deg, spec.dip_deg
    )
    # Right strike, dip off by more than the tolerance (kept inside [0, 90]).
    wrong_dip_deg = (
        spec.dip_deg + dip_offset_deg
        if spec.dip_deg + dip_offset_deg <= 90.0
        else spec.dip_deg - dip_offset_deg
    )
    assert not orientation_matches(plane.strike_deg, wrong_dip_deg, spec.strike_deg, spec.dip_deg)


# ---- Example tests: the verdict and the construction --------------------------------------------


@pytest.mark.parametrize(
    ("fit_strike", "fit_dip", "true_strike", "true_dip", "expected"),
    [
        pytest.param(359.0, 45.0, 2.0, 45.0, True, id="wrap-around 359 vs 2 matches"),
        pytest.param(2.0, 45.0, 359.0, 45.0, True, id="wrap-around 2 vs 359 matches"),
        pytest.param(355.0, 40.0, 0.0, 45.0, True, id="both exactly at tolerance"),
        pytest.param(354.0, 45.0, 0.0, 45.0, False, id="strike off by 6 across wrap"),
        pytest.param(30.0, 45.0, 20.0, 45.0, False, id="strike only off"),
        pytest.param(200.0, 45.0, 20.0, 45.0, False, id="dip direction flipped, dip right"),
        pytest.param(20.0, 52.0, 20.0, 45.0, False, id="dip only off"),
        pytest.param(359.0, 60.0, 2.0, 45.0, False, id="strike matches across wrap, dip off"),
        pytest.param(100.0, 10.0, 20.0, 45.0, False, id="both off"),
    ],
)
def test_orientation_verdict_requires_both_strike_and_dip(
    fit_strike: float, fit_dip: float, true_strike: float, true_dip: float, expected: bool
) -> None:
    assert orientation_matches(fit_strike, fit_dip, true_strike, true_dip) is expected


def test_construction_dips_to_the_right_of_strike() -> None:
    # Strike N (0°), dip 30°: right-hand rule puts the dip direction East, so the down-dip
    # vector goes East and down, and the normal is the module's documented upward normal.
    s, d, n = plane_basis(0.0, 30.0)
    np.testing.assert_allclose(s, [0.0, 1.0, 0.0], atol=1e-12)
    np.testing.assert_allclose(d, [math.cos(math.radians(30.0)), 0.0, 0.5], atol=1e-12)
    np.testing.assert_allclose(n, [0.5, 0.0, -math.cos(math.radians(30.0))], atol=1e-12)
