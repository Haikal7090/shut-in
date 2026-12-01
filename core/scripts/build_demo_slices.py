#!/usr/bin/env python3
"""Build the processed demo slices in ``data/processed/`` from the raw GDR files.

For each stimulation stage of Utah FORGE well 16A(78)-32 (April 2022) the script reads:

* the Liberty ``.FPA`` pumping telemetry (DOE GDR submission 1379) as text and passes it to
  :func:`shutin_core.ingest.fpa.parse_fpa` with the configured clock offset;
* the final GES microseismic catalogue ``.xlsx`` (DOE GDR submission 1558; Dyer, Karvounis &
  Bethmann, Geo-Energie Suisse) with openpyxl and passes the cell rows to
  :func:`shutin_core.ingest.catalogue.parse_catalogue`.

It then checks the clock alignment, builds the well trajectory and writes one directory per stage
with :func:`shutin_core.ingest.slices.write_stage_slices`. Run it from the repository root with the
``core[ingest]`` extra installed::

    python core/scripts/build_demo_slices.py --raw-dir ../Dataset/_extracted

Raw-data directory (first match wins): ``--raw-dir``, the ``SHUTIN_RAW_DIR`` environment variable,
then ``../Dataset/_extracted`` next to the repository. Raw files are only read; nothing from them
is copied into the repository except the processed slices.

Input files are found by name anywhere under the raw-data directory:

* telemetry: ``... Stage <N>.FPA``. The plug pressure-test recordings
  (``Stage 2 Plug PressureTest.FPA``, ``Stage 3 Plug Pressure Test.FPA``) are not stages and are
  skipped;
* catalogue: ``FORGE16AApril22AllStage <N>.xlsx`` inside a ``Dyer_Karvounis_Bethmann...`` folder
  (the final GDR 1558 catalogue). Same-named files elsewhere, such as the preliminary catalogue in
  ``seismic_prelim_2022/``, are skipped;
* survey (optional): an ``.xlsx``, ``.xlsm`` or ``.csv`` file with ``survey`` in its name.

``--fpa N=PATH``, ``--catalogue N=PATH`` and ``--survey PATH`` replace the discovered files.

Clock alignment (Requirement 3.2): for each stage the downhole pump start is found with
``find_downhole_pump_start``, ``scan_offsets`` runs over the candidate offsets
(-7, -6, -5, -4, +5, +6 h, plus the configured offset if it is not one of them), and the table is
printed. If the configured offset (``clock.pumping_clock_offset_h`` in ``config/app.yaml``) fails
for any stage, that is, unless ``n_post > 0`` and ``pre_start_ratio <= pre_start_ratio_max``,
nothing is written. The configured offset's result goes into each stage manifest for the
provenance panel (Requirement 3.3).

Trajectory: the GDR 1283 directional survey when one is given or found. Otherwise the check-shot
fallback, built from the check shots of every stage in the build (the GES catalogue holds one
check shot per stage), and the same trajectory is stored for every stage.

Size budget: the slices are written to a temporary directory and measured first; the build stops
before touching ``--out-dir`` when they would reach 20 MB (20,000,000 bytes). The total size of
``--out-dir`` is checked again after writing.

Exit codes:
    0  slices written
    2  bad arguments or unusable inputs (missing, ambiguous or unparseable files or config)
    3  the configured clock offset fails the alignment check for a stage; nothing written
    4  the processed slices reach the 20 MB size budget
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import re
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import yaml
from pydantic import ValidationError

from shutin_core.config import load_app_config, read_yaml
from shutin_core.errors import ShutinError, SurveyParseError
from shutin_core.ingest.alignment import (
    DEFAULT_CANDIDATE_OFFSETS_H,
    PumpStart,
    best_offset,
    find_downhole_pump_start,
    located_event_times,
    scan_offsets,
)
from shutin_core.ingest.catalogue import parse_catalogue
from shutin_core.ingest.fpa import parse_fpa, source_to_utc
from shutin_core.ingest.slices import (
    EVENTS_FILE,
    MANIFEST_FILE,
    SLICE_FORMAT_VERSION,
    TELEMETRY_FILE,
    TRAJECTORY_FILE,
    StageSlices,
    dataset_credits,
    stage_dir,
    write_stage_slices,
)
from shutin_core.ingest.survey import Trajectory, parse_survey, trajectory_from_check_shots
from shutin_core.schemas import (
    AlignmentResult,
    AppConfig,
    CatalogueIngestResult,
    FpaIngestResult,
    QualityTier,
    StageManifest,
)

try:
    import openpyxl
except ModuleNotFoundError:  # pragma: no cover - depends on the installed extras
    raise SystemExit(
        "build_demo_slices.py needs openpyxl: install the 'ingest' extra (pip install -e core[ingest])"
    ) from None

logger = logging.getLogger("build_demo_slices")

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR: Final[Path] = REPO_ROOT / "data" / "processed"
DEFAULT_CONFIG: Final[Path] = REPO_ROOT / "config" / "app.yaml"
RAW_DIR_ENV: Final[str] = "SHUTIN_RAW_DIR"
DEFAULT_RAW_DIR: Final[Path] = REPO_ROOT.parent / "Dataset" / "_extracted"
"""Fallback raw-data location, outside the repository (never committed)."""

STAGES: Final[tuple[int, ...]] = (1, 2, 3)
SIZE_BUDGET_BYTES: Final[int] = 20_000_000
"""The processed slices must stay below 20 MB in total (tech.md rule 7)."""

EXIT_OK: Final[int] = 0
EXIT_INPUT_ERROR: Final[int] = 2
EXIT_ALIGNMENT_FAILED: Final[int] = 3
EXIT_SIZE_BUDGET: Final[int] = 4

FPA_SOURCE_LABEL: Final[str] = "GDR 1379 .FPA Stage {stage}"

# "University of Utah Forge 16A(78)-32 Stage 3.FPA": the stage number must end the file stem.
FPA_STAGE_RE: Final = re.compile(r"stage\s*0*([1-9][0-9]*)\.fpa$", re.IGNORECASE)
PLUG_TEST_RE: Final = re.compile(r"plug|pressure\s*test", re.IGNORECASE)
# "FORGE16AApril22AllStage 3.xlsx" inside "Dyer_Karvounis_Bethmann_April_2022_UtahFORGE/".
CATALOGUE_NAME_RE: Final = re.compile(r"allstage\s*0*([1-9][0-9]*)\.xlsx$", re.IGNORECASE)
CATALOGUE_DIR_RE: Final = re.compile(r"dyer.*karvounis.*bethmann", re.IGNORECASE)
SURVEY_NAME_RE: Final = re.compile(r"survey", re.IGNORECASE)
SURVEY_SUFFIXES: Final = frozenset({".xlsx", ".xlsm", ".csv"})


class InputError(Exception):
    """An input file or directory is missing, ambiguous or unusable."""


# ---- Raw-data discovery -------------------------------------------------------------------------


@dataclass
class RawDiscovery:
    """Stage files found by name under the raw-data directory.

    Attributes:
        fpa: Stage number -> candidate ``.FPA`` telemetry files.
        catalogue: Stage number -> candidate final GES catalogue ``.xlsx`` files.
        surveys: Candidate directional-survey files.
        skipped: Stage-like files that were deliberately not used, with the reason.
    """

    fpa: dict[int, list[Path]] = field(default_factory=dict)
    catalogue: dict[int, list[Path]] = field(default_factory=dict)
    surveys: list[Path] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)


@dataclass(frozen=True)
class StageInputs:
    stage: int
    fpa_path: Path
    catalogue_path: Path


def resolve_raw_dir(cli_value: Path | None, environ: Mapping[str, str]) -> Path | None:
    """Raw-data directory: ``--raw-dir``, else ``$SHUTIN_RAW_DIR``, else the default if it exists."""
    if cli_value is not None:
        return cli_value
    env_value = environ.get(RAW_DIR_ENV, "").strip()
    if env_value:
        return Path(env_value)
    if DEFAULT_RAW_DIR.is_dir():
        return DEFAULT_RAW_DIR
    return None


def _relative(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            pass
    return str(path)


def discover_raw_files(raw_dir: Path) -> RawDiscovery:
    """Find stage telemetry, catalogue and survey files by name anywhere under ``raw_dir``."""
    found = RawDiscovery()
    files = sorted(
        p for p in raw_dir.rglob("*") if p.is_file() and not p.name.startswith("~$")
    )
    for path in files:
        name = path.name
        folders = path.relative_to(raw_dir).parts[:-1]

        if path.suffix.lower() == ".fpa":
            if PLUG_TEST_RE.search(name):
                found.skipped.append((path, "plug pressure test, not a stage"))
                continue
            match = FPA_STAGE_RE.search(name)
            if match:
                found.fpa.setdefault(int(match.group(1)), []).append(path)
            continue

        match = CATALOGUE_NAME_RE.search(name)
        if match:
            if any(CATALOGUE_DIR_RE.search(folder) for folder in folders):
                found.catalogue.setdefault(int(match.group(1)), []).append(path)
            else:
                found.skipped.append((path, "not in the final GES (Dyer_Karvounis_Bethmann) folder"))
            continue

        if path.suffix.lower() in SURVEY_SUFFIXES and SURVEY_NAME_RE.search(name):
            found.surveys.append(path)
    return found


def _pick(
    kind: str, option: str, stage: int, candidates: Sequence[Path], raw_dir: Path | None
) -> Path:
    if raw_dir is None:
        raise InputError(
            f"no raw-data directory for the stage {stage} {kind}: pass --raw-dir, set "
            f"{RAW_DIR_ENV}, or pass {option} {stage}=PATH"
        )
    if not candidates:
        raise InputError(
            f"no {kind} found for stage {stage} under {raw_dir}; pass {option} {stage}=PATH"
        )
    if len(candidates) > 1:
        listed = ", ".join(_relative(p, raw_dir) for p in candidates)
        raise InputError(
            f"{len(candidates)} {kind} files match stage {stage} ({listed}); "
            f"pass {option} {stage}=PATH to choose one"
        )
    return candidates[0]


def resolve_stage_inputs(
    raw_dir: Path | None,
    discovery: RawDiscovery,
    stages: Sequence[int],
    fpa_overrides: Mapping[int, Path],
    catalogue_overrides: Mapping[int, Path],
) -> list[StageInputs]:
    """Choose the telemetry and catalogue file of each stage; overrides win over discovery."""
    for option, overrides in (("--fpa", fpa_overrides), ("--catalogue", catalogue_overrides)):
        extra = sorted(set(overrides) - set(stages))
        if extra:
            raise InputError(f"{option} given for stage(s) {extra}, which are not being built")

    inputs: list[StageInputs] = []
    for stage in stages:
        fpa_path = fpa_overrides.get(stage) or _pick(
            "telemetry .FPA", "--fpa", stage, discovery.fpa.get(stage, []), raw_dir
        )
        catalogue_path = catalogue_overrides.get(stage) or _pick(
            "GES catalogue .xlsx", "--catalogue", stage, discovery.catalogue.get(stage, []), raw_dir
        )
        for path in (fpa_path, catalogue_path):
            if not path.is_file():
                raise InputError(f"stage {stage}: file not found: {path}")
        inputs.append(StageInputs(stage=stage, fpa_path=fpa_path, catalogue_path=catalogue_path))
    return inputs


def resolve_survey(
    cli_value: Path | None, no_survey: bool, discovery: RawDiscovery | None
) -> Path | None:
    """Survey file to use, or ``None`` for the check-shot fallback."""
    if no_survey:
        return None
    if cli_value is not None:
        if not cli_value.is_file():
            raise InputError(f"survey file not found: {cli_value}")
        return cli_value
    if discovery is None or not discovery.surveys:
        return None
    if len(discovery.surveys) > 1:
        listed = ", ".join(p.name for p in discovery.surveys)
        raise InputError(
            f"{len(discovery.surveys)} survey files found ({listed}); pass --survey PATH to choose "
            "one, or --no-survey to use the check-shot fallback"
        )
    return discovery.surveys[0]


# ---- Reading raw files --------------------------------------------------------------------------


def read_fpa_text(path: Path) -> str:
    """Text of an ``.FPA`` file (ASCII in practice; Latin-1 fallback for stray bytes)."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def read_catalogue(path: Path) -> CatalogueIngestResult:
    """Parse the single sheet of a GES catalogue workbook."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = workbook.worksheets
        if len(sheets) != 1:
            raise InputError(
                f"{path.name}: expected one sheet per stage file, found {workbook.sheetnames}"
            )
        sheet = sheets[0]
        # The <dimension> tag of an .xlsx is not always reliable; read every row that exists.
        sheet.reset_dimensions()
        return parse_catalogue(sheet.iter_rows(values_only=True))
    finally:
        workbook.close()


def read_survey(path: Path, datum_above_ground_ft: float) -> Trajectory:
    """Parse a directional survey from a ``.csv`` file or the first usable workbook sheet."""
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.reader(handle))
        return parse_survey(rows, datum_above_ground_ft=datum_above_ground_ft)

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        problems = []
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()
            try:
                return parse_survey(
                    sheet.iter_rows(values_only=True), datum_above_ground_ft=datum_above_ground_ft
                )
            except SurveyParseError as exc:
                problems.append(f"sheet {sheet.title!r}: {exc}")
        raise InputError(f"{path.name}: no sheet holds a usable survey ({'; '.join(problems)})")
    finally:
        workbook.close()


# ---- Per-stage ingest and alignment -------------------------------------------------------------


@dataclass(frozen=True)
class StageIngest:
    stage: int
    fpa: FpaIngestResult
    catalogue: CatalogueIngestResult
    pump_start: PumpStart
    scan: list[AlignmentResult]
    configured: AlignmentResult
    best: AlignmentResult | None


def candidate_offsets(configured_offset_h: float) -> tuple[float, ...]:
    """The standard scan candidates, plus the configured offset when it is not one of them."""
    candidates = tuple(float(h) for h in DEFAULT_CANDIDATE_OFFSETS_H)
    if float(configured_offset_h) in candidates:
        return candidates
    return (*candidates, float(configured_offset_h))


def ingest_stage(inputs: StageInputs, app_cfg: AppConfig) -> StageIngest:
    """Parse one stage's raw files and run the clock-alignment scan."""
    offset_h = app_cfg.clock.pumping_clock_offset_h
    fpa = parse_fpa(
        read_fpa_text(inputs.fpa_path),
        clock_offset_h=offset_h,
        source=FPA_SOURCE_LABEL.format(stage=inputs.stage),
    )
    catalogue = read_catalogue(inputs.catalogue_path)

    alignment = app_cfg.alignment
    pump_start = find_downhole_pump_start(
        fpa.frames, alignment.min_pump_rate_bpm, alignment.min_pump_pressure_psi
    )
    if pump_start is None:
        raise InputError(
            f"stage {inputs.stage}: no frame with slurry rate > {alignment.min_pump_rate_bpm:g} bpm "
            f"and treating pressure > {alignment.min_pump_pressure_psi:g} psi in "
            f"{inputs.fpa_path.name}; cannot check the clock alignment"
        )
    scan = scan_offsets(
        pump_start.t_local(fpa.meta.clock_offset_h),
        located_event_times(catalogue.events),
        candidate_offsets(offset_h),
        window_minutes=alignment.window_minutes,
        pre_start_ratio_max=alignment.pre_start_ratio_max,
    )
    configured = next(r for r in scan if r.offset_h == float(offset_h))
    return StageIngest(
        stage=inputs.stage,
        fpa=fpa,
        catalogue=catalogue,
        pump_start=pump_start,
        scan=scan,
        configured=configured,
        best=best_offset(scan),
    )


