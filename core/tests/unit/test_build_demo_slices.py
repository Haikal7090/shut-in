"""Unit tests for the raw-file discovery of ``core/scripts/build_demo_slices.py``."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "build_demo_slices.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("build_demo_slices", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


bds = _load_script()

# File names as they appear in the extracted GDR 1379 / GDR 1558 downloads.
RAW_TREE = [
    "Stage 1/University of Utah Forge 16A(78)-32 Stage 1.FPA",
    "Stage 1/University of Utah Forge 16A(78)-32 Stage 1.xlsx",
    "Stage 2/University of Utah Forge 16A(78)-32 Stage 2 Plug PressureTest.FPA",
    "Stage 2/University of Utah Forge 16A(78)-32 Stage 2.FPA",
    "Stage 3/University of Utah Forge 16A(78)-32 Stage 3 Plug Pressure Test.FPA",
    "Stage 3/University of Utah Forge 16A(78)-32 Stage 3.FPA",
    "Stage 3/Copy of Stratagen QC - 16A (78)-32 Stage 3 QC.xlsm",
    "Dyer_Karvounis_Bethmann_April_2022_UtahFORGE/FORGE16AApril22AllStage 1.xlsx",
    "Dyer_Karvounis_Bethmann_April_2022_UtahFORGE/FORGE16AApril22AllStage 2.xlsx",
    "Dyer_Karvounis_Bethmann_April_2022_UtahFORGE/FORGE16AApril22AllStage 3.xlsx",
    "Dyer_Karvounis_Bethmann_April_2022_UtahFORGE/FORGE16AApril22AllStage_sequence.mp4",
    "seismic_prelim_2022/FORGE16AApril22AllStage 1.xlsx",
    "seismic_prelim_2022/FORGE16AApril22AllStage 2.xlsx",
    "seismic_prelim_2022/FORGE16AApril22AllStage 3.xlsx",
]


@pytest.fixture
def raw_dir(tmp_path: Path) -> Path:
    for rel in RAW_TREE:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    return tmp_path


def test_discovery_maps_stage_files_and_skips_plug_tests_and_prelim(raw_dir: Path) -> None:
    found = bds.discover_raw_files(raw_dir)
    inputs = bds.resolve_stage_inputs(raw_dir, found, [1, 2, 3], {}, {})

    for item in inputs:
        assert item.fpa_path.name == f"University of Utah Forge 16A(78)-32 Stage {item.stage}.FPA"
        assert item.catalogue_path.name == f"FORGE16AApril22AllStage {item.stage}.xlsx"
        assert item.catalogue_path.parent.name == "Dyer_Karvounis_Bethmann_April_2022_UtahFORGE"
    skipped = {path.relative_to(raw_dir).as_posix() for path, _ in found.skipped}
    assert {rel for rel in RAW_TREE if "Plug" in rel or rel.startswith("seismic_prelim")} == skipped
    assert found.surveys == []


def test_override_replaces_the_discovered_file(raw_dir: Path) -> None:
    other = raw_dir / "elsewhere" / "stage3.FPA"
    other.parent.mkdir()
    other.touch()
    found = bds.discover_raw_files(raw_dir)  # finds two Stage 3 .FPA files now

    with pytest.raises(bds.InputError, match="2 telemetry .FPA files match stage 3"):
        bds.resolve_stage_inputs(raw_dir, found, [3], {}, {})
    (item,) = bds.resolve_stage_inputs(raw_dir, found, [3], {3: other}, {})
    assert item.fpa_path == other


def test_missing_stage_file_names_the_override_option(raw_dir: Path) -> None:
    found = bds.discover_raw_files(raw_dir)
    with pytest.raises(bds.InputError, match="--catalogue 4=PATH"):
        bds.resolve_stage_inputs(raw_dir, found, [4], {4: raw_dir / RAW_TREE[0]}, {})


def test_raw_dir_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bds, "DEFAULT_RAW_DIR", tmp_path)
    cli, env = Path("cli"), Path("env")
    assert bds.resolve_raw_dir(cli, {bds.RAW_DIR_ENV: str(env)}) == cli
    assert bds.resolve_raw_dir(None, {bds.RAW_DIR_ENV: str(env)}) == env
    assert bds.resolve_raw_dir(None, {}) == tmp_path
    monkeypatch.setattr(bds, "DEFAULT_RAW_DIR", tmp_path / "absent")
    assert bds.resolve_raw_dir(None, {}) is None


def test_configured_offset_is_always_scanned() -> None:
    assert bds.candidate_offsets(-5.0) == (-7.0, -6.0, -5.0, -4.0, 5.0, 6.0)
    assert bds.candidate_offsets(-3.0)[-1] == -3.0
