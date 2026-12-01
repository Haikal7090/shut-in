"""Parse the GES microseismic catalogue (GDR 1558; Dyer, Karvounis & Bethmann) into events.

One ``.xlsx`` per stage. Each sheet starts with title and glossary rows, then a table whose header
row reads ``Source``, ``Trig Date``, ``Trig Time``, ``Origin Date``, ``Origin Time``, ... with
whitespace-padded cells (e.g. ``' Trig Date '``). The glossary repeats the column names in its
first column (``'Source\\t'`` on one row, ``'Trig Date'`` on the next), so the header is recognised
only when the *first two* trimmed cells of the same row are ``Source`` and ``Trig Date``.

Source conventions (verified on the three final GES sheets):

* ``Origin Date`` is ``d/m/yyyy`` and ``Origin Time`` is ``HH:MM:SS.ffffff``, both **UTC** and both
  stored as padded strings. Spreadsheet readers may instead return ``datetime``/``date``/``time``/
  ``timedelta`` objects or Excel serial numbers; these are accepted too.
* ``X`` (East), ``Y`` (North) and ``Depth`` (TVD, positive down) are in **feet**, in the local frame
  with origin at ground level at the 16A(78)-32 wellhead. ``Error`` is in feet.
* ``MomMag`` holds Mw; ``-20`` is the "no magnitude" sentinel.
* ``Cluster`` is an integer. ``0`` means "not assigned to a sub-cluster", but in Stages 2-3 it holds
  the main event cloud, so it is kept as ``"Cluster-0"`` rather than dropped.
* ``Location`` names the location method and maps to a :class:`QualityTier` (see
  :data:`LOCATION_TIERS`). ``Unloc msmx`` rows carry placeholder ``0`` coordinates and an ``Error``
  of ``0`` or ``1000000``; they are stored with ``None`` coordinates and error.
* ``Status`` is ``4`` exactly for check shots (``L2 Check``), ``2`` for located and ``1`` for
  unlocated events. When the column is present, a ``Status`` of 4 must agree with ``L2 Check``.

The parser is pure: it takes the sheet's cell rows (``rows[0]`` is sheet row 1) and returns models.
The ingest script reads the workbook with openpyxl and passes the rows in.
"""

from __future__ import annotations

import math
import numbers
import re
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Final

from shutin_core.errors import CatalogueParseError
from shutin_core.schemas import CatalogueIngestResult, QualityTier, SeismicEvent

__all__ = [
    "CHECK_SHOT_STATUS",
    "HEADER_LEAD",
    "HEADER_SCAN_ROWS",
    "LOCATION_TIERS",
    "MW_MISSING_SENTINEL",
    "REQUIRED_COLUMNS",
    "parse_catalogue",
]

HEADER_SCAN_ROWS: Final[int] = 200
"""Leading rows searched for the table header (the real sheets have it on row 35)."""

HEADER_LEAD: Final[tuple[str, str]] = ("Source", "Trig Date")
"""Trimmed first two cells that identify the table header row."""

MW_MISSING_SENTINEL: Final[float] = -20.0
"""``MomMag`` value meaning "no magnitude"; stored as ``None``."""

CHECK_SHOT_STATUS: Final[int] = 4
"""``Status`` code of a located check shot."""

MW_VALID_RANGE: Final[tuple[float, float]] = (-3.0, 4.0)
DEPTH_TVD_FT_VALID_RANGE: Final[tuple[float, float]] = (0.0, 12_000.0)

COL_ORIGIN_DATE: Final[str] = "Origin Date"
COL_ORIGIN_TIME: Final[str] = "Origin Time"
COL_X: Final[str] = "X"
COL_Y: Final[str] = "Y"
COL_DEPTH: Final[str] = "Depth"
COL_MW: Final[str] = "MomMag"
COL_CLUSTER: Final[str] = "Cluster"
COL_ERROR: Final[str] = "Error"
COL_LOCATION: Final[str] = "Location"
COL_STATUS: Final[str] = "Status"  # optional cross-check for check shots

