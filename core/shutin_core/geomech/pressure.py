"""Bottomhole and pre-job pore pressure in field units (Requirements 8.3, 8.5a).

Two pressures feed the slip assessment:

* :func:`bottomhole_pressure_psi`: the fluid pressure at depth during pumping or shut-in,
  ``p_bh = p_surface + 0.052 · ρ_ppg · TVD_ft − p_friction`` (``domain-physics.md``). The
  hydrostatic term uses the density of the fluid column in the wellbore (default 8.4 ppg
  slickwater). Friction is a configurable input; it defaults to 0, which is correct during
  shut-in when nothing flows.
* :func:`hydrostatic_pore_pressure_psi`: the pre-job formation pore pressure from the configured
  ``pore_pressure`` gradient in ``config/stress_state.yaml`` (0.411 psi/ft, hydrostatic). It is the
  reference pressure for ΔCFS and the lower bound in post-telemetry mode (Requirement 8.5a).

The two gradients differ on purpose: ``0.052 · 8.4 = 0.4368`` psi/ft describes the wellbore fluid
column, while the pore-pressure gradient is a sourced property of the formation.

Both functions are pure. Each argument may be a Python ``float``/``int``, a numpy scalar or a numpy
array; arrays broadcast with numpy rules. The result is a ``float`` when every input is a scalar
and an array otherwise. Lists are not accepted: pass ``np.asarray(values)`` instead.

Input validation happens here, at the function boundary, with one vectorized comparison per
argument: depth and friction must be ``>= 0`` and density ``> 0``, element-wise, otherwise
:class:`ValueError` is raised. NaN fails these checks too, because a missing depth, density or
friction is a caller error. Surface pressure is not validated: NaN samples (missing telemetry)
propagate to NaN, and the result is never clamped.
"""

from __future__ import annotations

from typing import Any, Final, TypeAlias

import numpy as np
import numpy.typing as npt

from shutin_core.schemas import StressState

__all__ = [
    "DEFAULT_RHO_PPG",
    "PSI_PER_FT_PER_PPG",
    "bottomhole_pressure_psi",
    "hydrostatic_pore_pressure_psi",
]

FloatOrArray: TypeAlias = float | npt.NDArray[np.floating[Any]]
"""A scalar or a numpy array of floats, in the field unit named by the argument."""

PSI_PER_FT_PER_PPG: Final[float] = 0.052
"""Hydrostatic gradient in psi/ft per lb/gal of fluid density (oilfield convention)."""

DEFAULT_RHO_PPG: Final[float] = 8.4
"""Default wellbore fluid density in ppg (slickwater, ``domain-physics.md``)."""


def _require(name: str, value: Any, ok: npt.NDArray[np.bool_], rule: str) -> None:
    """Raise ``ValueError`` naming ``name`` unless every element of ``ok`` is True."""
    if not bool(np.all(ok)):
        arr = np.asarray(value, dtype=float)
        if arr.ndim == 0:
            raise ValueError(f"{name} must be {rule}, got {float(arr)!r}")
        n_bad = int(np.count_nonzero(~ok))
        raise ValueError(f"{name} must be {rule} element-wise; {n_bad} of {arr.size} values fail")


def _require_nonnegative(name: str, value: Any) -> None:
    """Raise ``ValueError`` if any element is negative or NaN."""
    ok = np.asarray(value, dtype=float) >= 0.0  # NaN compares False, so it fails too
    _require(name, value, ok, ">= 0")


def _require_positive(name: str, value: Any) -> None:
    """Raise ``ValueError`` if any element is zero, negative or NaN."""
    ok = np.asarray(value, dtype=float) > 0.0
    _require(name, value, ok, "> 0")


def bottomhole_pressure_psi(
    p_surface_psi: FloatOrArray,
    depth_tvd_ft: FloatOrArray,
    rho_ppg: FloatOrArray = DEFAULT_RHO_PPG,
    p_friction_psi: FloatOrArray = 0.0,
) -> FloatOrArray:
    """Bottomhole pressure from surface pressure, the fluid column and friction.

    ``p_bh_psi = p_surface_psi + 0.052 · rho_ppg · depth_tvd_ft − p_friction_psi``.

    Example: the Stage 1 ISIP of 4,019 psi at 8,500 ft TVD with 8.4 ppg fluid and no friction
    gives ``4019 + 0.052 · 8.4 · 8500 = 7731.8`` psi.

    Args:
        p_surface_psi: Surface pressure in psi (for example ``A1: Treating Pressure``). Not
            validated; NaN propagates.
        depth_tvd_ft: True vertical depth of the point of interest in ft, ``>= 0``.
        rho_ppg: Density of the wellbore fluid column in lb/gal (ppg), ``> 0``. Default 8.4.
        p_friction_psi: Total friction loss between surface and the point of interest in psi
            (pipe, perforation and near-wellbore friction), ``>= 0``. Default 0 (shut-in).

    Returns:
        Bottomhole pressure in psi. A ``float`` for scalar inputs, otherwise an array with the
        broadcast shape of the inputs. The value is not clamped.

    Raises:
        ValueError: If any depth or friction value is negative or NaN, or any density value is
            not positive.
    """
    _require_nonnegative("depth_tvd_ft", depth_tvd_ft)
    _require_positive("rho_ppg", rho_ppg)
    _require_nonnegative("p_friction_psi", p_friction_psi)
    return p_surface_psi + PSI_PER_FT_PER_PPG * rho_ppg * depth_tvd_ft - p_friction_psi


def hydrostatic_pore_pressure_psi(depth_tvd_ft: FloatOrArray, stress: StressState) -> FloatOrArray:
    """Pre-job formation pore pressure from the configured pore-pressure gradient.

    ``p_pore_psi = stress.pore_pressure.psi_per_ft · depth_tvd_ft``. With the committed
    ``config/stress_state.yaml`` the gradient is 0.411 psi/ft (hydrostatic; Brisson & Lecampion
    2026). This is the reference pressure for ΔCFS and the lower bound of the post-telemetry slip
    band (Requirement 8.5a).

    Args:
        depth_tvd_ft: True vertical depth in ft, ``>= 0``.
        stress: Loaded stress state. Only ``stress.pore_pressure.psi_per_ft`` is read.

    Returns:
        Pore pressure in psi. A ``float`` for a scalar depth, otherwise an array of the same
        shape as ``depth_tvd_ft``.

    Raises:
        ValueError: If any depth value is negative or NaN.
    """
    _require_nonnegative("depth_tvd_ft", depth_tvd_ft)
    return stress.pore_pressure.psi_per_ft * depth_tvd_ft
