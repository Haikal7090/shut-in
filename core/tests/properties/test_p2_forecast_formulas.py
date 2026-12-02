"""Deferred property P2: Forecast formulas — Σ, Gutenberg–Richter counts and the Omori fit.

**Validates: Requirements 11.1, 11.2, 11.3**

Each relation is written out here from ``domain-physics.md``, independently of
``shutin_core.forecast``, and checked over bounded Hypothesis inputs:

* **Seismogenic index** (Requirement 11.1): ``Σ = log10 N(≥M) − log10 V[m³] + b·M`` with
  ``V[m³] = V[bbl] · 0.158987``.
* **Gutenberg–Richter count** (Requirement 11.2): ``N(≥m) = V[m³] · 10^(Σ − b·m)``. At the
  magnitude Σ was estimated at it gives back the observed count, between two magnitudes it
  scales as ``10^(−b·(m1 − m2))``, it is linear in volume, and no volume gives no events.
* **Probability of at least one event** (Requirement 11.2): ``P(M ≥ m) = 1 − exp(−N)``, in
  ``[0, 1]``, and exactly 0 for ``N = 0``.
* **Omori decay** (Requirement 11.3): ``n(t) = K / (c + t)^p`` (``t`` hours since shut-in, ``n``
  events/hour). :func:`fit_omori` recovers known ``K``, ``c``, ``p`` from seeded synthetic rates,
  and :meth:`OmoriFit.expected_over` equals ``scipy.integrate.quad`` of the law, for ``p ≠ 1`` and
  for ``p ≈ 1`` (where the analytic integral switches to the log form).

Monotonicity of the expected count (Requirement 11.4) is the separate property in
``test_p2_forecast_monotonic.py``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import SearchStrategy
from scipy.integrate import quad

from shutin_core.forecast import (
    OmoriFit,
    expected_n_ge_m,
    fit_omori,
    prob_m_ge,
    seismogenic_index,
)
from tests.strategies import b_value, mw

M3_PER_BBL = 0.158987
"""1 bbl in m³, written out from ``domain-physics.md`` (not imported from ``shutin_core.units``)."""

REL_TOL_ROUND_TRIP = 1e-9
"""Σ → N(≥M) round trip. Float64 error is ~1e-14 here (|b·M| ≤ 12 inside a ``10**x``)."""

REL_TOL_FORMULA = 1e-12
"""Formula-against-formula checks that evaluate the same expression in a different order."""


# ---- Strategies ---------------------------------------------------------------------------------


def counts_ge_m() -> SearchStrategy[float]:
    """Observed ``N(≥M)``, 1 to 1,000,000 events. ``log10`` of a count below 1 is undefined."""
    return st.floats(1.0, 1e6)


def volumes_bbl() -> SearchStrategy[float]:
    """Injected volume, 0.1 to 100,000 bbl (the FORGE stages pumped 2,785–4,261 bbl each)."""
    return st.floats(0.1, 1e5)


def sigmas() -> SearchStrategy[float]:
    """Seismogenic index Σ in ``[−10, 2]``, a generous span for a stimulation.

    With ``b·m`` in ``[−9, 12]`` (``b_value()`` × ``mw()``) and the volumes above, the expected
    count ``V·10^(Σ − b·m)`` stays between ~1e-24 and ~1e16: no float underflow or overflow.
    """
    return st.floats(-10.0, 2.0)


# ---- Seismogenic index and Gutenberg–Richter (Requirements 11.1, 11.2) --------------------------


# Feature: shut-in-core, Property P2: Forecast formulas — Σ, Gutenberg–Richter counts and the Omori fit satisfy their defining relations
@settings(max_examples=200)
@given(n_ge_m=counts_ge_m(), v_bbl=volumes_bbl(), b=b_value(), m=mw())
def test_expected_count_inverts_the_seismogenic_index(
    n_ge_m: float, v_bbl: float, b: float, m: float
) -> None:
    # Σ estimated from N(≥M) over V, then the G–R count for the same V and M, gives N back.
    sigma = seismogenic_index(n_ge_m, v_bbl, b, m)
    assert math.isfinite(sigma)
    n_back = expected_n_ge_m(sigma, b, v_bbl, m)
    assert math.isclose(n_back, n_ge_m, rel_tol=REL_TOL_ROUND_TRIP), (n_back, n_ge_m)


# Feature: shut-in-core, Property P2: Forecast formulas — Σ, Gutenberg–Richter counts and the Omori fit satisfy their defining relations
@settings(max_examples=200)
@given(n_ge_m=counts_ge_m(), v_bbl=volumes_bbl(), b=b_value(), m=mw())
def test_seismogenic_index_matches_the_written_out_formula(
    n_ge_m: float, v_bbl: float, b: float, m: float
) -> None:
    # Independent unit check: the volume enters in m³, converted here with the literal constant.
    v_m3 = v_bbl * M3_PER_BBL
    expected = math.log10(n_ge_m) - math.log10(v_m3) + b * m
    sigma = seismogenic_index(n_ge_m, v_bbl, b, m)
    assert math.isclose(sigma, expected, rel_tol=REL_TOL_FORMULA, abs_tol=1e-12), (sigma, expected)


# Feature: shut-in-core, Property P2: Forecast formulas — Σ, Gutenberg–Richter counts and the Omori fit satisfy their defining relations
@settings(max_examples=200)
@given(sigma=sigmas(), b=b_value(), v_bbl=volumes_bbl(), m1=mw(), m2=mw())
def test_gutenberg_richter_count_scaling(
    sigma: float, b: float, v_bbl: float, m1: float, m2: float
) -> None:
    n1 = expected_n_ge_m(sigma, b, v_bbl, m1)
    n2 = expected_n_ge_m(sigma, b, v_bbl, m2)
    assert math.isfinite(n1) and n1 > 0.0
    assert math.isfinite(n2) and n2 > 0.0

    # The law itself, with the volume converted to m³ here.
    assert math.isclose(n1, v_bbl * M3_PER_BBL * 10.0 ** (sigma - b * m1), rel_tol=REL_TOL_FORMULA)

    # Gutenberg–Richter: one magnitude unit up divides the count by 10^b.
    assert math.isclose(n1 / n2, 10.0 ** (-b * (m1 - m2)), rel_tol=REL_TOL_ROUND_TRIP), (
        n1 / n2,
        10.0 ** (-b * (m1 - m2)),
    )

    # Linear in volume: doubling V doubles N, and no volume means no expected events.
    assert math.isclose(expected_n_ge_m(sigma, b, 2.0 * v_bbl, m1), 2.0 * n1, rel_tol=REL_TOL_FORMULA)
    assert expected_n_ge_m(sigma, b, 0.0, m1) == 0.0


# Feature: shut-in-core, Property P2: Forecast formulas — Σ, Gutenberg–Richter counts and the Omori fit satisfy their defining relations
@settings(max_examples=200)
@given(n=st.floats(0.0, 1e6))
def test_probability_of_at_least_one_event_is_poisson(n: float) -> None:
    prob = prob_m_ge(n)
    assert 0.0 <= prob <= 1.0
    # 1 − exp(−N) written naively loses relative precision for small N, hence the absolute floor
    # (one ULP of 1.0 is 2.2e-16); ``prob_m_ge`` itself uses ``expm1``.
    assert math.isclose(prob, 1.0 - math.exp(-n), rel_tol=REL_TOL_FORMULA, abs_tol=1e-15), (prob, n)
    assert prob_m_ge(0.0) == 0.0


# ---- Omori decay after shut-in (Requirement 11.3) -----------------------------------------------
#
# Synthetic post-shut-in rates are the exact law times multiplicative log-normal noise:
#     rate_i = K / (c + t_i)^p · exp(σ · ε_i),  ε_i ~ N(0, 1) from numpy.random.default_rng(seed)
# This is the error model of the log-space least squares in ``fit_omori``, so the fit is the
# maximum-likelihood estimate and every rate is positive (no bin is dropped).
#
# Ranges, chosen so K, c and p are identifiable from the bins:
# * c in [0.05, 1.0] h and bins geometric from OMORI_T_MIN_H = 0.005 h (18 s) to t_max in
#   [24, 72] h. Every c has at least one decade of bins below it (where the rate flattens, which
#   sets c) and at least t_max/c >= 24 above it (the power-law tail, which sets p).
# * p in [0.6, 2.0], strictly inside the solver bounds [0.3, 3.0].
# * K in [10, 1000] events/h. K only shifts log n, so it does not affect identifiability.
# * 40–120 bins (at least 13× the three parameters) and noise σ in [0, 0.01] (≤ 1 % scatter).
#
# Tolerances. In this small-noise regime the estimator error is linear in σ, so each tolerance is
# a floor plus a factor times σ:
# * Noise-free (σ = 0) the fit returns K, c, p to ~1e-8 relative. The floor 1e-5 leaves ~1000×
#   margin for the solver's stopping criterion.
# * The factors come from 20,000 seeds at the least identifiable corner (c = 1 h, p = 0.6,
#   40 bins, t_max = 24 h, σ = 0.01). The largest |error| / σ seen there was K 5.4, c 9.5,
#   p 2.2 (relative for K and c, absolute for p); none of the fits returned None. The factors
#   below are 2.3–2.8× those maxima, so at the largest noise the test allows K ±15 %, c ±25 %,
#   p ±0.05.
# The c tolerance is the widest because c is the least constrained Omori parameter (it trades off
# against p and K near t ≈ c).

OMORI_T_MIN_H = 0.005
OMORI_MAX_NOISE_SD = 0.01
OMORI_TOL_FLOOR = 1e-5
OMORI_K_REL_TOL_PER_SD = 15.0
OMORI_C_REL_TOL_PER_SD = 25.0
OMORI_P_ABS_TOL_PER_SD = 5.0

QUAD_EPSREL = 1e-10
REL_TOL_INTEGRAL = 1e-7
"""``expected_over`` against ``quad``. Covers quad's 1e-10 request and the log-form branch, which
is used for ``|p − 1| <= 1e-9`` (``math.isclose``) and then differs from the exact integral by at
most ``|p − 1| · max |ln(c + t)|`` ≈ 1e-9 · 5 relative over these ranges. Just outside that
switch the power form must not cancel: this property found ``k=10, c=1, p=0.9999999,
t 9 → 9.125 h`` off by 1.7e-7 before ``expected_over`` was rewritten with ``expm1``/``log1p``."""


@dataclass(frozen=True)
class OmoriCase:
    """A known Omori law plus the binning and the seeded noise used to sample it."""

    k: float
    c_h: float
    p: float
    t_max_h: float
    n_bins: int
    noise_sd: float
    seed: int


def synthetic_rates(case: OmoriCase) -> tuple[np.ndarray, np.ndarray]:
    """Bin times (hours since shut-in) and noisy rates (events/hour) for ``case``."""
    t_h = np.geomspace(OMORI_T_MIN_H, case.t_max_h, case.n_bins)
    rng = np.random.default_rng(case.seed)
    noise = np.exp(case.noise_sd * rng.standard_normal(case.n_bins))
    return t_h, case.k / (case.c_h + t_h) ** case.p * noise


@st.composite
def omori_cases(draw: st.DrawFn) -> OmoriCase:
    """Identifiable Omori laws and binnings (ranges justified in the block comment above)."""
    return OmoriCase(
        k=draw(st.floats(10.0, 1000.0)),
        c_h=draw(st.floats(0.05, 1.0)),
        p=draw(st.floats(0.6, 2.0)),
        t_max_h=draw(st.floats(24.0, 72.0)),
        n_bins=draw(st.integers(40, 120)),
        noise_sd=draw(st.floats(0.0, OMORI_MAX_NOISE_SD)),
        seed=draw(st.integers(0, 2**32 - 1)),
    )


def p_near_one() -> SearchStrategy[float]:
    """``p = 1 ± 10^u`` with ``u`` uniform in ``[−12, −6]``.

    Log-uniform in ``|p − 1|`` so both sides of the log-form switch in ``expected_over``
    (``math.isclose(p, 1)``, i.e. ``|p − 1| <= 1e-9``) are drawn about equally often.
    """
    return st.tuples(st.sampled_from([-1.0, 1.0]), st.floats(-12.0, -6.0)).map(
        lambda sign_exp: 1.0 + sign_exp[0] * 10.0 ** sign_exp[1]
    )


def integral_of_rate(law: OmoriFit, t_from_h: float, t_to_h: float) -> float:
    """Numerical ``∫ n(t) dt`` of the law's own ``rate_at`` over ``[t_from_h, t_to_h]``."""
    value, _abserr = quad(law.rate_at, t_from_h, t_to_h, epsabs=0.0, epsrel=QUAD_EPSREL, limit=200)
    return float(value)


