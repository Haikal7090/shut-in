"""``POST /forecast`` on the processed demo slices (task 26.4, Requirement 11.2).

Skipped when no processed slice is present (``data/processed/`` or ``$SHUTIN_DATA_DIR``). The app
is entered as a context manager so its lifespan loads the stages.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shutin_api.main import create_app
from shutin_core.schemas import ForecastResult

REPO_ROOT = Path(__file__).resolve().parents[2]


def _data_dir() -> Path:
    path = Path(os.environ.get("SHUTIN_DATA_DIR") or "data/processed")
    return path if path.is_absolute() else REPO_ROOT / path


pytestmark = pytest.mark.skipif(
    not any(_data_dir().glob("stage*/manifest.json")),
    reason="processed demo slices not found (no stage*/manifest.json)",
)

STAGE3_AFTER_SHUT_IN = "2022-04-21T18:21:00Z"


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def _body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "stage": 3,
        "t_utc": STAGE3_AFTER_SHUT_IN,
        "v_add_bbl": 500.0,
        "rate_bpm": 30.0,
    }
    body.update(overrides)
    return body


def test_forecast_ok_for_stage3_after_shut_in(client: TestClient) -> None:
    response = client.post("/forecast", json=_body(m_values=[1.0, 0.5]))

    assert response.status_code == 200
    result = ForecastResult.model_validate(response.json())
    assert result.status == "ok" and result.stage == 3
    assert result.t_utc.isoformat() == "2022-04-21T18:21:00+00:00"
    assert [row.m for row in result.rows] == [0.5, 1.0]  # deduplicated and sorted by the core
    assert result.sigma is not None and result.b is not None
    assert "GDR submission 1379" in result.sources["telemetry_dataset"]
    assert "GDR submission 1558" in result.sources["catalogue_dataset"]
    assert result.sources["m_values"] == "caller input"
    assert "method" in result.sources


def test_forecast_without_m_values_uses_the_core_defaults(client: TestClient) -> None:
    from shutin_core.forecast import DEFAULT_FORECAST_M_VALUES

    response = client.post("/forecast", json=_body())

    assert response.status_code == 200
    rows = response.json()["rows"]
    assert tuple(row["m"] for row in rows) == DEFAULT_FORECAST_M_VALUES


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"t_utc": "2022-04-21T18:21:00"}, "body.t_utc"),  # naive time
        ({"rate_bpm": 0.0}, "body.rate_bpm"),
        ({"m_values": []}, "body.m_values"),
    ],
)
def test_forecast_rejects_invalid_fields_with_422(
    client: TestClient, overrides: dict[str, object], field: str
) -> None:
    response = client.post("/forecast", json=_body(**overrides))

    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "validation_error"
    assert [f["field"] for f in body["fields"]] == [field]


def test_forecast_unknown_stage_is_404(client: TestClient) -> None:
    response = client.post("/forecast", json=_body(stage=9))

    assert response.status_code == 404
    assert response.json()["error"] == "not_found"
