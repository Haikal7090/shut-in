"""Deferred property P3: report provenance.

**Validates: Requirements 12.2b, 12.2c**

For tool results with drawn values (seismic statistics, replay states, fault planes) and a drawn
timeline, the drafted report

1. has every printed number supported by a cited tool value (``every_number_cites_tool``), is
   well-formed (``report_format_valid``) and is therefore ``satisfied``;
2. stays ``every_number_cites_tool`` False, and so not ``satisfied``, when one number that no
   tool produced is added;
3. is not ``satisfied`` when it cites tools for every number but is malformed (a required section
   removed, or a table row with a missing cell), because citing tools alone is not enough.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from shutin_core.schemas import TimelineEntry, ToolEnvelope

from shutin_agent.report import REQUIRED_SECTIONS, check_report, draft_report
from shutin_agent.tools import FakeToolClient

T0 = datetime(2022, 4, 21, 12, 0, tzinfo=UTC)
T_END = T0 + timedelta(hours=10)

_counts = st.integers(0, 60_000).map(float)
_mw = st.floats(-3.0, 3.0, allow_nan=False).map(lambda x: round(x, 2))
_psi = st.floats(0.0, 12_000.0, allow_nan=False)
_bpm = st.floats(0.0, 100.0, allow_nan=False)


def _envelope(tool: str, values: dict[str, float]) -> ToolEnvelope[Any]:
    return ToolEnvelope[Any](tool=tool, t_utc=T0, result={}, sources={}, values=values)


@st.composite
def _seismicity(draw: st.DrawFn) -> dict[str, float]:
    values = {"count": draw(_counts), "mw_max": draw(_mw)}
    if draw(st.booleans()):
        values.update(
            mc=draw(_mw),
            n_above_mc=draw(_counts),
            b=draw(st.floats(0.3, 3.0, allow_nan=False)),
            b_std=draw(st.floats(0.0, 1.0, allow_nan=False)),
        )
    return values


@st.composite
def _replay(draw: st.DrawFn) -> dict[str, float]:
    return {
        "p_treat_psi": draw(_psi),
        "q_slurry_bpm": draw(_bpm),
        "clock_offset_h": float(draw(st.integers(-12, 12))),
        "yellow_mw": 0.5,
        "red_mw": 1.0,
        "window_minutes": float(draw(st.integers(1, 120))),
    }


@st.composite
def _planes(draw: st.DrawFn) -> dict[str, float]:
    ids = draw(st.lists(st.integers(0, 99), max_size=5, unique=True))
    values = {
        "n_planes": float(len(ids)),
        "reference_strike_deg": 15.0,
        "reference_dip_deg": 80.0,
        "plane_tolerance_deg": float(draw(st.integers(5, 60))),
    }
    for i in ids:
        values[f"Fault-{i}.strike_deg"] = draw(st.floats(0.0, 360.0, allow_nan=False))
        values[f"Fault-{i}.dip_deg"] = draw(st.floats(0.0, 90.0, allow_nan=False))
        values[f"Fault-{i}.n_events"] = float(draw(st.integers(30, 9_000)))
        values[f"Fault-{i}.planarity"] = draw(st.floats(0.0, 1.0, allow_nan=False))
        values[f"Fault-{i}.angle_to_reference_deg"] = draw(st.floats(0.0, 90.0, allow_nan=False))
    return values


@st.composite
def _timeline(draw: st.DrawFn) -> list[TimelineEntry]:
    kinds = draw(
        st.lists(
            st.sampled_from(["breakdown", "max_pressure", "shut_in", "largest_event", "tl_change"]),
            max_size=8,
        )
    )
    entries = [
        TimelineEntry(t_utc=T0 + timedelta(minutes=10 * i), kind=k, label=f"label {k}")
        for i, k in enumerate(kinds)
    ]
    for e in entries:
        if e.kind == "tl_change":
            e.label = "Traffic light green \u2192 yellow (training thresholds)"
        elif e.kind == "largest_event":
            e.label = "Largest event Mw 1.26 (low confidence)"
    return entries


def _draft(seis: dict[str, float], replay: dict[str, float], planes: dict[str, float],
           timeline: list[TimelineEntry], fail: bool):
    results: dict[str, Any] = {
        "get_seismicity": _envelope("get_seismicity", seis),
        "get_replay_state": _envelope("get_replay_state", replay),
        "get_fault_planes": _envelope("get_fault_planes", planes),
    }
    if fail:
        results.pop("get_fault_planes")
    client = FakeToolClient(results)
    return asyncio.run(
        draft_report(client, stage=3, t_start_utc=T0, t_end_utc=T_END, timeline=timeline)
    )


@given(_seismicity(), _replay(), _planes(), _timeline(), st.booleans())
def test_every_number_in_a_drafted_report_cites_a_tool(seis, replay, planes, timeline, fail):
    report = _draft(seis, replay, planes, timeline, fail)
    result, format_problems, uncited = check_report(report.markdown, report.citations)
    assert uncited == [] and format_problems == []
    assert result.satisfied


@given(_seismicity(), _replay(), _planes(), _timeline())
def test_an_uncited_number_makes_the_report_not_satisfied(seis, replay, planes, timeline):
    report = _draft(seis, replay, planes, timeline, False)
    # 987654.321 is far outside the display tolerance of every drawn value.
    markdown = report.markdown + "\nExtra: peak pressure 987,654.321 psi.\n"
    result, _, uncited = check_report(markdown, report.citations)
    assert "987,654.321" in uncited
    assert result.report_format_valid and not result.every_number_cites_tool
    assert not result.satisfied


@given(
    _seismicity(), _replay(), _planes(), _timeline(),
    st.sampled_from(REQUIRED_SECTIONS), st.booleans(),
)
def test_cited_but_malformed_report_is_not_satisfied(
    seis, replay, planes, timeline, section, drop_section
):
    report = _draft(seis, replay, planes, timeline, False)
    lines = report.markdown.split("\n")
    if drop_section:
        lines = [ln for ln in lines if ln != f"## {section}"]  # numbers stay, structure breaks
    else:
        # break the first table row, if any; otherwise break the title
        idx = next((i for i, ln in enumerate(lines) if ln.startswith("| --- ")), None)
        if idx is None:
            lines[0] = lines[0].replace("# Post-job report", "# Report", 1)
        else:
            lines[idx] = "| --- |"
    result, format_problems, uncited = check_report("\n".join(lines), report.citations)
    assert uncited == []
    assert format_problems and not result.report_format_valid
    assert result.every_number_cites_tool and not result.satisfied
