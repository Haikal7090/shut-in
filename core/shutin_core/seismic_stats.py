"""Seismic statistics: magnitude of completeness, Aki–Utsu b-value with bootstrap, window stats.

Formulas (``domain-physics.md``, Requirement 6):

* **Mc** = magnitude of maximum curvature + 0.2. The maximum-curvature magnitude is the mode of
  the binned, non-cumulative frequency–magnitude distribution (Wiemer & Wyss 2000); the +0.2
  correction compensates its known underestimate of Mc (Woessner & Wiemer 2005).
* **b-value** (Aki 1965, with Utsu's binning correction):
  ``b = log10(e) / (mean(M) − (Mc − ΔM/2))`` over the events with ``M ≥ Mc``.
* **Uncertainty**: a non-parametric bootstrap of the events above Mc (Mc held fixed) gives
  ``b_std`` and a 95 % percentile confidence interval.

Binning. Both :func:`completeness_mc` and :func:`b_value_aki_utsu` first round each magnitude to
the nearest multiple of ``bin_width`` (ΔM), with ties rounded up (toward larger magnitude). The
catalogue gives ``MomMag`` to two decimals, so binning is what makes the ``ΔM/2`` correction in
the b-value formula correct: a bin centred on ``Mc`` collects raw magnitudes from ``Mc − ΔM/2``.
The ``M ≥ Mc`` selection compares binned magnitudes with ``Mc − 1e-9`` so float noise in a bin
centre (``0.30000000000000004``) does not drop the bin at Mc.

Every function here is pure: no I/O and no global state other than the constants below. The only
non-determinism is the bootstrap when ``seed`` is ``None``; pass an integer seed for reproducible
results.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Final

import numpy as np
import numpy.typing as npt

from shutin_core.filters import events_for_stats
from shutin_core.schemas import (
    BValueResult,
    InsufficientData,
    QualityTier,
    SeismicEvent,
    SeismicStats,
)

__all__ = [
    "B_CI_LEVEL",
    "DEFAULT_BIN_WIDTH_MW",
    "DEFAULT_N_BOOTSTRAP",
    "MC_CORRECTION_MW",
    "MIN_EVENTS_ABOVE_MC",
    "b_value_aki_utsu",
    "completeness_mc",
    "window_events",
    "window_stats",
]

MIN_EVENTS_ABOVE_MC: Final[int] = 50
"""Fewest events at or above Mc for which a b-value is returned (Requirement 6.2)."""

MC_CORRECTION_MW: Final[float] = 0.2
"""Correction added to the maximum-curvature magnitude to get Mc (Woessner & Wiemer 2005)."""

DEFAULT_BIN_WIDTH_MW: Final[float] = 0.1
"""Default magnitude bin width ΔM."""

DEFAULT_N_BOOTSTRAP: Final[int] = 200
"""Default number of bootstrap resamples for the b-value uncertainty."""

B_CI_LEVEL: Final[float] = 0.95
"""Confidence level of the bootstrap interval ``[b_ci_low, b_ci_high]``."""

_LOG10_E: Final[float] = math.log10(math.e)

_BIN_EPS: Final[float] = 1e-9
"""Nudge, in bin units, so that exact half-bin magnitudes such as 0.15 round up despite float error."""

_MAG_TOL: Final[float] = 1e-9
"""Tolerance, in magnitude units, of the ``M ≥ Mc`` comparison on binned magnitudes."""

_ROUND_DECIMALS: Final[int] = 10
"""Mc is rounded to this many decimals to strip float noise from ``bin centre + 0.2``."""

# Rank of each statistics-eligible tier, from best to worst location quality. ``min_quality``
# keeps every event whose rank is at most the rank of the requested tier.
_QUALITY_RANK: Final[dict[QualityTier, int]] = {
    QualityTier.verified: 0,
    QualityTier.low_confidence: 1,
    QualityTier.unlocated: 2,
}


# ---- Input checks and binning -------------------------------------------------------------------


def _check_bin_width(bin_width: float) -> float:
    bin_width = float(bin_width)
    if not (math.isfinite(bin_width) and bin_width > 0.0):
        raise ValueError(f"bin_width must be finite and > 0, got {bin_width!r}")
    return bin_width


def _check_n_bootstrap(n_bootstrap: int) -> int:
    if isinstance(n_bootstrap, bool) or not isinstance(n_bootstrap, (int, np.integer)):
        raise ValueError(f"n_bootstrap must be an integer >= 2, got {n_bootstrap!r}")
    if n_bootstrap < 2:
        raise ValueError(f"n_bootstrap must be an integer >= 2, got {n_bootstrap}")
    return int(n_bootstrap)


def _as_magnitudes(magnitudes: Sequence[float]) -> npt.NDArray[np.float64]:
    """Magnitudes as a 1-D float array; reject missing or non-finite values."""
    m = np.asarray(magnitudes, dtype=np.float64)
    if m.ndim != 1:
        raise ValueError(f"magnitudes must be one-dimensional, got shape {m.shape}")
    if not np.all(np.isfinite(m)):
        raise ValueError(
            "magnitudes must all be finite; drop missing (None) magnitudes before calling"
        )
    return m


def _bin_indices(m: npt.NDArray[np.float64], bin_width: float) -> npt.NDArray[np.int64]:
    """Index ``k`` of the bin centred on ``k · bin_width`` that holds each magnitude.

    Rounds to the nearest bin centre, ties up (toward larger magnitude).
    """
    return np.floor(m / bin_width + 0.5 + _BIN_EPS).astype(np.int64)


# ---- Magnitude of completeness ------------------------------------------------------------------


def completeness_mc(magnitudes: Sequence[float], bin_width: float = DEFAULT_BIN_WIDTH_MW) -> float:
    """Magnitude of completeness by maximum curvature + 0.2.

    The magnitudes are binned to the nearest multiple of ``bin_width`` (ties up), the
    non-cumulative count per bin is formed, and the bin centre with the highest count (the
    maximum-curvature magnitude) is returned plus :data:`MC_CORRECTION_MW`. When several bins
    share the highest count, the lowest-magnitude bin wins.

    Args:
        magnitudes: Moment magnitudes Mw. Missing magnitudes must be removed first.
        bin_width: Magnitude bin width ΔM, > 0.

    Returns:
        Mc in Mw units, rounded to 10 decimals to remove float noise.

    Raises:
        ValueError: ``magnitudes`` is empty, not 1-D, or holds a non-finite value (NaN, inf, or a
            ``None`` converted to NaN); or ``bin_width`` is not finite and positive.
    """
    bin_width = _check_bin_width(bin_width)
    m = _as_magnitudes(magnitudes)
    if m.size == 0:
        raise ValueError("completeness_mc needs at least one magnitude, got none")

    k = _bin_indices(m, bin_width)
    k_values, counts = np.unique(k, return_counts=True)  # k_values ascending
    k_mode = int(k_values[np.argmax(counts)])  # argmax returns the first (lowest-bin) maximum
    return round(k_mode * bin_width + MC_CORRECTION_MW, _ROUND_DECIMALS)


# ---- b-value ------------------------------------------------------------------------------------


def _b_from_mean(mean_mw: npt.ArrayLike, mc: float, bin_width: float) -> npt.NDArray[np.float64]:
    """Aki–Utsu MLE ``log10(e) / (mean(M) − (Mc − ΔM/2))``; NaN where the denominator is ≤ 0."""
    denom = np.asarray(mean_mw, dtype=np.float64) - (mc - bin_width / 2.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(denom > 0.0, _LOG10_E / denom, np.nan)


def b_value_aki_utsu(
    magnitudes: Sequence[float],
    mc: float,
    bin_width: float = DEFAULT_BIN_WIDTH_MW,
    n_bootstrap: int = DEFAULT_N_BOOTSTRAP,
    seed: int | None = None,
) -> BValueResult | InsufficientData:
    """Gutenberg–Richter b-value by the Aki–Utsu maximum-likelihood estimator, with a bootstrap.

    Magnitudes are binned as in :func:`completeness_mc`, then the events with binned
    ``M ≥ Mc`` (tolerance 1e-9) are kept and ``b = log10(e) / (mean(M) − (Mc − ΔM/2))``.

    Uncertainty: ``n_bootstrap`` resamples, each drawing as many events as are above Mc, with
    replacement, from the events above Mc; Mc stays fixed. Drawing events with replacement from
    binned data is the same as drawing the per-bin counts from a multinomial with the observed
    bin frequencies, which is how it is computed (cost ∝ resamples × bins, not × events).
    ``b_std`` is the sample standard deviation (ddof = 1) of the resampled b-values.
    ``[b_ci_low, b_ci_high]`` is the 95 % percentile interval (2.5th and 97.5th percentiles),
    widened to include ``b`` itself if needed, so ``b_ci_low ≤ b ≤ b_ci_high`` always holds.

    Non-value paths: :class:`InsufficientData` is returned, never a number and never an
    exception, when fewer than :data:`MIN_EVENTS_ABOVE_MC` (50) events are above Mc, including
    an empty input (Requirement 6.2). The denominator is at least ``ΔM/2 − 1e-9`` for every
    validated input, so b is always positive and finite when returned (Requirement 6.3); a
    non-positive or non-finite denominator is still guarded and also yields
    :class:`InsufficientData`.

    Args:
        magnitudes: Moment magnitudes Mw. Missing magnitudes must be removed first.
        mc: Magnitude of completeness, normally from :func:`completeness_mc`.
        bin_width: Magnitude bin width ΔM, > 0. Use the value Mc was computed with.
        n_bootstrap: Number of bootstrap resamples, >= 2.
        seed: Seed for ``numpy.random.default_rng``. ``None`` draws fresh OS entropy, so the
            bootstrap fields change between calls; pass an integer for reproducible output.

    Returns:
        :class:`BValueResult` with ``b``, ``mc``, ``n_above_mc``, ``b_std``, ``b_ci_low`` and
        ``b_ci_high``; or :class:`InsufficientData` with ``n_above_mc`` and ``required = 50``.

    Raises:
        ValueError: ``magnitudes`` is not 1-D or holds a non-finite value; ``mc`` is not finite;
            ``bin_width`` is not finite and positive; or ``n_bootstrap`` is not an integer >= 2.
    """
    bin_width = _check_bin_width(bin_width)
    mc = float(mc)
    if not math.isfinite(mc):
        raise ValueError(f"mc must be finite, got {mc!r}")
    n_bootstrap = _check_n_bootstrap(n_bootstrap)
    m = _as_magnitudes(magnitudes)

    k = _bin_indices(m, bin_width)
    k_above = k[k * bin_width >= mc - _MAG_TOL]
    n_above = int(k_above.size)
    if n_above < MIN_EVENTS_ABOVE_MC:
        return InsufficientData(n_above_mc=n_above, required=MIN_EVENTS_ABOVE_MC)

    k_values, counts = np.unique(k_above, return_counts=True)
    m_values = k_values * bin_width
    b = float(_b_from_mean(np.dot(counts, m_values) / n_above, mc, bin_width))
    if not (math.isfinite(b) and b > 0.0):
        # Unreachable for validated input (see docstring); never return an invalid number.
        return InsufficientData(n_above_mc=n_above, required=MIN_EVENTS_ABOVE_MC)

    rng = np.random.default_rng(seed)
    boot_counts = rng.multinomial(n_above, counts / n_above, size=n_bootstrap)
    b_boot = _b_from_mean(boot_counts @ m_values / n_above, mc, bin_width)
    b_boot = b_boot[np.isfinite(b_boot) & (b_boot > 0.0)]
    if b_boot.size < 2:
        # Also unreachable: every resample has the same positive denominator bound as b.
        return InsufficientData(n_above_mc=n_above, required=MIN_EVENTS_ABOVE_MC)

    tail_pct = 50.0 * (1.0 - B_CI_LEVEL)
    ci_low, ci_high = np.percentile(b_boot, [tail_pct, 100.0 - tail_pct])
    return BValueResult(
        b=b,
        mc=mc,
        n_above_mc=n_above,
        b_std=float(np.std(b_boot, ddof=1)),
        b_ci_low=min(float(ci_low), b),
        b_ci_high=max(float(ci_high), b),
    )


# ---- Window statistics --------------------------------------------------------------------------


def _check_aware(name: str, t: datetime) -> None:
    if not isinstance(t, datetime):
        raise ValueError(f"{name} must be a datetime, got {type(t).__name__}")
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware (UTC), got naive {t.isoformat()}")


def window_events(
    events: Iterable[SeismicEvent],
    t_from: datetime,
    t_to: datetime,
    min_quality: QualityTier | None = None,
) -> list[SeismicEvent]:
    """The events of a time window that :func:`window_stats` computes its statistics from.

    This is the selection step of :func:`window_stats` on its own, so an event list and the
    statistics of the same window always agree (``len(window_events(...)) == window_stats(...).count``).
    Selection, in order: check shots dropped (:func:`~shutin_core.filters.events_for_stats`),
    ``t_from <= origin_utc <= t_to`` (closed at both ends), then the ``min_quality`` gate described
    in :func:`window_stats`. Events with a missing ``mw`` are kept.

    Args:
        events: Catalogue events in any order; check shots may be included.
        t_from: Window start, timezone-aware.
        t_to: Window end, timezone-aware, ``>= t_from``.
        min_quality: Worst location tier to keep (``QualityTier`` or its string value), or
            ``None`` for all non-check-shot events.

    Returns:
        A new list of the selected events, in input order. The events are the input instances.

    Raises:
        ValueError: ``t_from`` or ``t_to`` is naive or not a datetime; ``t_from > t_to``; or
            ``min_quality`` is ``check_shot`` or not a quality tier.
    """
    _check_aware("t_from", t_from)
    _check_aware("t_to", t_to)
    if t_from > t_to:
        raise ValueError(
            f"t_from ({t_from.isoformat()}) must not be after t_to ({t_to.isoformat()})"
        )
    if min_quality is None:
        max_rank = _QUALITY_RANK[QualityTier.unlocated]
    else:
        tier = QualityTier(min_quality)
        if tier not in _QUALITY_RANK:
            raise ValueError(
                "min_quality must be verified, low_confidence, unlocated or None, "
                f"got {tier.value!r}"
            )
        max_rank = _QUALITY_RANK[tier]

    return [
        e
        for e in events_for_stats(events)
        if t_from <= e.origin_utc <= t_to and _QUALITY_RANK[e.quality] <= max_rank
    ]


def window_stats(
    events: Iterable[SeismicEvent],
    t_from: datetime,
    t_to: datetime,
    min_quality: QualityTier | None = None,
    *,
    bin_width: float = DEFAULT_BIN_WIDTH_MW,
    n_bootstrap: int = DEFAULT_N_BOOTSTRAP,
    seed: int | None = None,
) -> SeismicStats:
    """Count, largest Mw, Mc and b-value of the events in a time window.

    Selection (:func:`window_events`), in order:

    1. :func:`~shutin_core.filters.events_for_stats` drops check shots (Requirement 2.4).
    2. Time window: ``t_from <= origin_utc <= t_to``, closed at both ends, so a window ending
       at the replay clock includes an event at exactly that instant (as ``visible_events`` does).
    3. Location quality, from best to worst ``verified`` > ``low_confidence`` > ``unlocated``:
       ``min_quality`` keeps the events at that tier or better. ``verified`` keeps only verified
       (L2) events; ``low_confidence`` keeps verified + low-confidence; ``unlocated`` or ``None``
       keeps every non-check-shot event.

    ``count`` is the number of selected events, including those without a magnitude. ``mw_max``,
    ``mc`` and ``b`` use only the selected events with a finite ``mw`` (``None`` is ignored).
    With no such magnitude, ``mw_max`` and ``mc`` are ``None`` and ``b`` is
    ``InsufficientData(n_above_mc=0)``; with fewer than 50 events above Mc, ``b`` is
    :class:`InsufficientData` (see :func:`b_value_aki_utsu`). ``b`` is never ``None`` here.

    Args:
        events: Catalogue events in any order; check shots may be included.
        t_from: Window start, timezone-aware.
        t_to: Window end, timezone-aware, ``>= t_from``.
        min_quality: Worst location tier to keep (``QualityTier`` or its string value), or
            ``None`` for all non-check-shot events.
        bin_width: Magnitude bin width ΔM for Mc and b, > 0.
        n_bootstrap: Bootstrap resamples for the b-value uncertainty, >= 2.
        seed: Bootstrap seed; ``None`` is non-deterministic.

    Returns:
        :class:`SeismicStats` for the window.

    Raises:
        ValueError: ``t_from`` or ``t_to`` is naive or not a datetime; ``t_from > t_to``;
            ``min_quality`` is ``check_shot`` or not a quality tier; or a bin-width / bootstrap
            argument is invalid.
    """
    selected = window_events(events, t_from, t_to, min_quality)
    magnitudes = [e.mw for e in selected if e.mw is not None and math.isfinite(e.mw)]

    if not magnitudes:
        # Validate the statistics arguments even when there is nothing to compute.
        _check_bin_width(bin_width)
        _check_n_bootstrap(n_bootstrap)
        return SeismicStats(
            count=len(selected),
            mw_max=None,
            mc=None,
            b=InsufficientData(n_above_mc=0, required=MIN_EVENTS_ABOVE_MC),
        )

    mc = completeness_mc(magnitudes, bin_width)
    b = b_value_aki_utsu(magnitudes, mc, bin_width, n_bootstrap=n_bootstrap, seed=seed)
    return SeismicStats(count=len(selected), mw_max=float(max(magnitudes)), mc=mc, b=b)
