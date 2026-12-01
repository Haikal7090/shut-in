"""Slip tendency and ΔCFS on fitted fault planes (Requirements 8.2, 8.2a, 8.3, 8.4, 8.5a).

Frame and stress tensor
-----------------------
Vectors are ``(East, North, Down)``, as in :mod:`shutin_core.geomech.planes`. Stresses are total
stresses in psi, **compression positive**. At the plane centroid depth ``z = centroid_ft[2]``
(TVD, ft) the principal stresses and their directions are::

    Sv    = sv gradient        · z   along e_v = (0, 0, 1)
    SHmax = SHmax grid value   · z   along e_H = (sin θ, cos θ, 0)    θ = SHmax azimuth, cw from N
    Shmin = scenario gradient  · z   along e_h = (cos θ, −sin θ, 0)   (azimuth θ + 90°)

and the tensor is ``σ = Σ S_i e_i e_iᵀ``. For the plane's unit normal ``n`` the traction is
``t = σ·n``, the normal stress is ``σn = n·t`` and the shear stress is ``τ = |t − σn·n|``. The sign
of ``n`` does not change ``σn`` or ``τ``.

σhmin scenario (Requirement 8.2)
--------------------------------
``scenario="literature"`` uses ``stress.shmin_literature`` (0.752 psi/ft in the committed config,
the default) and ``scenario="isip_upper_bound"`` uses ``stress.shmin_isip_upper_bound``
(0.905 psi/ft, derived from the Stage 1 job-report ISIP). Both are always available so the UI can
show the difference.

Slip tendency and the SHmax band (Requirements 8.2a, 8.3)
---------------------------------------------------------
``Ts = τ / σn'`` with effective normal stress ``σn' = σn − p``, where ``p = p_pore_psi`` is the
fluid pressure on the plane (the bottomhole pressure). ``Ts >= μ`` means the plane is critically
stressed under cohesionless Coulomb friction.

SHmax magnitude has no preferred value, so ``Ts`` is evaluated on a uniform grid of
:data:`N_SHMAX_GRID` (21) SHmax gradients over the effective range
``[max(shmin, shmax_min), max(shmin, shmax_max)]``. The lower bound is clamped at the selected
σhmin so ``SHmax >= σhmin`` holds under ``isip_upper_bound`` (0.905 > 0.809 psi/ft). The band is
the grid ``min``, ``median`` and ``max``, so ``ts_min <= ts_mid <= ts_max`` by construction and
no monotonicity of ``Ts`` in SHmax is assumed (in normal faulting, raising SHmax toward Sv can
lower the shear stress on some orientations). With an odd grid size the median is one of the grid
values. 21 points give a spacing of 0.0126 psi/ft (about 106 psi at 8,400 ft) on the committed
literature range, which resolves the band well while staying cheap.

Hydraulically open plane
------------------------
If ``σn' <= 0`` at any grid point, ``Ts`` is undefined (division by a non-positive number). All
three band values are then ``None`` and ``reason`` is :data:`SIGMA_N_NONPOSITIVE`. ΔCFS is still
reported because it does not depend on ``σn'`` being positive.

ΔCFS sign convention
--------------------
The Coulomb failure function is ``CFF = τ − μ·σn'`` (compression positive). ``ΔCFS = Δτ − μ·Δσn'``
is the change of ``CFF`` from the reference state at ``p_ref_psi`` to the state at ``p``.
**Positive ΔCFS moves the plane toward failure; negative ΔCFS moves it away.** The default
``p_ref_psi`` is the pre-job hydrostatic pore pressure at the centroid depth
(:func:`~shutin_core.geomech.pressure.hydrostatic_pore_pressure_psi`).

In this model the total stresses do not depend on ``p`` (no poroelastic or thermal coupling), so
``Δτ = 0`` and ``Δσn' = σn'(p) − σn'(p_ref) = −(p − p_ref)``, giving ``ΔCFS = μ·(p − p_ref)``. It is
the same at every SHmax grid point and for every plane orientation, so ``dcfs_psi`` is one number.
``Δτ`` and ``Δσn'`` are reported in ``inputs`` (``dtau_psi``, ``dsigma_n_eff_psi``).

Monotonicity in pressure (Requirement 8.4)
------------------------------------------
With fixed stresses, every grid value ``τ_k / (σn_k − p)`` is non-decreasing in ``p`` while
``σn_k − p > 0``. This also holds in floating point, because IEEE subtraction and division are
monotone in their arguments. The min, median and max of non-decreasing functions are
non-decreasing, so the whole band rises (or stays level) with ``p``.

Post-telemetry mode (Requirement 8.5a)
--------------------------------------
After the ``.FPA`` recording ends the bottomhole pressure is unknown. The caller then passes a
lower bound (pre-job hydrostatic pore pressure) and an upper bound (last recorded shut-in
bottomhole pressure) to :func:`assess_slip_post_telemetry`, which returns one assessment per
bound, both flagged ``post_telemetry=True``.

Provenance
----------
``inputs`` holds every number used, under unit-suffixed keys, and ``sources`` has an entry for
every key in ``inputs``. Configured stress values cite their source from
``config/stress_state.yaml`` (the citation text resolved through ``StressState.source_citations``,
plus the source key and verification level). Derived values give their formula and the citation
of what they were derived from.

All functions are pure: no I/O, no globals, inputs are never mutated.
"""

