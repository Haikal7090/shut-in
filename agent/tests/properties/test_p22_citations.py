"""Property 22: every number The Medium states is traceable to a cited tool.

**Validates: Requirements 9.1, 9.5**

A message is built from 1–3 generated tool citations. Every quantity in its text is a cited value
printed at 0–3 decimals with correct rounding, optional thousands separators, ``-``/``−``/``+``
signs at a word start or after a magnitude symbol, units, magnitude and bearing notation
(``Mw1.26``, ``N15°E``), and percentages of cited fractions (``82 %`` from a cited 0.82). The
quantities are mixed with tokens the checker must skip: UTC clocks, ISO dates and datetimes,
``Stage N``, ``Stages 2–3``, ``Fault-N``, ``Cluster-N``, ``Plane-N``, dataset, well and quality
labels. Such a message must pass :func:`check_message`, and the extractor must see exactly the
printed quantities. Injecting one quantity that no citation supports (outside the display-rounding
tolerance of every cited value v, of 100·v and v/100, and of their negatives) must make the check
flag exactly that quantity.

Phrases and labels contain no digits, and every segment starts with letters or ``(`` after a
separator, so no number is glued to a neighbouring token (the checker's ``glued_label`` and
``Stages 1, 2 and 3`` rules would otherwise legitimately absorb it).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from shutin_agent.citations import check_message, extract_numbers
from shutin_core.schemas import MediumMessage, Severity, ToolCitation

TOOLS = (
    "get_replay_state",
    "get_seismicity",
    "get_fault_planes",
    "assess_slip",
    "forecast_seismicity",
)
MINUS_SIGNS = ("-", "\u2212")  # hyphen-minus and U+2212
PERCENT_SUFFIXES = (" %", "%")
SEPARATORS = (", ", "; ", " and ", ". ")
SKIP_PHRASES = ("at", "on", "in", "near", "for", "from", "per", "see")
ENDINGS = ("", ".")

utc_times = st.datetimes(
    min_value=datetime(2022, 4, 1), max_value=datetime(2022, 5, 31), timezones=st.just(timezone.utc)
)


@dataclass(frozen=True)
class Quantity:
    """A kind of tool value, with the physical range and the ways The Medium may print it."""

    key: str
    labels: tuple[str, ...]  # digit-free label written before the number
    lo: float
    hi: float
    # (prefix glued before the number, suffix after it); ("", " psi") is the spaced form
    forms: tuple[tuple[str, str], ...] = (("", ""),)
    integer: bool = False
    fraction: bool = False  # a fraction that may be printed as a percentage of 100·v


QUANTITIES = (
    Quantity(
        "p_treat_psi",
        ("treating pressure", "bottomhole pressure", "line pressure"),
        0.0,
        15_000.0,
        (("", " psi"), ("", "")),
    ),
    Quantity("q_slurry_bpm", ("slurry rate", "pump rate"), 0.0, 120.0, (("", " bpm"), ("", ""))),
    Quantity(
        "v_inj_bbl",
        ("cumulative volume", "injected volume"),
        0.0,
        20_000.0,
        (("", " bbl"), ("", "")),
    ),
    Quantity("dcfs_psi", ("\u0394CFS", "Coulomb stress change"), -2_000.0, 2_000.0, (("", " psi"),)),
    Quantity(
        "mw_max",
        ("Mw max", "largest magnitude", "event"),
        -3.0,
        4.0,
        (("", ""), ("M", ""), ("Mw", "")),
    ),
    Quantity("mc", ("Mc", "completeness magnitude"), -3.0, 4.0),
    Quantity("b_value", ("b-value", "b value"), 0.3, 3.0),
    Quantity("ts_max", ("slip tendency", "Ts"), 0.0, 2.0, fraction=True),
    Quantity("p_exceed", ("probability", "chance of exceedance"), 0.0, 1.0, fraction=True),
    Quantity("mu", ("friction \u03bc", "\u03bc"), 0.3, 1.0),
    Quantity(
        "strike_deg",
        ("strike", "plane strike"),
        0.0,
        360.0,
        (("", "\u00b0"), ("", " deg"), ("N", "\u00b0E")),
    ),
    Quantity("dip_deg", ("dip", "plane dip"), 0.0, 90.0, (("", "\u00b0"), ("", " deg"), ("", ""))),
    Quantity("n_events", ("event count", "located events"), 0.0, 40_000.0, integer=True),
    Quantity(
        "verified_pct", ("verified share", "located share"), 0.0, 100.0, (("", " %"), ("", "%"))
    ),
)


@dataclass(frozen=True)
class Segment:
    """One clause of a message: a label and a printed number, or a phrase with a skip token."""

    sep: str  # separator written before the segment (ignored for the first segment)
    lead: str  # digit-free label plus glued prefix, or the whole skip phrase
    token: str = ""  # the number as printed, sign included; empty for a skip segment
    tail: str = ""  # unit or percent sign after the number
    percent: bool = False


@dataclass(frozen=True)
class Scenario:
    citations: tuple[ToolCitation, ...]
    segments: tuple[Segment, ...]
    injected: Segment
    injected_value: float  # signed value as printed (percentage points for a percentage)
    position: int  # index at which the injected segment is inserted
    ending: str
    t_utc: datetime
    severity: Severity
    source: str


def _assemble(segments: list[Segment] | tuple[Segment, ...], ending: str) -> tuple[str, list]:
    """Join segments into message text; return the text and each segment's number span (or None)."""
    text = ""
    spans: list[tuple[int, int] | None] = []
    for i, seg in enumerate(segments):
        if i:
            text += seg.sep
        text += seg.lead
        start = len(text)
        text += seg.token
        spans.append((start, len(text)) if seg.token else None)
        text += seg.tail
    return text + ending, spans


