"""Unit tests for :mod:`shutin_agent.llm` (Requirement 9.4)."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest

from shutin_core.config import load_app_config, read_yaml
from shutin_core.schemas import AppConfig

from shutin_agent.llm import (
    LLMAdapter,
    LLMResult,
    LLMUnavailableError,
    ScriptedLLMAdapter,
    UnavailableLLMAdapter,
    select_llm_adapter,
)

APP_YAML = Path(__file__).resolve().parents[2] / "config" / "app.yaml"


def _app_cfg(provider: str) -> AppConfig:
    cfg = load_app_config(read_yaml(APP_YAML))
    medium = cfg.medium.model_copy(update={"llm_provider": provider})
    return cfg.model_copy(update={"medium": medium})


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_unavailable_adapter_raises_immediately() -> None:
    adapter = UnavailableLLMAdapter()
    assert isinstance(adapter, LLMAdapter)
    with pytest.raises(LLMUnavailableError):
        await asyncio.wait_for(adapter.complete("prompt", [], 4.0), timeout=0.5)


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_scripted_adapter_replies_in_order_then_runs_out() -> None:
    adapter = ScriptedLLMAdapter(["first", LLMResult(text="second", cited_tools=("assess_slip",))])

    first = await adapter.complete("p1", [], 4.0)
    second = await adapter.complete("p2", [], 4.0)
    with pytest.raises(LLMUnavailableError):
        await adapter.complete("p3", [], 4.0)

    assert first.text == "first" and second.cited_tools == ("assess_slip",)
    assert adapter.prompts == ["p1", "p2", "p3"]


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_scripted_delay_is_cancelled_by_the_callers_timeout() -> None:
    adapter = ScriptedLLMAdapter(["too late"], delay_s=5.0)
    loop = asyncio.get_running_loop()
    start = loop.time()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(adapter.complete("prompt", [], 0.05), timeout=0.05)
    assert loop.time() - start < 1.0


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_scripted_error_and_reply_function() -> None:
    failing = ScriptedLLMAdapter(["unused"], error=RuntimeError("provider down"))
    with pytest.raises(RuntimeError, match="provider down"):
        await failing.complete("prompt", [], 4.0)

    echo = ScriptedLLMAdapter(lambda prompt, tools: f"seen {len(tools)} tools")
    assert (await echo.complete("prompt", [], 4.0)).text == "seen 0 tools"

    with pytest.raises(ValueError):
        ScriptedLLMAdapter(["x"], delay_s=-1.0)


def test_select_llm_adapter_never_crashes(caplog: pytest.LogCaptureFixture) -> None:
    assert isinstance(select_llm_adapter(_app_cfg("none")), UnavailableLLMAdapter)
    assert isinstance(select_llm_adapter(_app_cfg(" None ")), UnavailableLLMAdapter)

    with caplog.at_level(logging.WARNING, logger="shutin_agent.llm"):
        unknown = select_llm_adapter(_app_cfg("mystery-llm"))
    assert isinstance(unknown, UnavailableLLMAdapter)
    assert "mystery-llm" in caplog.text

    scripted = ScriptedLLMAdapter(["hello"])
    chosen = select_llm_adapter(_app_cfg("Demo"), factories={"demo": lambda cfg: scripted})
    assert chosen is scripted

    def broken(cfg: AppConfig) -> LLMAdapter:
        raise KeyError("API key missing")

    assert isinstance(
        select_llm_adapter(_app_cfg("broken"), factories={"broken": broken}),
        UnavailableLLMAdapter,
    )