from __future__ import annotations

import math
from typing import Any, Final, get_args

import numpy as np
import numpy.typing as npt

from shutin_core.geomech.pressure import hydrostatic_pore_pressure_psi
from shutin_core.schemas import (
    FaultPlane,
    ShminScenario,
    SlipAssessment,
    StressGradient,
    StressState,
)
from shutin_core.units import deg_to_rad

__all__ = [
    "MU_MAX",
    "MU_MIN",
    "N_SHMAX_GRID",
    "SIGMA_N_NONPOSITIVE",
    "assess_slip",
    "assess_slip_post_telemetry",
]

N_SHMAX_GRID: Final[int] = 21
"""Number of uniform SHmax grid points over the effective SHmax range (odd, so the median is a grid
value)."""

SIGMA_N_NONPOSITIVE: Final[str] = "sigma_n_nonpositive"
"""``SlipAssessment.reason`` when ``σn' <= 0`` at any grid point (plane hydraulically open)."""

MU_MIN: Final[float] = 0.3
"""Smallest accepted friction coefficient (``domain-physics.md`` valid range)."""

MU_MAX: Final[float] = 1.0
"""Largest accepted friction coefficient (``domain-physics.md`` valid range)."""

_SCENARIOS: Final[tuple[str, ...]] = get_args(ShminScenario)


# ---- Validation ---------------------------------------------------------------------------------