def format_stage_summary(ingest: StageIngest) -> str:
    frames = ingest.fpa.frames
    p_treat = [f.p_treat_psi for f in frames if f.p_treat_psi is not None]
    q_max = max((f.q_slurry_bpm for f in frames), default=0.0)
    tiers = {tier: 0 for tier in QualityTier}
    for event in ingest.catalogue.events:
        tiers[event.quality] += 1
    tier_text = ", ".join(f"{tier.value} {n:,}" for tier, n in tiers.items())
    lines = [f"Stage {ingest.stage}"]
    if frames:
        lines.append(
            f"  telemetry: {len(frames):,} frames, {frames[0].t_utc:%Y-%m-%d %H:%M:%S} to "
            f"{frames[-1].t_utc:%Y-%m-%d %H:%M:%S} UTC; max p_treat "
            f"{max(p_treat, default=float('nan')):,.0f} psi, max q_slurry {q_max:.1f} bpm, "
            f"v_inj {frames[-1].v_inj_bbl:,.0f} bbl"
        )
    lines.append(f"  catalogue: n_ingested {ingest.catalogue.n_ingested:,} ({tier_text})")
    return "\n".join(lines)


def format_alignment_table(ingest: StageIngest, app_cfg: AppConfig) -> str:
    alignment = app_cfg.alignment
    configured_h = float(app_cfg.clock.pumping_clock_offset_h)
    start_local = ingest.pump_start.t_local(ingest.fpa.meta.clock_offset_h)
    window = f"{alignment.window_minutes:g} min"
    lines = [
        f"  clock alignment: downhole pump start {start_local:%Y-%m-%d %H:%M:%S} on the source "
        f"clock (q_slurry > {alignment.min_pump_rate_bpm:g} bpm and p_treat > "
        f"{alignment.min_pump_pressure_psi:g} psi)",
        f"  located events {window} before (n_pre) and after (n_post) pump start; "
        f"pass = n_post > 0 and n_pre/max(1, n_post) <= {alignment.pre_start_ratio_max:g}",
        "    offset_h  pump_start_utc        n_pre  n_post   ratio  result",
    ]
    for result in ingest.scan:
        start_utc = source_to_utc(start_local, result.offset_h)
        marks = []
        if result.offset_h == configured_h:
            marks.append("configured")
        if ingest.best is not None and result is ingest.best:
            marks.append("best")
        lines.append(
            f"    {result.offset_h:+8.1f}  {start_utc:%Y-%m-%d %H:%M:%S}  "
            f"{result.n_pre_start_30min:5d}  {result.n_post_start_30min:6d}  "
            f"{result.pre_start_ratio:6.3f}  {'PASS' if result.passed else 'fail'}"
            f"{'  <- ' + ', '.join(marks) if marks else ''}"
        )
    return "\n".join(lines)