def _message(scenario: Scenario, text: str) -> MediumMessage:
    return MediumMessage(
        t_utc=scenario.t_utc,
        severity=scenario.severity,
        text=text,
        citations=list(scenario.citations),
        source=scenario.source,
    )


def _render(draw, q: Quantity, magnitude, negative: bool, decimals: int, as_percent: bool) -> Segment:
    """Print ``magnitude`` (>= 0, float or Decimal) at ``decimals`` places as a quantity segment."""
    label = draw(st.sampled_from(q.labels))
    if as_percent:
        prefix, tail = "", draw(st.sampled_from(PERCENT_SUFFIXES))
    else:
        prefix, tail = draw(st.sampled_from(q.forms))
    if negative:
        sign = draw(st.sampled_from(MINUS_SIGNS))
    elif q.lo < 0:  # signed quantities may carry an explicit plus
        sign = draw(st.sampled_from(("", "", "+")))
    else:
        sign = ""
    spec = f",.{decimals}f" if draw(st.booleans()) else f".{decimals}f"
    return Segment(
        sep=draw(st.sampled_from(SEPARATORS)),
        lead=f"{label} {prefix}",
        token=sign + format(magnitude, spec),
        tail=tail,
        percent=tail.lstrip(" ").startswith("%"),
    )


def _uncited_grid_point(n: int, decimals: int, cited: list[float]) -> int:
    """Smallest ``m >= n`` such that ``m · 10^-decimals`` is outside every cited value's tolerance.

    The excluded set is ±v, ±100·v and ±v/100 for every cited v. The gap is the printed rounding
    tolerance plus a 1e-8 relative margin (ten times the checker's float epsilon), so each candidate
    excludes at most two grid points and the search ends within ``2 · len(candidates) + 1`` steps.
    """
    candidates = [s * k * v for v in cited for k in (1.0, 100.0, 0.01) for s in (1.0, -1.0)]
    half_step = 0.5 * 10.0**-decimals
    for m in range(n, n + 2 * len(candidates) + 2):
        p = float(Decimal(m).scaleb(-decimals))
        gap = half_step + 1e-8 * max(1.0, abs(p))
        if all(abs(p - c) > gap for c in candidates):
            return m
    raise AssertionError("no uncited grid point found")  # unreachable by the bound above


@st.composite
def cited_items(draw) -> tuple[Quantity, float]:
    q = draw(st.sampled_from(QUANTITIES))
    if q.integer:
        return q, float(draw(st.integers(int(q.lo), int(q.hi))))
    return q, draw(st.floats(q.lo, q.hi, allow_nan=False, allow_infinity=False))


@st.composite
def tool_citations(draw) -> tuple[ToolCitation, list[tuple[Quantity, float]]]:
    items = draw(st.lists(cited_items(), min_size=1, max_size=4))
    citation = ToolCitation(
        tool=draw(st.sampled_from(TOOLS)),
        t_utc=draw(utc_times),
        values={f"{q.key}_{i}": v for i, (q, v) in enumerate(items)},
    )
    return citation, items


@st.composite
def cited_segments(draw, pool: list[tuple[Quantity, float]]) -> Segment:
    """A cited value printed with correct rounding at 0–3 decimals (or as a percentage)."""
    q, v = draw(st.sampled_from(pool))
    decimals = 0 if q.integer else draw(st.integers(0, 3))
    as_percent = q.fraction and draw(st.booleans())
    x = 100.0 * v if as_percent else v
    return _render(draw, q, abs(x), x < 0, decimals, as_percent)