def _finite_float(name: str, value: Any) -> float:
    """Return ``value`` as a finite float; raise ``ValueError`` naming ``name`` otherwise."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number, got {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return number


def _pressure_psi(name: str, value: Any) -> float:
    """A finite pressure ``>= 0`` psi."""
    number = _finite_float(name, value)
    if number < 0.0:
        raise ValueError(f"{name} must be >= 0 psi, got {value!r}")
    return number


def _check_scenario(scenario: Any) -> None:
    if scenario not in _SCENARIOS:
        raise ValueError(f"scenario must be one of {_SCENARIOS}, got {scenario!r}")


def _check_mu(mu: Any) -> float:
    number = _finite_float("mu", mu)
    if not MU_MIN <= number <= MU_MAX:
        raise ValueError(f"mu must be in [{MU_MIN}, {MU_MAX}], got {mu!r}")
    return number


def _plane_geometry(plane: FaultPlane) -> tuple[npt.NDArray[np.float64], float]:
    """Unit normal ``(East, North, Down)`` and centroid depth (TVD, ft) of ``plane``."""
    normal = np.asarray(plane.normal, dtype=float)
    norm = float(np.linalg.norm(normal))
    if not (math.isfinite(norm) and norm > 0.0):
        raise ValueError(f"plane {plane.plane_id} has an invalid normal {plane.normal}")
    depth_tvd_ft = _finite_float(
        f"plane {plane.plane_id} centroid depth_tvd_ft", plane.centroid_ft[2]
    )
    if depth_tvd_ft < 0.0:
        raise ValueError(
            f"plane {plane.plane_id} centroid depth_tvd_ft must be >= 0, got {depth_tvd_ft!r}"
        )
    return normal / norm, depth_tvd_ft


# ---- Stress tensor and traction -----------------------------------------------------------------


def _shmin_gradient(stress: StressState, scenario: ShminScenario) -> StressGradient:
    """The σhmin gradient selected by ``scenario``."""
    if scenario == "literature":
        return stress.shmin_literature
    return stress.shmin_isip_upper_bound


def _stress_tensors_psi(
    shmax_psi: npt.NDArray[np.float64],
    shmin_psi: float,
    sv_psi: float,
    shmax_azimuth_deg: float,
) -> npt.NDArray[np.float64]:
    """Total stress tensors ``σ = Σ S_i e_i e_iᵀ`` in ``(East, North, Down)``, one per SHmax value.

    Returns an array of shape ``(len(shmax_psi), 3, 3)``, compression positive, in psi.
    """
    theta_rad = deg_to_rad(shmax_azimuth_deg)
    e_shmax = np.array([math.sin(theta_rad), math.cos(theta_rad), 0.0])
    e_shmin = np.array([math.cos(theta_rad), -math.sin(theta_rad), 0.0])
    e_sv = np.array([0.0, 0.0, 1.0])
    return (
        shmax_psi[:, None, None] * np.outer(e_shmax, e_shmax)
        + shmin_psi * np.outer(e_shmin, e_shmin)
        + sv_psi * np.outer(e_sv, e_sv)
    )


def _resolve_on_plane(
    sigma_psi: npt.NDArray[np.float64], normal: npt.NDArray[np.float64]
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Normal stress ``σn = n·σ·n`` and shear stress ``τ = |σ·n − σn·n|`` for each tensor (psi)."""
    traction_psi = sigma_psi @ normal  # (G, 3)
    sigma_n_psi = traction_psi @ normal  # (G,)
    tau_psi = np.linalg.norm(traction_psi - sigma_n_psi[:, None] * normal, axis=1)
    return sigma_n_psi, tau_psi


# ---- Provenance text ----------------------------------------------------------------------------


def _citation(stress: StressState, source_key: str | None) -> str:
    """Human-readable citation for a source key, with the key itself for traceability."""
    if source_key is None:
        return "config/stress_state.yaml (source key not recorded)"
    citation = stress.source_citations.get(source_key)
    if citation is None:
        return f"[source key: {source_key}]"
    return f"{citation} [source key: {source_key}]"


def _gradient_citation(stress: StressState, gradient: StressGradient) -> str:
    citation = stress.source_citations.get(gradient.source)
    head = f"{citation} " if citation is not None else ""
    return f"{head}[source key: {gradient.source}; verification: {gradient.verification}]"


# ---- Core assessment ----------------------------------------------------------------------------


