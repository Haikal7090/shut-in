"""Processed demo slices: per-stage Parquet and JSON files (Requirements 1.1, 2.5, 3.3).

The offline ingest script (``core/scripts/build_demo_slices.py``) parses the raw GDR files once and
writes one directory per stage with :func:`write_stage_slices`. The API, the MCP server and the
tests read the slices back with :func:`read_stage_slices`. This module is the ingest layer's file
I/O; it does no physics and changes no value.

Layout (``data_dir`` is ``data/processed`` by default; tests honour ``$SHUTIN_DATA_DIR``)::

    <data_dir>/stage{N}/
        telemetry.parquet    every 1 s TelemetryFrame from parse_fpa, in file order
        events.parquet       every SeismicEvent from parse_catalogue (check shots and unlocated
                             events included), in sheet order
        trajectory.parquet   WellTrajectoryPoint stations in well order (may hold zero rows)
        manifest.json        StageManifest: IngestMeta, n_ingested, AlignmentResult, trajectory
                             source, dataset credits, format version

A stage is *present* when its ``manifest.json`` exists; the test harness uses the same rule. The
writer deletes an old manifest first and writes the new one last, every file through a temporary
file and an atomic rename, so an interrupted rebuild leaves the stage absent instead of
half-written.

Parquet columns mirror the model fields one to one (zstd compression):

* timestamps are ``timestamp[us, tz=UTC]``; Python datetimes carry microseconds, so nothing is lost;
* numbers are ``float64``, so every value round-trips exactly, including the non-decreasing
  cumulative ``v_inj_bbl``; the build script checks the 20 MB size budget;
* missing values are Parquet nulls, never sentinels; the quality tier is stored as its enum value.

Reading checks the columns, then validates every row through the Pydantic models, so returned
datetimes are timezone-aware UTC. A corrupt, hand-edited or inconsistent stage directory raises
:class:`SliceFormatError`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, TypeAdapter, ValidationError

from shutin_core.errors import ShutinError
from shutin_core.ingest.survey import SOURCE_SURVEY
from shutin_core.schemas import SeismicEvent, StageManifest, TelemetryFrame, WellTrajectoryPoint

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ModuleNotFoundError as exc:  # pragma: no cover - depends on the installed extras
    raise ModuleNotFoundError(
        "shutin_core.ingest.slices needs pyarrow: install the 'ingest' extra (shutin-core[ingest])"
    ) from exc

__all__ = [
    "CREDIT_GDR_1283",
    "CREDIT_GDR_1379",
    "CREDIT_GDR_1558",
    "EVENTS_FILE",
    "EVENTS_SCHEMA",
    "MANIFEST_FILE",
    "PARQUET_COMPRESSION",
    "SLICE_FORMAT_VERSION",
    "TELEMETRY_FILE",
    "TELEMETRY_SCHEMA",
    "TRAJECTORY_FILE",
    "TRAJECTORY_SCHEMA",
    "SliceFormatError",
    "StageSlices",
    "available_stages",
    "dataset_credits",
    "read_stage_manifest",
    "read_stage_slices",
    "stage_dir",
    "write_stage_slices",
]

SLICE_FORMAT_VERSION: Final[int] = 1
"""Layout version written to ``StageManifest.format_version``; reading rejects any other value."""

TELEMETRY_FILE: Final[str] = "telemetry.parquet"
EVENTS_FILE: Final[str] = "events.parquet"
TRAJECTORY_FILE: Final[str] = "trajectory.parquet"
MANIFEST_FILE: Final[str] = "manifest.json"

PARQUET_COMPRESSION: Final[str] = "zstd"

_UTC_US: Final = pa.timestamp("us", tz="UTC")

TELEMETRY_SCHEMA: Final[pa.Schema] = pa.schema(
    [
        pa.field("t_utc", _UTC_US, nullable=False),
        pa.field("p_treat_psi", pa.float64()),
        pa.field("p_line_psi", pa.float64()),
        pa.field("q_slurry_bpm", pa.float64(), nullable=False),
        pa.field("temp_f", pa.float64()),
        pa.field("v_inj_bbl", pa.float64(), nullable=False),
        pa.field("post_telemetry", pa.bool_(), nullable=False),
    ]
)
"""Columns of ``telemetry.parquet``: one per :class:`TelemetryFrame` field."""

EVENTS_SCHEMA: Final[pa.Schema] = pa.schema(
    [
        pa.field("origin_utc", _UTC_US, nullable=False),
        pa.field("x_ft", pa.float64()),
        pa.field("y_ft", pa.float64()),
        pa.field("depth_tvd_ft", pa.float64()),
        pa.field("mw", pa.float64()),
        pa.field("cluster_id", pa.string()),
        pa.field("quality", pa.string(), nullable=False),  # QualityTier value
        pa.field("error_ft", pa.float64()),
        pa.field("location_method", pa.string(), nullable=False),
    ]
)
"""Columns of ``events.parquet``: one per :class:`SeismicEvent` field."""

TRAJECTORY_SCHEMA: Final[pa.Schema] = pa.schema(
    [
        pa.field("x_ft", pa.float64(), nullable=False),
        pa.field("y_ft", pa.float64(), nullable=False),
        pa.field("depth_tvd_ft", pa.float64(), nullable=False),
        pa.field("md_ft", pa.float64()),
    ]
)
"""Columns of ``trajectory.parquet``: one per :class:`WellTrajectoryPoint` field."""



def _check_schemas_match_models() -> None:
    """Fail at import if a model gained or lost a field: it would be dropped silently on write."""
    for model, schema in (
        (TelemetryFrame, TELEMETRY_SCHEMA),
        (SeismicEvent, EVENTS_SCHEMA),
        (WellTrajectoryPoint, TRAJECTORY_SCHEMA),
    ):
        if set(schema.names) != set(model.model_fields):
            raise RuntimeError(
                f"slice schema for {model.__name__} is out of date: columns "
                f"{sorted(schema.names)} vs fields {sorted(model.model_fields)}"
            )


_check_schemas_match_models()

CREDIT_GDR_1379: Final[str] = (
    "DOE GDR submission 1379: Utah FORGE well 16A(78)-32 stimulation pumping telemetry, "
    "April 2022 (Liberty Oilfield Services .FPA files). CC-BY."
)
CREDIT_GDR_1558: Final[str] = (
    "DOE GDR submission 1558: Utah FORGE well 16A(78)-32 April 2022 stimulation, final "
    "microseismic catalogue (Dyer, Karvounis & Bethmann, Geo-Energie Suisse). CC-BY."
)
CREDIT_GDR_1283: Final[str] = (
    "DOE GDR submission 1283: Utah FORGE well 16A(78)-32 drilling data (directional survey)."
)

_STAGE_DIR_RE: Final = re.compile(r"stage([1-9][0-9]*)")

_FRAMES: Final = TypeAdapter(list[TelemetryFrame])
_EVENTS: Final = TypeAdapter(list[SeismicEvent])
_TRAJECTORY: Final = TypeAdapter(list[WellTrajectoryPoint])


class SliceFormatError(ShutinError, ValueError):
    """A processed slice file is missing, unreadable, invalid, or disagrees with its manifest.

    Attributes:
        stage: Stage number of the slice directory.
        file: Name of the offending file inside ``stage{N}/`` (never a full path).
    """

    def __init__(self, message: str, *, stage: int, file: str):
        self.stage = stage
        self.file = file
        super().__init__(f"stage{stage}/{file}: {message}")


@dataclass(frozen=True, slots=True)
class StageSlices:
    """Everything stored for one stage.

    Sequences passed in (lists included) are stored as tuples. Construction checks that the slices
    are complete: ``frames`` holds ``manifest.ingest_meta.n_rows`` frames (the full 1 s series)
    and ``events`` holds ``manifest.n_ingested`` events (every ingested row, check shots included).

    Attributes:
        manifest: Provenance of the stage, including its ``stage`` number.
        frames: 1 s telemetry frames, in file order.
        events: All catalogue events, in sheet order.
        well_trajectory: Well stations in well order; may be empty (check-shot fallback).

    Raises:
        ValueError: A row count disagrees with the manifest.
    """

    manifest: StageManifest
    frames: tuple[TelemetryFrame, ...]
    events: tuple[SeismicEvent, ...]
    well_trajectory: tuple[WellTrajectoryPoint, ...]

    def __post_init__(self) -> None:
        for name in ("frames", "events", "well_trajectory"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        n_rows = self.manifest.ingest_meta.n_rows
        if len(self.frames) != n_rows:
            raise ValueError(
                f"{len(self.frames)} telemetry frames, but ingest_meta.n_rows is {n_rows}"
            )
        if len(self.events) != self.manifest.n_ingested:
            raise ValueError(
                f"{len(self.events)} events, but n_ingested is {self.manifest.n_ingested}"
            )

    @property
    def stage(self) -> int:
        """Stage number, taken from the manifest."""
        return self.manifest.stage

    @property
    def trajectory_source(self) -> str:
        """Trajectory source label: ``"GDR 1283 survey"`` or ``"check_shot_fallback"``."""
        return self.manifest.trajectory_source


# ---- Paths and credits --------------------------------------------------------------------------


def _check_stage(stage: int) -> None:
    if isinstance(stage, bool) or not isinstance(stage, int) or stage < 1:
        raise ValueError(f"stage must be an integer >= 1, got {stage!r}")


def stage_dir(data_dir: str | os.PathLike[str], stage: int) -> Path:
    """Directory of one stage's slices: ``<data_dir>/stage{N}``."""
    _check_stage(stage)
    return Path(data_dir) / f"stage{stage}"


