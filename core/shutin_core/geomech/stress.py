"""Load and validate ``config/stress_state.yaml`` into a :class:`StressState` (Requirement 8.1).

:func:`load_stress_state` is pure: it takes the already-parsed YAML mapping (adapters read the file
with ``shutin_core.config.read_yaml``) and returns a :class:`~shutin_core.schemas.StressState`.

Key map (YAML path -> ``StressState`` field; the block's ``source`` goes to the ``*_source``
field named in brackets)::

    reference_depth.tvd_ft               -> reference_depth_tvd_ft  [reference_depth_source]
    gradients.sv                         -> sv
    shmin_scenarios.literature           -> shmin_literature        (0.752 psi/ft, default)
    shmin_scenarios.isip_upper_bound     -> shmin_isip_upper_bound  (0.905 psi/ft)
    gradients.shmax.range_psi_per_ft     -> shmax_range_psi_per_ft  [shmax_source]
    gradients.pore_pressure              -> pore_pressure
    orientation.shmax_azimuth_deg_from_north_cw
                                         -> shmax_azimuth_deg       [shmax_azimuth_source]
    friction.mu_default                  -> mu_default              [mu_source]
    validation_targets.microseismic_mean_plane.strike_deg / .dip_deg
                                         -> validation_plane_strike_deg / _dip_deg
                                                                    [validation_plane_source]
    sources.<key>.citation               -> source_citations[<key>]

Gradient entries (``sv``, both σhmin scenarios, ``pore_pressure``) need ``psi_per_ft``, ``source``
and ``verification``. Every other used value needs its number and the ``source`` of its block.

Provenance: every ``source`` / ``*_source`` field holds the **source key** from the YAML (e.g.
``"brisson_lecampion_2026"``), not the citation text. The key must exist in the ``sources:`` block,
and its ``citation`` is copied into ``StressState.source_citations`` so the provenance panel and
the slip ``sources`` map can show a human-readable citation for each key (Requirement 10.2b).

Validation: a used value that is missing, lacks a ``source``, holds ``TODO`` (case-insensitive,
as a word, in the value, its ``source``, its ``verification`` or the cited ``citation``), is not
a finite number in its valid range, or names a source key that is not in ``sources:`` raises
:class:`~shutin_core.errors.StressConfigError` naming the dotted key (e.g.
``"gradients.sv.source: missing `source` ..."``).

``gradients.shmax.preferred_psi_per_ft: null`` is the documented "no preferred value" (SHmax is
poorly constrained, so slip is reported as a band over ``range_psi_per_ft``); it is not a missing
value. A non-null preferred value is still checked for ``TODO``, but it is not used.

Blocks not used by the core (``gradients.shmin`` with its 0.672–0.831 psi/ft range, ``regime``,
``friction.mu_range``, notes) are not read and not validated here.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from typing import Any, TypeAlias

from shutin_core.errors import StressConfigError
from shutin_core.schemas import StressGradient, StressState

__all__ = ["load_stress_state"]

_TODO = re.compile(r"\btodo\b", re.IGNORECASE)

_Check: TypeAlias = tuple[Callable[[float], bool], str]
"""A range check on a finite number and its rule text for the error message."""

# Valid ranges follow domain-physics.md (depth 0–12,000 ft, μ 0.3–1.0).
_POSITIVE: _Check = (lambda v: v > 0.0, "> 0")
_DEPTH_FT: _Check = (lambda v: 0.0 < v <= 12_000.0, "in (0, 12000] ft")
_AZIMUTH_DEG: _Check = (lambda v: 0.0 <= v < 360.0, "in [0, 360) degrees")
_DIP_DEG: _Check = (lambda v: 0.0 <= v <= 90.0, "in [0, 90] degrees")
_MU: _Check = (lambda v: 0.3 <= v <= 1.0, "in [0.3, 1.0]")


def load_stress_state(cfg: Mapping[str, Any]) -> StressState:
    """Validate a parsed ``config/stress_state.yaml`` mapping into a :class:`StressState`.

    Pure: no file access and no defaults for stress values. ``cfg`` is not modified.

    Args:
        cfg: The top-level mapping, as returned by ``shutin_core.config.read_yaml``.

    Returns:
        The stress state, with a source key for every value and the citation of every key used
        in ``source_citations``.

    Raises:
        StressConfigError: A used value is missing, unsourced, holds ``TODO``, is out of range, or
            names an unknown source key. ``error.key`` is the dotted path of the offending key.
    """
    if not isinstance(cfg, Mapping):
        raise StressConfigError(f"expected a mapping, got {type(cfg).__name__}", key="<root>")
    reader = _Reader(cfg)

    depth = reader.block("reference_depth")
    reference_depth_tvd_ft = reader.number(depth, "reference_depth", "tvd_ft", _DEPTH_FT)
    reference_depth_source = reader.source(depth, "reference_depth")

    sv = reader.gradient("gradients.sv")
    shmin_literature = reader.gradient("shmin_scenarios.literature")
    shmin_isip_upper_bound = reader.gradient("shmin_scenarios.isip_upper_bound")
    pore_pressure = reader.gradient("gradients.pore_pressure")

    shmax = reader.block("gradients.shmax")
    shmax_range = reader.pair(shmax, "gradients.shmax", "range_psi_per_ft")
    preferred = shmax.get("preferred_psi_per_ft")
    if preferred is not None:  # null is the documented "no preferred value"
        _as_number(preferred, "gradients.shmax.preferred_psi_per_ft", _POSITIVE)
    shmax_source = reader.source(shmax, "gradients.shmax")

    orientation = reader.block("orientation")
    shmax_azimuth_deg = reader.number(
        orientation, "orientation", "shmax_azimuth_deg_from_north_cw", _AZIMUTH_DEG
    )
    shmax_azimuth_source = reader.source(orientation, "orientation")

    friction = reader.block("friction")
    mu_default = reader.number(friction, "friction", "mu_default", _MU)
    mu_source = reader.source(friction, "friction")

    plane_path = "validation_targets.microseismic_mean_plane"
    plane = reader.block(plane_path)
    strike_deg = reader.number(plane, plane_path, "strike_deg", _AZIMUTH_DEG)
    dip_deg = reader.number(plane, plane_path, "dip_deg", _DIP_DEG)
    plane_source = reader.source(plane, plane_path)

    return StressState(
        reference_depth_tvd_ft=reference_depth_tvd_ft,
        sv=sv,
        shmin_literature=shmin_literature,
        shmin_isip_upper_bound=shmin_isip_upper_bound,
        shmax_range_psi_per_ft=shmax_range,
        pore_pressure=pore_pressure,
        shmax_azimuth_deg=shmax_azimuth_deg,
        mu_default=mu_default,
        validation_plane_strike_deg=strike_deg,
        validation_plane_dip_deg=dip_deg,
        reference_depth_source=reference_depth_source,
        shmax_source=shmax_source,
        shmax_azimuth_source=shmax_azimuth_source,
        mu_source=mu_source,
        validation_plane_source=plane_source,
        source_citations=dict(reader.citations),
    )


class _Reader:
    """Reads values out of the config mapping and records the citation of every source key used."""

    def __init__(self, cfg: Mapping[str, Any]) -> None:
        self._cfg = cfg
        self._sources = self.block("sources")
        self.citations: dict[str, str] = {}

    def block(self, path: str) -> Mapping[str, Any]:
        """Return the mapping at dotted ``path``; raise naming the first missing or bad key."""
        node: Any = self._cfg
        key = ""
        for part in path.split("."):
            if not isinstance(node, Mapping):
                raise StressConfigError(f"expected a mapping, got {type(node).__name__}", key=key)
            key = f"{key}.{part}" if key else part
            if node.get(part) is None:
                raise StressConfigError("missing section", key=key)
            node = node[part]
        if not isinstance(node, Mapping):
            raise StressConfigError(f"expected a mapping, got {type(node).__name__}", key=path)
        return node

    def number(self, block: Mapping[str, Any], path: str, name: str, check: _Check) -> float:
        key = f"{path}.{name}"
        value = block.get(name)
        if value is None:
            raise StressConfigError("missing value", key=key)
        return _as_number(value, key, check)

    def pair(self, block: Mapping[str, Any], path: str, name: str) -> tuple[float, float]:
        """Read a positive ``[min, max]`` pair with ``min <= max``."""
        key = f"{path}.{name}"
        value = block.get(name)
        if value is None:
            raise StressConfigError("missing value", key=key)
        if isinstance(value, str):
            _reject_todo(value, key)
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise StressConfigError(f"must be a [min, max] pair, got {value!r}", key=key)
        low = _as_number(value[0], f"{key}[0]", _POSITIVE)
        high = _as_number(value[1], f"{key}[1]", _POSITIVE)
        if low > high:
            raise StressConfigError(f"min {low} exceeds max {high}", key=key)
        return (low, high)

    def text(self, block: Mapping[str, Any], path: str, name: str) -> str:
        key = f"{path}.{name}"
        value = block.get(name)
        if value is None:
            raise StressConfigError(f"missing `{name}`; every stress value must carry it", key=key)
        if not isinstance(value, str) or not value.strip():
            raise StressConfigError(f"must be a non-empty string, got {value!r}", key=key)
        _reject_todo(value, key)
        return value.strip()

    def source(self, block: Mapping[str, Any], path: str) -> str:
        """Return the block's source key after checking it resolves to a citation."""
        source_key = self.text(block, path, "source")
        if source_key not in self._sources:
            raise StressConfigError(
                f"unknown source key {source_key!r}; add it to the `sources:` block",
                key=f"{path}.source",
            )
        if source_key not in self.citations:
            entry_path = f"sources.{source_key}"
            entry = self._sources[source_key]
            if not isinstance(entry, Mapping):
                raise StressConfigError("expected a mapping with a `citation`", key=entry_path)
            self.citations[source_key] = self.text(entry, entry_path, "citation")
        return source_key

    def gradient(self, path: str) -> StressGradient:
        block = self.block(path)
        return StressGradient(
            psi_per_ft=self.number(block, path, "psi_per_ft", _POSITIVE),
            source=self.source(block, path),
            verification=self.text(block, path, "verification"),
        )


def _reject_todo(value: str, key: str) -> None:
    if _TODO.search(value):
        raise StressConfigError(f"holds TODO ({value!r}); replace it with a sourced value", key=key)


def _as_number(value: Any, key: str, check: _Check) -> float:
    """Return ``value`` as a finite float that passes ``check``; raise naming ``key`` otherwise."""
    if isinstance(value, str):
        _reject_todo(value, key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StressConfigError(f"must be a number, got {value!r}", key=key)
    number = float(value)
    ok, rule = check
    if not math.isfinite(number) or not ok(number):
        raise StressConfigError(f"must be a finite number {rule}, got {value!r}", key=key)
    return number
