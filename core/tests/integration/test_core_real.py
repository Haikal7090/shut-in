"""Real-data integration tests for the replay, the bundle and the plane validation (marker ``data``).

Requirements 4.4, 4.6, 4.6a and 7.5, asserted on the processed FORGE 16A(78)-32 demo slices in
``data/processed/`` (or ``$SHUTIN_DATA_DIR``). The tests are skipped when no slice is present
(see ``core/tests/conftest.py``). Build the slices with ``python core/scripts/build_demo_slices.py``.

The stage repository is loaded once per module (eager, a few seconds for all three stages) with the
committed ``config/app.yaml`` and ``config/stress_state.yaml``.
"""

from __future__ import annotations

import gzip
import math
import random
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from shutin_core.config import load_app_config, read_yaml
from shutin_core.geomech.planes import angle_to_reference
from shutin_core.geomech.stress import load_stress_state
from shutin_core.repository import StageRepository
from shutin_core.schemas import StageBundle

pytestmark = pytest.mark.data

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / "config"

STAGES = (1, 2, 3)
VALIDATED_STAGES = (2, 3)  # the published mean plane is for Stages 2-3 (Brisson & Lecampion 2026)

MIN_POST_SHUT_IN = timedelta(hours=4)  # Requirement 4.6
SCRUB_BUDGET_S = 0.200  # Requirement 4.4
BUNDLE_GZIP_LIMIT_BYTES = 2 * 1024 * 1024  # "2 MB" read as 2 MiB = 2,097,152 bytes

N_EVEN_INSTANTS = 50
N_RANDOM_INSTANTS = 50
TIMING_SEED = 20220421  # fixed seed: the timed instants are the same on every run


@pytest.fixture(scope="module")
def repo(processed_data_dir: Path) -> StageRepository:
    app_cfg = load_app_config(read_yaml(CONFIG_DIR / "app.yaml"))
    stress = load_stress_state(read_yaml(CONFIG_DIR / "stress_state.yaml"))
    return StageRepository.load(processed_data_dir, app_cfg, stress)


def _shut_in_utc(bundle: StageBundle) -> datetime:
    shut_ins = [m.t_utc for m in bundle.key_moments if m.kind == "shut_in"]
    assert len(shut_ins) == 1, f"stage {bundle.stage}: expected one shut_in key moment, got {shut_ins}"
    return shut_ins[0]


def test_all_three_stages_are_loaded(repo: StageRepository) -> None:
    assert repo.stages() == list(STAGES)


# ---- Requirement 4.6: replay covers >= 4 h after shut-in ----------------------------------------


@pytest.mark.parametrize("stage", STAGES)
def test_bundle_covers_four_hours_after_shut_in(repo: StageRepository, stage: int) -> None:
    bundle = repo.bundle(stage)
    shut_in = _shut_in_utc(bundle)

    assert bundle.t_start_utc <= shut_in <= bundle.t_end_utc
    assert bundle.t_end_utc - shut_in >= MIN_POST_SHUT_IN, (
        f"stage {stage}: replay ends {bundle.t_end_utc - shut_in} after shut-in at {shut_in}"
    )


# ---- Requirement 4.6a: past the end of the .FPA recording ---------------------------------------


def test_stage3_state_past_telemetry_end_degrades_cleanly(repo: StageRepository) -> None:
    replay = repo.replay(3)
    bundle = repo.bundle(3)
    t_tel_end = replay.telemetry_end_utc
    assert t_tel_end < bundle.t_end_utc, "Stage 3 replay window must extend past the .FPA end"

    instants = [
        t_tel_end + timedelta(seconds=1),
        t_tel_end + timedelta(hours=1),
        t_tel_end + timedelta(hours=2),
        t_tel_end + timedelta(hours=3),
        bundle.t_end_utc,
    ]
    instants = [t for t in instants if t <= bundle.t_end_utc]
    v_inj_last_bbl = replay.frames[-1].v_inj_bbl

    n_visible_prev = len(replay.visible_events(t_tel_end))
    for t in instants:
        state = replay.state_at(t)

        assert state.t_utc == t
        assert state.post_telemetry is True
        assert state.frame.post_telemetry is True
        assert state.frame.q_slurry_bpm == 0.0
        assert state.frame.p_treat_psi is None
        assert state.frame.p_line_psi is None
        assert state.frame.v_inj_bbl == v_inj_last_bbl  # cumulative volume held, not reset
        assert state.n_visible == len(replay.visible_events(t))
        assert state.n_visible >= n_visible_prev  # the seismic replay keeps advancing
        n_visible_prev = state.n_visible

    # Trailing seismicity after the .FPA end is real and keeps arriving (largest S3 event ~2 h
    # after shut-in), so the visible set must grow over the post-telemetry window.
    assert n_visible_prev > len(replay.visible_events(t_tel_end))


