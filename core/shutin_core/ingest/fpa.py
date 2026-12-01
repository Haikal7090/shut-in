"""Parse Liberty Oilfield Services ``.FPA`` pumping telemetry (DOE GDR submission 1379).

File layout (checked against the Stage 1–3 and plug-test files of well 16A(78)-32):

* Header lines start with ``*``; blank lines separate the header items.
* ``*Start date and time: 4/21/2022 6:48:22 AM`` (line 3) is the source-clock reading of the first
  row, format ``M/D/YYYY h:mm:ss AM/PM`` (12-hour clock, no time zone).
* ``*Names of Data Channels:`` is followed by a blank line and then one line per channel,
  ``<name, space-padded>\\t<4-char code>`` (174 channels). The run of names ends at the next blank
  or ``*`` line. Channel order is the column order of the data rows.
* ``*Start of data`` precedes the data rows. Each row holds one tab-separated value per channel at
  a 1 s step, plus an empty trailing cell (the row ends with a tab). The ``Time (min)`` channel is
  the elapsed time since the start reading, printed with 4–6 decimals.
* Unused channels hold large negative sentinels (about −3,800).

:func:`parse_fpa` keeps five channels and returns :class:`~shutin_core.schemas.TelemetryFrame`
rows with UTC timestamps and the cumulative injected volume. It takes the file text, not a path,
so it stays pure; a script reads the file and passes its contents.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Final

import numpy as np

from shutin_core.errors import FpaParseError
from shutin_core.schemas import FpaIngestResult, IngestMeta, TelemetryFrame
from shutin_core.units import S_PER_MIN, seconds_to_minutes

__all__ = [
    "CH_P_LINE",
    "CH_P_TREAT",
    "CH_Q_SLURRY",
    "CH_TEMP",
    "CH_TIME_MIN",
    "CHANNEL_BLOCK_MARKER",
    "DEFAULT_CLOCK_OFFSET_H",
    "DEFAULT_SOURCE",
    "MAX_ABS_CLOCK_OFFSET_H",
    "SENTINEL_THRESHOLD",
    "START_LINE_MARKER",
    "parse_fpa",
    "source_to_utc",
    "utc_to_source",
]

logger = logging.getLogger(__name__)

SENTINEL_THRESHOLD: Final[float] = -1000.0
"""Any channel value ``<=`` this is a logger sentinel (unused channels read about −3,800)."""

DEFAULT_CLOCK_OFFSET_H: Final[float] = -5.0
"""Default source-clock timezone offset (UTC−5). Callers pass the value from ``config/app.yaml``."""

MAX_ABS_CLOCK_OFFSET_H: Final[float] = 24.0
"""Guard on ``|clock_offset_h|``; anything larger is not a timezone offset."""

DEFAULT_SOURCE: Final[str] = "GDR 1379 .FPA"

START_LINE_MARKER: Final[str] = "*Start date and time:"
CHANNEL_BLOCK_MARKER: Final[str] = "*Names of Data Channels:"

CH_TIME_MIN: Final[str] = "Time (min)"
CH_P_TREAT: Final[str] = "A1: Treating Pressure"
CH_P_LINE: Final[str] = "A2: Line Pressure"
CH_Q_SLURRY: Final[str] = "Slurry Rate"
CH_TEMP: Final[str] = "A31: Temp"

_SELECTED_CHANNELS: Final[tuple[str, ...]] = (CH_TIME_MIN, CH_P_TREAT, CH_P_LINE, CH_Q_SLURRY, CH_TEMP)

_START_VALUE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2}):(\d{2})\s*([AP]M)$",
    re.IGNORECASE,
)


# ---- Clock conversion ---------------------------------------------------------------------------


def _check_clock_offset(clock_offset_h: float) -> None:
    if not math.isfinite(clock_offset_h) or abs(clock_offset_h) > MAX_ABS_CLOCK_OFFSET_H:
        raise ValueError(
            f"clock_offset_h must be a finite timezone offset within ±{MAX_ABS_CLOCK_OFFSET_H} h, "
            f"got {clock_offset_h!r}"
        )


def source_to_utc(t_local: datetime, clock_offset_h: float) -> datetime:
    """Convert a naive source-clock reading to a timezone-aware UTC datetime.

    ``clock_offset_h`` follows the standard timezone convention: it is the source clock's offset
    from UTC, so a UTC−5 clock has ``clock_offset_h = -5.0``. The conversion is

        ``t_utc = t_local - timedelta(hours=clock_offset_h)``

    so ``-5.0`` adds 5 h to reach UTC (``9:35:57 PM`` local → ``02:35:57`` UTC the next day).
    The inverse is :func:`utc_to_source`
    (``t_local = t_utc.replace(tzinfo=None) + timedelta(hours=clock_offset_h)``).

    This is the only place a source clock is converted to UTC; the ``.FPA`` parser and the
    clock-alignment check both call it.

    Args:
        t_local: Naive source-clock reading (no ``tzinfo``).
        clock_offset_h: Source-clock timezone offset from UTC, in hours (finite, ``|x| <= 24``).

    Returns:
        The same instant as a timezone-aware datetime in UTC.

    Raises:
        ValueError: If ``t_local`` is timezone-aware or ``clock_offset_h`` is not a finite offset
            within ±24 h.
    """
    if t_local.tzinfo is not None and t_local.utcoffset() is not None:
        raise ValueError(f"t_local must be a naive source-clock reading, got aware {t_local!r}")
    _check_clock_offset(clock_offset_h)
    return (t_local - timedelta(hours=clock_offset_h)).replace(tzinfo=timezone.utc)


def utc_to_source(t_utc: datetime, clock_offset_h: float) -> datetime:
    """Convert a timezone-aware instant back to the naive source-clock reading.

    Exact inverse of :func:`source_to_utc`:

        ``t_local = t_utc (as UTC, tzinfo dropped) + timedelta(hours=clock_offset_h)``

    so ``utc_to_source(source_to_utc(t, h), h) == t`` for every naive ``t``. Use it with the offset
    the frames were ingested with (``IngestMeta.clock_offset_h``) to recover the source-clock time
    of a frame, e.g. the pump start fed to the clock-alignment scan.

    Args:
        t_utc: Timezone-aware instant (any zone; normalised to UTC first).
        clock_offset_h: Source-clock timezone offset from UTC, in hours (finite, ``|x| <= 24``).

    Returns:
        Naive source-clock reading.

    Raises:
        ValueError: If ``t_utc`` is naive or ``clock_offset_h`` is not a finite offset within
            ±24 h.
    """
    if t_utc.tzinfo is None or t_utc.utcoffset() is None:
        raise ValueError(f"t_utc must be timezone-aware, got naive {t_utc!r}")
    _check_clock_offset(clock_offset_h)
    return t_utc.astimezone(timezone.utc).replace(tzinfo=None) + timedelta(hours=clock_offset_h)


# ---- Header parsing -----------------------------------------------------------------------------


def _find_marker(lines: list[str], marker: str) -> int | None:
    """Return the 0-based index of the first line starting with ``marker``, or ``None``."""
    for i, line in enumerate(lines):
        if line.lstrip().startswith(marker):
            return i
    return None


def _parse_start_line(lines: list[str]) -> datetime:
    i = _find_marker(lines, START_LINE_MARKER)
    if i is None:
        raise FpaParseError("missing start date/time line", line=START_LINE_MARKER)
    line = lines[i]
    value = line.lstrip()[len(START_LINE_MARKER) :].strip()
    match = _START_VALUE_RE.match(value)
    if match is None:
        raise FpaParseError(
            "start date/time is not in the format M/D/YYYY h:mm:ss AM/PM", line_no=i + 1, line=line
        )
    month, day, year, hour12, minute, second = (int(g) for g in match.groups()[:6])
    is_pm = match.group(7).upper() == "PM"
    if not 1 <= hour12 <= 12:
        raise FpaParseError("start hour must be 1-12 on a 12-hour clock", line_no=i + 1, line=line)
    hour24 = hour12 % 12 + (12 if is_pm else 0)
    try:
        return datetime(year, month, day, hour24, minute, second)
    except ValueError as exc:
        raise FpaParseError(f"invalid start date/time ({exc})", line_no=i + 1, line=line) from exc


@dataclass(frozen=True)
class _ChannelBlock:
    names: list[str]
    marker_index: int  # 0-based index of the "*Names of Data Channels:" line
    end_index: int  # 0-based index of the first line after the run of names


def _parse_channel_block(lines: list[str]) -> _ChannelBlock:
    i_marker = _find_marker(lines, CHANNEL_BLOCK_MARKER)
    if i_marker is None:
        raise FpaParseError("missing channel-name block", line=CHANNEL_BLOCK_MARKER)
    i = i_marker + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    names: list[str] = []
    while i < len(lines) and lines[i].strip() and not lines[i].lstrip().startswith("*"):
        names.append(lines[i].split("\t", 1)[0].strip())
        i += 1
    if not names:
        raise FpaParseError(
            "channel-name block lists no channels", line_no=i_marker + 1, line=lines[i_marker]
        )
    return _ChannelBlock(names=names, marker_index=i_marker, end_index=i)


def _select_columns(block: _ChannelBlock, lines: list[str]) -> dict[str, int]:
    columns: dict[str, int] = {}
    marker_line = lines[block.marker_index]
    for channel in _SELECTED_CHANNELS:
        hits = [k for k, name in enumerate(block.names) if name == channel]
        if not hits:
            raise FpaParseError(
                f"channel {channel!r} not found in the channel-name block",
                line_no=block.marker_index + 1,
                line=marker_line,
            )
        if len(hits) > 1:
            raise FpaParseError(
                f"channel {channel!r} is listed {len(hits)} times in the channel-name block",
                line_no=block.marker_index + 1,
                line=marker_line,
            )
        columns[channel] = hits[0]
    return columns


# ---- Data rows ----------------------------------------------------------------------------------


def _cell_value(cells: list[str], col: int, channel: str, line_no: int, line: str) -> float | None:
    """Parse one cell; return ``None`` for a sentinel (``<= SENTINEL_THRESHOLD``)."""
    raw = cells[col].strip()
    try:
        value = float(raw)
    except ValueError:
        raise FpaParseError(
            f"{channel!r} value {raw!r} is not a number", line_no=line_no, line=line
        ) from None
    if not math.isfinite(value):
        raise FpaParseError(f"{channel!r} value {raw!r} is not finite", line_no=line_no, line=line)
    return None if value <= SENTINEL_THRESHOLD else value


def parse_fpa(
    text: str,
    clock_offset_h: float = DEFAULT_CLOCK_OFFSET_H,
    *,
    source: str = DEFAULT_SOURCE,
) -> FpaIngestResult:
    """Parse ``.FPA`` text into 1 s telemetry frames with UTC timestamps.

    Steps:

    1. Read the ``*Start date and time:`` line (``M/D/YYYY h:mm:ss AM/PM``, naive source clock).
    2. Read the ``*Names of Data Channels:`` block and locate ``Time (min)``,
       ``A1: Treating Pressure``, ``A2: Line Pressure``, ``Slurry Rate`` and ``A31: Temp``.
    3. Parse every tab-separated data row (blank and ``*`` lines such as ``*Start of data`` are
       skipped). A row must hold one cell per channel; one or more empty trailing cells (the row's
       trailing tab) are ignored.
    4. ``t_utc = source_to_utc(start_local + elapsed, clock_offset_h)``, where ``elapsed`` is
       ``Time (min)`` rounded to the nearest whole second (the logger's 1 s step; the printed
       minutes carry at most a few ms of print rounding). Elapsed seconds must strictly increase.
    5. Any selected value ``<= SENTINEL_THRESHOLD`` (−1,000) is missing (``None``), never a number.
       ``q_slurry_bpm`` cannot be missing in :class:`TelemetryFrame`, so a row whose
       ``Slurry Rate`` is a sentinel is excluded and logged (never coerced to 0). A sentinel in
       ``Time (min)`` is a parse error.
    6. ``v_inj_bbl`` is the cumulative trapezoidal integral of ``q_slurry_bpm`` (bbl/min) over
       elapsed minutes across the kept rows, starting at 0. It is non-decreasing whenever the rates
       are non-negative (true for every real Stage 1–3 file).

    Args:
        text: Full contents of one ``.FPA`` file.
        clock_offset_h: Source-clock timezone offset from UTC in hours (``-5.0`` = UTC−5, the
            configured ``clock.pumping_clock_offset_h``). Recorded in ``meta.clock_offset_h``.
        source: Provenance label stored in ``meta.source`` (e.g. ``"GDR 1379 .FPA Stage 3"``).

    Returns:
        :class:`FpaIngestResult` with ``meta.start_local`` (naive source reading),
        ``meta.clock_offset_h`` (the applied offset), ``meta.n_rows`` (number of frames returned)
        and the frames in file order.

    Raises:
        FpaParseError: The start line or the channel block is missing or malformed, a selected
            channel is absent or listed twice, or a data row is malformed (wrong cell count,
            non-numeric or non-finite selected value, sentinel time, non-increasing time). The
            error names the offending line.
        ValueError: ``clock_offset_h`` is not a finite offset within ±24 h.
    """
    _check_clock_offset(clock_offset_h)
    lines = text.removeprefix("\ufeff").splitlines()

    start_local = _parse_start_line(lines)
    block = _parse_channel_block(lines)
    columns = _select_columns(block, lines)
    n_channels = len(block.names)

    elapsed_s: list[int] = []
    p_treat_psi: list[float | None] = []
    p_line_psi: list[float | None] = []
    q_slurry_bpm: list[float] = []
    temp_f: list[float | None] = []
    excluded_line_nos: list[int] = []
    prev: tuple[int, int] | None = None  # (elapsed_s, line_no) of the previous data row

    for i in range(block.end_index, len(lines)):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("*"):
            continue
        line_no = i + 1
        cells = line.split("\t")
        while len(cells) > n_channels and not cells[-1].strip():
            cells.pop()
        if len(cells) != n_channels:
            raise FpaParseError(
                f"data row has {len(cells)} cells, expected {n_channels} (one per channel)",
                line_no=line_no,
                line=line,
            )

        t_min = _cell_value(cells, columns[CH_TIME_MIN], CH_TIME_MIN, line_no, line)
        if t_min is None:
            raise FpaParseError(f"{CH_TIME_MIN!r} is a sentinel", line_no=line_no, line=line)
        t_s = round(t_min * S_PER_MIN)
        if prev is not None and t_s <= prev[0]:
            raise FpaParseError(
                f"elapsed time {t_s} s does not increase after {prev[0]} s on line {prev[1]}",
                line_no=line_no,
                line=line,
            )
        prev = (t_s, line_no)

        q = _cell_value(cells, columns[CH_Q_SLURRY], CH_Q_SLURRY, line_no, line)
        p_treat = _cell_value(cells, columns[CH_P_TREAT], CH_P_TREAT, line_no, line)
        p_line = _cell_value(cells, columns[CH_P_LINE], CH_P_LINE, line_no, line)
        temp = _cell_value(cells, columns[CH_TEMP], CH_TEMP, line_no, line)
        if q is None:
            excluded_line_nos.append(line_no)
            logger.debug("excluded .FPA line %d: %r is a sentinel", line_no, CH_Q_SLURRY)
            continue

        elapsed_s.append(t_s)
        p_treat_psi.append(p_treat)
        p_line_psi.append(p_line)
        q_slurry_bpm.append(q)
        temp_f.append(temp)

    if excluded_line_nos:
        logger.warning(
            "excluded %d .FPA row(s) of %s whose %r is a sentinel (<= %s); first lines: %s",
            len(excluded_line_nos),
            source,
            CH_Q_SLURRY,
            SENTINEL_THRESHOLD,
            excluded_line_nos[:10],
        )

    t_rel_min = seconds_to_minutes(np.asarray(elapsed_s, dtype=float))
    q_arr = np.asarray(q_slurry_bpm, dtype=float)
    v_inj_bbl = np.zeros(len(q_arr))
    if len(q_arr) > 1:
        increments_bbl = 0.5 * (q_arr[1:] + q_arr[:-1]) * np.diff(t_rel_min)
        v_inj_bbl[1:] = np.cumsum(increments_bbl)

    frames = [
        TelemetryFrame(
            t_utc=source_to_utc(start_local + timedelta(seconds=t_s), clock_offset_h),
            p_treat_psi=p_treat_psi[k],
            p_line_psi=p_line_psi[k],
            q_slurry_bpm=q_slurry_bpm[k],
            temp_f=temp_f[k],
            v_inj_bbl=float(v_inj_bbl[k]),
        )
        for k, t_s in enumerate(elapsed_s)
    ]
    meta = IngestMeta(
        source=source,
        clock_offset_h=clock_offset_h,
        start_local=start_local,
        n_rows=len(frames),
    )
    return FpaIngestResult(meta=meta, frames=frames)
