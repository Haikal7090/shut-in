"""Typed domain errors raised by ``shutin_core``.

Each error carries the offending line, row/value or config key as attributes, and repeats it in
the message so a log line or test assertion names exactly what was wrong. Adapters (FastAPI, MCP)
translate these into safe error bodies; messages hold source-file content or config keys, never
file-system paths.

All errors subclass :class:`ShutinError` (catch-all for adapters). Parse and config errors also
subclass :class:`ValueError` (the input was malformed); lookup errors for an unknown stage or
plane (:class:`UnknownStageError`, :class:`UnknownPlaneError`) also subclass :class:`KeyError`, so
adapters can map them to 404.
"""

from __future__ import annotations

from collections.abc import Iterable


class ShutinError(Exception):
    """Base class for every domain error raised by ``shutin_core``."""


class FpaParseError(ShutinError, ValueError):
    """A Liberty ``.FPA`` telemetry file could not be parsed.

    Attributes:
        line_no: 1-based line number of the offending line, or ``None`` when the problem is a
            line that is missing altogether (e.g. no ``*Start date and time:`` line).
        line: The offending line's text, or the expected line marker when it is missing.
    """

    def __init__(self, message: str, *, line_no: int | None = None, line: str | None = None):
        self.line_no = line_no
        self.line = line
        where = []
        if line_no is not None:
            where.append(f"line {line_no}")
        if line is not None:
            where.append(repr(line))
        super().__init__(f"{message} [{': '.join(where)}]" if where else message)


class CatalogueParseError(ShutinError, ValueError):
    """A GES microseismic catalogue table could not be parsed.

    Attributes:
        row_no: 1-based row number in the sheet of the offending row, or ``None`` when the
            problem is not tied to one row (e.g. the header row was not found).
        column: Header name of the offending cell, when known (e.g. ``"Location"``).
        value: The offending cell value as text (e.g. an unknown ``Location`` string).
    """

    def __init__(
        self,
        message: str,
        *,
        row_no: int | None = None,
        column: str | None = None,
        value: str | None = None,
    ):
        self.row_no = row_no
        self.column = column
        self.value = value
        where = []
        if row_no is not None:
            where.append(f"row {row_no}")
        if column is not None:
            where.append(f"column {column!r}")
        if value is not None:
            where.append(f"value {value!r}")
        super().__init__(f"{message} [{', '.join(where)}]" if where else message)


class StressConfigError(ShutinError, ValueError):
    """The stress-state config is unusable: a value is missing, lacks a ``source``, or holds ``TODO``.

    Attributes:
        key: Dotted path of the offending config key (e.g. ``"gradients.sv.source"``).
    """

    def __init__(self, message: str, *, key: str):
        self.key = key
        super().__init__(f"{key}: {message}")


class SurveyParseError(ShutinError, ValueError):
    """A well directional-survey table (GDR 1283) could not be parsed.

    Attributes:
        row_no: 1-based row number of the offending row, or ``None`` when the problem is not tied
            to one row (e.g. no header row was found, or too few stations).
        column: Header text of the offending cell, when known (e.g. ``"Inc (deg)"``).
        value: The offending cell value as text.
    """

    def __init__(
        self,
        message: str,
        *,
        row_no: int | None = None,
        column: str | None = None,
        value: str | None = None,
    ):
        self.row_no = row_no
        self.column = column
        self.value = value
        where = []
        if row_no is not None:
            where.append(f"row {row_no}")
        if column is not None:
            where.append(f"column {column!r}")
        if value is not None:
            where.append(f"value {value!r}")
        super().__init__(f"{message} [{', '.join(where)}]" if where else message)


class _LookupMessageMixin:
    """``KeyError.__str__`` quotes its argument; show the message as written instead."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""


class UnknownStageError(_LookupMessageMixin, ShutinError, KeyError):
    """A stage number that the stage repository has not loaded (adapters map it to 404).

    Attributes:
        stage: The requested stage, as given.
        available: The loaded stage numbers, ascending.
    """

    def __init__(self, stage: object, *, available: Iterable[int] = ()):
        self.stage = stage
        self.available = tuple(sorted(available))
        super().__init__(f"stage {stage!r} is not loaded; loaded stages: {list(self.available)}")


class UnknownPlaneError(_LookupMessageMixin, ShutinError, KeyError):
    """A fault-plane id that was not fitted for the given stage (adapters map it to 404).

    Attributes:
        stage: The stage number.
        plane_id: The requested plane id, as given (e.g. ``"Fault-3"``).
        available: The plane ids fitted for the stage, in plane order.
    """

    def __init__(self, stage: int, plane_id: object, *, available: Iterable[str] = ()):
        self.stage = stage
        self.plane_id = plane_id
        self.available = tuple(available)
        super().__init__(
            f"plane {plane_id!r} is not fitted for stage {stage}; "
            f"fitted planes: {list(self.available)}"
        )
