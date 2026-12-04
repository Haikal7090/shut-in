"""DEBRIEF post-job report: drafting, format validation and citation check (Requirement 12.2).

:func:`draft_report` asks the MCP tools for every number and writes a Markdown report from the
results. The text is rule-based (no LLM), so the report is reproducible and never blocks on a
provider. Three independent checks then decide whether the report counts
(:class:`~shutin_core.schemas.ReportResult`):

``report_drafted``
    The report text was produced and is not blank.
``report_format_valid``
    :func:`validate_report_format`: one H1 title, the required H2 sections once each and in
    order, no empty section, well-formed tables (a separator row, the same column count on every
    row) and balanced code fences.
``every_number_cites_tool``
    :func:`~shutin_agent.citations.check_text` over the whole report: every printed number is
    supported by a value of a cited tool result. A report that cites tools but is malformed is
    **not** ``satisfied`` (Requirement 12.2c), and neither is a well-formed report with an
    uncited number.

Numbers
-------
Every number in the text is a value of one of the tool results in ``citations`` (printed with
rounding that the checker accepts). Times are ISO instants or UTC clock tokens, which the checker
does not treat as quantities. The timeline labels computed by the core (for example
"Breakdown 6,660 psi @ 4.8 bpm") are **not** copied into the report: the report names each moment
and takes its pressure and rate from ``get_replay_state`` at that instant instead.

A tool that fails is stated as "unavailable" (never with its error text, which could hold digits)
and listed in ``unavailable_tools``; the report is still drafted.

Traffic-light thresholds are training / calibration settings, not regulatory limits; the report
says so.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from shutin_core.schemas import (
    ReportResponse,
    ReportResult,
    TimelineEntry,
    ToolCitation,
)

from shutin_agent.citations import check_text
from shutin_agent.tools import ToolClient, ToolResult

__all__ = [
    "REQUIRED_SECTIONS",
    "DraftedReport",
    "build_report",
    "check_report",
    "draft_report",
    "validate_report_format",
]

REPORT_TITLE_PREFIX: Final[str] = "# Post-job report"
REQUIRED_SECTIONS: Final[tuple[str, ...]] = (
    "Summary",
    "Timeline",
    "Seismicity",
    "Fault planes",
    "Data sources and limits",
)
"""The H2 sections every report has, in this order."""

_UNAVAILABLE: Final[str] = "unavailable"
_MOMENT_TEXT: Final[dict[str, str]] = {
    "breakdown": "Formation breakdown",
    "max_pressure": "Maximum treating pressure",
    "shut_in": "Shut-in (pumps stopped)",
    "largest_event": "Largest event",
}
_TIER_RE = re.compile(r"\((verified|low confidence|unlocated|check shot)\)\s*$")
_PLANE_KEY_RE = re.compile(r"^(?P<id>[A-Za-z]+-\d+)\.strike_deg$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")


@dataclass(frozen=True, slots=True)
class DraftedReport:
    """A drafted report before its checks.

    Attributes:
        markdown: The report text.
        citations: One :class:`ToolCitation` per successful tool call used.
        unavailable_tools: Names of the tools whose call failed (repeats once per failed call).
    """

    markdown: str
    citations: tuple[ToolCitation, ...]
    unavailable_tools: tuple[str, ...]


# ---- Formatting helpers -------------------------------------------------------------------------
def _utc_text(t_utc: datetime) -> str:
    """``2022-04-21 16:16:17 UTC`` (whole seconds): an ISO datetime the checker skips."""
    return t_utc.strftime("%Y-%m-%d %H:%M:%S UTC")


def _num(values: Mapping[str, float], key: str, decimals: int = 0) -> str | None:
    """A tool value printed with thousands separators, or ``None`` when absent or not finite."""
    value = values.get(key)
    if value is None or not math.isfinite(value):
        return None
    return f"{value:,.{decimals}f}"


def _or_unavailable(text: str | None) -> str:
    return _UNAVAILABLE if text is None else text


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _row(*cells: str) -> str:
    return "| " + " | ".join(_cell(c) for c in cells) + " |"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = [_row(*header), "| " + " | ".join("---" for _ in header) + " |"]
    lines.extend(_row(*r) for r in rows)
    return lines


# ---- Tool calls ---------------------------------------------------------------------------------
class _Calls:
    """Calls tools one after another and records citations and failures."""

    def __init__(self, client: ToolClient) -> None:
        self._client = client
        self.citations: list[ToolCitation] = []
        self.unavailable: list[str] = []

    async def call(self, tool: str, args: Mapping[str, Any]) -> ToolResult | None:
        result = await self._client.call(tool, args)
        if not result.ok or result.citation is None:
            self.unavailable.append(tool)
            return None
        self.citations.append(result.citation)
        return result


def _first(entries: Sequence[TimelineEntry], kind: str) -> TimelineEntry | None:
    return next((e for e in entries if e.kind == kind), None)


# ---- Drafting -----------------------------------------------------------------------------------
async def draft_report(
    client: ToolClient,
    *,
    stage: int,
    t_start_utc: datetime,
    t_end_utc: datetime,
    timeline: Sequence[TimelineEntry],
) -> DraftedReport:
    """Draft the Markdown post-job report of one stage from tool results.

    Args:
        client: Tool access (MCP in-process, or a fake in tests). Failures never raise.
        stage: Stage number (1, 2 or 3).
        t_start_utc: First instant of the replay window.
        t_end_utc: Last instant of the replay window; the report covers the whole stage.
        timeline: The stage's annotated timeline (:func:`shutin_core.debrief.build_timeline`).
            It supplies the *instants* of the key moments; every number comes from tools.

    Returns:
        The report and the citations behind its numbers.
    """
    calls = _Calls(client)
    shut_in = _first(timeline, "shut_in")
    window = {"t_from": t_start_utc.isoformat(), "t_to": t_end_utc.isoformat(), "stage": stage}

    whole = await calls.call("get_seismicity", window)
    before = after = None
    if shut_in is not None:
        before = await calls.call(
            "get_seismicity",
            {
                "t_from": t_start_utc.isoformat(),
                "t_to": (shut_in.t_utc - timedelta(microseconds=1)).isoformat(),
                "stage": stage,
            },
        )
        after = await calls.call(
            "get_seismicity",
            {"t_from": shut_in.t_utc.isoformat(), "t_to": t_end_utc.isoformat(), "stage": stage},
        )

    # Pressure and rate at each pumping moment come from the replay state at that instant.
    replay: dict[str, ToolResult | None] = {}
    for entry in timeline:
        if entry.kind in ("breakdown", "max_pressure", "shut_in") and entry.kind not in replay:
            replay[entry.kind] = await calls.call(
                "get_replay_state", {"t_utc": entry.t_utc.isoformat(), "stage": stage}
            )
    planes = await calls.call("get_fault_planes", {"stage": stage})

    lines = _title_and_summary(stage, t_start_utc, t_end_utc, shut_in, whole, before, after)
    lines += _timeline_section(timeline, replay)
    lines += _seismicity_section(whole, before, after)
    lines += _planes_section(planes)
    lines += _sources_section(replay.get("shut_in") or next(iter(replay.values()), None))
    markdown = "\n".join(lines).rstrip() + "\n"
    return DraftedReport(
        markdown=markdown,
        citations=tuple(calls.citations),
        unavailable_tools=tuple(calls.unavailable),
    )


def _title_and_summary(
    stage: int,
    t_start_utc: datetime,
    t_end_utc: datetime,
    shut_in: TimelineEntry | None,
    whole: ToolResult | None,
    before: ToolResult | None,
    after: ToolResult | None,
) -> list[str]:
    lines = [
        f"{REPORT_TITLE_PREFIX}: Stage {stage}",
        "",
        "Utah FORGE 16A(78)-32 stimulation. Drafted by The Medium from tool results: "
        "every number below comes from a cited tool and none is computed in the text.",
        "",
        "## Summary",
        "",
        f"- Replay window: {_utc_text(t_start_utc)} to {_utc_text(t_end_utc)}.",
    ]
    if shut_in is None:
        lines.append("- Shut-in: not detected in the pumping record.")
    else:
        lines.append(f"- Shut-in (pumps stopped): {_utc_text(shut_in.t_utc)}.")
    if whole is None:
        lines.append(f"- Seismicity in the window: {_UNAVAILABLE} (get_seismicity).")
    else:
        count = _or_unavailable(_num(whole.values, "count"))
        mw_max = _or_unavailable(_num(whole.values, "mw_max", 2))
        lines.append(
            f"- Seismicity in the window: {count} events, largest Mw {mw_max} (get_seismicity)."
        )
    if before is not None and after is not None:
        mw_before = before.values.get("mw_max")
        mw_after = after.values.get("mw_max")
        mw_whole = whole.values.get("mw_max") if whole is not None else None
        if mw_after is not None and mw_whole is not None and mw_after >= mw_whole:
            lines.append(
                "- The largest event of the stage occurred after shut-in "
                "(get_seismicity, windows before and after shut-in)."
            )
        elif mw_before is not None and mw_whole is not None and mw_before >= mw_whole:
            lines.append(
                "- The largest event of the stage occurred before shut-in "
                "(get_seismicity, windows before and after shut-in)."
            )
    lines.append("")
    return lines


def _timeline_section(
    timeline: Sequence[TimelineEntry], replay: Mapping[str, ToolResult | None]
) -> list[str]:
    lines = ["## Timeline", ""]
    if not timeline:
        lines += ["No key moment was detected for this stage.", ""]
        return lines
    rows: list[list[str]] = []
    for entry in timeline:
        if entry.kind == "tl_change":
            what = entry.label
            pressure = rate = "n/a"
        else:
            what = _MOMENT_TEXT[entry.kind]
            tier = _TIER_RE.search(entry.label) if entry.kind == "largest_event" else None
            if tier is not None:
                what = f"{what} ({tier.group(1)})"
            state = replay.get(entry.kind)
            if entry.kind == "largest_event" or state is None:
                pressure = rate = "n/a" if entry.kind == "largest_event" else _UNAVAILABLE
            else:
                pressure = _or_unavailable(_num(state.values, "p_treat_psi"))
                rate = _or_unavailable(_num(state.values, "q_slurry_bpm", 1))
        rows.append([_utc_text(entry.t_utc), what, pressure, rate])
    lines += _table(["Time", "Moment", "Treating pressure (psi)", "Slurry rate (bpm)"], rows)
    lines += [
        "",
        "Pressure and rate come from get_replay_state at each instant. Traffic-light changes "
        "use training thresholds, not regulatory limits.",
        "",
    ]
    return lines


def _window_line(label: str, result: ToolResult | None) -> str:
    if result is None:
        return f"- {label}: {_UNAVAILABLE} (get_seismicity)."
    count = _or_unavailable(_num(result.values, "count"))
    mw_max = _num(result.values, "mw_max", 2)
    largest = "no magnitude" if mw_max is None else f"largest Mw {mw_max}"
    return f"- {label}: {count} events, {largest} (get_seismicity)."


def _seismicity_section(
    whole: ToolResult | None, before: ToolResult | None, after: ToolResult | None
) -> list[str]:
    lines = ["## Seismicity", ""]
    if whole is None:
        return lines + [f"Seismic statistics are {_UNAVAILABLE} (get_seismicity).", ""]
    values = whole.values
    mc = _num(values, "mc", 1)
    n_above = _num(values, "n_above_mc")
    lines.append(
        f"- Magnitude of completeness Mc {_or_unavailable(mc)} (maximum curvature method), "
        f"{_or_unavailable(n_above)} events at or above it (get_seismicity)."
    )
    b = _num(values, "b", 2)
    if b is None:
        lines.append("- b-value: insufficient events above Mc (get_seismicity).")
    else:
        b_std = _or_unavailable(_num(values, "b_std", 2))
        lines.append(
            f"- b-value {b} (Aki-Utsu), bootstrap standard deviation {b_std} (get_seismicity)."
        )
    if before is not None or after is not None:
        lines.append(_window_line("Before shut-in", before))
        lines.append(_window_line("After shut-in", after))
    lines += [
        "",
        "Low-confidence (Boot) events have approximate locations and magnitudes. "
        "Check shots are excluded.",
        "",
    ]
    return lines


def _planes_section(planes: ToolResult | None) -> list[str]:
    lines = ["## Fault planes", ""]
    if planes is None:
        return lines + [f"Fault planes are {_UNAVAILABLE} (get_fault_planes).", ""]
    values = planes.values
    ids = [m.group("id") for k in values if (m := _PLANE_KEY_RE.match(k))]
    n_planes = _or_unavailable(_num(values, "n_planes"))
    ref_strike = _num(values, "reference_strike_deg")
    ref_dip = _num(values, "reference_dip_deg")
    tol = _num(values, "plane_tolerance_deg")
    lines.append(
        f"{n_planes} planes were fitted by PCA to verified (L2) events (get_fault_planes)."
    )
    if ref_strike is not None and ref_dip is not None:
        lines.append(
            f"The published mean plane (Brisson & Lecampion) has strike {ref_strike}\u00b0 "
            f"and dip {ref_dip}\u00b0"
            + (f"; the check tolerance is {tol}\u00b0." if tol is not None else ".")
        )
    lines.append("")
    if ids:
        rows = [
            [
                pid,
                _or_unavailable(_num(values, f"{pid}.strike_deg")),
                _or_unavailable(_num(values, f"{pid}.dip_deg")),
                _or_unavailable(_num(values, f"{pid}.n_events")),
                _or_unavailable(_num(values, f"{pid}.planarity", 2)),
                _or_unavailable(_num(values, f"{pid}.angle_to_reference_deg")),
            ]
            for pid in ids
        ]
        lines += _table(
            [
                "Plane",
                "Strike (deg)",
                "Dip (deg)",
                "Events",
                "Planarity",
                "Angle to published plane (deg)",
            ],
            rows,
        )
        lines.append("")
    return lines


def _sources_section(replay: ToolResult | None) -> list[str]:
    lines = [
        "## Data sources and limits",
        "",
        "- Pumping telemetry: DOE GDR submission 1379, Liberty Oilfield Services `.FPA` files.",
        "- Microseismic catalogue: DOE GDR submission 1558 (Dyer, Karvounis & Bethmann, "
        "Geo-Energie Suisse), CC-BY.",
    ]
    offset = None if replay is None else _num(replay.values, "clock_offset_h", 0)
    if offset is not None and replay is not None:
        signed = replay.values["clock_offset_h"]
        sign = "\u2212" if signed < 0 else "+"
        lines.append(
            f"- Pumping clock offset applied at ingest: UTC{sign}{abs(signed):.0f} h "
            "(get_replay_state)."
        )
    if replay is not None:
        yellow = _num(replay.values, "yellow_mw", 1)
        red = _num(replay.values, "red_mw", 1)
        window = _num(replay.values, "window_minutes")
        if yellow is not None and red is not None and window is not None:
            lines.append(
                f"- Traffic light (training thresholds, not regulatory limits): yellow at Mw "
                f"{yellow}, red at Mw {red}, over a trailing window of {window} min "
                "(get_replay_state)."
            )
    lines += [
        "- Fault slip tendency depends on the pressure and the stress scenario; use the "
        "Geomechanics panel, which shows each stress value with its source.",
        "",
    ]
    return lines


# ---- Checks -------------------------------------------------------------------------------------
def _table_columns(line: str) -> int:
    """Number of cells of a Markdown table row (escaped pipes ``\\|`` are not separators)."""
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return len(re.split(r"(?<!\\)\|", inner))


def validate_report_format(markdown: str) -> list[str]:
    """Format problems of a report (empty list = valid).

    Checks: the first non-blank line is the single H1 title (``# Post-job report...``); the
    :data:`REQUIRED_SECTIONS` appear once each as H2 headings, in order; every section has body
    text; each table has a header row, a separator row and the same column count on every row;
    code fences are balanced; the text ends with a newline.
    """
    problems: list[str] = []
    if not markdown.strip():
        return ["the report is empty"]
    lines = markdown.split("\n")
    in_fence = False
    h1: list[int] = []
    h2: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("# "):
            h1.append(i)
        elif line.startswith("## "):
            h2.append((i, line[3:].strip()))
    if in_fence:
        problems.append("a code fence is not closed")
    first = next(i for i, ln in enumerate(lines) if ln.strip())
    if not lines[first].startswith(REPORT_TITLE_PREFIX):
        problems.append(f"the first line must be a title starting with '{REPORT_TITLE_PREFIX}'")
    if len(h1) != 1 or (h1 and h1[0] != first):
        problems.append("the report must have exactly one H1 title, on the first line")
    titles = [t for _, t in h2]
    for name in REQUIRED_SECTIONS:
        if titles.count(name) == 0:
            problems.append(f"missing section '{name}'")
        elif titles.count(name) > 1:
            problems.append(f"section '{name}' appears more than once")
    present = [t for t in titles if t in REQUIRED_SECTIONS]
    expected = [n for n in REQUIRED_SECTIONS if n in present]
    if present != expected and all(titles.count(n) <= 1 for n in REQUIRED_SECTIONS):
        problems.append("sections are out of order")
    bounds = [i for i, _ in h2] + [len(lines)]
    for k, (start, title) in enumerate(h2):
        body = [ln for ln in lines[start + 1 : bounds[k + 1]] if ln.strip()]
        if not body:
            problems.append(f"section '{title}' is empty")
    problems += _table_problems(lines)
    if not markdown.endswith("\n"):
        problems.append("the report must end with a newline")
    return problems


def _table_problems(lines: Sequence[str]) -> list[str]:
    problems: list[str] = []
    in_fence = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if _FENCE_RE.match(line):
            in_fence = not in_fence
        if in_fence or not line.lstrip().startswith("|"):
            i += 1
            continue
        start = i
        block: list[str] = []
        while i < len(lines) and lines[i].lstrip().startswith("|"):
            block.append(lines[i])
            i += 1
        where = f"table at line {start + 1}"
        if len(block) < 2:
            problems.append(f"{where} has no separator row")
            continue
        sep_cells = [c.strip() for c in re.split(r"(?<!\\)\|", block[1].strip().strip("|"))]
        if not all(_SEPARATOR_CELL_RE.match(c) for c in sep_cells):
            problems.append(f"{where} has no separator row")
        widths = {_table_columns(row) for row in block}
        if len(widths) != 1:
            problems.append(f"{where} has rows with different column counts")
    return problems


def check_report(markdown: str, citations: Sequence[ToolCitation]) -> tuple[
    ReportResult, list[str], list[str]
]:
    """Run the three checks of Requirement 12.2.

    Returns:
        ``(result, format_problems, uncited_numbers)``. ``uncited_numbers`` holds the printed
        text of each number no citation supports.
    """
    drafted = bool(markdown.strip())
    format_problems = validate_report_format(markdown)
    uncited = [u.text for u in check_text(markdown, list(citations))]
    result = ReportResult.from_checks(
        drafted=drafted,
        format_valid=not format_problems,
        every_number_cites_tool=not uncited,
    )
    return result, format_problems, uncited


async def build_report(
    client: ToolClient,
    *,
    stage: int,
    t_start_utc: datetime,
    t_end_utc: datetime,
    timeline: Sequence[TimelineEntry],
) -> ReportResponse:
    """Draft the report and run its checks (:func:`draft_report`, :func:`check_report`)."""
    drafted = await draft_report(
        client, stage=stage, t_start_utc=t_start_utc, t_end_utc=t_end_utc, timeline=timeline
    )
    result, format_problems, uncited = check_report(drafted.markdown, drafted.citations)
    return ReportResponse(
        stage=stage,
        t_utc=t_end_utc,
        markdown=drafted.markdown,
        citations=list(drafted.citations),
        result=result,
        format_problems=format_problems,
        uncited_numbers=uncited,
        unavailable_tools=list(drafted.unavailable_tools),
    )