REQUIRED_COLUMNS: Final[tuple[str, ...]] = (
    COL_ORIGIN_DATE,
    COL_ORIGIN_TIME,
    COL_X,
    COL_Y,
    COL_DEPTH,
    COL_MW,
    COL_CLUSTER,
    COL_ERROR,
    COL_LOCATION,
)

LOCATION_TIERS: Final[dict[str, QualityTier]] = {
    "L2 msmx": QualityTier.verified,
    "Boot msmx": QualityTier.low_confidence,
    "Unloc msmx": QualityTier.unlocated,
    "L2 Check": QualityTier.check_shot,
}
"""``Location`` method -> quality tier. Matching ignores case and repeated/padding whitespace
(the sheet glossary itself writes ``L2 check``); any other string is an error."""

_LOCATED_TIERS: Final[frozenset[QualityTier]] = frozenset(
    {QualityTier.verified, QualityTier.low_confidence, QualityTier.check_shot}
)

_DATE_RE: Final[re.Pattern[str]] = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_TIME_RE: Final[re.Pattern[str]] = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?")

# Excel 1900 date system: serial 1 = 1900-01-01, plus the fictitious 1900-02-29 (serial 60).
# From serial 61 (1900-03-01) on, date = 1899-12-30 + serial days.
_EXCEL_EPOCH: Final[datetime] = datetime(1899, 12, 30)
_EXCEL_FIRST_SERIAL: Final[int] = 61
_US_PER_DAY: Final[int] = 86_400_000_000


def _location_key(text: str) -> str:
    return " ".join(text.split()).casefold()


_TIER_BY_KEY: Final[dict[str, QualityTier]] = {
    _location_key(method): tier for method, tier in LOCATION_TIERS.items()
}


# ---- Public API ---------------------------------------------------------------------------------


def parse_catalogue(rows: Iterable[Sequence[object]]) -> CatalogueIngestResult:
    """Parse one GES catalogue sheet into :class:`SeismicEvent` models.

    Args:
        rows: The sheet's rows as cell sequences, top to bottom, with ``rows[0]`` being sheet
            row 1 (e.g. ``ws.iter_rows(values_only=True)``). Cells may be ``None``, strings,
            numbers, or ``datetime``/``date``/``time``/``timedelta`` objects.

    Returns:
        All events in sheet order, **including** check shots and unlocated events, and
        ``n_ingested``, the number of non-blank data rows before any exclusion (Req 2.5).
        Fully blank rows after the header are skipped and not counted.

    Raises:
        CatalogueParseError: if no header row is found within the first
            :data:`HEADER_SCAN_ROWS` rows, a required column is missing or duplicated, a
            ``Location`` string is unknown, a ``Status`` of 4 disagrees with ``L2 Check``, a
            located event lacks a coordinate, or a cell cannot be parsed or is out of its valid
            range (Mw in [-3, 4] unless -20; depth in [0, 12000] ft). The error names the
            1-based sheet row, the column and the offending value.
    """
    row_iter = iter(enumerate(rows, start=1))
    columns = _find_header(row_iter)  # consumes the rows up to and including the header

    events: list[SeismicEvent] = []
    for row_no, row in row_iter:
        if _is_blank(row):
            continue
        events.append(_parse_event(row, row_no, columns))
    return CatalogueIngestResult(events=events, n_ingested=len(events))


# ---- Header -------------------------------------------------------------------------------------


def _find_header(row_iter: Iterator[tuple[int, Sequence[object]]]) -> dict[str, int]:
    """Advance ``row_iter`` past the header row and return the column index of each header name."""
    for row_no, row in row_iter:
        cells = [_text(cell) for cell in row]
        if tuple(cells[:2]) == HEADER_LEAD:
            return _column_index(cells, row_no)
        if row_no >= HEADER_SCAN_ROWS:
            break
    raise CatalogueParseError(
        f"catalogue header row (first cells {HEADER_LEAD[0]!r}, {HEADER_LEAD[1]!r}) not found "
        f"in the first {HEADER_SCAN_ROWS} rows"
    )