# Feature: shut-in-core, Property P2: Forecast formulas — Σ, Gutenberg–Richter counts and the Omori fit satisfy their defining relations
@settings(max_examples=100)
@given(case=omori_cases(), t_from_h=st.floats(0.0, 72.0), duration_h=st.floats(0.1, 48.0))
def test_omori_fit_recovers_known_parameters(
    case: OmoriCase, t_from_h: float, duration_h: float
) -> None:
    t_h, rate = synthetic_rates(case)
    fit = fit_omori(t_h, rate)
    assert fit is not None, f"no Omori fit for {case}"

    k_rel_err = abs(fit.k / case.k - 1.0)
    c_rel_err = abs(fit.c / case.c_h - 1.0)
    p_abs_err = abs(fit.p - case.p)
    detail = f"fit K={fit.k:.6g} c={fit.c:.6g} p={fit.p:.6g} for {case}"
    assert k_rel_err <= OMORI_TOL_FLOOR + OMORI_K_REL_TOL_PER_SD * case.noise_sd, detail
    assert c_rel_err <= OMORI_TOL_FLOOR + OMORI_C_REL_TOL_PER_SD * case.noise_sd, detail
    assert p_abs_err <= OMORI_TOL_FLOOR + OMORI_P_ABS_TOL_PER_SD * case.noise_sd, detail

    # The fitted law's expected count is the integral of its own rate.
    t_to_h = t_from_h + duration_h
    expected = fit.expected_over(t_from_h, t_to_h)
    integral = integral_of_rate(fit, t_from_h, t_to_h)
    assert math.isclose(expected, integral, rel_tol=REL_TOL_INTEGRAL), (expected, integral, detail)


# Feature: shut-in-core, Property P2: Forecast formulas — Σ, Gutenberg–Richter counts and the Omori fit satisfy their defining relations
@settings(max_examples=200)
@given(
    k=st.floats(10.0, 1000.0),
    c_h=st.floats(0.05, 1.0),
    # p exactly 1, p within 1e-12..1e-6 of 1, and the full range the fit can return.
    p=st.one_of(st.just(1.0), p_near_one(), st.floats(0.3, 3.0)),
    t_from_h=st.floats(0.0, 72.0),
    duration_h=st.floats(0.01, 48.0),
)
def test_omori_expected_count_is_the_integral_of_the_rate(
    k: float, c_h: float, p: float, t_from_h: float, duration_h: float
) -> None:
    law = OmoriFit(k=k, c=c_h, p=p)
    t_to_h = t_from_h + duration_h
    expected = law.expected_over(t_from_h, t_to_h)
    integral = integral_of_rate(law, t_from_h, t_to_h)
    assert expected > 0.0
    assert math.isclose(expected, integral, rel_tol=REL_TOL_INTEGRAL), (expected, integral, law)