def available_stages(data_dir: str | os.PathLike[str]) -> list[int]:
    """Stage numbers with a ``stage{N}/manifest.json`` under ``data_dir``, ascending.

    Only canonical directory names count (``stage3``, not ``stage03`` or ``Stage3``). Returns an
    empty list when ``data_dir`` does not exist. Manifests are not parsed here.
    """
    root = Path(data_dir)
    if not root.is_dir():
        return []
    stages = []
    for child in root.iterdir():
        match = _STAGE_DIR_RE.fullmatch(child.name)
        if match and (child / MANIFEST_FILE).is_file():
            stages.append(int(match.group(1)))
    return sorted(stages)


def dataset_credits(trajectory_source: str) -> list[str]:
    """Dataset credits for ``StageManifest.datasets``.

    Always GDR 1379 (telemetry) and GDR 1558 (catalogue); GDR 1283 is added when the trajectory
    comes from its directional survey. The check-shot fallback uses GDR 1558 data only.
    """
    credits = [CREDIT_GDR_1379, CREDIT_GDR_1558]
    if trajectory_source == SOURCE_SURVEY:
        credits.append(CREDIT_GDR_1283)
    return credits


# ---- Writing ------------------------------------------------------------------------------------


def _cell(value: object) -> object:
    return value.value if isinstance(value, Enum) else value