def _column_index(cells: list[str], row_no: int) -> dict[str, int]:
    columns: dict[str, int] = {}
    for idx, name in enumerate(cells):
        if not name:
            continue
        if name in columns:
            raise CatalogueParseError(
                "duplicate catalogue header column", row_no=row_no, column=name
            )
        columns[name] = idx
    for name in REQUIRED_COLUMNS:
        if name not in columns:
            raise CatalogueParseError(
                "required catalogue column missing from header", row_no=row_no, column=name
            )
    return columns


# ---- Rows ---------------------------------------------------------------------------------------


def _parse_event(row: Sequence[object], row_no: int, columns: dict[str, int]) -> SeismicEvent:
    def cell(name: str) -> object:
        idx = columns.get(name)
        return row[idx] if idx is not None and idx < len(row) else None

    location_method = _text(cell(COL_LOCATION))
    tier = _TIER_BY_KEY.get(_location_key(location_method))
    if tier is None:
        raise CatalogueParseError(
            f"unknown location method (expected one of {sorted(LOCATION_TIERS)})",
            row_no=row_no,
            column=COL_LOCATION,
            value=location_method,
        )

    if COL_STATUS in columns:
        status = _number(cell(COL_STATUS), row_no, COL_STATUS)
        if status is not None and (status == CHECK_SHOT_STATUS) != (tier is QualityTier.check_shot):
            raise CatalogueParseError(
                f"Status {status:g} disagrees with location method {location_method!r} "
                f"(Status {CHECK_SHOT_STATUS} marks a check shot)",
                row_no=row_no,
                column=COL_STATUS,
                value=_text(cell(COL_STATUS)),
            )

    origin_utc = datetime.combine(
        _origin_date(cell(COL_ORIGIN_DATE), row_no),
        _origin_time(cell(COL_ORIGIN_TIME), row_no),
        tzinfo=timezone.utc,
    )

    x_ft = y_ft = depth_tvd_ft = error_ft = None
    if tier in _LOCATED_TIERS:
        x_ft = _required_number(cell(COL_X), row_no, COL_X)
        y_ft = _required_number(cell(COL_Y), row_no, COL_Y)
        depth_tvd_ft = _required_number(cell(COL_DEPTH), row_no, COL_DEPTH)
        _check_range(depth_tvd_ft, DEPTH_TVD_FT_VALID_RANGE, row_no, COL_DEPTH)
        error_ft = _number(cell(COL_ERROR), row_no, COL_ERROR)

    mw = _number(cell(COL_MW), row_no, COL_MW)
    if mw == MW_MISSING_SENTINEL:
        mw = None
    if mw is not None:
        _check_range(mw, MW_VALID_RANGE, row_no, COL_MW)

    return SeismicEvent(
        origin_utc=origin_utc,
        x_ft=x_ft,
        y_ft=y_ft,
        depth_tvd_ft=depth_tvd_ft,
        mw=mw,
        cluster_id=_cluster_id(cell(COL_CLUSTER), row_no),
        quality=tier,
        error_ft=error_ft,
        location_method=location_method,
    )


def _cluster_id(value: object, row_no: int) -> str | None:
    number = _number(value, row_no, COL_CLUSTER)
    if number is None:
        return None
    if number < 0 or not number.is_integer():
        raise CatalogueParseError(
            "cluster must be a non-negative integer",
            row_no=row_no,
            column=COL_CLUSTER,
            value=_text(value),
        )
    return f"Cluster-{int(number)}"


# ---- Time cells ---------------------------------------------------------------------------------


def _origin_date(value: object, row_no: int) -> date:
    """``Origin Date`` cell -> calendar date (UTC). Strings are ``d/m/yyyy``."""
    if isinstance(value, datetime):
        return _as_naive_utc(value).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        match = _DATE_RE.fullmatch(value.strip())
        if match is not None:
            day, month, year = (int(group) for group in match.groups())
            try:
                return date(year, month, day)
            except ValueError:
                pass
        raise CatalogueParseError(
            "origin date is not a valid d/m/yyyy date",
            row_no=row_no,
            column=COL_ORIGIN_DATE,
            value=value.strip(),
        )
    serial = _real(value)
    if serial is not None:
        return _excel_serial_to_datetime(math.floor(serial), row_no, COL_ORIGIN_DATE).date()
    raise _bad_cell("origin date", value, row_no, COL_ORIGIN_DATE)


