"""Unit and real-data tests for :mod:`shutin_agent.fallback` (Requirements 9.2, 9.3, 9.4, 5.4).

The real-data test builds Stage 3 triggers with ``shutin_core.alerts.detect_triggers``, fetches the
planned tools from the SHUT-IN MCP server in-process, and checks every message with the citation
checker. It is skipped when the processed demo slices are absent.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from shutin_core.alerts import detect_triggers
from shutin_core.repository import StageRepository
from shutin_core.schemas import AlertTrigger, MediumMessage, MediumQuestionRequest, Severity

from shutin_agent.citations import check_message, extract_numbers
from shutin_agent.fallback import (
    ACTION_LABEL,
    DECLINE_TEXT,
    EERIE_PHRASE,
    TRIGGER_CITATION_TOOL,
    UNAVAILABLE_TEXT,
    WHAT_LABEL,
    WHY_LABEL,
    RuleBasedFallback,
    ToolCall,
    classify_question,
    required_tools,
)
from shutin_agent.tools import McpToolClient, ToolResult

REPO_ROOT = Path(__file__).resolve().parents[2]
_DATA_DIR = Path(os.environ.get("SHUTIN_DATA_DIR") or REPO_ROOT / "data" / "processed")
_HAS_SLICES = _DATA_DIR.is_dir() and any(_DATA_DIR.glob("stage*/manifest.json"))

T_UTC = datetime(2022, 4, 21, 18, 16, 36, tzinfo=UTC)
FALLBACK = RuleBasedFallback()


def _assert_alert_shape(msg: MediumMessage) -> None:
    assert msg.source == "fallback"
    assert check_message(msg) == [], msg.text
    lines = msg.text.split("\n")
    assert [line.split(" ", 1)[0] for line in lines] == [WHAT_LABEL, WHY_LABEL, ACTION_LABEL]
    MediumMessage.model_validate(msg.model_dump())


# ---- Without data ---------------------------------------------------------------------------------


def test_question_routing_and_tool_plan() -> None:
    assert classify_question("What is the slip tendency on Fault-2?") == "slip"
    assert classify_question("What is the dip of Fault-0?") == "fault_planes"
    assert classify_question("Why did the traffic light turn red?") == "traffic_light"
    assert classify_question("What is the largest magnitude so far?") == "seismicity"
    assert classify_question("What is the treating pressure?") == "telemetry"
    assert classify_question("Considered credit?") is None  # no keyword inside other words

    what_if = MediumQuestionRequest(
        stage=3, t_utc=T_UTC, question="Slip on fault 4 at 7,000 psi?", scenario="isip_upper_bound"
    )
    assert required_tools(what_if) == [
        ToolCall(
            "assess_slip",
            {
                "plane_id": "Fault-4",
                "p_bh_psi": 7000.0,
                "scenario": "isip_upper_bound",
                "stage": 3,
                "t_utc": T_UTC,
            },
        )
    ]
    no_pressure = MediumQuestionRequest(stage=3, t_utc=T_UTC, question="Is Fault-4 stable?")
    assert required_tools(no_pressure) == []
    answer = FALLBACK.answer(no_pressure, [])
    assert extract_numbers(answer.text) == [] and answer.citations == []


def test_decline_and_unavailable_answers_carry_no_numbers() -> None:
    declined = FALLBACK.answer(
        MediumQuestionRequest(stage=3, t_utc=T_UTC, question="What's for lunch on 21 April?"), []
    )
    assert declined.text.startswith(DECLINE_TEXT)
    assert declined.citations == [] and check_message(declined) == []
    assert declined.severity == Severity.info

    failed = ToolResult.failure("get_seismicity", "window 1970 to 2022 failed with code 500")
    unavailable = FALLBACK.answer(
        MediumQuestionRequest(stage=3, t_utc=T_UTC, question="How many events?"), [failed]
    )
    assert unavailable.text.startswith(UNAVAILABLE_TEXT)
    assert extract_numbers(unavailable.text) == []


def test_tl_alert_with_failed_tools_cites_the_trigger_and_flags_low_confidence() -> None:
    trigger = AlertTrigger(
        stage=3,
        kind="tl_change",
        t_utc=T_UTC,
        detail={
            "from_level": "green",
            "to_level": "red",
            "window_mw_max": 1.26,
            "triggering_event_utc": "2022-04-21T18:16:36.789902Z",
            "triggering_tier": "low_confidence",
            "low_confidence_trigger": "true",
            "yellow_mw": 0.5,
            "red_mw": 1.0,
            "window_minutes": 30.0,
            "include_low_confidence": "true",
        },
    )
    calls = required_tools(trigger)
    assert [c.tool for c in calls] == ["get_replay_state", "get_seismicity"]
    assert calls[1].args["t_from"] == T_UTC - timedelta(minutes=30)
    results = [ToolResult.failure(c.tool, "boom 42", c.args) for c in calls]

    msg = FALLBACK.alert(trigger, results)

    _assert_alert_shape(msg)
    assert msg.severity == Severity.critical
    assert [c.tool for c in msg.citations] == [TRIGGER_CITATION_TOOL]
    assert "Mw 1.26" in msg.text and "Mw 1.0" in msg.text and "30 min" in msg.text
    assert "low-confidence" in msg.text and "training thresholds" in msg.text
    assert "unavailable" in msg.text and "42" not in msg.text


def test_open_plane_alert_states_no_slip_tendency_value() -> None:
    trigger = AlertTrigger(
        stage=3,
        kind="slip_threshold",
        t_utc=datetime(2022, 4, 21, 13, 40, 22, tzinfo=UTC),
        detail={
            "plane_id": "Fault-0",
            "scenario": "literature",
            "crossing": "sigma_n_nonpositive",
            "prev_ts_max": 0.3729,
            "threshold": 0.48,
            "mu": 0.6,
            "slip_alert_fraction": 0.8,
            "p_pore_psi": 7414.06,
            "dcfs_psi": 2456.12,
            "p_ref_psi": 3320.52,
            "post_telemetry": "false",
            "reason": "sigma_n_nonpositive",
        },
    )
    calls = required_tools(trigger)
    assert calls[1] == ToolCall(
        "assess_slip",
        {
            "plane_id": "Fault-0",
            "p_bh_psi": 7414.06,
            "scenario": "literature",
            "stage": 3,
            "t_utc": trigger.t_utc,
            "mu": 0.6,
        },
    )

    msg = FALLBACK.alert(trigger, [])

    _assert_alert_shape(msg)
    assert msg.severity == Severity.warning
    assert "hydraulically open under the literature σhmin scenario" in msg.text
    assert "7,414 psi" in msg.text and "ISIP-implied" in msg.text


# ---- Real data through the MCP server -------------------------------------------------------------


@pytest.fixture(scope="module")
def repository() -> StageRepository:
    from shutin_mcp.server import load_default_repository

    return load_default_repository(_DATA_DIR)


def _stage3_triggers(repo: StageRepository) -> list[AlertTrigger]:
    """The tl_change at the largest Stage 3 event, and the first slip crossings of each kind."""
    stage = 3
    mu = repo.stress.mu_default
    fraction = repo.app_cfg.medium.slip_alert_fraction_of_mu
    replay, bundle = repo.replay(stage), repo.bundle(stage)

    largest = next(k for k in bundle.key_moments if k.kind == "largest_event").t_utc
    prev_tl = replay.state_at(largest - timedelta(seconds=1)).traffic_light
    curr_tl = replay.state_at(largest).traffic_light
    triggers = detect_triggers(prev_tl, curr_tl, None, None, mu, fraction, stage, largest)

    # Slip tendency crosses the alert level while pressure builds up to breakdown. The previous
    # tick is held at an early, low-pressure instant, so both crossing kinds (a finite ts_max and
    # a hydraulically open plane) appear whatever the step between ticks.
    breakdown = next(k for k in bundle.key_moments if k.kind == "breakdown").t_utc
    crossings: dict[str, AlertTrigger] = {}
    t = max(bundle.t_start_utc, breakdown - timedelta(minutes=20))
    prev = repo.slip_at(stage, t)
    while len(crossings) < 2 and t < breakdown + timedelta(minutes=10):
        t += timedelta(seconds=30)
        tl = replay.state_at(t).traffic_light
        for trig in detect_triggers(tl, tl, prev, repo.slip_at(stage, t), mu, fraction, stage, t):
            crossings.setdefault(str(trig.detail["crossing"]), trig)
    return triggers + [crossings[k] for k in ("ts_max", "sigma_n_nonpositive") if k in crossings]


async def _run(client: McpToolClient, calls: list[ToolCall]) -> list[ToolResult]:
    return [await client.call(call.tool, call.args) for call in calls]


@pytest.mark.skipif(not _HAS_SLICES, reason=f"processed demo slices not found in {_DATA_DIR}")
@pytest.mark.asyncio
async def test_real_stage3_alerts_and_answers_are_fully_cited(
    repository: StageRepository,
) -> None:
    from shutin_mcp.server import create_mcp_server

    client = McpToolClient(create_mcp_server(repository))
    triggers = _stage3_triggers(repository)
    kinds = [(t.kind, t.detail.get("to_level") or t.detail.get("crossing")) for t in triggers]
    assert kinds == [
        ("tl_change", "red"),
        ("slip_threshold", "ts_max"),
        ("slip_threshold", "sigma_n_nonpositive"),
    ]

    messages: list[MediumMessage] = []
    for trigger in triggers:
        results = await _run(client, FALLBACK.required_tools(trigger))
        assert all(r.ok for r in results), [r.error for r in results]
        msg = FALLBACK.alert(trigger, results)
        _assert_alert_shape(msg)
        messages.append(msg)

    tl, slip_ts, slip_open = messages
    assert tl.severity == Severity.critical
    assert "low-confidence" in tl.text and EERIE_PHRASE in tl.text
    assert {c.tool for c in tl.citations} == {"get_replay_state", "get_seismicity"}
    assert slip_ts.severity == slip_open.severity == Severity.warning
    assert {"assess_slip", TRIGGER_CITATION_TOOL} <= {c.tool for c in slip_ts.citations}
    assert "hydraulically open" in slip_open.text

    largest_t = triggers[0].t_utc
    max_p_t = next(k for k in repository.bundle(3).key_moments if k.kind == "max_pressure").t_utc
    questions = [
        (max_p_t, "What are the treating pressure and rate?", "get_replay_state"),
        (largest_t, "Why is the traffic light red?", "get_replay_state"),
        (largest_t, "What is the largest magnitude so far, and the b-value?", "get_seismicity"),
        (largest_t, "Which fault planes are there?", "get_fault_planes"),
        (largest_t, "Slip tendency on Fault-0 at 7,000 psi?", "assess_slip"),
        (largest_t, "Will it rain tomorrow?", None),
    ]
    for t_utc, question, tool in questions:
        req = MediumQuestionRequest(stage=3, t_utc=t_utc, question=question)
        results = await _run(client, FALLBACK.required_tools(req))
        msg = FALLBACK.answer(req, results)
        messages.append(msg)
        assert msg.source == "fallback" and msg.severity == Severity.info
        assert check_message(msg) == [], msg.text
        if tool is None:
            assert msg.text.startswith(DECLINE_TEXT) and msg.citations == []
        else:
            assert [c.tool for c in msg.citations] == [tool], msg.text

    for msg in messages:
        print(f"[{msg.severity.value}] {msg.text}\n")