def _assess(
    plane: FaultPlane,
    p_pore_psi: Any,
    stress: StressState,
    scenario: ShminScenario,
    mu: Any,
    p_ref_psi: Any,
    *,
    p_pore_source: str,
    post_telemetry: bool,
    extra: dict[str, tuple[float, str]] | None = None,
) -> SlipAssessment:
    """Shared implementation of :func:`assess_slip` and :func:`assess_slip_post_telemetry`."""
    _check_scenario(scenario)
    mu_value = _check_mu(mu)
    p_psi = _pressure_psi("p_pore_psi", p_pore_psi)
    normal, depth_tvd_ft = _plane_geometry(plane)

    inputs: dict[str, float] = {}
    sources: dict[str, str] = {}

    def add(key: str, value: float, source: str) -> None:
        inputs[key] = float(value)
        sources[key] = source

    # Plane geometry.
    plane_source = (
        f"{plane.plane_id}: PCA plane fit of {plane.n_events} verified (L2) events in "
        f"{plane.cluster_id} (geomech.planes)"
    )
    add("depth_tvd_ft", depth_tvd_ft, f"centroid depth of {plane_source}")
    add("plane_strike_deg", plane.strike_deg, f"right-hand-rule strike of {plane_source}")
    add("plane_dip_deg", plane.dip_deg, f"dip of {plane_source}")

    # Principal stresses at the centroid depth.
    sv = stress.sv
    sv_psi = sv.psi_per_ft * depth_tvd_ft
    add("sv_gradient_psi_per_ft", sv.psi_per_ft, f"Sv gradient: {_gradient_citation(stress, sv)}")
    add("sv_psi", sv_psi, "sv_gradient_psi_per_ft × depth_tvd_ft")

    shmin = _shmin_gradient(stress, scenario)
    shmin_psi = shmin.psi_per_ft * depth_tvd_ft
    add(
        "shmin_gradient_psi_per_ft",
        shmin.psi_per_ft,
        f"σhmin scenario '{scenario}': {_gradient_citation(stress, shmin)}",
    )
    add("shmin_psi", shmin_psi, "shmin_gradient_psi_per_ft × depth_tvd_ft")

    shmax_range_min, shmax_range_max = stress.shmax_range_psi_per_ft
    shmax_citation = _citation(stress, stress.shmax_source)
    add("shmax_range_min_psi_per_ft", shmax_range_min, f"SHmax range (min): {shmax_citation}")
    add("shmax_range_max_psi_per_ft", shmax_range_max, f"SHmax range (max): {shmax_citation}")

    shmax_lo_psi_per_ft = max(shmin.psi_per_ft, shmax_range_min)
    shmax_hi_psi_per_ft = max(shmin.psi_per_ft, shmax_range_max)
    shmax_grid_psi_per_ft = np.linspace(shmax_lo_psi_per_ft, shmax_hi_psi_per_ft, N_SHMAX_GRID)
    shmax_grid_psi = shmax_grid_psi_per_ft * depth_tvd_ft
    add(
        "shmax_min_psi",
        shmax_grid_psi[0],
        "max(shmin_gradient_psi_per_ft, shmax_range_min_psi_per_ft) × depth_tvd_ft "
        "(lower bound clamped at σhmin so SHmax >= σhmin)",
    )
    add(
        "shmax_max_psi",
        shmax_grid_psi[-1],
        "max(shmin_gradient_psi_per_ft, shmax_range_max_psi_per_ft) × depth_tvd_ft",
    )
    add(
        "shmax_grid_n",
        N_SHMAX_GRID,
        "number of uniform SHmax grid points between shmax_min_psi and shmax_max_psi "
        "(geomech.slip.N_SHMAX_GRID)",
    )
    add(
        "shmax_azimuth_deg",
        stress.shmax_azimuth_deg,
        f"SHmax azimuth, clockwise from North: {_citation(stress, stress.shmax_azimuth_source)}",
    )

    # Resolve the tensor on the plane at every grid point.
    sigma_psi = _stress_tensors_psi(shmax_grid_psi, shmin_psi, sv_psi, stress.shmax_azimuth_deg)
    sigma_n_psi, tau_psi = _resolve_on_plane(sigma_psi, normal)
    sigma_n_eff_psi = sigma_n_psi - p_psi

    # Pressures and friction.
    add("p_pore_psi", p_psi, p_pore_source)
    if p_ref_psi is None:
        p_ref = float(hydrostatic_pore_pressure_psi(depth_tvd_ft, stress))
        pp = stress.pore_pressure
        add(
            "pore_pressure_gradient_psi_per_ft",
            pp.psi_per_ft,
            f"pore-pressure gradient (hydrostatic): {_gradient_citation(stress, pp)}",
        )
        add(
            "p_ref_psi",
            p_ref,
            "pre-job hydrostatic pore pressure: pore_pressure_gradient_psi_per_ft × depth_tvd_ft",
        )
    else:
        p_ref = _pressure_psi("p_ref_psi", p_ref_psi)
        add("p_ref_psi", p_ref, "caller input: ΔCFS reference pressure")

    if mu_value == stress.mu_default:
        mu_source = f"friction.mu_default: {_citation(stress, stress.mu_source)}"
    else:
        mu_source = "caller input: friction coefficient"
    add("mu", mu_value, mu_source)

    # Values at the middle of the SHmax grid, for explanation.
    mid = N_SHMAX_GRID // 2
    add("shmax_mid_psi", shmax_grid_psi[mid], "middle point of the SHmax grid")
    add(
        "sigma_n_at_shmax_mid_psi",
        sigma_n_psi[mid],
        "normal stress n·σ·n on the plane at shmax_mid_psi (compression positive)",
    )
    add(
        "tau_at_shmax_mid_psi",
        tau_psi[mid],
        "shear stress |σ·n − σn·n| on the plane at shmax_mid_psi",
    )
    add(
        "sigma_n_eff_min_psi",
        float(np.min(sigma_n_eff_psi)),
        "smallest effective normal stress σn − p_pore_psi over the SHmax grid",
    )

    # Slip-tendency band over the SHmax grid.
    if bool(np.all(sigma_n_eff_psi > 0.0)):
        ts = tau_psi / sigma_n_eff_psi
        ts_min: float | None = float(np.min(ts))
        ts_mid: float | None = float(np.median(ts))
        ts_max: float | None = float(np.max(ts))
        reason: str | None = None
    else:
        ts_min = ts_mid = ts_max = None
        reason = SIGMA_N_NONPOSITIVE

    # ΔCFS relative to p_ref: stresses are fixed, so Δτ = 0 and Δσn' = −(p − p_ref).
    dtau_psi = 0.0
    dsigma_n_eff_psi = p_ref - p_psi
    dcfs_psi = dtau_psi - mu_value * dsigma_n_eff_psi
    add(
        "dtau_psi",
        dtau_psi,
        "Δτ from p_ref_psi to p_pore_psi; 0 because total stresses do not depend on pressure",
    )
    add(
        "dsigma_n_eff_psi",
        dsigma_n_eff_psi,
        "Δσn' = σn'(p_pore_psi) − σn'(p_ref_psi) = −(p_pore_psi − p_ref_psi)",
    )

    for key, (value, source) in (extra or {}).items():
        add(key, value, source)

    return SlipAssessment(
        plane_id=plane.plane_id,
        scenario=scenario,
        mu=mu_value,
        p_pore_psi=p_psi,
        ts_min=ts_min,
        ts_mid=ts_mid,
        ts_max=ts_max,
        dcfs_psi=float(dcfs_psi),
        p_ref_psi=p_ref,
        inputs=inputs,
        sources=sources,
        post_telemetry=post_telemetry,
        reason=reason,
    )