def _origin_time(value: object, row_no: int) -> time:
    """``Origin Time`` cell -> UTC time of day. Strings are ``HH:MM:SS[.fraction]``; fraction
    digits beyond microseconds are truncated."""
    if isinstance(value, datetime):
        return _as_naive_utc(value).time()
    if isinstance(value, time):
        offset = value.utcoffset()
        if offset not in (None, timedelta(0)):
            raise CatalogueParseError(
                "origin time must be UTC", row_no=row_no, column=COL_ORIGIN_TIME, value=str(value)
            )
        return value.replace(tzinfo=None)
    if isinstance(value, timedelta):
        if timedelta(0) <= value < timedelta(days=1):
            return (datetime.min + value).time()
        raise _bad_cell("origin time", value, row_no, COL_ORIGIN_TIME)
    if isinstance(value, str):
        match = _TIME_RE.fullmatch(value.strip())
        if match is not None:
            hours, minutes, seconds, fraction = match.groups()
            microseconds = int((fraction or "")[:6].ljust(6, "0"))
            try:
                return time(int(hours), int(minutes), int(seconds), microseconds)
            except ValueError:
                pass
        raise CatalogueParseError(
            "origin time is not a valid HH:MM:SS[.ffffff] time",
            row_no=row_no,
            column=COL_ORIGIN_TIME,
            value=value.strip(),
        )
    day_fraction = _real(value)
    if day_fraction is not None and 0.0 <= day_fraction < 1.0:
        total_us = round(day_fraction * _US_PER_DAY)
        if total_us < _US_PER_DAY:
            return (datetime.min + timedelta(microseconds=total_us)).time()
    raise _bad_cell("origin time", value, row_no, COL_ORIGIN_TIME)


def _as_naive_utc(value: datetime) -> datetime:
    """Naive datetimes from the sheet are already UTC; aware ones are converted to UTC."""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _excel_serial_to_datetime(serial: float, row_no: int, column: str) -> datetime:
    if serial < _EXCEL_FIRST_SERIAL:
        raise CatalogueParseError(
            "Excel date serial before 1900-03-01 is not supported",
            row_no=row_no,
            column=column,
            value=f"{serial:g}",
        )
    try:
        return _EXCEL_EPOCH + timedelta(days=serial)
    except OverflowError as exc:
        raise CatalogueParseError(
            "Excel date serial out of range", row_no=row_no, column=column, value=f"{serial:g}"
        ) from exc


# ---- Generic cells ------------------------------------------------------------------------------


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _is_blank(row: Sequence[object]) -> bool:
    return all(_text(cell) == "" for cell in row)


def _real(value: object) -> float | None:
    """A finite real number cell as ``float`` (bools excluded), else ``None``."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _number(value: object, row_no: int, column: str) -> float | None:
    """Numeric cell -> ``float``; blank, ``None`` and NaN -> ``None``; anything else raises."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            raise _bad_cell("number", value, row_no, column) from None
    elif isinstance(value, numbers.Real) and not isinstance(value, bool):
        number = float(value)
    else:
        raise _bad_cell("number", value, row_no, column)
    if math.isnan(number):
        return None
    if math.isinf(number):
        raise _bad_cell("finite number", value, row_no, column)
    return number


def _required_number(value: object, row_no: int, column: str) -> float:
    number = _number(value, row_no, column)
    if number is None:
        raise CatalogueParseError(
            "located event is missing a coordinate", row_no=row_no, column=column
        )
    return number


def _check_range(
    number: float, valid: tuple[float, float], row_no: int, column: str
) -> None:
    lo, hi = valid
    if not lo <= number <= hi:
        raise CatalogueParseError(
            f"value outside the valid range [{lo:g}, {hi:g}]",
            row_no=row_no,
            column=column,
            value=f"{number:g}",
        )


def _bad_cell(expected: str, value: object, row_no: int, column: str) -> CatalogueParseError:
    return CatalogueParseError(
        f"expected a {expected}, got {type(value).__name__}",
        row_no=row_no,
        column=column,
        value=_text(value),
    )