# ---- Trajectory, slices and size budget ---------------------------------------------------------


def build_trajectory(
    survey_path: Path | None, datum_above_ground_ft: float, ingests: Sequence[StageIngest]
) -> Trajectory:
    """The survey trajectory, else the check-shot fallback pooled over every stage in the build."""
    if survey_path is not None:
        return read_survey(survey_path, datum_above_ground_ft)
    return trajectory_from_check_shots(
        event for ingest in ingests for event in ingest.catalogue.events
    )


def build_stage_slices(ingest: StageIngest, trajectory: Trajectory) -> StageSlices:
    manifest = StageManifest(
        format_version=SLICE_FORMAT_VERSION,
        stage=ingest.stage,
        ingest_meta=ingest.fpa.meta,
        n_ingested=ingest.catalogue.n_ingested,
        alignment=ingest.configured,
        trajectory_source=trajectory.source,
        datasets=dataset_credits(trajectory.source),
    )
    return StageSlices(
        manifest=manifest,
        frames=ingest.fpa.frames,
        events=ingest.catalogue.events,
        well_trajectory=trajectory.points,
    )


def dir_size_bytes(path: Path) -> int:
    """Total size of every file under ``path`` (0 when it does not exist)."""
    if not path.is_dir():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def write_all(out_dir: Path, all_slices: Iterable[StageSlices]) -> None:
    for slices in all_slices:
        write_stage_slices(out_dir, slices)