# ---- Public API ---------------------------------------------------------------------------------


def assess_slip(
    plane: FaultPlane,
    p_pore_psi: float,
    stress: StressState,
    scenario: ShminScenario = "literature",
    mu: float = 0.6,
    p_ref_psi: float | None = None,
) -> SlipAssessment:
    """Slip-tendency band and ΔCFS on one plane at one fluid pressure.

    See the module docstring for the stress tensor, the SHmax band and the ΔCFS sign convention.

    Args:
        plane: A fitted plane. ``normal`` is ``(East, North, Down)`` (normalised again here; either
            sign); ``centroid_ft[2]`` is the TVD in ft at which the stresses are evaluated.
        p_pore_psi: Fluid pressure on the plane in psi (bottomhole pressure), finite and ``>= 0``.
        stress: Stress state from :func:`~shutin_core.geomech.stress.load_stress_state`.
        scenario: σhmin scenario, ``"literature"`` (default) or ``"isip_upper_bound"``.
        mu: Friction coefficient that ``Ts`` is compared against, in ``[0.3, 1.0]``.
        p_ref_psi: Reference pressure for ΔCFS in psi, finite and ``>= 0``. Default (``None``):
            pre-job hydrostatic pore pressure at the centroid depth.

    Returns:
        A :class:`SlipAssessment` with ``ts_min <= ts_mid <= ts_max`` over the SHmax grid (all
        ``None`` with ``reason="sigma_n_nonpositive"`` when ``σn' <= 0`` at any grid point),
        ``dcfs_psi = μ·(p_pore_psi − p_ref_psi)`` (positive = toward failure), the reference
        pressure used, and ``inputs`` / ``sources`` for every value used.
        ``post_telemetry`` is ``False``.

    Raises:
        ValueError: If ``scenario`` is unknown, ``mu`` is outside ``[0.3, 1.0]``, a pressure is
            negative or not finite, or the plane has an invalid normal or a negative depth.
    """
    return _assess(
        plane,
        p_pore_psi,
        stress,
        scenario,
        mu,
        p_ref_psi,
        p_pore_source="caller input: fluid (bottomhole) pressure on the plane",
        post_telemetry=False,
    )