@st.composite
def skip_segments(draw) -> Segment:
    """A phrase whose digits are a clock, a date or an identifier, never a quantity."""
    t = draw(utc_times)
    n = draw(st.integers(0, 50))
    stage = draw(st.integers(1, 3))
    token = draw(
        st.sampled_from(
            (
                t.strftime("%H:%M:%S UTC"),
                t.strftime("%H:%M:%SZ"),
                t.strftime("%H:%M UTC"),
                t.strftime("%Y-%m-%d"),
                t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                f"Stage {stage}",
                "Stages 2\u20133",
                f"Fault-{n}",
                f"Cluster-{n}",
                f"Plane-{n}",
                "GDR 1379",
                "GDR 1558",
                "L2 msmx",
                "3D",
                "well 16A(78)-32",
            )
        )
    )
    if draw(st.integers(0, 4)) == 0:  # the persona's citation tag, "(assess_slip @ 18:16:36 UTC)"
        lead = f"({draw(st.sampled_from(TOOLS))} @ {t.strftime('%H:%M:%S')} UTC)"
    else:
        lead = f"{draw(st.sampled_from(SKIP_PHRASES))} {token}"
    return Segment(sep=draw(st.sampled_from(SEPARATORS)), lead=lead)


@st.composite
def injected_segments(draw, cited: list[float]) -> tuple[Segment, float]:
    """A quantity whose printed value no cited value supports, in any rendering form."""
    q = draw(st.sampled_from(QUANTITIES))
    decimals = 0 if q.integer else draw(st.integers(0, 3))
    as_percent = q.fraction and draw(st.booleans())
    scale = 100.0 if as_percent else 1.0
    x = draw(st.floats(scale * q.lo, scale * q.hi, allow_nan=False, allow_infinity=False))
    n = _uncited_grid_point(round(x * 10**decimals), decimals, cited)
    printed = Decimal(n).scaleb(-decimals)
    return _render(draw, q, abs(printed), n < 0, decimals, as_percent), float(printed)


@st.composite
def scenarios(draw) -> Scenario:
    drawn = draw(st.lists(tool_citations(), min_size=1, max_size=3))
    citations = tuple(c for c, _ in drawn)
    pool = [item for _, items in drawn for item in items]
    cited = [v for c in citations for v in c.values.values()]

    quantities = draw(st.lists(cited_segments(pool), min_size=1, max_size=8))
    skips = draw(st.lists(skip_segments(), max_size=4))
    segments = tuple(draw(st.permutations(quantities + skips)))
    injected, injected_value = draw(injected_segments(cited))
    return Scenario(
        citations=citations,
        segments=segments,
        injected=injected,
        injected_value=injected_value,
        position=draw(st.integers(0, len(segments))),
        ending=draw(st.sampled_from(ENDINGS)),
        t_utc=draw(utc_times),
        severity=draw(st.sampled_from(list(Severity))),
        source=draw(st.sampled_from(("llm", "fallback"))),
    )


# Feature: shut-in-core, Property 22: Every number The Medium states is traceable to a cited tool
@settings(max_examples=200)
@given(scenario=scenarios())
def test_p22_every_stated_number_traces_to_a_cited_tool(scenario: Scenario) -> None:
    # A message built only from cited values passes, and the extractor sees exactly those numbers
    # (skip tokens excluded, no printed quantity missed), so the pass is not vacuous.
    text, spans = _assemble(scenario.segments, scenario.ending)
    expected = [
        (seg.token, span, seg.percent)
        for seg, span in zip(scenario.segments, spans, strict=True)
        if span is not None
    ]
    assert [(n.text, n.span, n.percent) for n in extract_numbers(text)] == expected, text
    assert check_message(_message(scenario, text)) == [], text

    # Injecting one uncited quantity anywhere makes the check flag exactly that quantity.
    segments = list(scenario.segments)
    segments.insert(scenario.position, scenario.injected)
    injected_text, injected_spans = _assemble(segments, scenario.ending)
    uncited = check_message(_message(scenario, injected_text))

    assert [(u.text, u.span) for u in uncited] == [
        (scenario.injected.token, injected_spans[scenario.position])
    ], injected_text
    assert uncited[0].value == scenario.injected_value, injected_text
    assert uncited[0].number.percent is scenario.injected.percent, injected_text
