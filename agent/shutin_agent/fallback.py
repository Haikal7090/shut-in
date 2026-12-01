"""Rule-based fallback for The Medium (Requirements 9.2, 9.3, 9.4, 5.4).

When the LLM is unavailable, slow or wrong, :class:`RuleBasedFallback` writes the same
:class:`~shutin_core.schemas.MediumMessage` from templates, so the demo never depends on a model.
It never computes physics: every number it prints is a tool value, rounded for display only, and
the value's citation is in ``citations`` (``source == "fallback"``).

Tool plan
---------
:func:`required_tools` says which MCP calls a trigger or a question needs, so the orchestrator can
fetch them before calling the LLM or the fallback. The plan is deterministic:

* ``tl_change`` alert: ``get_replay_state(t_utc, stage)`` and ``get_seismicity`` over the
  trailing traffic-light window ``[t_utc - window_minutes, t_utc]`` (``window_minutes`` from the
  trigger detail, else the schema default).
* ``slip_threshold`` alert: ``get_replay_state(t_utc, stage)`` and ``assess_slip`` on the trigger's
  plane at the trigger's bottomhole pressure (``detail["p_pore_psi"]``, computed by the core),
  with the trigger's scenario and μ.
* Questions are routed by keywords (:func:`classify_question`, first match wins, in this order):

  - ``slip`` (slip, ΔCFS, stability, friction, μ): ``assess_slip`` when the question names a
    plane and a pressure in psi; otherwise no call.
  - ``fault_planes`` (fault, plane, strike, dip, cluster): ``get_fault_planes(stage)``.
  - ``traffic_light`` (traffic light, level, red, threshold): ``get_replay_state(t_utc, stage)``.
  - ``seismicity`` (magnitude, largest, b-value, events): ``get_seismicity`` from
    :data:`SEISMICITY_OPEN_START_UTC` (an open start) to ``t_utc``.
  - ``telemetry`` (pressure, rate, volume, pump): ``get_replay_state(t_utc, stage)``.

  A question that matches no intent gets the plain decline :data:`DECLINE_TEXT`. A needed tool
  result that is missing or failed gives :data:`UNAVAILABLE_TEXT`; the tool's error text is never
  quoted (it may hold numbers that are not tool values). The question text is never echoed.

  No MCP tool reports the bottomhole pressure at a replay instant, so a slip question is answered
  only for an explicit "plane + pressure in psi" what-if (the pressure is the operator's input,
  echoed back by ``assess_slip`` as ``p_bh_psi``); otherwise the answer says what is needed.

Citation policy
---------------
* Numbers come from MCP tool ``values`` first. A number that no MCP result holds (the slip alert
  level ``threshold``, ``slip_alert_fraction``, ``prev_ts_max``), or any number whose MCP tool
  failed, is taken from the trigger ``detail``. ``detect_triggers`` is a core function (served by
  ``POST /alerts/detect``), so those numbers are core values too; they are cited through a
  synthetic ``ToolCitation(tool="detect_triggers", t_utc=trigger.t_utc, values=<every numeric
  detail entry>)``, added to ``citations`` only when a detail number is printed.
* For a ``tl_change`` alert, replay-state numbers are used only when the replay state's level is
  the trigger's new level; otherwise the trigger detail is used, so the text stays consistent.
* Each sentence that states numbers ends with the label(s) of its sources,
  ``(tool @ HH:MM:SS UTC)`` (:func:`shutin_agent.prompt.citation_label`). ``citations`` lists
  exactly the citations used, in order of first use. The fixed template text holds no digits
  (``σn′ ≤ 0`` is written "effective normal stress not positive", the published plane's year is
  not printed), so :func:`shutin_agent.citations.check_message` returns ``[]`` on every message.

Number formats (display rounding only)
--------------------------------------
psi, bbl and counts: 0 decimals with thousands separators (``7,414``); bpm: 1 decimal; Mw, slip
tendency, b-value, b uncertainty and planarity: 2 decimals; degrees and °F: 0 decimals; thresholds
(Mw), μ, the alert fraction and Mc: up to 2 decimals with trailing zeros dropped, keeping one
(``1.0``, ``0.6``, ``0.48``); minutes: up to 1 decimal (``30``). A printed value always lies within
half a unit of its last printed decimal of the cited value, and ``-0`` is printed as ``0``.

Severity
--------
* ``tl_change``: by the new level. ``red`` → critical; ``yellow`` → warning (both a rise from green
  and a drop from red); ``green`` → info; unknown level → warning.
* ``slip_threshold``: warning, including a plane that became hydraulically open. Slip tendency is
  a model estimate over uncertain stresses (SHmax range, σhmin scenario), and hydraulic opening at
  treating pressure is expected near the well during stimulation, so critical is kept for the
  observed red light. The product voice stays calm on safety.
* Answers to questions: info.

Text shape and voice
--------------------
An alert is three lines: ``What: ...``, ``Why: ...`` (numbers with sources, the training-threshold
note, the low-confidence flag of the triggering event per Requirement 5.4, the post-telemetry note)
and ``Action: ...`` (advisory; the response plan and the operator decide). At most one eerie
phrase (:data:`EERIE_PHRASE`) appears, only in a rising traffic-light alert after the pumps have
stopped, and only as its own sentence (never one with a number or an action). No exclamation
marks, no capitals for emphasis.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, NamedTuple, TypeAlias

from shutin_core.schemas import (
    AlertTrigger,
    MediumMessage,
    MediumQuestionRequest,
    Severity,
    ShminScenario,
    ToolCitation,
    TrafficLightConfig,
)

from shutin_agent.prompt import citation_label
from shutin_agent.tools import ToolResult

__all__ = [
    "ACTION_LABEL",
    "DECLINE_TEXT",
    "EERIE_PHRASE",
    "QuestionIntent",
    "RuleBasedFallback",
    "SEISMICITY_OPEN_START_UTC",
    "TRIGGER_CITATION_TOOL",
    "ToolCall",
    "ToolResults",
    "UNAVAILABLE_TEXT",
    "WHAT_LABEL",
    "WHY_LABEL",
    "alert_tool_calls",
    "classify_question",
    "question_tool_calls",
    "required_tools",
    "trigger_citation",
]

ToolResults: TypeAlias = Sequence[ToolResult]
"""The tool results a message is built from (ok or failed, in call order)."""

QuestionIntent = Literal["slip", "fault_planes", "traffic_light", "seismicity", "telemetry"]

WHAT_LABEL: Final[str] = "What:"
WHY_LABEL: Final[str] = "Why:"
ACTION_LABEL: Final[str] = "Action:"

TRIGGER_CITATION_TOOL: Final[str] = "detect_triggers"
"""Tool name of the synthetic citation for numbers printed from an alert trigger's ``detail``."""