def _to_table(models: Sequence[BaseModel], schema: pa.Schema) -> pa.Table:
    arrays = [
        pa.array([_cell(getattr(model, field.name)) for model in models], type=field.type)
        for field in schema
    ]
    return pa.Table.from_arrays(arrays, schema=schema)


def _atomic_write(path: Path, write: Callable[[Path], object]) -> None:
    """Write through a hidden temporary file in the same directory, then rename it over ``path``."""
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        write(tmp)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_stage_slices(data_dir: str | os.PathLike[str], slices: StageSlices) -> Path:
    """Write one stage's slices to ``<data_dir>/stage{N}/``, replacing any previous build.

    The stage number comes from ``slices.manifest.stage``. Parquet files are written first and
    ``manifest.json`` last; an existing manifest is removed before any file is replaced, so readers
    never see a new manifest next to old data. The manifest is UTF-8 JSON with ``\\n`` line endings,
    so a rebuild from the same input produces the same text.

    Args:
        data_dir: Root of the processed slices (e.g. ``data/processed``); created if absent.
        slices: The stage's manifest, telemetry frames, events and trajectory.

    Returns:
        The stage directory.

    Raises:
        ValueError: ``slices.manifest.format_version`` is not :data:`SLICE_FORMAT_VERSION`.
    """
    manifest = slices.manifest
    if manifest.format_version != SLICE_FORMAT_VERSION:
        raise ValueError(
            f"manifest.format_version must be {SLICE_FORMAT_VERSION}, got {manifest.format_version}"
        )
    out_dir = stage_dir(data_dir, manifest.stage)

    # Build everything in memory first, so a conversion error leaves an existing build intact.
    tables = (
        (TELEMETRY_FILE, _to_table(slices.frames, TELEMETRY_SCHEMA)),
        (EVENTS_FILE, _to_table(slices.events, EVENTS_SCHEMA)),
        (TRAJECTORY_FILE, _to_table(slices.well_trajectory, TRAJECTORY_SCHEMA)),
    )
    manifest_json = manifest.model_dump_json(indent=2) + "\n"

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / MANIFEST_FILE).unlink(missing_ok=True)
    for name, table in tables:
        _atomic_write(
            out_dir / name,
            lambda tmp, t=table: pq.write_table(t, tmp, compression=PARQUET_COMPRESSION),
        )
    _atomic_write(
        out_dir / MANIFEST_FILE,
        lambda tmp: tmp.write_text(manifest_json, encoding="utf-8", newline="\n"),
    )
    return out_dir


# ---- Reading ------------------------------------------------------------------------------------


def _describe(exc: ValidationError) -> str:
    first = exc.errors(include_url=False)[0]
    where = ".".join(str(part) for part in first["loc"]) or "<root>"
    more = f" (and {exc.error_count() - 1} more)" if exc.error_count() > 1 else ""
    return f"invalid value at {where}: {first['msg']}{more}"


