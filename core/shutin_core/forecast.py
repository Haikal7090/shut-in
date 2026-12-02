"""FORECAST what-if: seismogenic index, Gutenberg–Richter counts and post-shut-in Omori decay.

This is the P2 FORECAST model (Requirement 11). It answers "if I pump ``v_add_bbl`` more at rate
``rate_bpm``, how many events of magnitude ≥ m should I expect, and how likely is at least one?",
and, once the pumps have stopped, "how fast is the seismicity decaying?". Every number is computed
here from data up to the replay clock; the LLM never produces any of it (tech.md rule 1).

Formulas (``domain-physics.md``)
--------------------------------
* **Seismogenic index** at a magnitude M:  ``Σ = log10 N(≥M) − log10 V_inj[m³] + b·M``.
  Σ is estimated at ``M = Mc`` using the observed count ``N(≥Mc)`` and the Aki–Utsu ``b`` over the
  pre-clock, non-check-shot events with a magnitude (the same selection as
  ``window_stats(min_quality=None)``), with the cumulative injected volume up to the clock.
* **Gutenberg–Richter expected count** for an added volume ``V_add``:
  ``N(≥m) = V_add[m³] · 10^(Σ − b·m)``. Non-decreasing in ``V_add`` (linear, coefficient ≥ 0) and
  non-increasing in ``m`` (``b > 0``), which is Requirement 11.4.
* **Probability of at least one event** of magnitude ≥ m, from a Poisson count with mean ``N``:
  ``P(M ≥ m) = 1 − exp(−N)``. In ``[0, 1)`` and non-decreasing in ``N``.
* **Omori decay** after shut-in:  ``n(t) = K / (c + t)^p``, with ``t`` the hours since shut-in and
  ``n`` the event rate in events per hour. Fitted in log space to binned post-shut-in rates
  (:func:`fit_omori`). The expected number of events over the next ``H`` hours is the analytic
  integral of ``n`` from the clock to the clock + ``H`` (the ``p == 1`` case uses the log form).

Units at the boundary (tech.md rule 4)
---------------------------------------
Volumes enter in barrels (``v_inj_bbl``, ``v_add_bbl``) and are converted to m³ only inside the two
index functions, through :func:`shutin_core.units.bbl_to_m3`. ``rate_bpm`` is bbl/min; it does not
enter Σ or the G–R count (the seismogenic-index model depends on volume, not rate), and is used
only for the added-injection duration ``v_add_bbl / rate_bpm`` (``duration_min``).

Thin-data handling (no NaN/inf, ever)
-------------------------------------
Both parts degrade to a machine-readable status rather than a sentinel number:

* :func:`forecast` returns a :class:`~shutin_core.schemas.ForecastResult` whose ``status`` is
  ``insufficient_events`` (too few magnitudes for a b-value), ``no_injected_volume`` (no volume up
  to the clock, so ``log10 V`` is undefined) or ``ok``. In the first two cases ``sigma``, ``b`` and
  ``rows`` are empty; :func:`forecast` raises ``ValueError`` only for invalid inputs.
* The Omori part carries its own ``omori_status``: ``no_shut_in_yet`` (no shut-in known at the
  clock, see below), ``insufficient_data`` (too few post-shut-in events/bins to fit) or ``ok``.
* :func:`fit_omori` returns ``None`` instead of a fit when it cannot fit the rates, and
  :func:`forecast` turns that into ``insufficient_data``.

Shut-in as known at the clock (causal rule)
------------------------------------------
The Omori part needs a shut-in time, and it is detected from telemetry at or before the clock
only, so frames after the clock never change the result (``_shut_in_at_clock``):

1. Keep only the frames with ``t_utc <= clock``.
2. Shut-in is known at the clock only when the pumps are off at the clock: the last kept frame
   (in time order; when the clock is past the ``.FPA`` end this is the last recorded frame) has
   ``q_slurry_bpm <= shut_in_rate_bpm``. The shut-in time is then
   :func:`~shutin_core.key_moments.find_shut_in` on the kept frames (the first stopped frame after
   the last pumping frame).
3. When the pumps are running at the clock, or the kept frames hold no pumping-to-stopped
   transition, there is no shut-in yet: ``omori_status == "no_shut_in_yet"`` and
   ``shut_in_utc`` is ``None``.

The bundle's ``shut_in`` key moment is computed on the full series, so it can be later than the
shut-in known at a mid-job clock. On the processed slices (1 s telemetry, 1 bpm threshold):

* Stage 3: the main treatment ends at 15:55:06 UTC, so clocks from 15:55:06 to 15:59:19 see
  shut-in at 15:55:06. From 15:59:20 the rate channel shows a 9 s spike (up to 24 bpm), then
  readings of about 0.8–1.4 bpm that cross the threshold every few seconds, then about 3.5 bpm
  from 16:07:10 to 16:15:27, and short readings above 1 bpm until 16:16:16. In that span a clock
  sees either ``no_shut_in_yet`` (the last frame reads above 1 bpm, e.g. at 16:10) or the latest
  sub-threshold transition (e.g. 15:59:57 at 16:00:00); no candidate is old enough for an Omori
  fit (``insufficient_data``). From 16:16:17 on, every clock sees 16:16:17, the bundle marker.
* Stage 2 stopped the pumps right after breakdown (13:33:50 UTC) and resumed at 13:36:10
  (steadily from 13:36:19); a clock during the resumed pumping sees ``no_shut_in_yet``, not that
  pause (clocks inside the pause see 13:33:50). From 15:42:35 on,
  every clock sees 15:42:35, the bundle marker.

From the last ``.FPA`` frame on, the result always equals the bundle marker.

Determinism
-----------
The b-value bootstrap is seeded (:data:`DEFAULT_SEED`) so the API and MCP output is reproducible,
and the Omori fit is a deterministic bounded least-squares solve with no randomness.

Every function here is pure: no I/O and no global state other than the constants below.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Final

import numpy as np
import numpy.typing as npt
from scipy.optimize import curve_fit

from shutin_core.filters import events_for_stats
from shutin_core.key_moments import DEFAULT_SHUT_IN_RATE_BPM, find_shut_in
from shutin_core.schemas import (
    ForecastMagnitudeRow,
    ForecastResult,
    InsufficientData,
    OmoriCurvePoint,
    SeismicEvent,
    TelemetryFrame,
)
from shutin_core.seismic_stats import (
    DEFAULT_BIN_WIDTH_MW,
    DEFAULT_N_BOOTSTRAP,
    b_value_aki_utsu,
    completeness_mc,
)
from shutin_core.units import bbl_to_m3

__all__ = [
    "DEFAULT_FORECAST_M_VALUES",
    "DEFAULT_OMORI_BIN_MINUTES",
    "DEFAULT_OMORI_HORIZON_H",
    "DEFAULT_SEED",
    "MAX_RATE_BPM",
    "MIN_OMORI_BINS",
    "MIN_OMORI_EVENTS",
    "MW_MAX",
    "MW_MIN",
    "N_OMORI_CURVE_POINTS",
    "OmoriFit",
    "expected_n_ge_m",
    "fit_omori",
    "forecast",
    "prob_m_ge",
    "seismogenic_index",
]

# Valid ranges (``domain-physics.md``), used as runtime guards.
MW_MIN: Final[float] = -3.0
MW_MAX: Final[float] = 4.0
MAX_RATE_BPM: Final[float] = 120.0
"""Largest accepted injection rate (bpm)."""

DEFAULT_SEED: Final[int] = 0
"""Fixed seed for the b-value bootstrap, so a forecast is reproducible for the API and MCP."""

DEFAULT_FORECAST_M_VALUES: Final[tuple[float, ...]] = (0.5, 1.0, 1.5, 2.0)
"""Magnitudes (Mw) a forecast reports when the caller gives none (``POST /forecast``, the
``forecast_seismicity`` MCP tool). 0.5 and 1.0 are the default yellow / red training thresholds of
the traffic light; 1.5 and 2.0 lie above the largest catalogued event (Mw 1.29, Stage 2)."""

DEFAULT_OMORI_BIN_MINUTES: Final[float] = 10.0
"""Width of the post-shut-in rate bins the Omori law is fitted to (minutes)."""

DEFAULT_OMORI_HORIZON_H: Final[float] = 24.0
"""Default horizon the expected remaining event count is integrated over (hours)."""

MIN_OMORI_EVENTS: Final[int] = 10
"""Fewest post-shut-in events for which an Omori fit is attempted."""

MIN_OMORI_BINS: Final[int] = 4
"""Fewest non-empty (positive-rate) bins for an Omori fit (3 parameters + 1)."""

N_OMORI_CURVE_POINTS: Final[int] = 24
"""Number of samples of the fitted decay returned for the UI."""

_P_MIN: Final[float] = 0.3
_P_MAX: Final[float] = 3.0
"""Bounds on the Omori exponent ``p`` (a sane physical range)."""

_SECONDS_PER_HOUR: Final[float] = 3600.0


# ---- Index and probability formulas -------------------------------------------------------------


def seismogenic_index(n_ge_m: float, v_inj_bbl: float, b: float, m: float) -> float:
    """Seismogenic index ``Σ = log10 N(≥M) − log10 V_inj[m³] + b·M`` (``domain-physics.md``).

    The injected volume is converted from barrels to m³ at this boundary with
    :func:`~shutin_core.units.bbl_to_m3`.

    Args:
        n_ge_m: Observed count of events at or above the magnitude ``m`` (``N(≥M)``), >= 1. The
            logarithm of a count below 1 is undefined, so the caller must guard an empty window.
        v_inj_bbl: Cumulative injected volume up to the estimate time (bbl), > 0.
        b: Gutenberg–Richter b-value, finite and > 0.
        m: Magnitude the index is estimated at (normally Mc), finite.

    Returns:
        The seismogenic index Σ (dimensionless).

    Raises:
        ValueError: ``n_ge_m`` < 1, ``v_inj_bbl`` <= 0, ``b`` not finite or <= 0, ``m`` not finite,
            or any argument is not finite.
    """
    n_ge_m = float(n_ge_m)
    v_inj_bbl = float(v_inj_bbl)
    b = float(b)
    m = float(m)
    if not math.isfinite(n_ge_m) or n_ge_m < 1.0:
        raise ValueError(f"n_ge_m must be a finite count >= 1, got {n_ge_m!r}")
    if not math.isfinite(v_inj_bbl) or v_inj_bbl <= 0.0:
        raise ValueError(f"v_inj_bbl must be finite and > 0, got {v_inj_bbl!r}")
    if not math.isfinite(b) or b <= 0.0:
        raise ValueError(f"b must be finite and > 0, got {b!r}")
    if not math.isfinite(m):
        raise ValueError(f"m must be finite, got {m!r}")
    v_inj_m3 = bbl_to_m3(v_inj_bbl)
    return math.log10(n_ge_m) - math.log10(v_inj_m3) + b * m


def expected_n_ge_m(sigma: float, b: float, v_bbl: float, m: float) -> float:
    """Gutenberg–Richter expected count ``N(≥m) = V_add[m³] · 10^(Σ − b·m)`` (``domain-physics.md``).

    The volume is converted from barrels to m³ at this boundary with
    :func:`~shutin_core.units.bbl_to_m3`.

    The result is non-decreasing in ``v_bbl`` (a non-negative linear factor) and non-increasing in
    ``m`` (``b > 0`` makes ``10^(−b·m)`` decreasing), which is Requirement 11.4.

    Args:
        sigma: Seismogenic index Σ, finite.
        b: Gutenberg–Richter b-value, finite and > 0.
        v_bbl: Added volume (bbl), >= 0. ``0`` gives ``0`` expected events.
        m: Magnitude threshold, finite.

    Returns:
        Expected number of events with magnitude ≥ ``m``, >= 0.

    Raises:
        ValueError: ``sigma`` not finite, ``b`` not finite or <= 0, ``v_bbl`` not finite or < 0, or
            ``m`` not finite.
    """
    sigma = float(sigma)
    b = float(b)
    v_bbl = float(v_bbl)
    m = float(m)
    if not math.isfinite(sigma):
        raise ValueError(f"sigma must be finite, got {sigma!r}")
    if not math.isfinite(b) or b <= 0.0:
        raise ValueError(f"b must be finite and > 0, got {b!r}")
    if not math.isfinite(v_bbl) or v_bbl < 0.0:
        raise ValueError(f"v_bbl must be finite and >= 0, got {v_bbl!r}")
    if not math.isfinite(m):
        raise ValueError(f"m must be finite, got {m!r}")
    if v_bbl == 0.0:
        return 0.0
    return float(bbl_to_m3(v_bbl) * (10.0 ** (sigma - b * m)))


def prob_m_ge(n: float) -> float:
    """Probability of at least one event, ``P = 1 − exp(−N)``, from a Poisson mean ``N``.

    Args:
        n: Expected count ``N`` (for example from :func:`expected_n_ge_m`), finite and >= 0.

    Returns:
        ``1 − exp(−N)``, non-decreasing in ``n``. Mathematically in ``[0, 1)``, but in IEEE float64
        it saturates to exactly ``1.0`` once ``N`` is large (``exp(−N)`` underflows below the ULP of
        1.0, around ``N > 37``), so the returned value is in the closed range ``[0, 1]``.

    Raises:
        ValueError: ``n`` not finite or < 0.
    """
    n = float(n)
    if not math.isfinite(n) or n < 0.0:
        raise ValueError(f"n must be finite and >= 0, got {n!r}")
    return -math.expm1(-n)


# ---- Omori fit ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OmoriFit:
    """A fitted modified-Omori law ``n(t) = K / (c + t)^p`` (``t`` in hours, ``n`` in events/hour).

    Attributes:
        k: Productivity ``K`` (events·hour^(p−1)), > 0.
        c: Time offset ``c`` (hours), > 0.
        p: Decay exponent ``p``, in ``[0.3, 3.0]``.
    """

    k: float
    c: float
    p: float

    def rate_at(self, t_h: float) -> float:
        """Modelled event rate (events/hour) ``t_h`` hours after shut-in, ``t_h >= 0``."""
        return self.k / (self.c + t_h) ** self.p

    def expected_over(self, t_from_h: float, t_to_h: float) -> float:
        """Expected event count between ``t_from_h`` and ``t_to_h`` hours after shut-in.

        The analytic integral of ``K / (c + t)^p``; the ``p == 1`` singularity uses the log form.
        Written with ``log1p`` / ``expm1`` as
        ``K · (c + t_from)^(1−p) · expm1((1 − p) · ΔL) / (1 − p)``, ``ΔL = ln((c + t_to)/(c + t_from))``,
        which equals ``K/(1−p) · [(c + t)^(1−p)]`` but does not cancel catastrophically when ``p``
        is close to (yet not within ``1e-9`` of) 1 or the interval is short.
        """
        c = self.c
        delta_log = math.log1p((t_to_h - t_from_h) / (c + t_from_h))
        if math.isclose(self.p, 1.0):
            return self.k * delta_log
        exponent = 1.0 - self.p
        return self.k * (c + t_from_h) ** exponent * math.expm1(exponent * delta_log) / exponent


def _omori_log_model(
    t_h: npt.NDArray[np.float64], log_k: float, c: float, p: float
) -> npt.NDArray[np.float64]:
    """``log n(t) = log K − p · log(c + t)`` — the Omori law fitted in log space."""
    return log_k - p * np.log(c + t_h)


def fit_omori(
    t_since_shut_in: Sequence[float],
    rate: Sequence[float],
) -> OmoriFit | None:
    """Fit ``n(t) = K / (c + t)^p`` to binned post-shut-in event rates (Requirement 11.3).

    The fit is done in log space (``log n = log K − p·log(c + t)``) over the bins with a positive
    rate, by bounded least squares (``K > 0``, ``c > 0``, ``0.3 ≤ p ≤ 3``). It is deterministic: no
    randomness, a fixed initial guess. Bins with a zero rate are dropped because the log is
    undefined there; at least :data:`MIN_OMORI_BINS` positive-rate bins are required.

    Args:
        t_since_shut_in: Bin times, hours since shut-in, each finite and >= 0.
        rate: Event rate at each bin (events per hour), each finite and >= 0, same length as
            ``t_since_shut_in``.

    Returns:
        The :class:`OmoriFit`, or ``None`` when the rates cannot be fitted (too few positive-rate
        bins, the solver does not converge, or the result is not finite / out of bounds). Never an
        exception for a thin window, and never a non-finite parameter.

    Raises:
        ValueError: the two arrays differ in length, or hold a non-finite or negative value.
    """
    t_arr = np.asarray(t_since_shut_in, dtype=np.float64)
    r_arr = np.asarray(rate, dtype=np.float64)
    if t_arr.ndim != 1 or r_arr.ndim != 1:
        raise ValueError("t_since_shut_in and rate must be one-dimensional")
    if t_arr.shape != r_arr.shape:
        raise ValueError(
            f"t_since_shut_in and rate must have the same length, got {t_arr.shape} and {r_arr.shape}"
        )
    if not np.all(np.isfinite(t_arr)) or np.any(t_arr < 0.0):
        raise ValueError("t_since_shut_in must be finite and >= 0")
    if not np.all(np.isfinite(r_arr)) or np.any(r_arr < 0.0):
        raise ValueError("rate must be finite and >= 0")

    positive = r_arr > 0.0
    t_pos = t_arr[positive]
    r_pos = r_arr[positive]
    if t_pos.size < MIN_OMORI_BINS:
        return None

    log_r = np.log(r_pos)
    t_span = float(t_pos.max() - t_pos.min())
    c0 = max(0.1, 0.1 * t_span)
    log_k0 = float(np.mean(log_r) + 1.0 * math.log(c0 + float(np.median(t_pos))))
    c_upper = max(10.0, 10.0 * (float(t_pos.max()) + 1.0))
    bounds = ([-np.inf, 1e-6, _P_MIN], [np.inf, c_upper, _P_MAX])
    try:
        popt, _ = curve_fit(
            _omori_log_model,
            t_pos,
            log_r,
            p0=[log_k0, c0, 1.0],
            bounds=bounds,
            maxfev=10000,
        )
    except (RuntimeError, ValueError):
        return None

    log_k, c, p = (float(popt[0]), float(popt[1]), float(popt[2]))
    k = math.exp(log_k) if math.isfinite(log_k) else math.inf
    if not (math.isfinite(k) and k > 0.0 and math.isfinite(c) and c > 0.0 and math.isfinite(p)):
        return None
    return OmoriFit(k=k, c=c, p=p)


# ---- Input validation for ``forecast`` ----------------------------------------------------------


def _require_aware(t_utc: datetime) -> datetime:
    if not isinstance(t_utc, datetime):
        raise ValueError(f"t_utc must be a datetime, got {type(t_utc).__name__}")
    if t_utc.tzinfo is None or t_utc.utcoffset() is None:
        raise ValueError(f"t_utc must be timezone-aware (UTC), got naive {t_utc!r}")
    return t_utc.astimezone(timezone.utc)


def _check_rate_bpm(rate_bpm: float) -> float:
    rate_bpm = float(rate_bpm)
    if not math.isfinite(rate_bpm) or not (0.0 < rate_bpm <= MAX_RATE_BPM):
        raise ValueError(f"rate_bpm must be finite in (0, {MAX_RATE_BPM:g}], got {rate_bpm!r}")
    return rate_bpm


def _check_v_add_bbl(v_add_bbl: float) -> float:
    v_add_bbl = float(v_add_bbl)
    if not math.isfinite(v_add_bbl) or v_add_bbl < 0.0:
        raise ValueError(f"v_add_bbl must be finite and >= 0, got {v_add_bbl!r}")
    return v_add_bbl


def _check_shut_in_rate_bpm(shut_in_rate_bpm: float) -> float:
    shut_in_rate_bpm = float(shut_in_rate_bpm)
    if not math.isfinite(shut_in_rate_bpm) or shut_in_rate_bpm < 0.0:
        raise ValueError(f"shut_in_rate_bpm must be finite and >= 0, got {shut_in_rate_bpm!r}")
    return shut_in_rate_bpm


def _clean_m_values(m_values: Sequence[float]) -> list[float]:
    """Validated, deduplicated, ascending list of requested magnitudes within [MW_MIN, MW_MAX]."""
    cleaned: set[float] = set()
    for m in m_values:
        m = float(m)
        if not math.isfinite(m) or not (MW_MIN <= m <= MW_MAX):
            raise ValueError(f"every m must be finite in [{MW_MIN:g}, {MW_MAX:g}], got {m!r}")
        cleaned.add(m)
    if not cleaned:
        raise ValueError("m_values must hold at least one magnitude")
    return sorted(cleaned)


# ---- Forecast -----------------------------------------------------------------------------------


def _frame_time_utc(frame: TelemetryFrame) -> datetime:
    """``frame.t_utc`` in UTC; a naive frame time is an error."""
    ft = frame.t_utc
    if ft.tzinfo is None or ft.utcoffset() is None:
        raise ValueError(f"frame t_utc must be timezone-aware, got naive {ft!r}")
    return ft.astimezone(timezone.utc)


def _volume_to_clock(frames: Iterable[TelemetryFrame], t_utc: datetime) -> float:
    """Cumulative injected volume (bbl) at the last frame with ``t_utc <= clock``, or 0."""
    v_inj_bbl = 0.0
    best_t: datetime | None = None
    for frame in frames:
        ft = _frame_time_utc(frame)
        if ft <= t_utc and (best_t is None or ft >= best_t):
            best_t = ft
            v_inj_bbl = frame.v_inj_bbl
    return max(0.0, float(v_inj_bbl))


def _shut_in_at_clock(
    frames: Iterable[TelemetryFrame], t_utc: datetime, shut_in_rate_bpm: float
) -> datetime | None:
    """Shut-in time known at the clock (causal rule in the module docstring), or ``None``.

    Only frames with ``t_utc <= clock`` are used. ``None`` when there is no such frame, when the
    last of them (in time order, stable for equal times like
    :func:`~shutin_core.key_moments.find_shut_in`) is pumping (``q_slurry_bpm >
    shut_in_rate_bpm``), or when they hold no pumping-to-stopped transition. Otherwise the result
    of :func:`~shutin_core.key_moments.find_shut_in` on those frames, in UTC.
    """
    pre_clock = sorted(
        (f for f in frames if _frame_time_utc(f) <= t_utc),
        key=_frame_time_utc,
    )
    if not pre_clock or pre_clock[-1].q_slurry_bpm > shut_in_rate_bpm:
        return None  # no telemetry yet, or the pumps are running at the clock
    t_shut_in = find_shut_in(pre_clock, shut_in_rate_bpm)
    return t_shut_in.astimezone(timezone.utc) if t_shut_in is not None else None


def _shut_in_source(shut_in_rate_bpm: float) -> str:
    """``sources["shut_in"]``: the causal shut-in rule, with the pumping threshold used."""
    return (
        "shut-in as known at t_utc, from telemetry frames at or before t_utc only: known only "
        f"when the pumps are off at t_utc (the last frame at or before t_utc has q_slurry_bpm <= "
        f"{shut_in_rate_bpm:g} bpm), and then the last pumping-to-stopped transition of those "
        "frames (shutin_core.key_moments.find_shut_in); otherwise omori_status is no_shut_in_yet. "
        "It can be earlier than the bundle's shut_in key moment, which uses the whole stage "
        "(shutin_core.forecast)"
    )


def _omori_bins(
    post_events_h: Sequence[float], total_h: float, bin_minutes: float
) -> tuple[list[float], list[float]]:
    """Bin centres (h) and rates (events/h) for post-shut-in event times, last bin possibly short."""
    w_h = bin_minutes / 60.0
    edges = [0.0]
    while edges[-1] + w_h < total_h - 1e-12:
        edges.append(edges[-1] + w_h)
    edges.append(total_h)

    times = np.asarray(post_events_h, dtype=np.float64)
    centres: list[float] = []
    rates: list[float] = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        width = hi - lo
        if width <= 0.0:
            continue
        # Closed on the right for the final bin so an event exactly at the clock is counted.
        in_bin = (times >= lo) & (times < hi) if hi < total_h else (times >= lo) & (times <= hi)
        centres.append((lo + hi) / 2.0)
        rates.append(float(np.count_nonzero(in_bin)) / width)
    return centres, rates


def _above_mc(event: SeismicEvent, mc: float | None) -> bool:
    """Keep the event for the Omori rate: at or above Mc when Mc is known, else any event.

    Fitting the decay of the *complete* catalogue (events with a magnitude ≥ Mc) is standard; it
    avoids letting sub-completeness micro-seismicity dominate the rate and gives a physical ``p``.
    When no Mc is available (no magnitudes up to the clock) every non-check-shot event is used.
    """
    if mc is None:
        return True
    return event.mw is not None and math.isfinite(event.mw) and event.mw >= mc - 1e-9


def _build_omori(
    events: Sequence[SeismicEvent],
    t_shut_in: datetime | None,
    t_utc: datetime,
    *,
    mc: float | None,
    bin_minutes: float,
    horizon_h: float,
):
    """Omori status and, when fitted, the :class:`OmoriFit`, now-rate, remaining count, curve and
    the clock's offset from shut-in (hours, the "now" point on the curve).

    The rate is built from post-shut-in events at or above Mc (see :func:`_above_mc`).
    """
    if t_shut_in is None or t_utc <= t_shut_in:
        return "no_shut_in_yet", None, None, None, [], None

    total_h = (t_utc - t_shut_in).total_seconds() / _SECONDS_PER_HOUR
    post_h = [
        (e.origin_utc.astimezone(timezone.utc) - t_shut_in).total_seconds() / _SECONDS_PER_HOUR
        for e in events
        if _above_mc(e, mc) and t_shut_in < e.origin_utc.astimezone(timezone.utc) <= t_utc
    ]
    if len(post_h) < MIN_OMORI_EVENTS:
        return "insufficient_data", None, None, None, [], None

    centres, rates = _omori_bins(post_h, total_h, bin_minutes)
    fit = fit_omori(centres, rates)
    if fit is None:
        return "insufficient_data", None, None, None, [], None

    rate_now = fit.rate_at(total_h)
    remaining = fit.expected_over(total_h, total_h + horizon_h)
    if not (math.isfinite(rate_now) and math.isfinite(remaining)):
        return "insufficient_data", None, None, None, [], None

    t_grid = np.linspace(0.0, total_h + horizon_h, N_OMORI_CURVE_POINTS)
    curve = [
        OmoriCurvePoint(t_h_since_shut_in=float(t), rate_per_h=float(fit.rate_at(float(t))))
        for t in t_grid
    ]
    return "ok", fit, float(rate_now), float(remaining), curve, float(total_h)


def forecast(
    events_until_clock: Iterable[SeismicEvent],
    frames_until_clock: Iterable[TelemetryFrame],
    v_add_bbl: float,
    rate_bpm: float,
    m_values: Sequence[float],
    *,
    t_utc: datetime,
    stage: int | None = None,
    bin_width_mw: float = DEFAULT_BIN_WIDTH_MW,
    seed: int = DEFAULT_SEED,
    omori_bin_minutes: float = DEFAULT_OMORI_BIN_MINUTES,
    omori_horizon_h: float = DEFAULT_OMORI_HORIZON_H,
    shut_in_rate_bpm: float = DEFAULT_SHUT_IN_RATE_BPM,
) -> ForecastResult:
    """FORECAST what-if at the replay clock ``t_utc`` (Requirement 11).

    Only data up to the clock is used, and the clock is explicit and enforced here: events are kept
    when ``origin_utc <= t_utc`` and telemetry frames when ``t_utc <= clock``, so a caller that
    passes a whole stage gets exactly the result of passing the clock-filtered data. Check shots
    are dropped (:func:`~shutin_core.filters.events_for_stats`).

    Σ and ``b`` are estimated at ``M = Mc`` from the pre-clock events with a magnitude (Mc from
    :func:`~shutin_core.seismic_stats.completeness_mc`, ``b`` and ``N(≥Mc)`` from
    :func:`~shutin_core.seismic_stats.b_value_aki_utsu`, seeded for determinism). The expected count
    and probability for each requested ``m`` use the added volume ``v_add_bbl``. After shut-in the
    Omori decay is fitted to the post-shut-in rate and extrapolated over ``omori_horizon_h``.

    The shut-in time follows the causal rule of the module docstring: it is found on the frames at
    or before the clock (:func:`~shutin_core.key_moments.find_shut_in`), and only when the pumps
    are off at the clock (the last such frame has ``q_slurry_bpm <= shut_in_rate_bpm``). When the
    pumps are running at the clock, or no pumping-to-stopped transition precedes it,
    ``omori_status`` is ``no_shut_in_yet``. A mid-job pause followed by more pumping is therefore
    never taken as shut-in while the pumps run, and the shut-in known at a mid-job clock can be
    earlier than the bundle's ``shut_in`` key moment (computed on the whole stage).
    ``shut_in_utc`` is the shut-in used (``None`` with ``no_shut_in_yet``), and ``omori_t_now_h``
    the hours from it to the clock (only with ``omori_status == "ok"``), the "now" point on
    ``omori_curve``.

    ``rate_bpm`` does not enter Σ or the G–R count; it is recorded and used only for the
    added-injection duration ``v_add_bbl / rate_bpm`` (``duration_min``).

    Args:
        events_until_clock: Catalogue events of the stage, any order, check shots allowed. Filtered
            to ``origin_utc <= t_utc`` here.
        frames_until_clock: Telemetry frames of the stage, any order. Filtered to ``t_utc <= clock``
            here; the cumulative injected volume is taken from the last frame at or before the
            clock, and the shut-in time is found on the filtered frames only.
        v_add_bbl: Additional volume to pump in the what-if (bbl), >= 0.
        rate_bpm: Injection rate for the added volume (bbl/min), in ``(0, 120]``.
        m_values: Magnitudes to report ``N(≥m)`` and ``P(M ≥ m)`` for; deduplicated and sorted,
            each finite in ``[-3, 4]``.
        t_utc: Replay clock, timezone-aware (keyword-only, required).
        stage: Stage number, recorded on the result for provenance.
        bin_width_mw: Magnitude bin width for Mc and ``b``, > 0.
        seed: Seed for the b-value bootstrap (fixed by default for reproducible output).
        omori_bin_minutes: Width of the post-shut-in rate bins (minutes).
        omori_horizon_h: Horizon the expected remaining count is integrated over (hours).
        shut_in_rate_bpm: Pumping threshold (bpm), finite and >= 0: the pumps are off at or below
            it. Used for the "pumps off at the clock" check and for
            :func:`~shutin_core.key_moments.find_shut_in`.

    Returns:
        A :class:`~shutin_core.schemas.ForecastResult`. ``status`` is ``ok`` when Σ, ``b`` and the
        per-``m`` rows are populated; ``insufficient_events`` when there are too few magnitudes for a
        b-value; ``no_injected_volume`` when no volume was injected up to the clock. The Omori part
        carries its own ``omori_status``. No field is ever ``NaN`` or ``inf``.

    Raises:
        ValueError: ``t_utc`` is naive or not a datetime; ``rate_bpm`` out of ``(0, 120]``;
            ``v_add_bbl`` < 0; ``m_values`` empty or holding an out-of-range/non-finite value; a
            frame time is naive; ``shut_in_rate_bpm`` is negative or not finite; or
            ``bin_width_mw`` is invalid.
    """
    t_utc = _require_aware(t_utc)
    v_add_bbl = _check_v_add_bbl(v_add_bbl)
    rate_bpm = _check_rate_bpm(rate_bpm)
    m_list = _clean_m_values(m_values)
    shut_in_rate_bpm = _check_shut_in_rate_bpm(shut_in_rate_bpm)

    # Clock filtering: events at or before the clock (check shots dropped), frames at or before it.
    pre_clock_events = [
        e for e in events_for_stats(events_until_clock)
        if e.origin_utc.astimezone(timezone.utc) <= t_utc
    ]
    frames_list = list(frames_until_clock)
    v_inj_bbl_to_clock = _volume_to_clock(frames_list, t_utc)
    duration_min = v_add_bbl / rate_bpm if v_add_bbl > 0.0 else None

    # Magnitude of completeness up to the clock: needed for b/Σ and for the Omori rate filter.
    magnitudes = [e.mw for e in pre_clock_events if e.mw is not None and math.isfinite(e.mw)]
    mc = completeness_mc(magnitudes, bin_width_mw) if magnitudes else None

    # Omori is independent of Σ/b, so compute it whatever the seismogenic-index status.
    # Shut-in as known at the clock: frames after the clock are never looked at (causal rule).
    t_shut_in = _shut_in_at_clock(frames_list, t_utc, shut_in_rate_bpm)
    omori_status, omori_fit, rate_now, remaining, curve, t_now_h = _build_omori(
        pre_clock_events,
        t_shut_in,
        t_utc,
        mc=mc,
        bin_minutes=omori_bin_minutes,
        horizon_h=omori_horizon_h,
    )

    sources = {
        "sigma": "shutin_core.forecast.seismogenic_index (domain-physics.md)",
        "b": "shutin_core.seismic_stats.b_value_aki_utsu (Aki-Utsu MLE)",
        "mc": "shutin_core.seismic_stats.completeness_mc (max curvature + 0.2)",
        "expected_n_ge_m": "shutin_core.forecast.expected_n_ge_m (Gutenberg-Richter)",
        "prob_m_ge": "shutin_core.forecast.prob_m_ge (Poisson 1 - exp(-N))",
        "v_inj_bbl_to_clock": "telemetry cumulative volume at the clock (GDR 1379)",
        "omori": "shutin_core.forecast.fit_omori (modified Omori law)",
        "shut_in": _shut_in_source(shut_in_rate_bpm),
    }
    parameters_used: dict[str, float] = {
        "v_add_bbl": v_add_bbl,
        "rate_bpm": rate_bpm,
        "v_inj_bbl_to_clock": v_inj_bbl_to_clock,
        "v_inj_m3_to_clock": float(bbl_to_m3(v_inj_bbl_to_clock)),
        "bin_width_mw": float(bin_width_mw),
    }
    if duration_min is not None:
        parameters_used["duration_min"] = duration_min

    omori_params = (
        {"k": omori_fit.k, "c": omori_fit.c, "p": omori_fit.p} if omori_fit is not None else None
    )
    base = dict(
        t_utc=t_utc,
        stage=stage,
        v_inj_bbl_to_clock=v_inj_bbl_to_clock,
        v_add_bbl=v_add_bbl,
        rate_bpm=rate_bpm,
        duration_min=duration_min,
        omori_status=omori_status,
        omori_params=omori_params,
        omori_rate_now_per_h=rate_now,
        omori_expected_remaining=remaining,
        omori_horizon_h=omori_horizon_h if omori_status == "ok" else None,
        omori_curve=curve,
        shut_in_utc=t_shut_in if omori_status != "no_shut_in_yet" else None,
        omori_t_now_h=t_now_h,
        sources=sources,
    )
    if omori_fit is not None:
        parameters_used.update({"omori_k": omori_fit.k, "omori_c": omori_fit.c, "omori_p": omori_fit.p})

    # Seismogenic index + Gutenberg–Richter (Mc already computed above for the Omori filter).
    if mc is None:
        return ForecastResult(
            status="insufficient_events",
            sigma=None,
            b=None,
            parameters_used=parameters_used,
            **base,
        )

    b_result = b_value_aki_utsu(
        magnitudes, mc, bin_width_mw, n_bootstrap=DEFAULT_N_BOOTSTRAP, seed=seed
    )
    if isinstance(b_result, InsufficientData):
        return ForecastResult(
            status="insufficient_events",
            sigma=None,
            b=None,
            mc=mc,
            n_ge_mc=b_result.n_above_mc,
            parameters_used=parameters_used,
            **base,
        )

    b = b_result.b
    n_ge_mc = b_result.n_above_mc
    if v_inj_bbl_to_clock <= 0.0:
        return ForecastResult(
            status="no_injected_volume",
            sigma=None,
            b=b,
            mc=mc,
            n_ge_mc=n_ge_mc,
            parameters_used=parameters_used,
            **base,
        )

    sigma = seismogenic_index(n_ge_mc, v_inj_bbl_to_clock, b, mc)
    rows = [
        ForecastMagnitudeRow(
            m=m,
            expected_n_ge_m=(n := expected_n_ge_m(sigma, b, v_add_bbl, m)),
            prob_m_ge=prob_m_ge(n),
        )
        for m in m_list
    ]
    parameters_used.update({"mc": mc, "b": b, "sigma": sigma, "n_ge_mc": float(n_ge_mc)})
    return ForecastResult(
        status="ok",
        sigma=sigma,
        b=b,
        mc=mc,
        n_ge_mc=n_ge_mc,
        rows=rows,
        parameters_used=parameters_used,
        **base,
    )