DECLINE_TEXT: Final[str] = "I can't answer that from the available data."
UNAVAILABLE_TEXT: Final[str] = "That value is unavailable right now."
EERIE_PHRASE: Final[str] = "The pumps have stopped; the ground has not."

SEISMICITY_OPEN_START_UTC: Final[datetime] = datetime(1970, 1, 1, tzinfo=UTC)
"""``t_from`` for "so far" seismicity questions: every event of the stage up to ``t_utc``."""

MAX_PLANES_LISTED: Final[int] = 3
"""A fault-plane answer lists at most this many planes (those with the most events)."""

_CAPABILITIES: Final[str] = (
    "I can report pressure, rate and injected volume, the traffic light, seismicity statistics, "
    "fault planes, and slip tendency on a plane at a bottomhole pressure you give in psi."
)
_TRAINING_NOTE: Final[str] = "These are training thresholds, not regulatory limits."
_SLIP_TRAINING_NOTE: Final[str] = "The alert level is a training setting, not a regulatory limit."
_BOOT_NOTE: Final[str] = "Magnitudes of low-confidence (automatic Boot) events are approximate."
_SIGMA_N_NONPOSITIVE: Final[str] = "sigma_n_nonpositive"  # shutin_core.geomech.slip reason

_LEVEL_RANK: Final[Mapping[str, int]] = {"green": 0, "yellow": 1, "red": 2}
_LEVEL_SEVERITY: Final[Mapping[str, Severity]] = {
    "green": Severity.info,
    "yellow": Severity.warning,
    "red": Severity.critical,
}
_SCENARIO_TEXT: Final[Mapping[str, str]] = {
    "literature": "literature",
    "isip_upper_bound": "ISIP-implied (upper bound)",
}
_OTHER_SCENARIO: Final[Mapping[str, ShminScenario]] = {
    "literature": "isip_upper_bound",
    "isip_upper_bound": "literature",
}


# ---- Tool plan ------------------------------------------------------------------------------------


class ToolCall(NamedTuple):
    """One MCP call to make before writing a message; unpacks as ``(tool, args)``."""

    tool: str
    args: dict[str, Any]


_INTENT_PATTERNS: Final[tuple[tuple[QuestionIntent, re.Pattern[str]], ...]] = (
    (
        "slip",
        re.compile(
            r"\bslip|δ\s*cfs|\bcfs\b|\bdcfs\b|coulomb|\bstabilit|\bstable\b|reactivat"
            r"|hydraulically\s+open|\bfriction|\bmu\b|μ",
            re.IGNORECASE,
        ),
    ),
    (
        "fault_planes",
        re.compile(
            r"\bfaults?\b|\bplanes?\b|\bstrikes?\b|\bdips?\b|\bdipping\b|orientation"
            r"|\bclusters?\b|\bazimuth",
            re.IGNORECASE,
        ),
    ),
    (
        "traffic_light",
        re.compile(
            r"\btraffic|\blights?\b|\blevels?\b|\bred\b|\byellow\b|\bgreen\b|\bthresholds?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "seismicity",
        re.compile(
            r"magnitude|\bmw\b|\blargest\b|\bbiggest\b|\bstrongest\b|\bb[\s-]?values?\b|\bmc\b"
            r"|completeness|\bevents?\b|earthquake|\bquakes?\b|seismic|tremor|microseism",
            re.IGNORECASE,
        ),
    ),
    (
        "telemetry",
        re.compile(
            r"pressure|\bpsi\b|\brates?\b|\bbpm\b|volume|\bbbl\b|\bbarrels?\b|\bpump|inject"
            r"|temperature|\btemp\b",
            re.IGNORECASE,
        ),
    ),
)
_PLANE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\bfault[\s_#-]*([0-9]+)\b", re.IGNORECASE)
_PSI_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![0-9.,])([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]+)?\s*psi\b", re.IGNORECASE
)


def classify_question(question: str) -> QuestionIntent | None:
    """The intent of an operator question, by keyword (first match in the table order), or None."""
    for intent, pattern in _INTENT_PATTERNS:
        if pattern.search(question):
            return intent
    return None


def _plane_in(question: str) -> str | None:
    """The first plane id named in the question, normalised to ``Fault-<n>``."""
    match = _PLANE_ID_RE.search(question)
    return f"Fault-{int(match.group(1))}" if match else None


def _psi_in(question: str) -> float | None:
    """The first pressure in psi written in the question (the operator's what-if input)."""
    match = _PSI_RE.search(question)
    if match is None:
        return None
    value = float(match.group(1).replace(",", "") + (match.group(2) or ""))
    return value if math.isfinite(value) else None


