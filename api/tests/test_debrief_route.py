"""DEBRIEF routes on the processed demo slices (task 28.4, Requirements 12.1, 12.2).

Skipped when no processed slice is present (``data/processed/`` or ``$SHUTIN_DATA_DIR``).
"""
from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from shutin_api.main import create_app
from shutin_core.schemas import ReportResponse, TimelineEntry

REPO_ROOT = Path(__file__).resolve().parents[2]


def _data_dir() -> Path:
    path = Path(os.environ.get("SHUTIN_DATA_DIR") or "data/processed")
    return path if path.is_absolute() else REPO_ROOT / path


pytestmark = pytest.mark.skipif(
    not any(_data_dir().glob("stage*/manifest.json")),
    reason="processed demo slices not found (no stage*/manifest.json)",
)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def test_timeline_is_sorted_and_has_shut_in(client: TestClient) -> None:
    response = client.get("/debrief/timeline", params={"stage": 3})
    assert response.status_code == 200
    entries = [TimelineEntry.model_validate(e) for e in response.json()]
    assert [e.t_utc for e in entries] == sorted(e.t_utc for e in entries)
    assert "shut_in" in {e.kind for e in entries}


def test_timeline_unknown_stage_is_404(client: TestClient) -> None:
    assert client.get("/debrief/timeline", params={"stage": 9}).status_code == 404


def test_report_is_satisfied_and_cited(client: TestClient) -> None:
    response = client.post("/medium/report", json={"stage": 3})
    assert response.status_code == 200
    report = ReportResponse.model_validate(response.json())
    assert report.result.satisfied
    assert report.format_problems == [] and report.uncited_numbers == []
    assert report.markdown.startswith("# Post-job report: Stage 3")
    assert {c.tool for c in report.citations} >= {"get_seismicity", "get_fault_planes"}


def test_report_unknown_stage_is_404(client: TestClient) -> None:
    assert client.post("/medium/report", json={"stage": 9}).status_code == 404