# ---- Requirement 4.4: scrub latency; bundle size -------------------------------------------------


def _timing_instants(t_from: datetime, t_to: datetime, extra: list[datetime]) -> list[datetime]:
    span_s = (t_to - t_from).total_seconds()
    even = [
        t_from + timedelta(seconds=span_s * i / (N_EVEN_INSTANTS - 1))
        for i in range(N_EVEN_INSTANTS)
    ]
    rng = random.Random(TIMING_SEED)
    rand = [t_from + timedelta(seconds=rng.uniform(0.0, span_s)) for _ in range(N_RANDOM_INSTANTS)]
    return even + rand + extra


def test_stage3_scrub_state_and_visible_events_under_200_ms(repo: StageRepository) -> None:
    replay = repo.replay(3)
    bundle = repo.bundle(3)
    one_s = timedelta(seconds=1)
    instants = _timing_instants(
        bundle.t_start_utc,
        bundle.t_end_utc,
        extra=[
            replay.telemetry_start_utc - one_s,  # synthesized pre-pump frame
            replay.telemetry_start_utc,
            _shut_in_utc(bundle),
            replay.telemetry_end_utc,
            replay.telemetry_end_utc + one_s,  # synthesized post-telemetry frame
        ],
    )

    # Warm-up: first calls pay one-off costs (pydantic validators, caches).
    replay.state_at(bundle.t_end_utc)
    replay.visible_events(bundle.t_end_utc)

    durations_s: list[float] = []
    for t in instants:
        t0 = time.perf_counter()
        state = replay.state_at(t)
        visible = replay.visible_events(t)
        durations_s.append(time.perf_counter() - t0)
        assert state.n_visible == len(visible)

    worst_s = max(durations_s)
    mean_s = sum(durations_s) / len(durations_s)
    print(
        f"stage 3 scrub over {len(instants)} instants: "
        f"mean {mean_s * 1e3:.3f} ms, worst {worst_s * 1e3:.3f} ms"
    )
    assert worst_s < SCRUB_BUDGET_S, (
        f"worst state_at + visible_events took {worst_s * 1e3:.1f} ms "
        f"(budget {SCRUB_BUDGET_S * 1e3:.0f} ms)"
    )


def test_stage3_bundle_gzipped_under_2_mib(repo: StageRepository) -> None:
    raw = repo.bundle(3).model_dump_json().encode("utf-8")
    n_gzip_bytes = len(gzip.compress(raw))
    print(f"stage 3 bundle: {len(raw) / 2**20:.2f} MiB raw, {n_gzip_bytes / 2**20:.3f} MiB gzipped")
    assert n_gzip_bytes < BUNDLE_GZIP_LIMIT_BYTES


# ---- Requirement 7.5: fitted planes vs the published mean plane ----------------------------------


def test_validation_reference_is_the_published_mean_plane(repo: StageRepository) -> None:
    # Strike N15°E, dip 80° (Brisson & Lecampion 2026), from config/stress_state.yaml.
    assert repo.stress.validation_plane_strike_deg == 15.0
    assert repo.stress.validation_plane_dip_deg == 80.0


@pytest.mark.parametrize("stage", VALIDATED_STAGES)
def test_fitted_planes_within_tolerance_of_published_plane(
    repo: StageRepository, stage: int
) -> None:
    planes = repo.planes(stage)
    angles_deg = repo.fault_plane_validation(stage)
    within = repo.fault_plane_within_tolerance(stage)
    tolerance_deg = repo.app_cfg.validation.plane_tolerance_deg
    strike_ref_deg = repo.stress.validation_plane_strike_deg
    dip_ref_deg = repo.stress.validation_plane_dip_deg

    assert planes, f"stage {stage}: no fault plane was fitted"
    plane_ids = [p.plane_id for p in planes]
    assert list(angles_deg) == plane_ids
    assert list(within) == plane_ids

    for plane in planes:
        angle_deg = angles_deg[plane.plane_id]
        independent_deg = angle_to_reference(plane, strike_ref_deg, dip_ref_deg)

        assert math.isfinite(angle_deg)
        assert 0.0 <= angle_deg <= 90.0
        assert angle_deg == pytest.approx(independent_deg, abs=1e-9)
        assert angle_deg <= tolerance_deg, (
            f"stage {stage} {plane.plane_id}: {angle_deg:.1f}° from N15°E/80° "
            f"exceeds the {tolerance_deg:.1f}° tolerance"
        )
        assert within[plane.plane_id] is True
