"""Explicit unit conversions between SHUT-IN field units and SI.

The core and the UI work in field units (psi, bbl, bpm, ft, °F). SI appears only inside formulas
that need it (for example the seismogenic index uses injected volume in m³), and the conversion
happens at the function boundary through the helpers below.

Every function is pure and linear: it multiplies its input by a named constant. The input may be
a Python ``float``/``int``, a numpy scalar, or a numpy array; the result has the matching type
(``float`` in, ``float`` out; array in, array of the same shape out). Lists are not accepted:
pass ``np.asarray(values)`` instead.

Constants:

- ``M3_PER_BBL = 0.158987``: the project convention from ``domain-physics.md`` (US oil barrel,
  42 US gal = 0.158987294928 m³, rounded to 6 significant figures).
- ``PA_PER_PSI = 6894.757293168361``: exact (1 lbf / in², with 1 lbf = 4.4482216152605 N and
  1 in = 0.0254 m).
- ``M_PER_FT = 0.3048``: exact (international foot).
- ``KPA_PER_M_PER_PSI_PER_FT = 22.6206``: the project convention used in
  ``config/stress_state.yaml``. It is ``PA_PER_PSI / M_PER_FT / 1000 = 22.62059...`` rounded to
  6 significant figures, so composing :func:`psi_to_pa` and :func:`ft_to_m` agrees with
  :func:`psi_per_ft_to_kpa_per_m` to about 2e-7 relative.
"""

from __future__ import annotations

import math
from typing import Any, Final, TypeVar

import numpy as np
import numpy.typing as npt

__all__ = [
    "DEG_PER_RAD",
    "KPA_PER_M_PER_PSI_PER_FT",
    "M3_PER_BBL",
    "M_PER_FT",
    "PA_PER_PSI",
    "RAD_PER_DEG",
    "S_PER_MIN",
    "bbl_to_m3",
    "deg_to_rad",
    "ft_to_m",
    "kpa_per_m_to_psi_per_ft",
    "m3_to_bbl",
    "m_to_ft",
    "minutes_to_seconds",
    "pa_to_psi",
    "psi_per_ft_to_kpa_per_m",
    "psi_to_pa",
    "rad_to_deg",
    "seconds_to_minutes",
]

# A scalar or a numpy array of floats. The return type follows the input type.
FloatOrArray = TypeVar("FloatOrArray", float, npt.NDArray[np.floating[Any]])

M3_PER_BBL: Final[float] = 0.158987
"""Cubic metres per US oil barrel (project convention, ``domain-physics.md``)."""

PA_PER_PSI: Final[float] = 6894.757293168361
"""Pascals per psi (exact)."""

M_PER_FT: Final[float] = 0.3048
"""Metres per international foot (exact)."""

KPA_PER_M_PER_PSI_PER_FT: Final[float] = 22.6206
"""kPa/m per psi/ft (project convention, ``config/stress_state.yaml``)."""

RAD_PER_DEG: Final[float] = math.pi / 180.0
"""Radians per degree."""

DEG_PER_RAD: Final[float] = 180.0 / math.pi
"""Degrees per radian."""

S_PER_MIN: Final[float] = 60.0
"""Seconds per minute."""


# ---- Volume -------------------------------------------------------------------------------------


def bbl_to_m3(v_bbl: FloatOrArray) -> FloatOrArray:
    """Convert volume from barrels to cubic metres.

    Args:
        v_bbl: Volume in bbl (US oil barrel).

    Returns:
        Volume in m³, using 1 bbl = 0.158987 m³.
    """
    return v_bbl * M3_PER_BBL


def m3_to_bbl(v_m3: FloatOrArray) -> FloatOrArray:
    """Convert volume from cubic metres to barrels.

    Args:
        v_m3: Volume in m³.

    Returns:
        Volume in bbl (US oil barrel), using 1 bbl = 0.158987 m³.
    """
    return v_m3 / M3_PER_BBL


# ---- Pressure -----------------------------------------------------------------------------------


def psi_to_pa(p_psi: FloatOrArray) -> FloatOrArray:
    """Convert pressure or stress from psi to pascals.

    Args:
        p_psi: Pressure in psi.

    Returns:
        Pressure in Pa, using 1 psi = 6894.757293168361 Pa (exact).
    """
    return p_psi * PA_PER_PSI


def pa_to_psi(p_pa: FloatOrArray) -> FloatOrArray:
    """Convert pressure or stress from pascals to psi.

    Args:
        p_pa: Pressure in Pa.

    Returns:
        Pressure in psi, using 1 psi = 6894.757293168361 Pa (exact).
    """
    return p_pa / PA_PER_PSI


# ---- Length -------------------------------------------------------------------------------------


def ft_to_m(length_ft: FloatOrArray) -> FloatOrArray:
    """Convert length or depth from feet to metres.

    Args:
        length_ft: Length in ft (international foot).

    Returns:
        Length in m, using 1 ft = 0.3048 m (exact).
    """
    return length_ft * M_PER_FT


def m_to_ft(length_m: FloatOrArray) -> FloatOrArray:
    """Convert length or depth from metres to feet.

    Args:
        length_m: Length in m.

    Returns:
        Length in ft (international foot), using 1 ft = 0.3048 m (exact).
    """
    return length_m / M_PER_FT


# ---- Pressure / stress gradient -----------------------------------------------------------------


def psi_per_ft_to_kpa_per_m(gradient_psi_per_ft: FloatOrArray) -> FloatOrArray:
    """Convert a pressure or stress gradient from psi/ft to kPa/m.

    Args:
        gradient_psi_per_ft: Gradient in psi/ft.

    Returns:
        Gradient in kPa/m, using 1 psi/ft = 22.6206 kPa/m.
    """
    return gradient_psi_per_ft * KPA_PER_M_PER_PSI_PER_FT


def kpa_per_m_to_psi_per_ft(gradient_kpa_per_m: FloatOrArray) -> FloatOrArray:
    """Convert a pressure or stress gradient from kPa/m to psi/ft.

    Args:
        gradient_kpa_per_m: Gradient in kPa/m.

    Returns:
        Gradient in psi/ft, using 1 psi/ft = 22.6206 kPa/m.
    """
    return gradient_kpa_per_m / KPA_PER_M_PER_PSI_PER_FT


# ---- Angle --------------------------------------------------------------------------------------


def deg_to_rad(angle_deg: FloatOrArray) -> FloatOrArray:
    """Convert an angle from degrees to radians.

    Args:
        angle_deg: Angle in degrees (strike, dip, azimuth, ...). No wrapping is applied.

    Returns:
        Angle in radians.
    """
    return angle_deg * RAD_PER_DEG


def rad_to_deg(angle_rad: FloatOrArray) -> FloatOrArray:
    """Convert an angle from radians to degrees.

    Args:
        angle_rad: Angle in radians. No wrapping is applied.

    Returns:
        Angle in degrees.
    """
    return angle_rad * DEG_PER_RAD


# ---- Time ---------------------------------------------------------------------------------------


def minutes_to_seconds(t_min: FloatOrArray) -> FloatOrArray:
    """Convert a duration or elapsed time from minutes to seconds.

    Args:
        t_min: Time in minutes (for example the ``.FPA`` ``Time (min)`` channel).

    Returns:
        Time in seconds.
    """
    return t_min * S_PER_MIN


def seconds_to_minutes(t_s: FloatOrArray) -> FloatOrArray:
    """Convert a duration or elapsed time from seconds to minutes.

    Args:
        t_s: Time in seconds.

    Returns:
        Time in minutes.
    """
    return t_s / S_PER_MIN
