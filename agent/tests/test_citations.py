"""Unit tests for the Medium citation checker (Requirements 9.1, 9.5)."""

from datetime import datetime, timezone

import pytest

from shutin_agent.citations import check_message, check_text, extract_numbers
from shutin_core.schemas import MediumMessage, Severity, ToolCitation

T_UTC = datetime(2022, 4, 21, 18, 16, 36, tzinfo=timezone.utc)
PERSONA = "slip tendency 0.82 on Fault-3 (slip_assessment @ 18:16:36 UTC)"


def _cite(tool: str = "assess_slip", **values: float) -> ToolCitation:
    return ToolCitation(tool=tool, t_utc=T_UTC, values=values)


def _message(text: str, *citations: ToolCitation) -> MediumMessage:
    return MediumMessage(
        t_utc=T_UTC,
        severity=Severity.warning,
        text=text,
        citations=list(citations),
        source="fallback",
    )


def _values(text: str) -> list[float]:
    return [n.value for n in extract_numbers(text)]


def test_persona_example_is_fully_cited() -> None:
    assert check_message(_message(PERSONA, _cite(ts_max=0.8213))) == []


def test_injected_uncited_pressure_is_flagged() -> None:
    text = PERSONA + " Treating pressure peaked at 7,229 psi."
    uncited = check_message(_message(text, _cite(ts_max=0.8213)))

    assert [(u.text, u.value) for u in uncited] == [("7,229", 7229.0)]
    start, end = uncited[0].span
    assert text[start:end] == "7,229"


def test_clocks_dates_and_identifiers_are_not_numbers() -> None:
    text = (
        "Fault-3, Cluster-1 and Cluster-0 in Stage 3 (Stages 2–3, Stages 1, 2 and 3) "
        "from GDR 1379 and 1558, L2 msmx events near well 16A(78)-32 in the 3D view, "
        "at 18:16:36 UTC, 18:16:36.250Z and 2022-04-21T18:16:36Z on 2022-04-21."
    )
    assert extract_numbers(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("breakdown 6,817 psi", [6817.0]),
        ("24,645 events", [24645.0]),
        ("1,234,567.8 bbl", [1234567.8]),
        ("Mw −0.10 (unicode minus)", [-0.10]),
        ("ΔCFS -12.5 psi", [-12.5]),
        ("ΔCFS=+12.5 psi", [12.5]),
        ("thresholds 0.5, 1.0 and 0.5,1.0", [0.5, 1.0, 0.5, 1.0]),
        ("1,2", [1.0, 2.0]),
        ("band 0.41–0.58", [0.41, 0.58]),
        ("band 0.41-0.58", [0.41, 0.58]),
        ("reference N15°E / 80°", [15.0, 80.0]),
        ("an M1.3 event, Mw-0.4 and Mw1.26", [1.3, -0.4, 1.26]),
        ("clock offset UTC−5", [-5.0]),
        ("trailing 30 min window, 30min", [30.0, 30.0]),
        ("b uncertainty 1.2e-3", [0.0012]),
        ("82 % and 82%", [82.0, 82.0]),
        ("ratio 1:10", [1.0, 10.0]),
        ("Fault 2 is spaced, so 2 is checked", [2.0, 2.0]),
        ("1. Hold rate at 0 bpm.\n2) Watch Fault-2.", [0.0]),
    ],
)
def test_extract_numbers_values(text: str, expected: list[float]) -> None:
    assert _values(text) == pytest.approx(expected)


def test_printed_decimals_set_the_tolerance() -> None:
    by_text = {n.text: n for n in extract_numbers("0.82, 6,817, −0.10, 1.2e-3 and 82 %")}

    # tolerance = 0.5 * 10**-decimals plus a float epsilon of 1e-9 * max(1, |value|)
    assert by_text["0.82"].decimals == 2
    assert by_text["0.82"].tolerance == pytest.approx(0.005, abs=1e-8)
    assert by_text["6,817"].decimals == 0
    assert by_text["6,817"].tolerance == pytest.approx(0.5, abs=1e-5)
    assert by_text["−0.10"].decimals == 2
    assert by_text["1.2e-3"].decimals == 4
    assert by_text["82"].percent is True
    assert by_text["0.82"].percent is False


@pytest.mark.parametrize(
    ("text", "cited", "ok"),
    [
        ("0.82", 0.8249, True),
        ("0.82", 0.815, True),
        ("0.82", 0.826, False),
        ("6,817 psi", 6816.6, True),
        ("6,817 psi", 6818.0, False),
        ("7,200 psi", 7229.0, False),  # no significant-figure leniency for integers
        ("Mw −0.10", 0.10, False),  # signs matter
        ("Mw −0.10", -0.10, True),
        ("82 %", 0.82, True),  # percentage against a cited fraction
        ("82 %", 82.0, True),  # percentage against cited percentage points
        ("82", 0.82, False),  # no percent sign, no fraction match
    ],
)
def test_display_rounding_match(text: str, cited: float, ok: bool) -> None:
    uncited = check_text(text, [_cite(x=cited)])
    assert (uncited == []) is ok


def test_values_from_any_citation_count() -> None:
    text = "Mw 1.26 in a trailing 30 min window; slip tendency 0.82 vs μ 0.6."
    citations = [
        _cite("get_replay_state", mw_max=1.26, window_minutes=30.0),
        _cite("assess_slip", ts_max=0.82, mu=0.6),
    ]
    assert check_text(text, citations) == []


def test_message_without_citations_flags_every_number() -> None:
    uncited = check_message(_message("Mw 1.26, 2 h after shut-in."))

    assert [u.value for u in uncited] == [1.26, 2.0]
    assert all(u.reason == "message has no cited tool values" for u in uncited)
