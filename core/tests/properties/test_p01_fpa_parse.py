"""Property 1: ``parse_fpa`` recovers the selected channels and masks sentinels.

The generator builds synthetic ``.FPA`` text in the GDR 1379 Liberty layout: two ``*`` header
lines, the start reading on line 3 (``*Start date and time: M/D/YYYY h:mm:ss AM/PM``), the
``*Names of Data Channels:`` block (blank line, then ``<name, space-padded>\\t<code>`` per channel),
``*Start of data``, and tab-separated 1 s rows that end with a trailing tab. The five used channels
appear exactly once, in a random column order, among random unused channels.

Values are printed with a fixed number of decimals per channel, so the expected value is
``float(rendered_text)`` and the comparison is exact. Sentinels (−1,000 exactly, about −3,800, or
anything at or below −1,000) are injected at random on ``A1: Treating Pressure``,
``A2: Line Pressure`` and ``A31: Temp`` (expected ``None``) and on ``Slurry Rate`` (the row is
dropped, because a frame cannot have a missing rate).

The channel names and header markers are written as literals from the real file format, not
imported from ``fpa.py``, so the test checks the format rather than the parser's own constants.

**Validates: Requirements 1.1, 1.2**
"""

from __future__ import annotations

import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import SearchStrategy

from shutin_core.ingest.fpa import parse_fpa
from tests.strategies import pressure_psi, rate_bpm

SENTINEL_MAX = -1000.0
"""Requirement 1.2: a channel value ``<=`` this is a sentinel and must be stored as missing."""

DEFAULT_OFFSET_H = -5.0
"""Default source-clock offset (UTC−5) applied when ``clock_offset_h`` is not passed."""

TIME_MIN = "Time (min)"
P_TREAT = "A1: Treating Pressure"
P_LINE = "A2: Line Pressure"
Q_SLURRY = "Slurry Rate"
TEMP = "A31: Temp"
USED_CHANNELS = (TIME_MIN, P_TREAT, P_LINE, Q_SLURRY, TEMP)
MASKABLE_CHANNELS = (P_TREAT, P_LINE, TEMP)  # sentinel -> None in the frame

# TelemetryFrame attribute for each value channel.
FRAME_FIELD = {
    P_TREAT: "p_treat_psi",
    P_LINE: "p_line_psi",
    Q_SLURRY: "q_slurry_bpm",
    TEMP: "temp_f",
}

# A31: Temp has no shared valid range; this span covers surface fluid temperatures in °F.
TEMP_F_RANGE = (-40.0, 400.0)

VALUE_STRATEGY: dict[str, SearchStrategy[float]] = {
    P_TREAT: pressure_psi(),
    P_LINE: pressure_psi(),
    Q_SLURRY: rate_bpm(),
    TEMP: st.floats(*TEMP_F_RANGE, allow_nan=False, allow_infinity=False),
}

_NAME_ALPHABET = string.ascii_letters + string.digits + " :()-./"
_CODE_ALPHABET = string.ascii_uppercase + string.digits


@dataclass(frozen=True)
class SyntheticRow:
    elapsed_s: int
    expected: dict[str, float | None]  # parsed value per value channel; None = sentinel


@dataclass(frozen=True)
class SyntheticFpa:
    text: str
    start_local: datetime
    clock_offset_h: float | None  # None: call parse_fpa with its default offset
    rows: tuple[SyntheticRow, ...]


def sentinels() -> SearchStrategy[float]:
    """Values the logger writes for missing data: the −1,000 boundary, ~−3,800, or lower."""
    return st.one_of(
        st.just(SENTINEL_MAX),
        st.floats(-3_900.0, -3_700.0),
        st.floats(-10_000.0, SENTINEL_MAX),
    )


def render_start(t_local: datetime) -> str:
    """Format a naive reading like the real file: ``4/16/2022 9:35:57 PM``."""
    hour12 = t_local.hour % 12 or 12
    am_pm = "AM" if t_local.hour < 12 else "PM"
    return (
        f"{t_local.month}/{t_local.day}/{t_local.year} "
        f"{hour12}:{t_local.minute:02d}:{t_local.second:02d} {am_pm}"
    )


def unused_channel_names() -> SearchStrategy[str]:
    return st.text(_NAME_ALPHABET, min_size=1, max_size=24).filter(
        lambda name: name.strip() != "" and name.strip() not in USED_CHANNELS
    )


