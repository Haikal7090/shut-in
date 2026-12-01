"""Unit tests for ``api/scripts/export_openapi.py`` (task 16.4, Requirement 10.3)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

import shutin_api

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_openapi.py"

# Contract types the frontend imports from the generated `api.d.ts`.
EXPECTED_SCHEMAS = (
    "StageBundle",
    "ReplayState",
    "SlipAssessment",
    "AlertTrigger",
    "ProvenanceInfo",
    "FaultPlanesResponse",
    "SeismicityResponse",
    "StagesResponse",
)


def _load_script():
    spec = importlib.util.spec_from_file_location("export_openapi", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


export_openapi = _load_script()


@pytest.fixture(autouse=True)
def _no_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the app at missing config and data: exporting the schema must not load either."""
    monkeypatch.setenv("SHUTIN_CONFIG_DIR", str(tmp_path / "no-config"))
    monkeypatch.setenv("SHUTIN_DATA_DIR", str(tmp_path / "no-data"))


def test_default_output_is_web_openapi_json() -> None:
    assert export_openapi.DEFAULT_OUT == export_openapi.REPO_ROOT / "web" / "openapi.json"


def test_export_is_byte_identical_across_runs(tmp_path: Path) -> None:
    out = tmp_path / "web" / "openapi.json"  # the parent directory does not exist yet

    assert export_openapi.main(["--out", str(out)]) == 0
    first = out.read_bytes()
    out.unlink()
    assert export_openapi.main(["--out", str(out)]) == 0

    assert out.read_bytes() == first
    assert first.endswith(b"\n") and b"\r\n" not in first
    text = first.decode("utf-8")
    assert text == export_openapi.render(json.loads(text))  # keys sorted, canonical layout
    assert "σhmin" in text  # UTF-8, not \u escapes


def test_schema_has_stable_info_and_the_contract_models(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    assert export_openapi.main(["--out", str(out)]) == 0
    schema = json.loads(out.read_text(encoding="utf-8"))

    assert schema["info"]["title"] == "SHUT-IN API"
    assert schema["info"]["version"] == shutin_api.__version__
    names = set(schema["components"]["schemas"])
    assert set(EXPECTED_SCHEMAS) <= names
    assert not [n for n in names if n.endswith(("-Input", "-Output"))]
    assert {"/stages", "/replay/state", "/slip", "/provenance"} <= set(schema["paths"])


def test_check_reports_missing_and_stale_files_without_writing(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    assert export_openapi.main(["--check", "--out", str(out)]) == 1
    assert not out.exists()

    assert export_openapi.main(["--out", str(out)]) == 0
    assert export_openapi.main(["--check", "--out", str(out)]) == 0

    out.write_text("{}\n", encoding="utf-8")
    assert export_openapi.main(["--check", "--out", str(out)]) == 1
    assert out.read_text(encoding="utf-8") == "{}\n"
