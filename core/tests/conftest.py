"""Shared pytest configuration for the ``shutin_core`` test suite.

Hypothesis
    Registers and loads the ``shutin`` profile (``max_examples=100``, the minimum required for
    every design property). Pick another profile with ``pytest --hypothesis-profile=<name>``.

Marker ``data``
    Tests marked ``@pytest.mark.data`` read the processed demo slices in ``data/processed/``
    (override with the ``SHUTIN_DATA_DIR`` environment variable). They are skipped when no slice
    is present, i.e. when no ``stage*/manifest.json`` exists. Build the slices with
    ``python core/scripts/build_demo_slices.py`` (raw data stays outside the repo).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from hypothesis import settings

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = REPO_ROOT / "data" / "processed"

# deadline=None: the first example of a test often pays numpy/pandas/pydantic warm-up cost,
# which would otherwise trip Hypothesis' 200 ms deadline and make tests flaky.
settings.register_profile("shutin", max_examples=100, deadline=None)
settings.load_profile("shutin")


def _resolve_data_dir() -> Path:
    env_dir = os.environ.get("SHUTIN_DATA_DIR")
    return Path(env_dir).resolve() if env_dir else DEFAULT_DATA_DIR


def _slices_present(data_dir: Path) -> bool:
    return data_dir.is_dir() and any(data_dir.glob("stage*/manifest.json"))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "data: needs processed demo slices in data/processed/ (or $SHUTIN_DATA_DIR); "
        "skipped when they are absent",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    data_dir = _resolve_data_dir()
    if _slices_present(data_dir):
        return
    skip_data = pytest.mark.skip(
        reason=f"processed demo slices not found in {data_dir} (no stage*/manifest.json)"
    )
    for item in items:
        if item.get_closest_marker("data") is not None:
            item.add_marker(skip_data)


@pytest.fixture(scope="session")
def processed_data_dir() -> Path:
    """Directory holding the processed per-stage slices (``stage1/``, ``stage2/``, ``stage3/``)."""
    return _resolve_data_dir()