def read_stage_manifest(data_dir: str | os.PathLike[str], stage: int) -> StageManifest:
    """Read and check ``<data_dir>/stage{N}/manifest.json`` without loading the Parquet files.

    Raises:
        FileNotFoundError: The stage has no manifest (the stage is absent).
        SliceFormatError: The manifest is invalid, has another format version, or names another
            stage.
    """
    path = stage_dir(data_dir, stage) / MANIFEST_FILE
    if not path.is_file():
        raise FileNotFoundError(
            f"stage{stage}/{MANIFEST_FILE} not found; build the slices with "
            "core/scripts/build_demo_slices.py"
        )
    try:
        manifest = StageManifest.model_validate_json(path.read_bytes())
    except ValidationError as exc:
        raise SliceFormatError(_describe(exc), stage=stage, file=MANIFEST_FILE) from exc
    if manifest.format_version != SLICE_FORMAT_VERSION:
        raise SliceFormatError(
            f"format_version {manifest.format_version} is not supported "
            f"(expected {SLICE_FORMAT_VERSION}); rebuild the slices",
            stage=stage,
            file=MANIFEST_FILE,
        )
    if manifest.stage != stage:
        raise SliceFormatError(
            f"manifest is for stage {manifest.stage}", stage=stage, file=MANIFEST_FILE
        )
    return manifest


def _read_rows(directory: Path, stage: int, file: str, schema: pa.Schema) -> list[dict[str, Any]]:
    """Read the schema's columns of one Parquet file as row dicts, cast to the schema's types."""
    path = directory / file
    if not path.is_file():
        raise SliceFormatError("file is missing", stage=stage, file=file)
    try:
        file_schema = pq.read_schema(path)
    except (pa.ArrowException, OSError) as exc:
        raise SliceFormatError(
            f"not a readable Parquet file ({type(exc).__name__})", stage=stage, file=file
        ) from exc
    missing = [name for name in schema.names if name not in file_schema.names]
    if missing:
        raise SliceFormatError(f"missing column(s) {missing}", stage=stage, file=file)
    for field in schema:
        if pa.types.is_timestamp(field.type):
            found = file_schema.field(field.name).type
            if not (pa.types.is_timestamp(found) and found.tz):
                raise SliceFormatError(
                    f"column {field.name!r} must be a timezone-aware timestamp, found {found}",
                    stage=stage,
                    file=file,
                )
    try:
        table = pq.read_table(path, columns=list(schema.names))
        columns = [table.column(field.name).cast(field.type) for field in schema]
    except (pa.ArrowException, OSError) as exc:
        raise SliceFormatError(
            f"cannot read columns as {schema.types} ({type(exc).__name__}: {exc})",
            stage=stage,
            file=file,
        ) from exc
    names = schema.names
    # Column-wise conversion is about twice as fast as Table.to_pylist() on Stage 3.
    return [dict(zip(names, row)) for row in zip(*(column.to_pylist() for column in columns))]


def _read_models(
    directory: Path, stage: int, file: str, schema: pa.Schema, adapter: TypeAdapter[list[Any]]
) -> tuple[Any, ...]:
    rows = _read_rows(directory, stage, file, schema)
    try:
        return tuple(adapter.validate_python(rows))
    except ValidationError as exc:
        raise SliceFormatError(_describe(exc), stage=stage, file=file) from exc


def read_stage_slices(data_dir: str | os.PathLike[str], stage: int) -> StageSlices:
    """Read one stage's slices from ``<data_dir>/stage{N}/``.

    Every row is validated through its Pydantic model: telemetry frames, events and trajectory
    points come back as :class:`TelemetryFrame`, :class:`SeismicEvent` and
    :class:`WellTrajectoryPoint` with timezone-aware UTC datetimes, in the order they were written.

    Args:
        data_dir: Root of the processed slices (e.g. ``data/processed``).
        stage: Stage number (>= 1).

    Returns:
        The stage's :class:`StageSlices`.

    Raises:
        FileNotFoundError: The stage has no ``manifest.json``.
        SliceFormatError: A file is missing or unreadable, lacks a column, holds an invalid value
            or a timezone-naive timestamp column, or its row count disagrees with the manifest.
        ValueError: ``stage`` is not an integer >= 1.
    """
    manifest = read_stage_manifest(data_dir, stage)
    directory = stage_dir(data_dir, stage)
    frames = _read_models(directory, stage, TELEMETRY_FILE, TELEMETRY_SCHEMA, _FRAMES)
    events = _read_models(directory, stage, EVENTS_FILE, EVENTS_SCHEMA, _EVENTS)
    well_trajectory = _read_models(
        directory, stage, TRAJECTORY_FILE, TRAJECTORY_SCHEMA, _TRAJECTORY
    )
    try:
        return StageSlices(
            manifest=manifest, frames=frames, events=events, well_trajectory=well_trajectory
        )
    except ValueError as exc:
        raise SliceFormatError(str(exc), stage=stage, file=MANIFEST_FILE) from exc