@st.composite
def synthetic_fpa(draw: st.DrawFn) -> SyntheticFpa:
    start_local = draw(
        st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2099, 12, 31, 23, 59, 59))
    ).replace(microsecond=0)
    clock_offset_h = draw(st.one_of(st.none(), st.integers(-48, 56).map(lambda q: q / 4)))

    extras = draw(st.lists(unused_channel_names(), max_size=8))
    columns = draw(st.permutations([*USED_CHANNELS, *extras]))

    # Fixed printed decimals per channel (per file), as in the real export.
    time_decimals = draw(st.integers(4, 6))
    decimals = {name: draw(st.integers(0, 4)) for name in FRAME_FIELD}

    channel_lines = [
        name.ljust(draw(st.integers(len(name), len(name) + 12)))
        + "\t"
        + draw(st.text(_CODE_ALPHABET, min_size=4, max_size=4))
        for name in columns
    ]

    first_elapsed_s = draw(st.integers(0, 600))
    n_rows = draw(st.integers(1, 60))
    rows: list[SyntheticRow] = []
    row_lines: list[str] = []
    for k in range(n_rows):
        elapsed_s = first_elapsed_s + k  # 1 s step
        expected: dict[str, float | None] = {}
        cells: list[str] = []
        for name in columns:
            if name == TIME_MIN:
                cells.append(f"{elapsed_s / 60.0:.{time_decimals}f}")
                continue
            if name not in FRAME_FIELD:  # unused channel: number or sentinel, never checked
                value = draw(st.one_of(sentinels(), st.floats(0.0, 15_000.0)))
                cells.append(f"{value:.2f}")
                continue
            if name == Q_SLURRY:
                is_sentinel = draw(st.integers(0, 4)) == 0  # rarer: the whole row is dropped
            else:
                is_sentinel = draw(st.booleans())
            value = draw(sentinels() if is_sentinel else VALUE_STRATEGY[name])
            rendered = f"{value:.{decimals[name]}f}"
            # Sentinels stay <= -1,000 after rounding; real values stay well above it.
            assert (float(rendered) <= SENTINEL_MAX) == is_sentinel
            expected[name] = None if is_sentinel else float(rendered)
            cells.append(rendered)
        rows.append(SyntheticRow(elapsed_s=elapsed_s, expected=expected))
        row_lines.append("\t".join(cells) + "\t")  # rows end with a trailing tab

    lines = [
        "*Liberty Oilfield Services data export",
        "*Well 16A(78)-32 synthetic stage",
        f"*Start date and time: {render_start(start_local)}",
        "",
        "*Names of Data Channels:",
        "",
        *channel_lines,
        "",
        "*Start of data",
        *row_lines,
    ]
    newline = draw(st.sampled_from(["\n", "\r\n"]))
    return SyntheticFpa(
        text=newline.join(lines) + newline,
        start_local=start_local,
        clock_offset_h=clock_offset_h,
        rows=tuple(rows),
    )


# Feature: shut-in-core, Property 1: FPA parse recovers channels and masks sentinels
@settings(max_examples=100)
@given(fpa=synthetic_fpa())
def test_fpa_parse_recovers_channels_and_masks_sentinels(fpa: SyntheticFpa) -> None:
    if fpa.clock_offset_h is None:
        result = parse_fpa(fpa.text)
        applied_offset_h = DEFAULT_OFFSET_H
    else:
        result = parse_fpa(fpa.text, fpa.clock_offset_h)
        applied_offset_h = fpa.clock_offset_h

    kept = [row for row in fpa.rows if row.expected[Q_SLURRY] is not None]
    assert len(result.frames) == len(kept)
    assert result.meta.n_rows == len(kept)
    assert result.meta.clock_offset_h == applied_offset_h
    assert result.meta.start_local == fpa.start_local

    utc_start = (fpa.start_local - timedelta(hours=applied_offset_h)).replace(tzinfo=timezone.utc)
    for frame, row in zip(result.frames, kept, strict=True):
        assert frame.t_utc.tzinfo is not None
        assert frame.t_utc.utcoffset() == timedelta(0)
        assert frame.t_utc == utc_start + timedelta(seconds=row.elapsed_s)
        for channel, field in FRAME_FIELD.items():
            actual = getattr(frame, field)
            expected = row.expected[channel]
            if expected is None:
                assert actual is None, f"{channel} sentinel was not masked: {actual!r}"
            else:
                assert actual == expected, f"{channel}: parsed {actual!r}, expected {expected!r}"