def assess_slip_post_telemetry(
    plane: FaultPlane,
    p_lower_psi: float,
    p_upper_psi: float,
    stress: StressState,
    scenario: ShminScenario = "literature",
    mu: float = 0.6,
    p_ref_psi: float | None = None,
) -> tuple[SlipAssessment, SlipAssessment]:
    """Bounded slip assessment when surface pressure is missing after telemetry ends (Req. 8.5a).

    Evaluates :func:`assess_slip` at both pressure bounds. Because the slip-tendency band is
    non-decreasing in pressure, the lower-bound band is at or below the upper-bound band whenever
    both are defined.

    Args:
        plane: A fitted plane (see :func:`assess_slip`).
        p_lower_psi: Lower pressure bound in psi: the pre-job hydrostatic pore pressure, normally
            ``hydrostatic_pore_pressure_psi(plane.centroid_ft[2], stress)``.
        p_upper_psi: Upper pressure bound in psi: the last recorded shut-in bottomhole pressure.
            Must be ``>= p_lower_psi``.
        stress: Stress state from :func:`~shutin_core.geomech.stress.load_stress_state`.
        scenario: σhmin scenario, ``"literature"`` (default) or ``"isip_upper_bound"``.
        mu: Friction coefficient in ``[0.3, 1.0]``.
        p_ref_psi: ΔCFS reference pressure (default: pre-job hydrostatic at the centroid depth).

    Returns:
        ``(lower, upper)``: the assessments at ``p_lower_psi`` and ``p_upper_psi``, both with
        ``post_telemetry=True``. Each carries both bounds in ``inputs`` (``p_lower_bound_psi``,
        ``p_upper_bound_psi``).

    Raises:
        ValueError: If a bound is negative or not finite, ``p_lower_psi > p_upper_psi``, or any
            argument fails the checks of :func:`assess_slip`.
    """
    p_lower = _pressure_psi("p_lower_psi", p_lower_psi)
    p_upper = _pressure_psi("p_upper_psi", p_upper_psi)
    if p_lower > p_upper:
        raise ValueError(f"p_lower_psi ({p_lower!r}) must be <= p_upper_psi ({p_upper!r})")

    lower_source = "post-telemetry lower bound (caller input: pre-job hydrostatic pore pressure)"
    upper_source = (
        "post-telemetry upper bound (caller input: last recorded shut-in bottomhole pressure)"
    )
    extra = {
        "p_lower_bound_psi": (p_lower, lower_source),
        "p_upper_bound_psi": (p_upper, upper_source),
    }
    lower = _assess(
        plane,
        p_lower,
        stress,
        scenario,
        mu,
        p_ref_psi,
        p_pore_source=lower_source,
        post_telemetry=True,
        extra=extra,
    )
    upper = _assess(
        plane,
        p_upper,
        stress,
        scenario,
        mu,
        p_ref_psi,
        p_pore_source=upper_source,
        post_telemetry=True,
        extra=extra,
    )
    return lower, upper