def format_sizes(out_dir: Path, stages: Sequence[int]) -> str:
    lines = []
    for stage in stages:
        directory = stage_dir(out_dir, stage)
        sizes = ", ".join(
            f"{name} {(directory / name).stat().st_size / 1e6:.2f} MB"
            for name in (TELEMETRY_FILE, EVENTS_FILE, TRAJECTORY_FILE, MANIFEST_FILE)
        )
        lines.append(f"  stage{stage}/: {dir_size_bytes(directory) / 1e6:.2f} MB ({sizes})")
    return "\n".join(lines)


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


# ---- Command line -------------------------------------------------------------------------------


def _stage_path(value: str) -> tuple[int, Path]:
    stage_text, sep, path_text = value.partition("=")
    if not sep or not path_text.strip():
        raise argparse.ArgumentTypeError(f"expected STAGE=PATH (e.g. 3=path/to/file), got {value!r}")
    try:
        stage = int(stage_text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"stage must be an integer, got {stage_text!r}") from None
    if stage < 1:
        raise argparse.ArgumentTypeError(f"stage must be >= 1, got {stage}")
    return stage, Path(path_text.strip())


def _overrides(pairs: Sequence[tuple[int, Path]] | None, option: str) -> dict[int, Path]:
    result: dict[int, Path] = {}
    for stage, path in pairs or ():
        if stage in result:
            raise InputError(f"{option} given twice for stage {stage}")
        result[stage] = path
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Build the processed demo slices (data/processed/stage{N}/) from the raw GDR 1379 "
            "telemetry and GDR 1558 catalogue files. Raw data stays outside the repository."
        )
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        help=f"raw-data directory (default: ${RAW_DIR_ENV}, else ../Dataset/_extracted next to "
        "the repository)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="output directory for the slices (default: data/processed in the repository)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="application config (default: config/app.yaml in the repository)",
    )
    parser.add_argument(
        "--stages",
        type=int,
        nargs="+",
        default=list(STAGES),
        metavar="N",
        help="stages to build (default: 1 2 3)",
    )
    parser.add_argument(
        "--fpa",
        type=_stage_path,
        action="append",
        metavar="N=PATH",
        help="use this .FPA telemetry file for stage N (repeatable)",
    )
    parser.add_argument(
        "--catalogue",
        type=_stage_path,
        action="append",
        metavar="N=PATH",
        help="use this GES catalogue .xlsx for stage N (repeatable)",
    )
    survey = parser.add_mutually_exclusive_group()
    survey.add_argument(
        "--survey",
        type=Path,
        help="GDR 1283 directional survey (.xlsx/.xlsm/.csv); default: a file with 'survey' in "
        "its name under the raw-data directory, else the check-shot fallback",
    )
    survey.add_argument(
        "--no-survey",
        action="store_true",
        help="ignore any survey file and use the check-shot fallback trajectory",
    )
    parser.add_argument(
        "--survey-datum-ft",
        type=float,
        default=0.0,
        help="height of the survey depth datum above ground level, ft (default: 0)",
    )
    return parser


