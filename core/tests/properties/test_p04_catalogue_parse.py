"""Property 4: catalogue parse recovers fields, maps tiers, and masks the Mw sentinel.

Renders synthetic GES catalogue sheets as cell rows (what ``ws.iter_rows(values_only=True)``
yields): title/glossary rows, including the real sheet's decoys where ``'Source\\t'`` and
``'Trig Date'`` sit on separate rows; a whitespace-padded header with extra unused columns in random
positions; data rows whose cells use the encodings a spreadsheet reader may return (padded strings,
numbers, ``datetime``/``date``/``time``/``timedelta`` objects, Excel serials); and interleaved fully
blank rows. :func:`parse_catalogue` must recover every rendered field.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.strategies import DrawFn, SearchStrategy

from shutin_core.ingest.catalogue import parse_catalogue
from shutin_core.schemas import QualityTier
from tests.strategies import depth_tvd_ft, mw

# Requirement 2.2, written out here so the test checks the spec, not the implementation's own table.
EXPECTED_TIERS: dict[str, QualityTier] = {
    "L2 msmx": QualityTier.verified,
    "Boot msmx": QualityTier.low_confidence,
    "Unloc msmx": QualityTier.unlocated,
    "L2 Check": QualityTier.check_shot,
}
_LOCATED_TIERS = frozenset({QualityTier.verified, QualityTier.low_confidence, QualityTier.check_shot})

HEADER_LEAD: tuple[str, str] = ("Source", "Trig Date")
REQUIRED_COLUMNS: tuple[str, ...] = (
    "Origin Date",
    "Origin Time",
    "X",
    "Y",
    "Depth",
    "MomMag",
    "Cluster",
    "Error",
    "Location",
)
EXTRA_COLUMNS: tuple[str, ...] = ("Trig Time", "Quality", "Status", "Nsta", "Comment")

ORIGIN_MIN = datetime(1990, 1, 1)
ORIGIN_MAX = datetime(2060, 12, 31, 23, 59, 59, 999_999)
EXCEL_EPOCH = date(1899, 12, 30)  # 1900 date system, valid from serial 61 (1900-03-01) on
US_PER_DAY = 86_400_000_000

# Rows modelled on the real glossary above the table. None of them has ``Source`` then
# ``Trig Date`` as its first two trimmed cells, so none may be taken for the header.
GLOSSARY_ROWS: tuple[tuple[object, ...], ...] = (
    ("Utah FORGE 16A(78)-32 stimulation: final GES microseismic catalogue",),
    ("Source\t", "Detection source / processing chain"),
    ("Trig Date", "Trigger date (UTC)"),
    ("Source", None),
    ("Source", "Trig Time"),
    ("Trig Date", "Source"),
    (" Sources ", "Trig Date"),
    (None, "Source", "Trig Date"),
    ("Location", "L2 msmx: visually checked; Boot msmx: automatic; L2 check: check shot"),
    ("MomMag", "Moment magnitude Mw; -20 = no magnitude"),
)


def _trimmed(cell: object) -> str:
    return "" if cell is None else str(cell).strip()


def _location_key(text: str) -> str:
    return " ".join(text.split()).casefold()


def _time_us(t: time) -> int:
    return ((t.hour * 60 + t.minute) * 60 + t.second) * 1_000_000 + t.microsecond


@dataclass(frozen=True)
class ExpectedEvent:
    origin_utc: datetime
    quality: QualityTier
    location_method: str
    x_ft: float | None
    y_ft: float | None
    depth_tvd_ft: float | None
    error_ft: float | None
    mw: float | None
    mw_is_sentinel: bool
    cluster_id: str


@dataclass(frozen=True)
class Sheet:
    rows: list[tuple[object, ...]]
    expected: list[ExpectedEvent]


# ---- Cell strategies ----------------------------------------------------------------------------

_PAD = st.text(alphabet=" \t", max_size=3)
_BLANK_CELL = st.sampled_from([None, "", " ", "\t", " \t "])
_JUNK_CELL = st.one_of(st.none(), st.text(max_size=12), st.integers(-10, 1_000_000))

blank_rows: SearchStrategy[tuple[object, ...]] = st.lists(_BLANK_CELL, max_size=8).map(tuple)

free_text_rows: SearchStrategy[tuple[object, ...]] = (
    st.lists(st.one_of(st.none(), st.text(max_size=20), st.integers()), min_size=1, max_size=4)
    .map(tuple)
    .filter(lambda row: tuple(_trimmed(cell) for cell in row[:2]) != HEADER_LEAD)
)

glossary_rows: SearchStrategy[tuple[object, ...]] = st.one_of(
    st.sampled_from(GLOSSARY_ROWS), blank_rows, free_text_rows
)


@st.composite
def padded(draw: DrawFn, text: str) -> str:
    return draw(_PAD) + text + draw(_PAD)


@st.composite
def number_cell(draw: DrawFn, value: float) -> object:
    """A float as a numeric cell or as a padded string that round-trips exactly."""
    if draw(st.booleans()):
        return value
    return draw(padded(repr(value)))


@st.composite
def integer_cell(draw: DrawFn, value: int) -> object:
    return draw(
        st.sampled_from([value, float(value)]) | padded(str(value)) | padded(f"{value}.0")
    )


@st.composite
def location_label(draw: DrawFn, canonical: str) -> str:
    """``canonical`` with random letter case, internal whitespace and outer padding."""
    sep = draw(st.sampled_from([" ", "  ", "\t", " \t "]))
    text = sep.join(canonical.split(" "))
    flips = draw(st.lists(st.booleans(), min_size=len(text), max_size=len(text)))
    text = "".join(c.swapcase() if flip else c for c, flip in zip(text, flips, strict=True))
    return draw(padded(text))


@st.composite
def origin_date_cell(draw: DrawFn, origin: datetime) -> object:
    style = draw(st.sampled_from(["text", "datetime", "date", "serial"]))
    if style == "text":
        day = f"{origin.day:02d}" if draw(st.booleans()) else str(origin.day)
        month = f"{origin.month:02d}" if draw(st.booleans()) else str(origin.month)
        return draw(padded(f"{day}/{month}/{origin.year}"))
    if style == "datetime":  # a date-formatted cell, or a full datetime in the date column
        return draw(st.sampled_from([datetime.combine(origin.date(), time()), origin]))
    if style == "date":
        return origin.date()
    serial = (origin.date() - EXCEL_EPOCH).days
    return draw(st.sampled_from([serial, float(serial)]))


@st.composite
def origin_time_cell(draw: DrawFn, origin: datetime) -> object:
    style = draw(st.sampled_from(["text", "time", "datetime", "timedelta", "serial"]))
    t = origin.time()
    if style == "text":
        fraction = f"{t.microsecond:06d}"
        variant = draw(st.sampled_from(["full", "trimmed", "extra_digits"]))
        if variant == "trimmed":
            fraction = fraction.rstrip("0")
        elif variant == "extra_digits":  # sub-microsecond digits are truncated by the parser
            fraction += draw(st.text(alphabet="0123456789", min_size=1, max_size=3))
        hour = f"{t.hour:02d}" if draw(st.booleans()) else str(t.hour)
        text = f"{hour}:{t.minute:02d}:{t.second:02d}" + (f".{fraction}" if fraction else "")
        return draw(padded(text))
    if style == "time":
        return t
    if style == "datetime":
        return draw(st.sampled_from([datetime.combine(EXCEL_EPOCH, t), origin]))
    if style == "timedelta":
        return timedelta(microseconds=_time_us(t))
    return _time_us(t) / US_PER_DAY  # Excel day fraction


@st.composite
def event_rows(draw: DrawFn) -> tuple[dict[str, object], ExpectedEvent]:
    """Cells of one catalogue event keyed by column name, and what the parser must return."""
    canonical = draw(st.sampled_from(sorted(EXPECTED_TIERS)))
    tier = EXPECTED_TIERS[canonical]
    label = draw(location_label(canonical))

    origin = draw(st.datetimes(min_value=ORIGIN_MIN, max_value=ORIGIN_MAX))
    cells: dict[str, object] = {
        "Location": label,
        "Origin Date": draw(origin_date_cell(origin)),
        "Origin Time": draw(origin_time_cell(origin)),
    }

    if tier in _LOCATED_TIERS:
        x_ft = draw(st.floats(-30_000.0, 30_000.0, allow_nan=False, allow_infinity=False))
        y_ft = draw(st.floats(-30_000.0, 30_000.0, allow_nan=False, allow_infinity=False))
        depth_ft = draw(depth_tvd_ft())
        error_ft = draw(st.none() | st.floats(0.0, 10_000.0, allow_nan=False))
        cells["X"] = draw(number_cell(x_ft))
        cells["Y"] = draw(number_cell(y_ft))
        cells["Depth"] = draw(number_cell(depth_ft))
        cells["Error"] = draw(_BLANK_CELL) if error_ft is None else draw(number_cell(error_ft))
        expected_coords = (x_ft, y_ft, depth_ft, error_ft)
    else:  # Unloc msmx rows carry placeholder zeros and a 0 / 1e6 error
        for name in ("X", "Y", "Depth"):
            cells[name] = draw(st.sampled_from([0, 0.0, "0", " 0 "]))
        cells["Error"] = draw(st.sampled_from([0, 1_000_000, 1e6, " 1000000 "]))
        expected_coords = (None, None, None, None)

    mw_is_sentinel = draw(st.booleans())
    if mw_is_sentinel:
        cells["MomMag"] = draw(st.sampled_from([-20, -20.0, "-20", " -20.0 "]))
        expected_mw = None
    else:
        expected_mw = draw(mw())
        cells["MomMag"] = draw(number_cell(expected_mw))

    cluster = draw(st.integers(0, 99))
    cells["Cluster"] = draw(integer_cell(cluster))

    status = {QualityTier.check_shot: 4, QualityTier.unlocated: 1}.get(tier, 2)
    cells["Status"] = draw(st.none() | integer_cell(status))  # used only if the column exists

    x_ft, y_ft, depth_ft, error_ft = expected_coords
    return cells, ExpectedEvent(
        origin_utc=origin.replace(tzinfo=timezone.utc),
        quality=tier,
        location_method=label.strip(),
        x_ft=x_ft,
        y_ft=y_ft,
        depth_tvd_ft=depth_ft,
        error_ft=error_ft,
        mw=expected_mw,
        mw_is_sentinel=mw_is_sentinel,
        cluster_id=f"Cluster-{cluster}",
    )


@st.composite
def catalogue_sheets(draw: DrawFn) -> Sheet:
    glossary = draw(st.lists(glossary_rows, max_size=30))

    extras = draw(st.lists(st.sampled_from(EXTRA_COLUMNS), unique=True))
    n_unnamed = draw(st.integers(0, 2))
    columns: list[str | None] = [
        *HEADER_LEAD,
        *draw(st.permutations([*REQUIRED_COLUMNS, *extras, *([None] * n_unnamed)])),
    ]
    header = tuple(
        draw(padded(name)) if name is not None else draw(_BLANK_CELL) for name in columns
    )

    rows: list[tuple[object, ...]] = [*glossary, header]
    expected: list[ExpectedEvent] = []
    for cells, event in draw(st.lists(event_rows(), min_size=1, max_size=30)):
        rows.extend(draw(st.lists(blank_rows, max_size=2)))
        rows.append(
            tuple(
                cells[name] if name in cells else draw(_JUNK_CELL)
                for name in columns
            )
        )
        expected.append(event)
    rows.extend(draw(st.lists(blank_rows, max_size=2)))
    return Sheet(rows=rows, expected=expected)


# ---- Property -----------------------------------------------------------------------------------


# Feature: shut-in-core, Property 4: Catalogue parse recovers fields, maps tiers, and masks the Mw sentinel
@settings(max_examples=200)
@given(sheet=catalogue_sheets())
def test_catalogue_parse_recovers_fields_maps_tiers_and_masks_mw_sentinel(sheet: Sheet) -> None:
    """For any synthetic GES table with leading glossary rows and whitespace-padded headers, the
    parser locates the header row and a render->parse round-trip recovers each event's origin time
    (UTC), coordinates, cluster, error and location method; every known ``Location`` string maps to
    exactly one ``QualityTier``; and a ``MomMag`` of -20 becomes ``None``.

    **Validates: Requirements 2.1, 2.2, 2.3**
    """
    result = parse_catalogue(iter(sheet.rows))

    # Blank rows are skipped and not counted; events keep sheet order (compared positionally).
    assert result.n_ingested == len(sheet.expected)
    assert len(result.events) == len(sheet.expected)

    for event, exp in zip(result.events, sheet.expected, strict=True):
        assert event.origin_utc.utcoffset() == timedelta(0)
        assert event.origin_utc == exp.origin_utc  # exact to the microsecond

        matches = [
            tier
            for label, tier in EXPECTED_TIERS.items()
            if _location_key(label) == _location_key(event.location_method)
        ]
        assert matches == [exp.quality]
        assert event.quality == exp.quality
        assert event.location_method == exp.location_method

        assert (event.x_ft, event.y_ft, event.depth_tvd_ft, event.error_ft) == (
            exp.x_ft,
            exp.y_ft,
            exp.depth_tvd_ft,
            exp.error_ft,
        )
        assert event.cluster_id == exp.cluster_id

        assert (event.mw is None) == exp.mw_is_sentinel
        assert event.mw == exp.mw