def alert_tool_calls(trigger: AlertTrigger) -> list[ToolCall]:
    """The MCP calls an alert needs (see the module docstring)."""
    replay = ToolCall("get_replay_state", {"t_utc": trigger.t_utc, "stage": trigger.stage})
    detail = trigger.detail
    if trigger.kind == "tl_change":
        window_min = _finite(detail.get("window_minutes"))
        if window_min is None or window_min <= 0:
            window_min = TrafficLightConfig().window_minutes
        try:
            t_from = trigger.t_utc - timedelta(minutes=window_min)
        except OverflowError:
            t_from = trigger.t_utc - timedelta(minutes=TrafficLightConfig().window_minutes)
        seismicity = ToolCall(
            "get_seismicity", {"t_from": t_from, "t_to": trigger.t_utc, "stage": trigger.stage}
        )
        return [replay, seismicity]

    calls = [replay]
    plane_id = _text(detail.get("plane_id"))
    p_bh_psi = _finite(detail.get("p_pore_psi"))
    if plane_id is not None and p_bh_psi is not None:
        args: dict[str, Any] = {
            "plane_id": plane_id,
            "p_bh_psi": p_bh_psi,
            "scenario": _scenario(detail.get("scenario")),
            "stage": trigger.stage,
            "t_utc": trigger.t_utc,
        }
        mu = _finite(detail.get("mu"))
        if mu is not None:
            args["mu"] = mu
        calls.append(ToolCall("assess_slip", args))
    return calls


def question_tool_calls(req: MediumQuestionRequest) -> list[ToolCall]:
    """The MCP calls a question needs; empty when it will be declined or cannot be asked."""
    intent = classify_question(req.question)
    if intent in ("telemetry", "traffic_light"):
        return [ToolCall("get_replay_state", {"t_utc": req.t_utc, "stage": req.stage})]
    if intent == "seismicity":
        return [
            ToolCall(
                "get_seismicity",
                {"t_from": SEISMICITY_OPEN_START_UTC, "t_to": req.t_utc, "stage": req.stage},
            )
        ]
    if intent == "fault_planes":
        return [ToolCall("get_fault_planes", {"stage": req.stage})]
    if intent == "slip":
        plane_id, p_bh_psi = _plane_in(req.question), _psi_in(req.question)
        if plane_id is None or p_bh_psi is None:
            return []
        return [
            ToolCall(
                "assess_slip",
                {
                    "plane_id": plane_id,
                    "p_bh_psi": p_bh_psi,
                    "scenario": req.scenario,
                    "stage": req.stage,
                    "t_utc": req.t_utc,
                },
            )
        ]
    return []


def required_tools(item: AlertTrigger | MediumQuestionRequest) -> list[ToolCall]:
    """The MCP calls to make for an alert trigger or an operator question."""
    if isinstance(item, AlertTrigger):
        return alert_tool_calls(item)
    if isinstance(item, MediumQuestionRequest):
        return question_tool_calls(item)
    raise TypeError(f"expected AlertTrigger or MediumQuestionRequest, got {type(item).__name__}")


