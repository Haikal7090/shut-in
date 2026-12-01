"""Real-data integration tests for the ingest layer (marker ``data``).

These tests read the processed demo slices (``data/processed/stage{1,2,3}/``, or
``$SHUTIN_DATA_DIR``) and check them against the calibration anchors in
``.kiro/steering/domain-physics.md``:

* Requirements 1.4, 1.4a: max treating pressure and max slurry rate per stage within 1 % of the
  verified job maxima, computed from the pressure and rate channels only (the cumulative-volume
  derivation of Requirement 1.5 plays no part in the check).
* Requirement 2.5: ingested catalogue row counts, check shots included.
* Requirement 3.2: the configured clock offset (``config/app.yaml``) passes the alignment check,
  recomputed here from the frames and events rather than read from the stored manifest.
* tech.md rule 7: the processed slices stay below 20 MB in total.

They are skipped when no ``stage*/manifest.json`` is present (see ``core/tests/conftest.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import pytest

from shutin_core.config import load_app_config, read_yaml
from shutin_core.ingest.alignment import (
    find_downhole_pump_start,
    located_event_times,
    measure_onset_lag,
)
from shutin_core.ingest.slices import StageSlices, available_stages, read_stage_slices
from shutin_core.schemas import AppConfig

pytestmark = pytest.mark.data

REPO_ROOT = Path(__file__).resolve().parents[3]
APP_CONFIG_PATH = REPO_ROOT / "config" / "app.yaml"

MAXIMA_REL_TOL = 0.01
"""Requirement 1.4: maxima must match within 1 %."""

SIZE_BUDGET_BYTES = 20_000_000
"""tech.md rule 7: processed demo slices total < 20 MB (same limit as the build script)."""


@dataclass(frozen=True, slots=True)
class StageExpectation:
    """Calibration anchors for one stage (domain-physics.md: verified maxima and event counts)."""

    stage: int
    max_p_treat_psi: float
    max_q_slurry_bpm: float
    n_ingested: int


EXPECTED: tuple[StageExpectation, ...] = (
    StageExpectation(stage=1, max_p_treat_psi=6_135.0, max_q_slurry_bpm=54.8, n_ingested=5_264),
    StageExpectation(stage=2, max_p_treat_psi=7_077.0, max_q_slurry_bpm=36.4, n_ingested=6_732),
    StageExpectation(stage=3, max_p_treat_psi=7_229.0, max_q_slurry_bpm=35.7, n_ingested=24_645),
)

STAGE_PARAMS = [pytest.param(e, id=f"stage{e.stage}") for e in EXPECTED]


# ---- Fixtures -----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def app_cfg() -> AppConfig:
    """The validated ``config/app.yaml`` (clock offset and alignment settings)."""
    return load_app_config(read_yaml(APP_CONFIG_PATH))


@pytest.fixture(scope="module")
def stage_slices(processed_data_dir: Path) -> Callable[[int], StageSlices]:
    """Loader that reads each stage's slices once per module (Stage 3 takes about 1 s)."""
    present = available_stages(processed_data_dir)
    cache: dict[int, StageSlices] = {}

    def load(stage: int) -> StageSlices:
        if stage not in cache:
            assert stage in present, (
                f"stage{stage}/manifest.json not found under {processed_data_dir} "
                f"(stages present: {present}); rebuild with core/scripts/build_demo_slices.py"
            )
            cache[stage] = read_stage_slices(processed_data_dir, stage)
        return cache[stage]

    return load


def _max_present(values: Iterable[float | None]) -> float:
    """Maximum of the non-missing values; fails the test when every value is missing."""
    present = [v for v in values if v is not None]
    assert present, "channel has no non-missing values"
    return max(present)


# ---- Requirements 1.4, 1.4a: calibration maxima -------------------------------------------------


@pytest.mark.parametrize("expected", STAGE_PARAMS)
def test_max_pressure_and_rate_match_job_maxima(
    expected: StageExpectation, stage_slices: Callable[[int], StageSlices]
) -> None:
    frames = stage_slices(expected.stage).frames

    max_p_treat_psi = _max_present(f.p_treat_psi for f in frames)
    max_q_slurry_bpm = _max_present(f.q_slurry_bpm for f in frames)

    assert max_p_treat_psi == pytest.approx(expected.max_p_treat_psi, rel=MAXIMA_REL_TOL)
    assert max_q_slurry_bpm == pytest.approx(expected.max_q_slurry_bpm, rel=MAXIMA_REL_TOL)


# ---- Requirement 2.5: ingested catalogue counts -------------------------------------------------


@pytest.mark.parametrize("expected", STAGE_PARAMS)
def test_n_ingested_matches_catalogue_row_count(
    expected: StageExpectation, stage_slices: Callable[[int], StageSlices]
) -> None:
    slices = stage_slices(expected.stage)

    assert slices.manifest.n_ingested == expected.n_ingested
    assert len(slices.events) == expected.n_ingested  # every row, check shots included


# ---- Requirement 3.2: clock alignment with the configured offset --------------------------------


@pytest.mark.parametrize("expected", STAGE_PARAMS)
def test_configured_offset_passes_alignment_check(
    expected: StageExpectation,
    stage_slices: Callable[[int], StageSlices],
    app_cfg: AppConfig,
) -> None:
    slices = stage_slices(expected.stage)
    manifest = slices.manifest
    offset_h = app_cfg.clock.pumping_clock_offset_h
    settings = app_cfg.alignment

    # The slices were ingested with, and validated for, the configured offset.
    assert manifest.ingest_meta.clock_offset_h == offset_h
    assert manifest.alignment.offset_h == offset_h
    assert manifest.alignment.passed

    # Recompute from the data instead of trusting the stored result.
    pump_start = find_downhole_pump_start(
        slices.frames, settings.min_pump_rate_bpm, settings.min_pump_pressure_psi
    )
    assert pump_start is not None, "no downhole pump start found in the telemetry"
    result = measure_onset_lag(
        pump_start.t_local(manifest.ingest_meta.clock_offset_h),
        located_event_times(slices.events),
        offset_h=offset_h,
        window_minutes=settings.window_minutes,
        pre_start_ratio_max=settings.pre_start_ratio_max,
    )

    assert result.n_post_start_30min > 0
    assert result.pre_start_ratio <= settings.pre_start_ratio_max
    assert result.passed
    # The provenance panel shows the stored result (Requirement 3.3); it must match the data.
    assert result == manifest.alignment, "stored alignment is stale; rebuild the slices"


# ---- tech.md rule 7: size budget ----------------------------------------------------------------


def test_processed_slices_stay_under_size_budget(processed_data_dir: Path) -> None:
    files = [path for path in processed_data_dir.rglob("*") if path.is_file()]
    total_bytes = sum(path.stat().st_size for path in files)

    assert files, f"no files under {processed_data_dir}"
    assert total_bytes < SIZE_BUDGET_BYTES, (
        f"{processed_data_dir} totals {total_bytes:,} bytes (budget < {SIZE_BUDGET_BYTES:,})"
    )
