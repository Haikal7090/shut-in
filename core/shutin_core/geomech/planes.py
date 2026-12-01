"""PCA fault planes fitted to clusters of verified microseismic events (Requirement 7).

Frame
-----
Coordinates are the local GES frame in feet: ``x_ft`` = East, ``y_ft`` = North and
``depth_tvd_ft`` = TVD, positive down. Every vector here is written ``(East, North, Down)``.

Fit
---
For one cluster, the points are centred on their mean (the centroid) and the 3 × 3 covariance is
decomposed with eigenvalues ``λ1 >= λ2 >= λ3``. The plane normal is the eigenvector of the
smallest eigenvalue ``λ3``. Planarity is ``1 − λ3/λ2``: 1 for points exactly on a plane, near 0
for a cloud with no preferred thin direction.

Orientation convention
----------------------
* **Normal sign.** The stored normal is a unit vector that points **upward**: ``n_down <= 0``.
  With Down positive, the horizontal part ``(n_east, n_north)`` of an upward normal points in the
  **dip direction**.
* **Dip** ``= atan2(hypot(n_east, n_north), |n_down|)``, in ``[0°, 90°]``.
* **Dip direction** is the azimuth of ``(n_east, n_north)``, clockwise from North.
* **Strike** follows the right-hand rule: ``strike = dip direction − 90°``, wrapped to
  ``[0°, 360°)``. Looking along the strike, the plane dips to the right.
* **Vertical plane** (``|n_down| <= 1e-12``): "upward" does not fix the sign, and the strike is
  ambiguous by 180°. The sign is chosen so that the strike lies in ``[0°, 180°)``; ``n_down`` is
  then within 1e-12 of zero and may be a tiny positive number.
* **Horizontal plane** (``hypot(n_east, n_north) <= 1e-12``): the strike is undefined and is
  reported as ``0°``, with dip ``0°``.

For a plane with strike ``s`` and dip ``δ``, the upward normal under this convention is
``(sin δ · cos s, −sin δ · sin s, −cos δ)``.

Plane ids
---------
Catalogue cluster ids look like ``"Cluster-3"``. The plane fitted to that cluster gets the stable
id ``"Fault-3"`` (the ``Cluster-`` prefix is replaced by ``Fault-``), so the main cloud
``"Cluster-0"`` becomes ``"Fault-0"``. Any other cluster id ``c`` becomes ``"Fault-c"``.

Degenerate input
----------------
Fewer points than ``min_events``, non-finite coordinates, zero spread, or collinear points (``λ2``
negligible against ``λ1``, so no unique plane exists) return ``None`` and log the reason through
the module logger. A plane with an undefined normal is never emitted.

All functions are pure: no I/O apart from logging, no globals, inputs are never mutated.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from typing import Final

import numpy as np
import numpy.typing as npt

from shutin_core.filters import verified_located
from shutin_core.schemas import FaultPlane, SeismicEvent
from shutin_core.units import deg_to_rad, rad_to_deg

__all__ = [
    "MIN_EVENTS_PER_PLANE",
    "angle_to_reference",
    "fit_plane_pca",
    "fit_planes",
]

logger = logging.getLogger(__name__)

MIN_EVENTS_PER_PLANE: Final[int] = 30
"""Minimum number of verified events a cluster needs before a plane is fitted (Requirement 7.1)."""

_MIN_POINTS_PCA: Final[int] = 3
"""Fewest points that can define a plane; ``min_events`` may not go below this."""

_ZERO_VARIANCE_REL_TOL: Final[float] = 1e-12
"""Zero spread when ``sqrt(λ1)`` is at most this fraction of the coordinate scale (ft)."""

_COLLINEAR_REL_TOL: Final[float] = 1e-8
"""Collinear when ``λ2 / λ1`` is at most this ratio (spread across the line < 1e-4 of along it)."""

_VERTICAL_TOL: Final[float] = 1e-12
"""A unit normal with ``|n_down|`` at most this is treated as horizontal (vertical plane)."""

_HORIZONTAL_TOL: Final[float] = 1e-12
"""A unit normal with horizontal length at most this is treated as vertical (horizontal plane)."""

_CLUSTER_PREFIX: Final[str] = "Cluster-"
_PLANE_PREFIX: Final[str] = "Fault-"


# ---- Orientation helpers ------------------------------------------------------------------------


def _wrap_360(angle_deg: float) -> float:
    """Wrap an angle to ``[0, 360)``. Guards the float case where ``-tiny % 360.0 == 360.0``."""
    wrapped = angle_deg % 360.0
    return 0.0 if wrapped >= 360.0 else wrapped


def _orient_normal(normal: npt.ArrayLike) -> tuple[np.ndarray, float, float]:
    """Apply the module's orientation convention to a plane normal.

    Args:
        normal: Any non-zero normal vector ``(East, North, Down)``, either sign.

    Returns:
        ``(unit_normal, strike_deg, dip_deg)``: the unit normal with its sign fixed by the
        convention in the module docstring, the right-hand-rule strike in ``[0, 360)``, and the
        dip in ``[0, 90]``.
    """
    n = np.asarray(normal, dtype=float)
    n = n / np.linalg.norm(n)
    if n[2] > 0.0:
        n = -n  # point upward: n_down <= 0

    horizontal = math.hypot(float(n[0]), float(n[1]))
    if horizontal <= _HORIZONTAL_TOL:
        strike_deg = 0.0  # horizontal plane: strike undefined, reported as 0
    else:
        dip_direction_deg = _wrap_360(rad_to_deg(math.atan2(float(n[0]), float(n[1]))))
        strike_deg = _wrap_360(dip_direction_deg - 90.0)
        if abs(float(n[2])) <= _VERTICAL_TOL and strike_deg >= 180.0:
            n = -n  # vertical plane: pick the sign that puts the strike in [0, 180)
            strike_deg = _wrap_360(strike_deg - 180.0)

    dip_deg = rad_to_deg(math.atan2(horizontal, abs(float(n[2]))))
    return n, strike_deg, min(max(dip_deg, 0.0), 90.0)


def _normal_from_strike_dip(strike_deg: float, dip_deg: float) -> np.ndarray:
    """Upward unit normal ``(East, North, Down)`` of a plane given by right-hand-rule strike/dip."""
    strike_rad = deg_to_rad(strike_deg)
    dip_rad = deg_to_rad(dip_deg)
    return np.array(
        [
            math.sin(dip_rad) * math.cos(strike_rad),
            -math.sin(dip_rad) * math.sin(strike_rad),
            -math.cos(dip_rad),
        ]
    )


# ---- Cluster ids --------------------------------------------------------------------------------


def _plane_id(cluster_id: str) -> str:
    """``"Cluster-3"`` -> ``"Fault-3"``; any other id ``c`` -> ``"Fault-c"``."""
    if cluster_id.startswith(_CLUSTER_PREFIX) and len(cluster_id) > len(_CLUSTER_PREFIX):
        return _PLANE_PREFIX + cluster_id[len(_CLUSTER_PREFIX) :]
    return _PLANE_PREFIX + cluster_id


def _cluster_sort_key(cluster_id: str) -> tuple[int, int, str]:
    """Natural order: ``Cluster-2`` before ``Cluster-10``; non-numeric ids after, by name."""
    suffix = cluster_id[len(_CLUSTER_PREFIX) :] if cluster_id.startswith(_CLUSTER_PREFIX) else ""
    if suffix.isdigit():
        return (0, int(suffix), cluster_id)
    return (1, 0, cluster_id)


def _check_min_events(min_events: int) -> None:
    if isinstance(min_events, bool) or not isinstance(min_events, int):
        raise ValueError(f"min_events must be an integer, got {min_events!r}")
    if min_events < _MIN_POINTS_PCA:
        raise ValueError(f"min_events must be >= {_MIN_POINTS_PCA}, got {min_events}")


# ---- Public API ---------------------------------------------------------------------------------


def fit_plane_pca(
    points_ft: npt.ArrayLike,
    cluster_id: str,
    *,
    min_events: int = MIN_EVENTS_PER_PLANE,
) -> FaultPlane | None:
    """Fit a plane to one cluster of event locations by PCA.

    Args:
        points_ft: Event locations, shape ``(n, 3)``, columns ``(x_ft East, y_ft North,
            depth_tvd_ft Down)`` in feet.
        cluster_id: Catalogue cluster id, e.g. ``"Cluster-0"``. The plane id is derived from it
            (``"Fault-0"``).
        min_events: Fewest points accepted (default 30, Requirement 7.1; must be >= 3).

    Returns:
        A :class:`FaultPlane` with the upward unit normal, right-hand-rule strike in ``[0, 360)``,
        dip in ``[0, 90]``, centroid ``(x_ft, y_ft, depth_tvd_ft)``, ``n_events`` and planarity
        ``1 − λ3/λ2`` in ``[0, 1]``. ``None`` when the input is below ``min_events`` or
        degenerate (non-finite, zero spread or collinear); the reason is logged.

    Raises:
        ValueError: If ``points_ft`` is not an ``(n, 3)`` array or ``min_events`` is invalid.
    """
    _check_min_events(min_events)
    pts_ft = np.asarray(points_ft, dtype=float)
    if pts_ft.size == 0:
        pts_ft = pts_ft.reshape(0, 3)
    if pts_ft.ndim != 2 or pts_ft.shape[1] != 3:
        raise ValueError(f"points_ft must have shape (n, 3), got {pts_ft.shape}")

    n_events = int(pts_ft.shape[0])
    if n_events < min_events:
        logger.info(
            "cluster %s: %d events < %d required; no plane fitted", cluster_id, n_events, min_events
        )
        return None
    if not np.all(np.isfinite(pts_ft)):
        logger.warning("cluster %s: non-finite coordinates; no plane fitted", cluster_id)
        return None

    centroid_ft = pts_ft.mean(axis=0)
    centred_ft = pts_ft - centroid_ft
    cov_ft2 = centred_ft.T @ centred_ft / n_events
    eigvals, eigvecs = np.linalg.eigh(cov_ft2)  # ascending eigenvalues
    lam3, lam2, lam1 = (max(float(v), 0.0) for v in eigvals)

    scale_ft = max(float(np.max(np.abs(pts_ft))), 1.0)
    if lam1 <= (_ZERO_VARIANCE_REL_TOL * scale_ft) ** 2:
        logger.warning("cluster %s: zero spread (all points coincide); no plane fitted", cluster_id)
        return None
    if lam2 <= _COLLINEAR_REL_TOL * lam1:
        logger.warning(
            "cluster %s: points are collinear (lambda2/lambda1 = %.3g); no plane fitted",
            cluster_id,
            lam2 / lam1,
        )
        return None

    normal, strike_deg, dip_deg = _orient_normal(eigvecs[:, 0])
    planarity = min(max(1.0 - lam3 / lam2, 0.0), 1.0)

    return FaultPlane(
        plane_id=_plane_id(cluster_id),
        cluster_id=cluster_id,
        strike_deg=strike_deg,
        dip_deg=dip_deg,
        normal=(float(normal[0]), float(normal[1]), float(normal[2])),
        centroid_ft=(float(centroid_ft[0]), float(centroid_ft[1]), float(centroid_ft[2])),
        n_events=n_events,
        planarity=planarity,
    )


def fit_planes(
    events: Iterable[SeismicEvent], min_events: int = MIN_EVENTS_PER_PLANE
) -> list[FaultPlane]:
    """Fit one PCA plane per cluster of verified, located events.

    Only ``verified`` (``L2 msmx``) events with a finite location are used
    (:func:`~shutin_core.filters.verified_located`). Events without a ``cluster_id`` are skipped.
    Every cluster is fitted, including the main cloud ``"Cluster-0"``. Clusters with fewer than
    ``min_events`` verified events, and degenerate clusters, produce no plane; the reason is
    logged.

    Args:
        events: Catalogue events in any order, any quality tier.
        min_events: Fewest verified events per cluster (default 30; must be >= 3).

    Returns:
        The fitted planes, ordered by cluster number (``Cluster-0``, ``Cluster-1``, ...,
        ``Cluster-10``), with ``plane_id`` ``"Fault-{N}"``.

    Raises:
        ValueError: If ``min_events`` is invalid or two cluster ids map to the same plane id.
    """
    _check_min_events(min_events)

    points_by_cluster: dict[str, list[tuple[float, float, float]]] = {}
    n_unclustered = 0
    for event in verified_located(events):
        if event.cluster_id is None:
            n_unclustered += 1
            continue
        assert event.x_ft is not None and event.y_ft is not None and event.depth_tvd_ft is not None
        points_by_cluster.setdefault(event.cluster_id, []).append(
            (event.x_ft, event.y_ft, event.depth_tvd_ft)
        )
    if n_unclustered:
        logger.info("%d verified events have no cluster id; not used for planes", n_unclustered)

    cluster_ids = sorted(points_by_cluster, key=_cluster_sort_key)
    plane_ids = [_plane_id(c) for c in cluster_ids]
    if len(set(plane_ids)) != len(plane_ids):
        raise ValueError(f"cluster ids {cluster_ids} do not map to unique plane ids")

    planes: list[FaultPlane] = []
    for cluster_id in cluster_ids:
        plane = fit_plane_pca(
            np.asarray(points_by_cluster[cluster_id], dtype=float),
            cluster_id,
            min_events=min_events,
        )
        if plane is not None:
            planes.append(plane)
    return planes


def angle_to_reference(plane: FaultPlane, strike_deg: float, dip_deg: float) -> float:
    """Acute angle between a fitted plane and a reference plane, for validation (Requirement 7.5).

    The angle is measured between the two plane normals and folded to ``[0°, 90°]``, so it does
    not depend on the sign of either normal. Use it to compare fitted Stage 2–3 planes with the
    published mean plane (strike N15°E, dip 80°; Brisson & Lecampion 2026):
    ``angle_to_reference(plane, 15.0, 80.0)``.

    Args:
        plane: A fitted plane; its ``normal`` is ``(East, North, Down)``.
        strike_deg: Reference strike, right-hand rule, degrees (any finite value; wrapped).
        dip_deg: Reference dip in ``[0, 90]`` degrees.

    Returns:
        The angle in degrees, in ``[0, 90]``.

    Raises:
        ValueError: If the reference strike or dip is out of range, or the plane normal is zero.
    """
    if not math.isfinite(strike_deg):
        raise ValueError(f"strike_deg must be finite, got {strike_deg!r}")
    if not (math.isfinite(dip_deg) and 0.0 <= dip_deg <= 90.0):
        raise ValueError(f"dip_deg must be in [0, 90], got {dip_deg!r}")

    n_plane = np.asarray(plane.normal, dtype=float)
    norm = float(np.linalg.norm(n_plane))
    if not (math.isfinite(norm) and norm > 0.0):
        raise ValueError(f"plane {plane.plane_id} has an invalid normal {plane.normal}")
    n_plane = n_plane / norm
    n_ref = _normal_from_strike_dip(strike_deg, dip_deg)

    # atan2(|a x b|, |a . b|) is accurate for small angles, unlike acos, and folds to [0, 90].
    cross = float(np.linalg.norm(np.cross(n_plane, n_ref)))
    dot = abs(float(np.dot(n_plane, n_ref)))
    return min(max(rad_to_deg(math.atan2(cross, dot)), 0.0), 90.0)