# ---- Values, sources and citations ----------------------------------------------------------------


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _flag(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _scenario(value: Any) -> ShminScenario:
    return "isip_upper_bound" if value == "isip_upper_bound" else "literature"


def _level(value: Any) -> str | None:
    return value if isinstance(value, str) and value in _LEVEL_RANK else None


def _get(obj: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(obj, Mapping):
            return None
        obj = obj.get(key)
    return obj


def trigger_citation(trigger: AlertTrigger) -> ToolCitation | None:
    """The synthetic ``detect_triggers`` citation: every numeric entry of the trigger detail."""
    values = {k: v for k, raw in trigger.detail.items() if (v := _finite(raw)) is not None}
    if not values:
        return None
    return ToolCitation(tool=TRIGGER_CITATION_TOOL, t_utc=trigger.t_utc, values=values)


@dataclass(frozen=True, slots=True)
class _Source:
    """Citable numbers from one tool result (or the trigger detail)."""

    citation: ToolCitation

    def num(self, key: str) -> float | None:
        return _finite(self.citation.values.get(key))


def _pick(key: str, *sources: _Source | None) -> tuple[float | None, _Source | None]:
    """The first finite value of ``key`` in ``sources`` and the source it came from."""
    for source in sources:
        if source is not None:
            value = source.num(key)
            if value is not None:
                return value, source
    return None, None


def _find(results: ToolResults, tool: str) -> ToolResult | None:
    """The first ok result of ``tool``; else its first failed result; else None."""
    failed: ToolResult | None = None
    for result in results:
        if result.tool != tool:
            continue
        if result.ok:
            return result
        if failed is None:
            failed = result
    return failed


def _source_of(result: ToolResult | None) -> _Source | None:
    if result is None or not result.ok or result.citation is None:
        return None
    return _Source(result.citation)


def _payload(result: ToolResult | None) -> Any:
    """The tool's core result as plain JSON data (None when the call failed)."""
    if result is None or not result.ok or result.envelope is None:
        return None
    return result.envelope.model_dump(mode="json").get("result")


class _Writer:
    """Collects the citations a message uses and writes their labels."""

    def __init__(self) -> None:
        self.citations: list[ToolCitation] = []

    def cite(self, *sources: _Source | None) -> str:
        labels: list[str] = []
        for source in sources:
            if source is None:
                continue
            if source.citation not in self.citations:
                self.citations.append(source.citation)
            label = citation_label(source.citation)
            if label not in labels:
                labels.append(label)
        return " ".join(labels)


def _sentence(body: str, label: str = "") -> str:
    return f"{body} {label}." if label else f"{body}."


def _join(parts: Sequence[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


# ---- Display formatting (rounding only, no arithmetic on values) ----------------------------------


def _fixed(value: float, decimals: int, *, grouped: bool = False) -> str:
    text = f"{value:,.{decimals}f}" if grouped else f"{value:.{decimals}f}"
    if text.startswith("-") and not any(ch in "123456789" for ch in text):
        text = text[1:]  # "-0.00" -> "0.00"
    return text


def _compact(value: float, max_decimals: int, min_decimals: int = 0) -> str:
    text = _fixed(value, max_decimals)
    if "." not in text:
        return text
    whole, frac = text.split(".")
    frac = frac.rstrip("0").ljust(min_decimals, "0")
    return f"{whole}.{frac}" if frac else whole


def _psi(v: float) -> str:
    return _fixed(v, 0, grouped=True)


def _bbl(v: float) -> str:
    return _fixed(v, 0, grouped=True)


def _count(v: float) -> str:
    return _fixed(v, 0, grouped=True)


def _bpm(v: float) -> str:
    return _fixed(v, 1)


def _mw(v: float) -> str:
    return _fixed(v, 2)


def _two(v: float) -> str:  # slip tendency, b-value and its uncertainty, planarity
    return _fixed(v, 2)


def _setting(v: float) -> str:  # Mw thresholds, μ, the alert fraction, Mc
    return _compact(v, 2, 1)


def _deg(v: float) -> str:
    return _fixed(v, 0)


def _temp_f(v: float) -> str:
    return _fixed(v, 0)


def _minutes(v: float) -> str:
    return _compact(v, 1, 0)


def _clock(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%H:%M:%S UTC")


def _parse_utc(text: str | None) -> datetime | None:
    if text is None:
        return None
    try:
        t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None and t.utcoffset() is not None else None


def _band(lo: float | None, hi: float | None) -> str | None:
    if lo is None and hi is None:
        return None
    if lo is None or hi is None or _two(lo) == _two(hi):
        return _two(hi if hi is not None else lo)  # type: ignore[arg-type]
    return f"{_two(lo)}–{_two(hi)}"


# ---- Pump state (comparisons only) ----------------------------------------------------------------

_PumpState = Literal["pumping", "stopped", "not_started", "unknown"]


def _pump_state(replay: ToolResult | None) -> _PumpState:
    source = _source_of(replay)
    if source is None:
        return "unknown"
    if _get(_payload(replay), "post_telemetry") is True:
        return "stopped"
    q = source.num("q_slurry_bpm")
    if q is None:
        return "unknown"
    if q > 0:
        return "pumping"
    v = source.num("v_inj_bbl")
    return "stopped" if v is not None and v > 0 else "not_started"


def _unavailable(tool: str) -> str:
    return f"{UNAVAILABLE_TEXT} The {tool} tool did not return a result."


# ---- The fallback ---------------------------------------------------------------------------------


class RuleBasedFallback:
    """Templated alerts and answers with the same shape as LLM messages (``source="fallback"``).

    Stateless and deterministic: the same trigger or question and tool results always give the
    same message. See the module docstring for templates, severity and citation rules.
    """

    def required_tools(self, item: AlertTrigger | MediumQuestionRequest) -> list[ToolCall]:
        """The MCP calls to make before :meth:`alert` or :meth:`answer` (:func:`required_tools`)."""
        return required_tools(item)

    # ---- Alerts ---------------------------------------------------------------------------------

    def alert(self, trigger: AlertTrigger, tool_results: ToolResults) -> MediumMessage:
        """What / why / action alert for a ``tl_change`` or ``slip_threshold`` trigger."""
        if trigger.kind == "tl_change":
            text, severity, citations = _tl_alert(trigger, tool_results)
        else:
            text, severity, citations = _slip_alert(trigger, tool_results)
        return MediumMessage(
            t_utc=trigger.t_utc,
            severity=severity,
            text=text,
            citations=citations,
            source="fallback",
        )

    # ---- Questions ------------------------------------------------------------------------------

    def answer(self, req: MediumQuestionRequest, tool_results: ToolResults) -> MediumMessage:
        """Answer an operator question from tool results, or decline plainly."""
        intent = classify_question(req.question)
        writer = _Writer()
        if intent is None:
            text = f"{DECLINE_TEXT} {_CAPABILITIES}"
        else:
            text = _ANSWERS[intent](req, tool_results, writer)
        return MediumMessage(
            t_utc=req.t_utc,
            severity=Severity.info,
            text=text,
            citations=writer.citations,
            source="fallback",
        )


def _message_text(what: str, why: Sequence[str], action: str) -> str:
    return f"{WHAT_LABEL} {what}\n{WHY_LABEL} {' '.join(why)}\n{ACTION_LABEL} {action}"


# ---- Traffic-light alert --------------------------------------------------------------------------


def _tl_alert(
    trigger: AlertTrigger, results: ToolResults
) -> tuple[str, Severity, list[ToolCitation]]:
    detail = trigger.detail
    writer = _Writer()
    from_level, to_level = _level(detail.get("from_level")), _level(detail.get("to_level"))
    if to_level is None:
        rising: bool | None = None
    elif from_level is None:
        rising = to_level != "green"
    else:
        rising = _LEVEL_RANK[to_level] > _LEVEL_RANK[from_level]

    replay = _find(results, "get_replay_state")
    seismicity = _find(results, "get_seismicity")
    replay_src = _source_of(replay)
    replay_level = _level(_get(_payload(replay), "traffic_light", "level"))
    tl_src = replay_src if replay_src is not None and replay_level == to_level else None
    trig = trigger_citation(trigger)
    trig_src = _Source(trig) if trig is not None else None
    tl_sources = (tl_src, trig_src)

    clock = _clock(trigger.t_utc)
    if from_level is not None and to_level is not None:
        what = f"Traffic light {from_level} → {to_level} at {clock} (Stage {trigger.stage})."
    else:
        what = f"The traffic-light level changed at {clock} (Stage {trigger.stage})."

    why: list[str] = []
    window, window_src = _pick("window_minutes", *tl_sources)
    window_text = (
        f"trailing {_minutes(window)} min window" if window is not None else "trailing window"
    )
    mw, mw_src = _pick("window_mw_max", *tl_sources)
    yellow, yellow_src = _pick("yellow_mw", *tl_sources)
    red, red_src = _pick("red_mw", *tl_sources)

    if rising and to_level in ("red", "yellow"):
        thr, thr_src = (red, red_src) if to_level == "red" else (yellow, yellow_src)
        if mw is None:
            why.append("The magnitude that set the level is unavailable right now.")
        else:
            body = f"The largest event in the {window_text} is Mw {_mw(mw)}"
            if thr is not None:
                body += f", at or above the {to_level} threshold of Mw {_setting(thr)}"
            why.append(_sentence(body, writer.cite(window_src, mw_src, thr_src)))
    elif to_level == "yellow":  # falling from red
        body = (
            f"The largest event left in the {window_text} is Mw {_mw(mw)}"
            if mw is not None
            else f"The largest event has left the {window_text}"
        )
        if red is not None:
            body += f", below the red threshold of Mw {_setting(red)}"
        why.append(_sentence(body, writer.cite(window_src, mw_src, red_src)))
    elif to_level == "green":
        if mw is not None:
            body = f"The largest event left in the {window_text} is Mw {_mw(mw)}"
            if yellow is not None:
                body += f", below the yellow threshold of Mw {_setting(yellow)}"
            why.append(_sentence(body, writer.cite(window_src, mw_src, yellow_src)))
        else:
            body = f"No event with a magnitude remains in the {window_text}"
            if yellow is not None:
                body += f"; the yellow threshold is Mw {_setting(yellow)}"
            why.append(_sentence(body, writer.cite(window_src, yellow_src)))
    elif mw is not None:
        why.append(
            _sentence(
                f"The largest event in the {window_text} is Mw {_mw(mw)}",
                writer.cite(window_src, mw_src),
            )
        )
    why.append(_TRAINING_NOTE)

    tier = _text(detail.get("triggering_tier"))
    low_confidence = _flag(detail.get("low_confidence_trigger")) or tier == "low_confidence"
    if to_level != "green" and (low_confidence or tier is not None):
        event_t = _parse_utc(_text(detail.get("triggering_event_utc")))
        at = f" at {_clock(event_t)}" if event_t is not None and _clock(event_t) != clock else ""
        if low_confidence:
            why.append(
                f"The triggering event{at} is low-confidence (automatic Boot location), so its "
                "magnitude and location are approximate."
            )
        elif tier == "verified":
            why.append(f"The triggering event{at} is verified (L2).")
        elif tier == "unlocated":
            why.append(f"The triggering event{at} is unlocated (no location).")

    pump = _pump_state(replay)
    if rising:
        seis_src = _source_of(seismicity)
        count = seis_src.num("count") if seis_src is not None else None
        if count is not None:
            why.append(
                _sentence(
                    f"The window holds {_count(count)} events, check shots excluded",
                    writer.cite(seis_src),
                )
            )
        elif seismicity is not None:
            why.append("The event count for the window is unavailable right now.")
        why.extend(_pump_context(replay, replay_src, pump, writer))
    elif replay is not None and replay_src is None:
        why.append("The replay state is unavailable right now.")

    action = _tl_action(to_level, rising, pump, low_confidence)
    severity = _LEVEL_SEVERITY.get(to_level or "", Severity.warning)
    return _message_text(what, why, action), severity, writer.citations


def _pump_context(
    replay: ToolResult | None, src: _Source | None, pump: _PumpState, writer: _Writer
) -> list[str]:
    """Telemetry sentences for a rising traffic-light alert (with the one eerie phrase)."""
    if replay is not None and src is None:
        return ["The replay state is unavailable right now."]
    if src is None:
        return []
    q, v, p = src.num("q_slurry_bpm"), src.num("v_inj_bbl"), src.num("p_treat_psi")
    if pump == "stopped":
        has_number = v is not None
        if _get(_payload(replay), "post_telemetry") is True:
            body = "The pumping record has ended, so pressures are no longer recorded"
            if v is not None:
                body += f"; {_bbl(v)} bbl were injected"
        else:
            body = "Pumping has stopped"
            if q is not None:
                body += f": rate is {_bpm(q)} bpm"
                has_number = True
            if v is not None:
                body += f", with {_bbl(v)} bbl injected"
        return [_sentence(body, writer.cite(src) if has_number else ""), EERIE_PHRASE]
    if pump == "pumping" and q is not None:
        if p is not None:
            body = f"Treating pressure is {_psi(p)} psi at {_bpm(q)} bpm"
        else:
            body = f"Slurry rate is {_bpm(q)} bpm"
        if v is not None:
            body += f", with {_bbl(v)} bbl injected"
        return [_sentence(body, writer.cite(src))]
    return []


def _tl_action(
    to_level: str | None, rising: bool | None, pump: _PumpState, low_confidence: bool
) -> str:
    confirm = (
        "have the seismic team confirm the event's magnitude and location"
        if low_confidence
        else "have the seismic team review the event"
    )
    if rising and to_level == "red":
        if pump == "pumping":
            return f"Reduce or stop injection as your response plan directs, and {confirm}."
        if pump == "stopped":
            return f"Keep the well shut in and monitored, and {confirm} before any restart."
        return f"Hold any injection changes, and {confirm}."
    if rising and to_level == "yellow":
        if pump == "pumping":
            return f"Avoid rate increases, watch the next events closely, and {confirm}."
        if pump == "stopped":
            return f"Keep monitoring and {confirm}; the largest events can come after shut-in."
        return f"Avoid injection changes, watch the next events closely, and {confirm}."
    if to_level == "yellow":
        return "Stay cautious and keep monitoring; a lower level is not an all-clear."
    if to_level == "green":
        if pump == "pumping":
            return "Keep monitoring before any rate increase."
        if pump == "stopped":
            return "Keep monitoring; a green light after shut-in is not an all-clear."
        return "Keep monitoring."
    return "Check the traffic-light panel and keep monitoring."


# ---- Slip-threshold alert -------------------------------------------------------------------------


def _slip_alert(
    trigger: AlertTrigger, results: ToolResults
) -> tuple[str, Severity, list[ToolCitation]]:
    detail = trigger.detail
    writer = _Writer()
    plane = _text(detail.get("plane_id"))
    plane_name = plane or "the plane"
    scenario = _scenario(detail.get("scenario"))
    scenario_text = _SCENARIO_TEXT[scenario]
    other_text = _SCENARIO_TEXT[_OTHER_SCENARIO[scenario]]

    slip = _find(results, "assess_slip")
    slip_src = _source_of(slip)
    payload = _payload(slip)
    if slip_src is not None and (
        _get(payload, "plane_id") != plane or _get(payload, "scenario") != scenario
    ):
        slip_src = None  # a result for another plane or scenario does not describe this alert
    trig = trigger_citation(trigger)
    trig_src = _Source(trig) if trig is not None else None

    if slip_src is not None:
        band_src: _Source | None = slip_src
        reason = _text(_get(payload, "reason"))
        p_bh, p_src = _pick("p_bh_psi", slip_src)
    else:
        band_src = trig_src
        reason = _text(detail.get("reason"))
        if _text(detail.get("crossing")) == _SIGMA_N_NONPOSITIVE:
            reason = _SIGMA_N_NONPOSITIVE
        p_bh, p_src = _pick("p_pore_psi", trig_src)
    ts_min = band_src.num("ts_min") if band_src is not None else None
    ts_mid = band_src.num("ts_mid") if band_src is not None else None
    ts_max = band_src.num("ts_max") if band_src is not None else None
    is_open = ts_max is None and reason == _SIGMA_N_NONPOSITIVE
    mu, mu_src = _pick("mu", slip_src, trig_src)
    threshold, _ = _pick("threshold", trig_src)
    fraction, _ = _pick("slip_alert_fraction", trig_src)
    prev, _ = _pick("prev_ts_max", trig_src)

    clock = _clock(trigger.t_utc)
    where = f"(Stage {trigger.stage}, {scenario_text} σhmin scenario)"
    if is_open:
        subject = plane or "A fault plane"
        what = f"{subject} became hydraulically open at {clock} {where}."
    else:
        what = f"Slip tendency on {plane_name} reached the alert level at {clock} {where}."

    why: list[str] = []
    at_pressure = (
        f"At a bottomhole pressure of {_psi(p_bh)} psi" if p_bh is not None else "At the alert time"
    )
    alert_level = (
        f"the alert level of {_two(threshold)}"
        + (f" ({_setting(fraction)} × μ)" if fraction is not None else "")
        if threshold is not None
        else "the alert level"
    )
    if is_open:
        why.append(
            f"{at_pressure} {writer.cite(p_src)}, the effective normal stress on {plane_name} is "
            "not positive over at least part of the SHmax range, so slip tendency is undefined "
            f"and the plane is hydraulically open under the {scenario_text} σhmin scenario."
            if p_src is not None
            else f"The effective normal stress on {plane_name} is not positive over at least "
            "part of the SHmax range, so slip tendency is undefined and the plane is "
            f"hydraulically open under the {scenario_text} σhmin scenario."
        )
        if prev is not None:
            why.append(
                _sentence(
                    f"At the previous check the top of its slip-tendency band was {_two(prev)}, "
                    f"below {alert_level}",
                    writer.cite(trig_src),
                )
            )
    elif ts_max is not None:
        band = _band(ts_min, ts_max)
        body = f"{at_pressure}, slip tendency on {plane_name} is {band} over the SHmax range"
        if ts_mid is not None:
            body += f" (mid {_two(ts_mid)})"
        if mu is not None:
            body += f", against μ {_setting(mu)}"
        why.append(_sentence(body, writer.cite(p_src, band_src, mu_src)))
        reach = f"That reaches {alert_level}"
        if prev is not None:
            reach += f", up from {_two(prev)} at the previous check"
        cites_trigger = threshold is not None or prev is not None
        why.append(_sentence(reach, writer.cite(trig_src) if cites_trigger else ""))
    else:
        why.append(f"Slip tendency on {plane_name} is unavailable right now.")
    why.append(_SLIP_TRAINING_NOTE)

    dcfs, dcfs_src = _pick("dcfs_psi", slip_src, trig_src)
    p_ref, p_ref_src = _pick("p_ref_psi", slip_src, trig_src)
    if dcfs is not None:
        body = f"ΔCFS is {_psi(dcfs)} psi"
        if p_ref is not None:
            body += f" relative to the pre-job pore pressure of {_psi(p_ref)} psi"
        body += "; positive is toward failure"
        why.append(_sentence(body, writer.cite(dcfs_src, p_ref_src)))
    if _flag(detail.get("post_telemetry")):
        why.append(
            "The pumping record has ended, so this pressure is an upper bound taken from the "
            "last recorded shut-in pressure."
        )
    if slip is not None and slip_src is None:
        why.append(
            "The assess_slip tool is unavailable right now, so these values come from the alert "
            "trigger."
        )

    pump = _pump_state(_find(results, "get_replay_state"))
    first = (
        "Keep the well shut in and monitored"
        if pump == "stopped"
        else "Avoid further pressure increases"
    )
    action = (
        f"{first}, review {plane_name} with the geomechanics team, and compare the result under "
        f"the {other_text} σhmin scenario."
    )
    return _message_text(what, why, action), Severity.warning, writer.citations


# ---- Question answers -----------------------------------------------------------------------------


def _answer_telemetry(req: MediumQuestionRequest, results: ToolResults, writer: _Writer) -> str:
    replay = _find(results, "get_replay_state")
    src = _source_of(replay)
    if src is None:
        return _unavailable("get_replay_state")
    clock = _clock(src.citation.t_utc)
    p_treat, p_line = src.num("p_treat_psi"), src.num("p_line_psi")
    q, v = src.num("q_slurry_bpm"), src.num("v_inj_bbl")
    injected = f"{_bbl(v)} bbl" if v is not None else None
    sentences: list[str] = []
    if _get(_payload(replay), "post_telemetry") is True:
        sentences.append(
            f"At {clock} the pumping record has ended, so pressures are no longer recorded."
        )
        parts = []
        if q is not None:
            parts.append(f"Rate is {_bpm(q)} bpm")
        if injected is not None:
            parts.append(f"{injected} were injected" if not parts else f"with {injected} injected")
        if parts:
            sentences.append(_sentence(", ".join(parts), writer.cite(src)))
    else:
        parts = []
        if p_treat is not None:
            parts.append(f"treating pressure is {_psi(p_treat)} psi")
        if p_line is not None:
            parts.append(f"line pressure is {_psi(p_line)} psi")
        if q is not None:
            parts.append(f"slurry rate is {_bpm(q)} bpm")
        body = f"At {clock}, {_join(parts)}" if parts else f"At {clock}"
        if injected is not None:
            body += f", with {injected} injected so far" if parts else f", {injected} were injected"
        if parts or injected is not None:
            sentences.append(_sentence(body, writer.cite(src)))
        if p_treat is None:
            sentences.append("Treating pressure is not recorded at this second.")
    temp = src.num("temp_f")
    if temp is not None and re.search(r"temperature|\btemp\b", req.question, re.IGNORECASE):
        sentences.append(_sentence(f"Temperature is {_temp_f(temp)} °F", writer.cite(src)))
    return " ".join(sentences) if sentences else _unavailable("get_replay_state")


def _answer_traffic_light(
    req: MediumQuestionRequest, results: ToolResults, writer: _Writer
) -> str:
    replay = _find(results, "get_replay_state")
    src = _source_of(replay)
    if src is None:
        return _unavailable("get_replay_state")
    tl = _get(_payload(replay), "traffic_light")
    level = _level(_get(tl, "level"))
    clock = _clock(src.citation.t_utc)
    sentences = [
        f"At {clock} the traffic light is {level}."
        if level is not None
        else "The traffic-light level is unavailable right now."
    ]
    window = src.num("window_minutes")
    window_text = (
        f"trailing {_minutes(window)} min window" if window is not None else "trailing window"
    )
    mw = src.num("window_mw_max")
    if mw is not None:
        sentences.append(
            _sentence(f"The largest event in the {window_text} is Mw {_mw(mw)}", writer.cite(src))
        )
    else:
        sentences.append(
            _sentence(f"No event in the {window_text} has a magnitude", writer.cite(src))
        )
    yellow, red = src.num("yellow_mw"), src.num("red_mw")
    if yellow is not None and red is not None:
        sentences.append(
            _sentence(
                f"The thresholds are Mw {_setting(yellow)} for yellow and Mw {_setting(red)} "
                "for red",
                writer.cite(src),
            )
        )
    sentences.append(_TRAINING_NOTE)
    if level in ("yellow", "red") and _get(tl, "triggering_tier") == "low_confidence":
        sentences.append(
            "The event that sets the level is low-confidence (automatic Boot location), so its "
            "magnitude and location are approximate."
        )
    return " ".join(sentences)


def _answer_seismicity(req: MediumQuestionRequest, results: ToolResults, writer: _Writer) -> str:
    seismicity = _find(results, "get_seismicity")
    src = _source_of(seismicity)
    count = src.num("count") if src is not None else None
    if src is None or count is None:
        return _unavailable("get_seismicity")
    clock = _clock(src.citation.t_utc)
    sentences: list[str] = []
    if count <= 0:
        sentences.append(
            _sentence(
                f"Up to {clock}, Stage {req.stage} has no events, check shots excluded",
                writer.cite(src),
            )
        )
        return " ".join(sentences)
    body = f"Up to {clock}, Stage {req.stage} has {_count(count)} events, check shots excluded"
    mw_max = src.num("mw_max")
    if mw_max is not None:
        body += f"; the largest is Mw {_mw(mw_max)}"
    sentences.append(_sentence(body, writer.cite(src)))

    b, mc, n_above = src.num("b"), src.num("mc"), src.num("n_above_mc")
    required = src.num("b_required_n_above_mc")
    if b is not None:
        body = f"The b-value is {_two(b)}"
        b_std = src.num("b_std")
        if b_std is not None:
            body += f" ± {_two(b_std)} (bootstrap)"
        if mc is not None:
            body += f" above Mc {_setting(mc)}"
        if n_above is not None:
            body += f", from {_count(n_above)} events"
        sentences.append(_sentence(body, writer.cite(src)))
    elif required is not None:
        body = f"A b-value needs {_count(required)} events above Mc"
        if mc is not None:
            body += f" ({_setting(mc)})"
        if n_above is not None:
            body += f" and {_count(n_above)} are available"
        body += ", so it is not reported"
        sentences.append(_sentence(body, writer.cite(src)))
    else:
        sentences.append("No b-value is available for this window.")
    sentences.append(_BOOT_NOTE)
    return " ".join(sentences)


def _plane_sort_key(plane_id: str) -> tuple[str, int, str]:
    """Natural order of plane ids: ``Fault-2`` before ``Fault-10``."""
    match = re.search(r"([0-9]+)$", plane_id)
    if match is None:
        return (plane_id, 0, plane_id)
    return (plane_id[: match.start()], int(match.group(1)), plane_id)


def _plane_text(plane_id: str, src: _Source) -> str:
    parts: list[str] = []
    strike, dip = src.num(f"{plane_id}.strike_deg"), src.num(f"{plane_id}.dip_deg")
    if strike is not None:
        parts.append(f"strike {_deg(strike)}°")
    if dip is not None:
        parts.append(f"dip {_deg(dip)}°")
    n_events = src.num(f"{plane_id}.n_events")
    if n_events is not None:
        parts.append(f"{_count(n_events)} events")
    angle = src.num(f"{plane_id}.angle_to_reference_deg")
    if angle is not None:
        parts.append(f"{_deg(angle)}° from the published plane")
    return f"{plane_id} " + ", ".join(parts) if parts else plane_id


def _answer_fault_planes(
    req: MediumQuestionRequest, results: ToolResults, writer: _Writer
) -> str:
    planes = _find(results, "get_fault_planes")
    src = _source_of(planes)
    if src is None:
        return _unavailable("get_fault_planes")
    suffix = ".strike_deg"
    ids = sorted(
        {key[: -len(suffix)] for key in src.citation.values if key.endswith(suffix)},
        key=_plane_sort_key,
    )
    sentences: list[str] = []
    asked = _plane_in(req.question)
    if asked is not None:
        if asked in ids:
            sentences.append(
                _sentence(
                    f"{_plane_text(asked, src)}; strike and dip follow the right-hand rule",
                    writer.cite(src),
                )
            )
        else:
            sentences.append(
                _sentence(
                    f"{asked} is not among the fitted planes of Stage {req.stage}",
                    writer.cite(src),
                )
            )
    else:
        n_planes = src.num("n_planes")
        if not ids:
            sentences.append(
                _sentence(
                    f"Stage {req.stage} has no fitted fault plane: no cluster has enough "
                    "verified (L2) events",
                    writer.cite(src),
                )
            )
            return " ".join(sentences)
        count_text = f"{_count(n_planes)} fitted fault planes" if n_planes is not None else (
            "fitted fault planes"
        )
        sentences.append(
            _sentence(
                f"Stage {req.stage} has {count_text}, each fitted by PCA to a cluster of "
                "verified (L2) events from the whole stage",
                writer.cite(src),
            )
        )
        by_events = sorted(
            ids,
            key=lambda pid: src.num(f"{pid}.n_events") or 0.0,
            reverse=True,
        )[:MAX_PLANES_LISTED]
        listed = "; ".join(_plane_text(pid, src) for pid in by_events)
        lead = "The plane with the most events is" if len(by_events) == 1 else (
            "The planes with the most events are"
        )
        sentences.append(_sentence(f"{lead} {listed}", writer.cite(src)))
    ref_strike, ref_dip = src.num("reference_strike_deg"), src.num("reference_dip_deg")
    if ref_strike is not None and ref_dip is not None:
        sentences.append(
            _sentence(
                f"The published mean plane is strike {_deg(ref_strike)}°, dip {_deg(ref_dip)}° "
                "(Brisson & Lecampion)",
                writer.cite(src),
            )
        )
    return " ".join(sentences)


def _answer_slip(req: MediumQuestionRequest, results: ToolResults, writer: _Writer) -> str:
    slip = _find(results, "assess_slip")
    if slip is None:
        return (
            "Slip tendency needs a plane and a bottomhole pressure, and no tool reports the "
            "bottomhole pressure at this replay time. Ask again with a plane id and a pressure "
            "in psi; the slip panel shows the current band."
        )
    src = _source_of(slip)
    if src is None:
        return _unavailable("assess_slip")
    payload = _payload(slip)
    plane = _text(_get(payload, "plane_id")) or _plane_in(req.question) or "the plane"
    scenario = _scenario(_get(payload, "scenario"))
    scenario_text = _SCENARIO_TEXT[scenario]
    p_bh = src.num("p_bh_psi")
    on = (
        f"On {plane} at a bottomhole pressure of {_psi(p_bh)} psi"
        if p_bh is not None
        else f"On {plane}"
    )
    ts_min, ts_mid, ts_max, mu = (src.num(k) for k in ("ts_min", "ts_mid", "ts_max", "mu"))
    sentences: list[str] = []
    if ts_max is not None:
        body = f"{on}, slip tendency is {_band(ts_min, ts_max)} over the SHmax range"
        if ts_mid is not None:
            body += f" (mid {_two(ts_mid)})"
        if mu is not None:
            body += f", against μ {_setting(mu)}"
        body += f", under the {scenario_text} σhmin scenario"
        sentences.append(_sentence(body, writer.cite(src)))
    elif _get(payload, "reason") == _SIGMA_N_NONPOSITIVE:
        sentences.append(
            _sentence(
                f"{on}, the effective normal stress is not positive over at least part of the "
                "SHmax range, so slip tendency is undefined: the plane is hydraulically open "
                f"under the {scenario_text} σhmin scenario",
                writer.cite(src) if p_bh is not None else "",
            )
        )
    else:
        return f"Slip tendency on {plane} is unavailable right now."
    dcfs, p_ref = src.num("dcfs_psi"), src.num("p_ref_psi")
    if dcfs is not None:
        body = f"ΔCFS is {_psi(dcfs)} psi"
        if p_ref is not None:
            body += f" relative to the pre-job pore pressure of {_psi(p_ref)} psi"
        body += "; positive is toward failure"
        sentences.append(_sentence(body, writer.cite(src)))
    sentences.append(
        "The result changes with the σhmin scenario; compare it under the "
        f"{_SCENARIO_TEXT[_OTHER_SCENARIO[scenario]]} scenario."
    )
    return " ".join(sentences)


_AnswerFn: TypeAlias = Callable[[MediumQuestionRequest, ToolResults, _Writer], str]

_ANSWERS: Final[Mapping[QuestionIntent, _AnswerFn]] = {
    "slip": _answer_slip,
    "fault_planes": _answer_fault_planes,
    "traffic_light": _answer_traffic_light,
    "seismicity": _answer_seismicity,
    "telemetry": _answer_telemetry,
}
