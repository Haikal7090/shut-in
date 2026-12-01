"""Citation checker for The Medium (Requirements 9.1, 9.5; design Property 22).

The Medium may state a number only if a tool produced it. :func:`extract_numbers` finds every
physical or statistical number in a message, and :func:`check_message` reports each one that no
value in the message's ``citations`` matches within display-rounding tolerance. An empty result
means the message is fully cited.

What counts as a number (checked)
---------------------------------
* Integers and decimals: ``0.82``, ``1.26``, ``.5``, ``30``.
* Thousands separators: ``6,817``, ``24,645``, ``1,234,567.8``. A comma is a thousands separator
  only inside the integer part, after 1–3 leading digits, and followed by exactly three digits.
  ``0.5, 1.0`` and ``0.5,1.0`` are two numbers; ``1,2`` is two numbers.
* Exponents: ``1.2e-3`` (value 0.0012, printed to 4 decimal places).
* Signs: ``-`` (hyphen-minus), ``−`` (U+2212) and ``+`` are a sign only when they directly precede
  the digits and follow the start of the text, whitespace, an opening bracket, a quote, or one of
  ``= : < > ≤ ≥ ~ ≈ , ; / |``. They are also a sign right after ``UTC``/``GMT`` (``UTC−5`` → −5)
  and after a magnitude symbol ``M``/``Mw``/``ML`` (``Mw-0.4`` → −0.4). Between digits the hyphen
  is a range separator (``0.41-0.58`` → 0.41 and 0.58). The en dash ``–`` is always a separator.
* Units, attached or spaced: ``6,817 psi``, ``30 min``, ``30min``, ``80°``, ``600×``. Speed labels
  such as ``600×`` are not special-cased.
* Percentages: ``82 %`` and ``82%`` give value 82 with ``percent=True``. A percentage matches a cited
  value printed in percentage points (82) **or** a cited fraction (0.82), so a tool may return
  either form.
* Orientations: ``N15°E / 80°`` gives 15 and 80. The published reference plane comes from config
  through a tool, so its numbers must be cited like any other value. Bearings ``N…`` and
  ``S…°E``/``S…°W`` stay checked even though the digits touch a letter.
* Magnitude notation: ``M1.3``, ``Mw1.26``, ``M2`` are checked.

What is skipped (never treated as a cited quantity)
---------------------------------------------------
1. ``iso_datetime``: ISO dates and datetimes, ``2022-04-21``, ``2022-04-21T18:16:36Z``,
   ``2022-04-21 18:16:36.5 UTC``, ``2022-04-21T18:16:36+00:00``.
2. ``utc_clock``: clock tokens, ``18:16:36 UTC``, ``18:16:36.250Z``, ``18:16 UTC``, ``18:16``,
   ``9:35:57`` (hours 0–23, minutes and seconds 0–59; ``H:MM`` with a one-digit hour needs seconds
   or a ``UTC``/``Z`` suffix, so a ratio like ``1:10`` stays checked). Canonical time is UTC, so a
   bare clock is a UTC clock. Instants cannot be cited as numbers: ``ToolCitation.values`` holds
   floats, and the citation's own ``t_utc`` carries the instant.
3. ``hyphenated_id``: a word of two or more ASCII letters, a hyphen and an integer, e.g.
   ``Fault-2``, ``Cluster-0``, ``Stage-3``, ``Plane-1``. ``UTC-5``, ``GMT-5``, ``Mw-1`` and
   ``ML-1`` are not identifiers (they are signed numbers).
4. ``stage_label``: ``Stage 3``, ``stage 3``, ``Stage #3``, ``Stages 2–3``, ``Stages 1, 2 and 3``.
5. ``dataset_label``: ``GDR 1379``, ``GDR 1558``, ``GDR submissions 1379 and 1558``.
6. ``well_name``: ``16A(78)-32``, ``well 58-32``.
7. ``dimension_label``: ``2D``, ``3D``.
8. ``list_marker``: Markdown list markers at the start of a line, ``1. `` and ``2) ``.
9. ``glued_label``: an integer glued to a preceding letter forms a label, e.g. ``L2`` (``L2 msmx``),
   ``S3``, ``P1``, ``log10``, ``σ3``. Exceptions that stay checked: decimals (``Ts0.82``), magnitude
   symbols (``M1.3``) and bearings (``N15°E``, ``S20°W``).

Not skipped, by design (flagged unless cited, because a false alarm is safer than a missed
uncited value): spaced ``Fault 2`` / ``Cluster 1`` (canonical ids are hyphenated, and ``fault 30 m``
is a quantity), years outside a date (``2026``), ordinals (``3rd``), SI thousands spaces (``6 817`` is
two numbers), decimal commas (``0,82`` is two numbers), and ``×10⁻³`` notation (superscripts are
not digits).

Matching
--------
A number printed with ``d`` decimal places (net of any exponent) has tolerance
``0.5 · 10^-d`` plus a tiny float epsilon, so ``0.82`` accepts cited values in [0.815, 0.825] and
``6,817`` accepts [6816.5, 6817.5]. The number is cited when any finite value in any citation lies
within that tolerance (or, for a percentage, when 100 × the value does). Signs matter: a printed
``−0.10`` never matches a cited ``0.10``. Printed integers get no significant-figure leniency:
``7,200`` does not match a cited 7,229.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from shutin_core.schemas import MediumMessage, ToolCitation

__all__ = [
    "ExtractedNumber",
    "SkipSpan",
    "UncitedNumber",
    "check_message",
    "check_text",
    "cited_values",
    "extract_numbers",
    "find_skip_spans",
]

# Relative float epsilon added to the display-rounding tolerance so that values sitting exactly on a
# rounding boundary (e.g. 0.825 printed as "0.82" under half-even rounding) are not rejected because
# of binary floating-point error.
_REL_EPS = 1e-9
# Exponents beyond this are clamped when computing the tolerance, to avoid float overflow.
_MAX_ABS_DECIMALS = 300


@dataclass(frozen=True, slots=True)
class ExtractedNumber:
    """A numeric token found in message text."""

    value: float  # signed value; for a percentage, the printed percentage (82 for "82 %")
    text: str  # the token as printed, sign and exponent included, e.g. "6,817", "−0.10"
    span: tuple[int, int]  # [start, end) character offsets of ``text`` in the message
    decimals: int  # printed decimal places net of the exponent: "0.82" -> 2, "1.2e-3" -> 4
    tolerance: float  # display-rounding tolerance: 0.5 * 10**-decimals plus a float epsilon
    percent: bool = False  # printed with a trailing "%"


@dataclass(frozen=True, slots=True)
class UncitedNumber:
    """A number in a message that no cited tool value supports."""

    number: ExtractedNumber
    reason: str

    @property
    def value(self) -> float:
        return self.number.value

    @property
    def text(self) -> str:
        return self.number.text

    @property
    def span(self) -> tuple[int, int]:
        return self.number.span


@dataclass(frozen=True, slots=True)
class SkipSpan:
    """A region of text whose digits are not quantities (a clock, a date, an identifier)."""

    start: int
    end: int
    rule: str  # one of the rule names in the module docstring, e.g. "utc_clock"


# --------------------------------------------------------------------------------------------
# Skip rules
# --------------------------------------------------------------------------------------------

_ISO_DATETIME_RE = re.compile(
    r"(?<![0-9])(?P<y>[0-9]{4})-(?P<mo>[0-9]{2})-(?P<d>[0-9]{2})"
    r"(?:[T ](?P<h>[0-9]{2}):(?P<mi>[0-9]{2})(?::(?P<s>[0-9]{2})(?:\.[0-9]+)?)?)?"
    r"(?:Z(?![A-Za-z])|[+\-][0-9]{2}:?[0-9]{2}(?![0-9])|[ ]?UTC(?![A-Za-z]))?"
    r"(?![0-9])"
)

_CLOCK_RE = re.compile(
    r"(?<![0-9:])(?P<h>[0-9]{1,2}):(?P<mi>[0-9]{2})(?::(?P<s>[0-9]{2})(?:\.[0-9]+)?)?(?![0-9:])"
    r"(?P<suffix>[ ]?(?:UTC|Z)(?![A-Za-z]))?"
)

_HYPHEN_ID_RE = re.compile(
    r"(?<![A-Za-z_])(?P<label>[A-Za-z][A-Za-z_]+)-(?P<num>[0-9]+)(?![0-9]|[.,][0-9])"
)
_NOT_ID_LABELS = frozenset({"UTC", "GMT", "MW", "ML"})  # compared upper-case

_STAGE_RE = re.compile(
    r"\bstage[ \t\-]*(?:no\.[ \t]*|#[ \t]*)?[0-9]+(?![0-9]|[.,][0-9])", re.IGNORECASE
)
_STAGES_RE = re.compile(
    r"\bstages[ \t]+#?[0-9]+"
    r"(?:[ \t]*(?:[\-\u2013\u2014,/&]|and|or|to)[ \t]*#?[0-9]+)*"
    r"(?![0-9]|[.,][0-9])",
    re.IGNORECASE,
)

_GDR_RE = re.compile(
    r"\bGDR(?:[ \t]+submissions?)?[ \t]*#?[0-9]{3,5}(?![0-9])"
    r"(?:[ \t]*(?:and|&)[ \t]*[0-9]{3,5}(?![0-9]))*"
)

_WELL_RE = re.compile(
    r"(?<![0-9A-Za-z])[0-9]{1,3}[A-Z]\([0-9]{1,3}\)-[0-9]{1,3}(?![0-9])"
    r"|(?i:\bwell)[ \t]+[0-9]{1,3}-[0-9]{1,3}(?![0-9]|[.,][0-9])"
)

_DIMENSION_RE = re.compile(r"(?<![0-9A-Za-z.])[1-4]D(?![A-Za-z0-9])")

_LIST_MARKER_RE = re.compile(r"^[ \t]*[0-9]{1,2}[.)](?=[ \t])", re.MULTILINE)


def _valid_iso(m: re.Match[str]) -> bool:
    if not (1 <= int(m["mo"]) <= 12 and 1 <= int(m["d"]) <= 31):
        return False
    if m["h"] is None:
        return True
    return int(m["h"]) <= 23 and int(m["mi"]) <= 59 and (m["s"] is None or int(m["s"]) <= 60)


def _valid_clock(m: re.Match[str]) -> bool:
    if int(m["h"]) > 23 or int(m["mi"]) > 59:
        return False
    if m["s"] is not None and int(m["s"]) > 60:
        return False
    # A one-digit hour without seconds or a UTC suffix reads as a ratio ("1:10"), not a clock.
    return not (len(m["h"]) == 1 and m["s"] is None and m["suffix"] is None)


def _valid_hyphen_id(m: re.Match[str]) -> bool:
    return m["label"].upper() not in _NOT_ID_LABELS


_SkipRule = tuple[str, re.Pattern[str], Callable[[re.Match[str]], bool] | None]

_SKIP_RULES: tuple[_SkipRule, ...] = (
    ("iso_datetime", _ISO_DATETIME_RE, _valid_iso),
    ("utc_clock", _CLOCK_RE, _valid_clock),
    ("hyphenated_id", _HYPHEN_ID_RE, _valid_hyphen_id),
    ("stage_label", _STAGE_RE, None),
    ("stage_label", _STAGES_RE, None),
    ("dataset_label", _GDR_RE, None),
    ("well_name", _WELL_RE, None),
    ("dimension_label", _DIMENSION_RE, None),
    ("list_marker", _LIST_MARKER_RE, None),
)


def find_skip_spans(text: str) -> list[SkipSpan]:
    """Return the regions of ``text`` whose digits are clocks, dates or identifiers.

    Spans from different rules may overlap; they are returned sorted by start offset. The
    ``glued_label`` rule (``L2``, ``log10``) depends on the surrounding number token and is applied
    inside :func:`extract_numbers` rather than here.
    """
    spans: list[SkipSpan] = []
    for rule, pattern, is_valid in _SKIP_RULES:
        for m in pattern.finditer(text):
            if m.end() > m.start() and (is_valid is None or is_valid(m)):
                spans.append(SkipSpan(m.start(), m.end(), rule))
    spans.sort(key=lambda s: (s.start, s.end))
    return spans


# --------------------------------------------------------------------------------------------
# Number extraction
# --------------------------------------------------------------------------------------------

_NUMBER_RE = re.compile(
    r"(?P<sign>[\-\u2212+])?"
    r"(?P<mant>"
    r"(?<![0-9])[0-9]{1,3}(?:,[0-9]{3}(?![0-9]))+(?:\.[0-9]+)?"  # 6,817 / 1,234,567.8
    r"|(?<![0-9])[0-9]+(?:\.[0-9]+)?"  # 0.82 / 30 / 6817
    r"|(?<![0-9])\.[0-9]+"  # .5
    r")"
    r"(?P<exp>[eE][\-+]?[0-9]+)?"
)
_NEGATIVE_SIGNS = frozenset({"-", "\u2212"})
_SIGN_CONTEXT_CHARS = frozenset("([{=:<>\u2264\u2265~\u2248,;/|\"'\u201c\u2018")
_SIGNED_AFTER_WORDS = frozenset({"UTC", "GMT", "M", "Mw", "ML"})
_MAGNITUDE_PREFIXES = frozenset({"M", "Mw", "ML"})
_BEARING_SUFFIX_RE = re.compile(r"[ \u00a0]?°?[ \u00a0]?[EW](?![A-Za-z])")
_PERCENT_RE = re.compile(r"[ \u00a0\u202f]?%")


def _word_before(text: str, idx: int) -> str:
    """The run of letters (and underscores) that ends right before ``text[idx]``."""
    j = idx
    while j > 0 and (text[j - 1].isalpha() or text[j - 1] == "_"):
        j -= 1
    return text[j:idx]


def _sign_applies(text: str, sign_idx: int) -> bool:
    if sign_idx == 0:
        return True
    prev = text[sign_idx - 1]
    if prev.isspace() or prev in _SIGN_CONTEXT_CHARS:
        return True
    return _word_before(text, sign_idx) in _SIGNED_AFTER_WORDS


def _is_glued_label(text: str, m: re.Match[str]) -> bool:
    """True when an unsigned integer is glued to a preceding letter run, as in ``L2`` or ``log10``."""
    word = _word_before(text, m.start("mant"))
    if not word:
        return False
    if "." in m["mant"]:  # Ts0.82, Mw1.26: a decimal is a quantity
        return False
    if word in _MAGNITUDE_PREFIXES or word == "N":  # M2, N15°E
        return False
    if word == "S" and _BEARING_SUFFIX_RE.match(text, m.end()):  # S20°W
        return False
    return True


def _tolerance(value: float, decimals: int) -> float:
    if not math.isfinite(value):
        return 0.0
    decimals = max(-_MAX_ABS_DECIMALS, min(_MAX_ABS_DECIMALS, decimals))
    return 0.5 * 10.0 ** (-decimals) + _REL_EPS * max(1.0, abs(value))


def extract_numbers(text: str) -> list[ExtractedNumber]:
    """Return every physical or statistical number in ``text``, in order of appearance.

    Clocks, dates and identifier labels are skipped (see the module docstring for each rule with
    examples). Thousands separators, signs, decimals, exponents and percentages are parsed, and
    each number carries the display-rounding tolerance implied by its printed decimals.
    """
    skip_mask = [False] * len(text)
    for span in find_skip_spans(text):
        skip_mask[span.start : span.end] = [True] * (span.end - span.start)

    numbers: list[ExtractedNumber] = []
    for m in _NUMBER_RE.finditer(text):
        mant_start, mant_end = m.span("mant")
        if any(skip_mask[mant_start:mant_end]):
            continue

        sign = m["sign"]
        if sign is not None and not _sign_applies(text, m.start("sign")):
            sign = None
        if sign is None and _is_glued_label(text, m):
            continue

        mant = m["mant"].replace(",", "")
        exp = m["exp"] or ""
        value = float(mant + exp)
        if sign in _NEGATIVE_SIGNS:
            value = -value
        frac_digits = len(mant.split(".", 1)[1]) if "." in mant else 0
        decimals = frac_digits - (int(exp[1:]) if exp else 0)

        start = m.start("sign") if sign is not None else mant_start
        end = m.end()
        numbers.append(
            ExtractedNumber(
                value=value,
                text=text[start:end],
                span=(start, end),
                decimals=decimals,
                tolerance=_tolerance(value, decimals),
                percent=_PERCENT_RE.match(text, end) is not None,
            )
        )
    return numbers


# --------------------------------------------------------------------------------------------
# Citation matching
# --------------------------------------------------------------------------------------------


def cited_values(citations: Iterable[ToolCitation]) -> list[float]:
    """Flatten every finite value of every citation into one list."""
    return [
        float(v) for c in citations for v in c.values.values() if math.isfinite(float(v))
    ]


def _is_cited(number: ExtractedNumber, values: list[float]) -> bool:
    if not math.isfinite(number.value):
        return False
    for v in values:
        if abs(v - number.value) <= number.tolerance:
            return True
        if number.percent and abs(100.0 * v - number.value) <= number.tolerance:
            return True
    return False


def _reason(number: ExtractedNumber, values: list[float]) -> str:
    if not values:
        return "message has no cited tool values"
    what = f"{number.text}%" if number.percent else number.text
    form = " (as percentage points or a fraction)" if number.percent else ""
    return f"no cited value within ±{number.tolerance:.3g} of {what}{form}"


def check_text(text: str, citations: Iterable[ToolCitation]) -> list[UncitedNumber]:
    """Return the numbers in ``text`` that no value in ``citations`` supports (empty = fully cited)."""
    values = cited_values(citations)
    return [
        UncitedNumber(number=n, reason=_reason(n, values))
        for n in extract_numbers(text)
        if not _is_cited(n, values)
    ]


def check_message(msg: MediumMessage) -> list[UncitedNumber]:
    """Return the uncited numbers in a Medium message (empty list = every number traces to a tool)."""
    return check_text(msg.text, msg.citations)
