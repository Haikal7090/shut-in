"""Bounded Hypothesis primitives shared by all ``shutin_core`` tests.

Ranges follow the "Valid ranges" section of ``.kiro/steering/domain-physics.md``. Composite
strategies specific to one module live in that module's test file; this module holds only the
primitives.

Each factory returns the full valid range by default and accepts a narrower sub-range, for
example ``dip_deg(15.0, 80.0)`` for the plane-recovery property. A sub-range outside the valid
range raises ``ValueError``, so a test cannot silently generate unphysical inputs. NaN and
infinities are never generated.

Usage::

    from tests.strategies import mw, pressure_psi
"""

from __future__ import annotations

from hypothesis import strategies as st
from hypothesis.strategies import SearchStrategy

# Valid ranges (inclusive unless noted).
MW_RANGE = (-3.0, 4.0)
PRESSURE_PSI_RANGE = (0.0, 15_000.0)
RATE_BPM_RANGE = (0.0, 120.0)
DEPTH_TVD_FT_RANGE = (0.0, 12_000.0)
B_VALUE_RANGE = (0.3, 3.0)
MU_RANGE = (0.3, 1.0)
STRIKE_DEG_RANGE = (0.0, 360.0)  # half-open [0, 360): 360° is the same azimuth as 0°
DIP_DEG_RANGE = (0.0, 90.0)


def _bounded_floats(
    name: str,
    valid: tuple[float, float],
    min_value: float | None,
    max_value: float | None,
    *,
    exclude_max: bool = False,
) -> SearchStrategy[float]:
    lo, hi = valid
    min_value = lo if min_value is None else float(min_value)
    max_value = hi if max_value is None else float(max_value)
    if not lo <= min_value <= max_value <= hi:
        raise ValueError(
            f"{name} sub-range [{min_value}, {max_value}] must lie within [{lo}, {hi}]"
        )
    if exclude_max and min_value >= max_value:
        raise ValueError(f"{name} sub-range [{min_value}, {max_value}) is empty")
    return st.floats(
        min_value=min_value,
        max_value=max_value,
        exclude_max=exclude_max,
        allow_nan=False,
        allow_infinity=False,
    )


def mw(min_value: float | None = None, max_value: float | None = None) -> SearchStrategy[float]:
    """Moment magnitude Mw in [-3, 4]."""
    return _bounded_floats("Mw", MW_RANGE, min_value, max_value)


def pressure_psi(
    min_value: float | None = None, max_value: float | None = None
) -> SearchStrategy[float]:
    """Pressure in psi, [0, 15000]."""
    return _bounded_floats("pressure_psi", PRESSURE_PSI_RANGE, min_value, max_value)


def rate_bpm(
    min_value: float | None = None, max_value: float | None = None
) -> SearchStrategy[float]:
    """Slurry rate in bpm, [0, 120]."""
    return _bounded_floats("rate_bpm", RATE_BPM_RANGE, min_value, max_value)


def depth_tvd_ft(
    min_value: float | None = None, max_value: float | None = None
) -> SearchStrategy[float]:
    """True vertical depth in ft (positive down), [0, 12000]."""
    return _bounded_floats("depth_tvd_ft", DEPTH_TVD_FT_RANGE, min_value, max_value)


def b_value(
    min_value: float | None = None, max_value: float | None = None
) -> SearchStrategy[float]:
    """Gutenberg-Richter b-value, [0.3, 3.0]."""
    return _bounded_floats("b_value", B_VALUE_RANGE, min_value, max_value)


def mu(min_value: float | None = None, max_value: float | None = None) -> SearchStrategy[float]:
    """Friction coefficient μ, [0.3, 1.0]."""
    return _bounded_floats("mu", MU_RANGE, min_value, max_value)


def strike_deg(
    min_value: float | None = None, max_value: float | None = None
) -> SearchStrategy[float]:
    """Strike in degrees (right-hand rule), [0, 360). The upper end is excluded at 360°."""
    max_value = STRIKE_DEG_RANGE[1] if max_value is None else float(max_value)
    return _bounded_floats(
        "strike_deg",
        STRIKE_DEG_RANGE,
        min_value,
        max_value,
        exclude_max=max_value == STRIKE_DEG_RANGE[1],
    )


def dip_deg(min_value: float | None = None, max_value: float | None = None) -> SearchStrategy[float]:
    """Dip in degrees, [0, 90]."""
    return _bounded_floats("dip_deg", DIP_DEG_RANGE, min_value, max_value)
