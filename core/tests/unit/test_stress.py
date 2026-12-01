"""Unit tests for ``shutin_core.geomech.stress.load_stress_state`` (Requirement 8.1)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from shutin_core.config import read_yaml
from shutin_core.errors import StressConfigError
from shutin_core.geomech.stress import load_stress_state

STRESS_YAML = Path(__file__).resolve().parents[3] / "config" / "stress_state.yaml"
BL = "brisson_lecampion_2026"


@pytest.fixture(scope="module")
def committed_cfg() -> dict[str, Any]:
    return read_yaml(STRESS_YAML)


def test_committed_config_loads_with_sourced_values(committed_cfg: dict[str, Any]) -> None:
    original = copy.deepcopy(committed_cfg)
    stress = load_stress_state(committed_cfg)

    assert committed_cfg == original  # input not modified
    assert stress.reference_depth_tvd_ft == 8386
    assert (stress.sv.psi_per_ft, stress.sv.source, stress.sv.verification) == (1.132, BL, "verbatim")
    assert stress.shmin_literature.psi_per_ft == 0.752
    assert stress.shmin_isip_upper_bound.psi_per_ft == 0.905
    assert stress.shmin_isip_upper_bound.source == "job_report_stage1"
    assert stress.shmin_isip_upper_bound.verification == "derived"
    assert stress.shmax_range_psi_per_ft == (0.809, 1.061)  # preferred_psi_per_ft: null is fine
    assert stress.pore_pressure.psi_per_ft == 0.411
    assert stress.shmax_azimuth_deg == 20
    assert stress.mu_default == 0.6
    assert (stress.validation_plane_strike_deg, stress.validation_plane_dip_deg) == (15, 80)
    for field in (
        "reference_depth_source",
        "shmax_source",
        "shmax_azimuth_source",
        "mu_source",
        "validation_plane_source",
    ):
        assert getattr(stress, field) == BL
    assert set(stress.source_citations) == {BL, "job_report_stage1"}  # only the keys used
    assert "arXiv:2604.17990" in stress.source_citations[BL]
    assert "GDR submission 1379" in stress.source_citations["job_report_stage1"]


_DELETE = object()


def _set(cfg: dict[str, Any], path: str, value: Any) -> None:
    """Set (or, with ``_DELETE``, remove) the value at dotted ``path``."""
    *parents, leaf = path.split(".")
    node = cfg
    for part in parents:
        node = node[part]
    if value is _DELETE:
        del node[leaf]
    else:
        node[leaf] = value


@pytest.mark.parametrize(
    ("path", "value", "fragment"),
    [
        ("gradients.sv.source", _DELETE, "missing `source`"),
        ("orientation.source", None, "missing `source`"),
        ("gradients.sv.psi_per_ft", "TODO", "TODO"),
        ("friction.source", "todo: find a source", "TODO"),
        ("shmin_scenarios.literature.psi_per_ft", _DELETE, "missing value"),
        ("gradients.shmax.preferred_psi_per_ft", "TODO", "TODO"),
        ("gradients.pore_pressure.source", "no_such_paper", "unknown source key"),
        ("sources.job_report_stage1.citation", "TODO", "TODO"),
        ("friction.mu_default", 1.5, "[0.3, 1.0]"),
    ],
)
def test_unsourced_todo_or_invalid_values_raise_naming_the_key(
    committed_cfg: dict[str, Any], path: str, value: Any, fragment: str
) -> None:
    cfg = copy.deepcopy(committed_cfg)
    _set(cfg, path, value)

    with pytest.raises(StressConfigError) as excinfo:
        load_stress_state(cfg)

    assert excinfo.value.key == path  # the error names the key that was broken
    assert str(excinfo.value).startswith(f"{path}: ")
    assert fragment in str(excinfo.value)