def run(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    stages = sorted(set(args.stages))
    if any(stage < 1 for stage in stages):
        raise InputError(f"stages must be >= 1, got {stages}")
    fpa_overrides = _overrides(args.fpa, "--fpa")
    catalogue_overrides = _overrides(args.catalogue, "--catalogue")

    app_cfg = load_app_config(read_yaml(args.config))
    offset_h = app_cfg.clock.pumping_clock_offset_h

    raw_dir = resolve_raw_dir(args.raw_dir, environ)
    discovery: RawDiscovery | None = None
    if raw_dir is not None:
        if not raw_dir.is_dir():
            raise InputError(f"raw-data directory not found: {raw_dir}")
        raw_dir = raw_dir.resolve()
        if _is_within(raw_dir, REPO_ROOT):
            logger.warning(
                "the raw-data directory is inside the repository; make sure it is git-ignored "
                "(raw data must never be committed)"
            )
        discovery = discover_raw_files(raw_dir)
    inputs = resolve_stage_inputs(
        raw_dir, discovery or RawDiscovery(), stages, fpa_overrides, catalogue_overrides
    )
    survey_path = resolve_survey(args.survey, args.no_survey, discovery)
    out_dir: Path = args.out_dir

    print(f"Raw-data directory: {raw_dir if raw_dir is not None else '(none; explicit files only)'}")
    print(f"Output directory:   {out_dir}")
    print(f"Clock offset:       {offset_h:+g} h (clock.pumping_clock_offset_h)")
    for item in inputs:
        print(f"  stage {item.stage}: telemetry {_relative(item.fpa_path, raw_dir)}")
        print(f"           catalogue {_relative(item.catalogue_path, raw_dir)}")
    if discovery is not None:
        for path, reason in discovery.skipped:
            print(f"  skipped {_relative(path, raw_dir)}: {reason}")
    print()

    ingests = []
    for item in inputs:
        ingest = ingest_stage(item, app_cfg)
        ingests.append(ingest)
        print(format_stage_summary(ingest))
        print(format_alignment_table(ingest, app_cfg))
        print()

    failed = [ingest for ingest in ingests if not ingest.configured.passed]
    if failed:
        for ingest in failed:
            best = ingest.best
            hint = f"best passing candidate: {best.offset_h:+g} h" if best else "no candidate passed"
            print(
                f"error: stage {ingest.stage}: the configured clock offset {offset_h:+g} h fails the "
                f"alignment check (n_pre {ingest.configured.n_pre_start_30min}, n_post "
                f"{ingest.configured.n_post_start_30min}, ratio "
                f"{ingest.configured.pre_start_ratio:.3f}); {hint}",
                file=sys.stderr,
            )
        print("error: nothing written", file=sys.stderr)
        return EXIT_ALIGNMENT_FAILED

    trajectory = build_trajectory(survey_path, args.survey_datum_ft, ingests)
    if survey_path is not None:
        print(f"Trajectory: {trajectory.source} ({survey_path.name}), {len(trajectory.points)} points")
    else:
        print(
            f"Trajectory: {trajectory.source} ({len(trajectory.points)} located check shots pooled "
            f"over stages {', '.join(str(s) for s in stages)}; same trajectory for every stage)"
        )
        if not trajectory.points:
            logger.warning("no located check shot found: the stages get an empty well trajectory")
    all_slices = [build_stage_slices(ingest, trajectory) for ingest in ingests]

    with tempfile.TemporaryDirectory(prefix="shutin-slices-") as staging:
        write_all(Path(staging), all_slices)
        staged_bytes = dir_size_bytes(Path(staging))
    if staged_bytes >= SIZE_BUDGET_BYTES:
        print(
            f"error: the slices total {staged_bytes / 1e6:.2f} MB, at or above the "
            f"{SIZE_BUDGET_BYTES / 1e6:.0f} MB budget; nothing written to {out_dir}",
            file=sys.stderr,
        )
        return EXIT_SIZE_BUDGET

    write_all(out_dir, all_slices)
    total_bytes = dir_size_bytes(out_dir)
    print(f"Wrote {len(all_slices)} stage(s) to {out_dir}:")
    print(format_sizes(out_dir, stages))
    print(
        f"Total size of {out_dir}: {total_bytes / 1e6:.2f} MB "
        f"(budget < {SIZE_BUDGET_BYTES / 1e6:.0f} MB)"
    )
    if total_bytes >= SIZE_BUDGET_BYTES:
        print(
            f"error: {out_dir} totals {total_bytes / 1e6:.2f} MB, at or above the "
            f"{SIZE_BUDGET_BYTES / 1e6:.0f} MB budget (other files in the directory count too)",
            file=sys.stderr,
        )
        return EXIT_SIZE_BUDGET
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    try:
        return run(args, os.environ)
    except (InputError, ShutinError, ValidationError, yaml.YAMLError, OSError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR


if __name__ == "__main__":
    sys.exit(main())
