"""Deferred property P2: forecast monotonicity.

**Validates: Requirements 11.4**

Requirement 11.4: the expected count ``N(≥M)`` is non-decreasing in the added volume and
non-increasing in ``M``. The probability ``P(M ≥ m) = 1 − exp(−N)`` must follow the same directions.
The property is checked at two levels:

1. **The formula.** ``expected_n_ge_m(Σ, b, v, m) = V[m³] · 10^(Σ − b·m)`` and ``prob_m_ge(N)``
   for drawn Σ, b, volume pairs and magnitude pairs.
2. **End to end.** ``forecast`` on fixed, seeded synthetic stages (Gutenberg–Richter magnitudes and
   telemetry with a known cumulative volume), with drawn added-volume pairs, rates and magnitude
   lists. Σ and b are estimated from the data, so this level also checks that they do not depend
   on the what-if volume, and that the rows come back deduplicated and sorted by ``m``.

Tolerances
----------
The volume direction of ``N`` is compared exactly. ``V`` enters as ``v_bbl · 0.158987`` times a
factor that does not depend on ``V``, and IEEE multiplication by a positive number is monotone under
round-to-nearest. The magnitude direction goes through ``10.0 ** y`` and the probability through
``expm1``; the C math library does not guarantee those are correctly rounded, so two close inputs
could in principle come out an ulp or two out of order. Those comparisons allow a relative slack of
:data:`MONO_REL_TOL`. Equal inputs must give exactly equal outputs.

Overflow
--------
With Σ in ``[−5, 3]``, b in ``[0.3, 3]`` and m in ``[−3, 4]``, the exponent ``Σ − b·m`` stays in
``[−17, 12]``, so ``N <= 50,000 bbl · 0.159 · 10^12 ≈ 8e15``, far below float overflow. The
synthetic stages give Σ near −1, inside the same range.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from shutin_core.forecast import MW_MAX, expected_n_ge_m, forecast, prob_m_ge
from shutin_core.schemas import ForecastResult, QualityTier, SeismicEvent, TelemetryFrame
from tests.strategies import b_value, mw, rate_bpm

SIGMA_MIN = -5.0
SIGMA_MAX = 3.0
"""Realistic seismogenic-index range for the formula level (keeps ``Σ − b·m`` bounded)."""

V_ADD_MAX_BBL = 50_000.0
"""Largest drawn added volume (bbl), about ten times a FORGE stage."""

MONO_REL_TOL = 1e-12
"""Relative slack for comparisons that pass through ``pow`` or ``expm1`` (see module docstring)."""

T0_UTC = datetime(2022, 4, 21, 14, 0, 0, tzinfo=timezone.utc)
MW_FLOOR = -1.0
"""Lowest synthetic magnitude. The G–R histogram peaks in its bin, so Mc lands near −0.8."""


# ---- Synthetic stages (built once at import) ----------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Stage:
    """A synthetic stage: events, telemetry frames and a replay clock after all of them."""

    name: str
    events: tuple[SeismicEvent, ...] = field(compare=False)
    frames: tuple[TelemetryFrame, ...] = field(compare=False)
    t_utc: datetime
    v_inj_bbl: float

    def __repr__(self) -> str:  # keep Hypothesis failure output short
        return f"_Stage({self.name!r})"


def _gr_magnitudes(rng: np.random.Generator, n: int, b_true: float) -> np.ndarray:
    """Gutenberg–Richter magnitudes above :data:`MW_FLOOR`, rounded to 0.01 like the catalogue."""
    beta = b_true * math.log(10.0)
    mags = MW_FLOOR + rng.exponential(1.0 / beta, size=n)
    return np.round(np.minimum(mags, MW_MAX), 2)


def _events(
    rng: np.random.Generator, origins_s: np.ndarray, b_true: float
) -> list[SeismicEvent]:
    """Located events at ``T0_UTC + origins_s``; about 30 % low-confidence, the rest verified."""
    mags = _gr_magnitudes(rng, origins_s.size, b_true)
    low_conf = rng.random(origins_s.size) < 0.3
    xs = rng.normal(0.0, 200.0, origins_s.size)
    ys = rng.normal(0.0, 200.0, origins_s.size)
    zs = rng.normal(8_500.0, 150.0, origins_s.size)
    return [
        SeismicEvent(
            origin_utc=T0_UTC + timedelta(seconds=float(t_s)),
            x_ft=float(x),
            y_ft=float(y),
            depth_tvd_ft=float(z),
            mw=float(m),
            cluster_id=None,
            quality=QualityTier.low_confidence if low else QualityTier.verified,
            error_ft=None,
            location_method="Boot msmx" if low else "L2 msmx",
        )
        for t_s, m, low, x, y, z in zip(origins_s, mags, low_conf, xs, ys, zs)
    ]


def _build_stage(
    name: str,
    *,
    seed: int,
    b_true: float,
    q_bpm: float,
    pump_min: int,
    n_pump_events: int,
    post_min: int = 0,
    n_post_events: int = 0,
) -> _Stage:
    """Pump at ``q_bpm`` for ``pump_min`` minutes (1-minute frames), then optionally shut in.

    Without a shut-in the last frame is still pumping, so the Omori part stays
    ``no_shut_in_yet``. With ``post_min > 0`` the pumps stop at ``T0 + pump_min`` and
    post-shut-in events decay exponentially, so the Omori path also runs. The clock is the last
    frame, after every event.
    """
    rng = np.random.default_rng(seed)
    frames: list[TelemetryFrame] = []
    for k in range(pump_min + post_min + 1):
        pumping = k < pump_min or post_min == 0
        frames.append(
            TelemetryFrame(
                t_utc=T0_UTC + timedelta(minutes=k),
                p_treat_psi=6_000.0 if pumping else 4_000.0,
                p_line_psi=5_900.0 if pumping else 3_950.0,
                q_slurry_bpm=q_bpm if pumping else 0.0,
                temp_f=None,
                v_inj_bbl=q_bpm * min(k, pump_min),
            )
        )

    origins_s = rng.uniform(0.0, pump_min * 60.0, size=n_pump_events)
    if n_post_events:
        delays_s = rng.exponential(30.0 * 60.0, size=n_post_events)
        delays_s = delays_s[delays_s < post_min * 60.0]
        origins_s = np.concatenate([origins_s, pump_min * 60.0 + delays_s])

    return _Stage(
        name=name,
        events=tuple(_events(rng, origins_s, b_true)),
        frames=tuple(frames),
        t_utc=frames[-1].t_utc,
        v_inj_bbl=frames[-1].v_inj_bbl,
    )


STAGES: tuple[_Stage, ...] = (
    _build_stage("pumping, b~1.0", seed=11, b_true=1.0, q_bpm=35.0, pump_min=120, n_pump_events=800),
    _build_stage("pumping, b~1.5", seed=12, b_true=1.5, q_bpm=50.0, pump_min=90, n_pump_events=700),
    _build_stage(
        "after shut-in, b~0.8",
        seed=13,
        b_true=0.8,
        q_bpm=30.0,
        pump_min=120,
        n_pump_events=600,
        post_min=120,
        n_post_events=300,
    ),
)


# ---- Strategies ---------------------------------------------------------------------------------


def _volume_bbl() -> st.SearchStrategy[float]:
    """Added volume in bbl, ``[0, V_ADD_MAX_BBL]`` (0 included: no extra pumping)."""
    return st.floats(0.0, V_ADD_MAX_BBL, allow_nan=False, allow_infinity=False)


@dataclass(frozen=True)
class _FormulaCase:
    sigma: float
    b: float
    v_lo_bbl: float
    v_hi_bbl: float
    m_lo: float
    m_hi: float


@st.composite
def formula_cases(draw: st.DrawFn) -> _FormulaCase:
    """Σ, b, an ordered volume pair and an ordered magnitude pair."""
    v_lo, v_hi = sorted((draw(_volume_bbl()), draw(_volume_bbl())))
    m_lo, m_hi = sorted((draw(mw()), draw(mw())))
    return _FormulaCase(
        sigma=draw(st.floats(SIGMA_MIN, SIGMA_MAX, allow_nan=False, allow_infinity=False)),
        b=draw(b_value()),
        v_lo_bbl=v_lo,
        v_hi_bbl=v_hi,
        m_lo=m_lo,
        m_hi=m_hi,
    )


@dataclass(frozen=True)
class _ForecastCase:
    stage: _Stage
    v_lo_bbl: float
    v_hi_bbl: float
    rate_bpm: float
    m_values: list[float]


@st.composite
def forecast_cases(draw: st.DrawFn) -> _ForecastCase:
    """A synthetic stage, an ordered added-volume pair, a rate, and magnitudes (duplicates allowed)."""
    v_lo, v_hi = sorted((draw(_volume_bbl()), draw(_volume_bbl())))
    return _ForecastCase(
        stage=draw(st.sampled_from(STAGES)),
        v_lo_bbl=v_lo,
        v_hi_bbl=v_hi,
        rate_bpm=draw(rate_bpm(0.1, 120.0)),
        m_values=draw(st.lists(mw(), min_size=1, max_size=8)),
    )


# ---- Checks -------------------------------------------------------------------------------------


def _non_increasing(first: float, second: float) -> bool:
    """``second <= first``, up to the libm slack."""
    return second <= first + MONO_REL_TOL * abs(first)


def _non_decreasing(first: float, second: float) -> bool:
    """``second >= first``, up to the libm slack."""
    return second >= first - MONO_REL_TOL * abs(first)


def _check_count_and_prob(n: float, p: float) -> None:
    assert math.isfinite(n) and n >= 0.0, n
    assert math.isfinite(p) and 0.0 <= p <= 1.0, p


def _run(stage: _Stage, v_add_bbl: float, rate: float, m_values: list[float]) -> ForecastResult:
    return forecast(stage.events, stage.frames, v_add_bbl, rate, m_values, t_utc=stage.t_utc)


# ---- Properties ---------------------------------------------------------------------------------


# Feature: shut-in-core, Property P2: Forecast monotonicity — expected N(≥M) is non-decreasing in added volume and non-increasing in M
@settings(max_examples=300)
@given(case=formula_cases())
def test_p2_expected_count_and_probability_are_monotonic(case: _FormulaCase) -> None:
    s, b = case.sigma, case.b
    n_vlo_mlo = expected_n_ge_m(s, b, case.v_lo_bbl, case.m_lo)
    n_vhi_mlo = expected_n_ge_m(s, b, case.v_hi_bbl, case.m_lo)
    n_vlo_mhi = expected_n_ge_m(s, b, case.v_lo_bbl, case.m_hi)
    n_vhi_mhi = expected_n_ge_m(s, b, case.v_hi_bbl, case.m_hi)
    counts = (n_vlo_mlo, n_vhi_mlo, n_vlo_mhi, n_vhi_mhi)
    probs = tuple(prob_m_ge(n) for n in counts)
    p_vlo_mlo, p_vhi_mlo, p_vlo_mhi, p_vhi_mhi = probs
    for n, p in zip(counts, probs):
        _check_count_and_prob(n, p)

    # Non-decreasing in added volume (exact for N; see module docstring).
    assert n_vlo_mlo <= n_vhi_mlo
    assert n_vlo_mhi <= n_vhi_mhi
    assert _non_decreasing(p_vlo_mlo, p_vhi_mlo)
    assert _non_decreasing(p_vlo_mhi, p_vhi_mhi)

    # Non-increasing in magnitude.
    assert _non_increasing(n_vlo_mlo, n_vlo_mhi)
    assert _non_increasing(n_vhi_mlo, n_vhi_mhi)
    assert _non_increasing(p_vlo_mlo, p_vlo_mhi)
    assert _non_increasing(p_vhi_mlo, p_vhi_mhi)

    # Equal inputs give exactly equal outputs; no added volume gives no events.
    if case.v_lo_bbl == case.v_hi_bbl:
        assert (n_vlo_mlo, n_vlo_mhi) == (n_vhi_mlo, n_vhi_mhi)
        assert (p_vlo_mlo, p_vlo_mhi) == (p_vhi_mlo, p_vhi_mhi)
    if case.m_lo == case.m_hi:
        assert (n_vlo_mlo, n_vhi_mlo) == (n_vlo_mhi, n_vhi_mhi)
        assert (p_vlo_mlo, p_vhi_mlo) == (p_vlo_mhi, p_vhi_mhi)
    if case.v_lo_bbl == 0.0:
        assert n_vlo_mlo == n_vlo_mhi == 0.0
        assert p_vlo_mlo == p_vlo_mhi == 0.0


# Feature: shut-in-core, Property P2: Forecast monotonicity — expected N(≥M) is non-decreasing in added volume and non-increasing in M
@settings(max_examples=100)
@given(case=forecast_cases())
def test_p2_forecast_rows_are_monotonic_in_volume_and_magnitude(case: _ForecastCase) -> None:
    stage = case.stage
    lo = _run(stage, case.v_lo_bbl, case.rate_bpm, case.m_values)
    hi = _run(stage, case.v_hi_bbl, case.rate_bpm, case.m_values)
    expected_ms = sorted(set(case.m_values))

    for result in (lo, hi):
        # Generator precondition: every synthetic stage supports a full forecast.
        assert result.status == "ok", (stage.name, result.status)
        assert result.sigma is not None and math.isfinite(result.sigma)
        assert result.b is not None and math.isfinite(result.b) and result.b > 0.0
        assert result.v_inj_bbl_to_clock == stage.v_inj_bbl
        assert [row.m for row in result.rows] == expected_ms
        for row in result.rows:
            _check_count_and_prob(row.expected_n_ge_m, row.prob_m_ge)
        # Non-increasing along the ascending magnitudes.
        for prev, nxt in zip(result.rows, result.rows[1:]):
            assert _non_increasing(prev.expected_n_ge_m, nxt.expected_n_ge_m), (prev, nxt)
            assert _non_increasing(prev.prob_m_ge, nxt.prob_m_ge), (prev, nxt)

    # Σ, b and Mc come from the data up to the clock, not from the what-if volume.
    assert (lo.sigma, lo.b, lo.mc, lo.n_ge_mc) == (hi.sigma, hi.b, hi.mc, hi.n_ge_mc)

    # Non-decreasing in added volume at each requested magnitude.
    for row_lo, row_hi in zip(lo.rows, hi.rows):
        assert row_lo.expected_n_ge_m <= row_hi.expected_n_ge_m, (row_lo, row_hi)
        assert _non_decreasing(row_lo.prob_m_ge, row_hi.prob_m_ge), (row_lo, row_hi)
        if case.v_lo_bbl == case.v_hi_bbl:
            assert row_lo == row_hi
    if case.v_lo_bbl == 0.0:
        assert all(row.expected_n_ge_m == 0.0 and row.prob_m_ge == 0.0 for row in lo.rows)
