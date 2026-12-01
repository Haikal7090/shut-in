"""Unit tests for :mod:`shutin_agent.medium` (Requirements 9.1, 9.2, 9.3, 9.4, 9.5).

The tools are canned (:class:`FakeToolClient`) and the LLM is scripted, so these tests need no data
and no provider.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from shutin_core.config import load_app_config, read_yaml
from shutin_core.schemas import AlertTrigger, MediumQuestionRequest, Severity, ToolEnvelope

from shutin_agent.citations import check_message
from shutin_agent.fallback import TRIGGER_CITATION_TOOL, UNAVAILABLE_TEXT
from shutin_agent.llm import ScriptedLLMAdapter, UnavailableLLMAdapter
from shutin_agent.medium import Medium
from shutin_agent.tools import FakeToolClient

APP_YAML = Path(__file__).resolve().parents[2] / "config" / "app.yaml"
T_UTC = datetime(2022, 4, 21, 18, 16, 36, tzinfo=UTC)
LABEL = "(get_replay_state @ 18:16:36 UTC)"


def _replay_envelope(args: dict[str, Any] | None = None) -> ToolEnvelope[dict[str, Any]]:
    return ToolEnvelope[dict[str, Any]](
        tool="get_replay_state",
        t_utc=T_UTC,
        result={
            "post_telemetry": False,
            "traffic_light": {"level": "red", "triggering_tier": "verified"},
        },
        sources={"p_treat_psi": "GDR 1379 FPA telemetry"},
        values={
            "p_treat_psi": 6817.0,
            "p_line_psi": 6700.0,
            "q_slurry_bpm": 35.2,
            "v_inj_bbl": 2785.0,
            "window_minutes": 30.0,
            "window_mw_max": 1.26,
            "yellow_mw": 0.5,
            "red_mw": 1.0,
        },
    )


def _seismicity_envelope(args: dict[str, Any] | None = None) -> ToolEnvelope[dict[str, Any]]:
    return ToolEnvelope[dict[str, Any]](
        tool="get_seismicity",
        t_utc=T_UTC,
        result={"count": 412},
        sources={"catalogue": "GDR 1558"},
        values={"count": 412.0, "mw_max": 1.26},
    )


def _question(text: str = "What is the treating pressure?") -> MediumQuestionRequest:
    return MediumQuestionRequest(stage=3, t_utc=T_UTC, question=text)


def _red_trigger() -> AlertTrigger:
    return AlertTrigger(
        stage=3,
        kind="tl_change",
        t_utc=T_UTC,
        detail={
            "from_level": "green",
            "to_level": "red",
            "window_mw_max": 1.26,
            "triggering_tier": "verified",
            "yellow_mw": 0.5,
            "red_mw": 1.0,
            "window_minutes": 30.0,
        },
    )


@pytest.mark.asyncio
async def test_unavailable_llm_gives_the_fallback_without_context_calls() -> None:
    tools = FakeToolClient({"get_replay_state": _replay_envelope})
    medium = Medium.from_config(load_app_config(read_yaml(APP_YAML)), tools)
    assert isinstance(medium.llm, UnavailableLLMAdapter) and medium.timeout_s > 0

    outcome = await medium.handle_question_with_outcome(_question())
    declined = await medium.handle_question(_question("What's for lunch?"))

    assert outcome.fallback_reason == "llm_unavailable" and outcome.llm_s is None
    assert outcome.message.source == "fallback" and check_message(outcome.message) == []
    assert "6,817 psi" in outcome.message.text
    assert declined.source == "fallback" and not declined.citations
    assert [tool for tool, _ in tools.calls] == ["get_replay_state"]  # no context call


@pytest.mark.asyncio
async def test_cited_llm_reply_is_posted_with_tool_citations() -> None:
    reply = f"Treating pressure is 6,817 psi at 35.2 bpm {LABEL}."
    llm = ScriptedLLMAdapter([reply, "I can't answer that from the available data."])
    tools = FakeToolClient({"get_replay_state": _replay_envelope})
    medium = Medium(tools, llm, timeout_s=1.0)

    outcome = await medium.handle_question_with_outcome(_question())
    declined = await medium.handle_question(_question("What's for lunch?"))

    msg = outcome.message
    assert outcome.fallback_reason is None and msg.source == "llm" and msg.text == reply
    assert msg.severity == Severity.info
    assert [c.tool for c in msg.citations] == ["get_replay_state"]
    assert check_message(msg) == []
    assert '"p_treat_psi": 6817.0' in llm.prompts[0] and f"cite as: {LABEL}" in llm.prompts[0]
    # An unclassified question still fetches the replay state as context for the LLM.
    assert declined.source == "llm" and [t for t, _ in tools.calls] == ["get_replay_state"] * 2


@pytest.mark.asyncio
async def test_llm_alert_keeps_rule_based_severity_and_cites_the_trigger() -> None:
    reply = (
        f"The largest event in the trailing window is Mw 1.26, at the red training threshold "
        f"of Mw 1.0 {LABEL}. Reduce injection as the response plan directs."
    )
    tools = FakeToolClient(
        {"get_replay_state": _replay_envelope, "get_seismicity": _seismicity_envelope}
    )
    medium = Medium(tools, ScriptedLLMAdapter([reply]), timeout_s=1.0)

    msg = await medium.handle_alert(_red_trigger())

    assert msg.source == "llm" and msg.severity == Severity.critical and msg.t_utc == T_UTC
    assert [c.tool for c in msg.citations] == [
        "get_replay_state",
        "get_seismicity",
        TRIGGER_CITATION_TOOL,
    ]


@pytest.mark.asyncio
async def test_uncited_number_in_llm_reply_falls_back() -> None:
    reply = f"Treating pressure is 6,817 psi, about 7,300 psi at the bottom {LABEL}."
    tools = FakeToolClient({"get_replay_state": _replay_envelope})
    medium = Medium(tools, ScriptedLLMAdapter([reply]), timeout_s=1.0)

    outcome = await medium.handle_question_with_outcome(_question())

    assert outcome.fallback_reason == "uncited_numbers" and outcome.llm_text == reply
    assert [u.text for u in outcome.uncited] == ["7,300"]
    assert outcome.message.source == "fallback" and check_message(outcome.message) == []
    assert "7,300" not in outcome.message.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("llm", "reason"),
    [
        (ScriptedLLMAdapter(["  \n "]), "empty_reply"),
        (ScriptedLLMAdapter(["unused"], error=RuntimeError("provider down 503")), "llm_error"),
        (ScriptedLLMAdapter([]), "llm_unavailable"),
    ],
)
async def test_llm_failures_fall_back(llm: ScriptedLLMAdapter, reason: str) -> None:
    medium = Medium(FakeToolClient({"get_replay_state": _replay_envelope}), llm, timeout_s=1.0)

    outcome = await medium.handle_question_with_outcome(_question())

    assert outcome.fallback_reason == reason and outcome.message.source == "fallback"
    assert "503" not in outcome.message.text


@pytest.mark.asyncio
async def test_slow_llm_returns_the_fallback_within_the_timeout() -> None:
    medium = Medium(
        FakeToolClient({"get_replay_state": _replay_envelope}),
        ScriptedLLMAdapter(["too late"], delay_s=5.0),
        timeout_s=0.1,
    )
    loop = asyncio.get_running_loop()
    start = loop.time()

    outcome = await medium.handle_question_with_outcome(_question())

    assert loop.time() - start < 1.0
    assert outcome.fallback_reason == "llm_timeout" and outcome.message.source == "fallback"
    assert outcome.llm_s is not None and outcome.llm_s < 1.0


@pytest.mark.asyncio
async def test_failing_tools_are_stated_as_unavailable() -> None:
    llm = ScriptedLLMAdapter(lambda prompt, tools: f"The largest event is Mw 1.26 {LABEL}.")
    failing = FakeToolClient({"get_replay_state": RuntimeError("timeout after 42 s")})

    all_failed = await Medium(failing, llm, timeout_s=1.0).handle_question_with_outcome(
        _question()
    )
    assert all_failed.fallback_reason == "tools_unavailable" and llm.prompts == []
    assert all_failed.message.text.startswith(UNAVAILABLE_TEXT)
    assert "42" not in all_failed.message.text

    partial = await Medium(
        FakeToolClient({"get_replay_state": _replay_envelope}), llm, timeout_s=1.0
    ).handle_alert_with_outcome(_red_trigger())  # get_seismicity has no canned result
    assert len(llm.prompts) == 1 and "TOOL get_seismicity: UNAVAILABLE" in llm.prompts[0]
    assert partial.fallback_reason == "unavailable_not_stated"
    assert partial.message.source == "fallback" and "unavailable" in partial.message.text


@pytest.mark.asyncio
async def test_slow_tool_is_cut_off_by_the_tool_budget() -> None:
    class SlowTools(FakeToolClient):
        async def call(self, tool: str, args: Any = None) -> Any:
            if tool == "get_seismicity":
                await asyncio.sleep(5.0)
            return await super().call(tool, args)

    tools = SlowTools(
        {"get_replay_state": _replay_envelope, "get_seismicity": _seismicity_envelope}
    )
    medium = Medium(tools, UnavailableLLMAdapter(), timeout_s=1.0, tool_budget_s=0.1)

    outcome = await medium.handle_alert_with_outcome(_red_trigger())

    assert outcome.tools_s < 1.0
    assert [r.ok for r in outcome.tool_results] == [True, False]
    assert outcome.message.source == "fallback" and check_message(outcome.message) == []


@pytest.mark.asyncio
async def test_invalid_arguments_raise() -> None:
    tools = FakeToolClient({})
    with pytest.raises(ValueError):
        Medium(tools, UnavailableLLMAdapter(), timeout_s=0.0)
    with pytest.raises(ValueError):
        Medium(tools, UnavailableLLMAdapter(), timeout_s=1.0, tool_budget_s=float("inf"))
    medium = Medium(tools, UnavailableLLMAdapter(), timeout_s=1.0)
    with pytest.raises(TypeError):
        await medium.handle_alert(_question())  # type: ignore[arg-type]
