"""The Medium orchestrator (Requirements 9.1, 9.2, 9.3, 9.4, 9.5).

:class:`Medium` turns an alert trigger or an operator question into one
:class:`~shutin_core.schemas.MediumMessage`. It never computes physics and it never raises for an
LLM or tool problem: every call returns a message (``source="llm"`` or ``source="fallback"``).
Only wrong input types (and invalid constructor arguments) raise.

Flow (``handle_alert`` and ``handle_question``)
-----------------------------------------------
1. **Tools first.** The plan is :func:`shutin_agent.fallback.required_tools`. When the LLM may be
   used and a question has an empty plan (an unclassified question, or a slip question without a
   plane and a pressure), ``get_replay_state(t_utc, stage)`` is fetched as context so the LLM can
   still answer simply or decline. With no LLM the context call is skipped: the fallback does not
   use it. All calls (and, on the LLM path, ``list_tools``) run concurrently.
2. **Tool budget.** Each call is already bounded by the client (``McpToolClient(call_timeout_s)``);
   ``tool_budget_s`` (default :data:`DEFAULT_TOOL_BUDGET_S`) also bounds the whole fetch so the API
   stays responsive. A call still running at the budget is cancelled and reported as a failed
   :class:`~shutin_agent.tools.ToolResult`. FastMCP runs synchronous tools on the event loop, so
   the budget stops a hung session, not a ``shutin_core`` computation that is already running.
3. **Fallback ready.** The rule-based message is always built from the tool results (cheap,
   deterministic), so every exit below has a message of the same shape (Requirement 9.4).
4. **LLM.** Skipped when the adapter is :class:`~shutin_agent.llm.UnavailableLLMAdapter` or when
   every tool call failed (the LLM would have no citable number, while the fallback can cite the
   trigger). Otherwise ``asyncio.wait_for(llm.complete(prompt, specs, timeout_s), timeout_s)``
   with the prompt from :func:`shutin_agent.prompt.build_prompt`.
5. **Checks on the reply.** The reply becomes an LLM message (see *LLM messages*), then:

   * empty or whitespace-only text → fallback (``empty_reply``);
   * :func:`shutin_agent.citations.check_message` finds any uncited number → fallback
     (``uncited_numbers``; the uncited tokens are logged and kept in :class:`MediumOutcome`).
     Uncited values are never edited out of the text: a sentence with a number removed can read
     as a different claim, so the whole reply is replaced (Requirement 9.5);
   * a required tool failed and the reply does not say "unavailable" (or "not available") →
     fallback (``unavailable_not_stated``), because the fallback always states it plainly.

Fallback reasons (:data:`FallbackReason`)
-----------------------------------------
``llm_unavailable`` (no provider, or the adapter raised
:class:`~shutin_agent.llm.LLMUnavailableError`), ``tools_unavailable`` (every tool call failed),
``llm_timeout`` (no reply within ``timeout_s``), ``llm_error`` (the adapter raised, or returned
something that is not an :class:`~shutin_agent.llm.LLMResult` with text), ``empty_reply``,
``uncited_numbers`` and ``unavailable_not_stated``. Exception text from the LLM or the tools is
never put in a message (it may hold numbers that are not tool values) and only the exception type
is logged.

LLM messages
------------
* ``t_utc`` is the trigger's or the question's replay instant; ``source="llm"``.
* ``severity`` is the fallback's severity. Severity is rule-based (traffic-light level, slip
  alert, question), never decided by the LLM, so the same trigger always has the same severity.
* ``citations`` are the citations of every ok tool result, in call order, plus for an alert the
  synthetic ``detect_triggers`` citation of the trigger detail
  (:func:`shutin_agent.fallback.trigger_citation`): the message lists all the evidence it was
  written from. Duplicates are dropped.

Timing
------
A call takes at most about ``tool_budget_s + timeout_s`` plus milliseconds of local work (prompt,
fallback, checks). Durations are measured with :func:`time.monotonic`, logged, and returned in
:class:`MediumOutcome` by :meth:`Medium.handle_alert_with_outcome` and
:meth:`Medium.handle_question_with_outcome`. The orchestrator is async and keeps no per-call state,
so alerts and questions may run concurrently; the replay loop never waits on it.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal, TypeAlias, TypeVar

from shutin_core.schemas import (
    AlertTrigger,
    AppConfig,
    MediumMessage,
    MediumQuestionRequest,
    ReportResponse,
    TimelineEntry,
    ToolCitation,
)

from shutin_agent.citations import UncitedNumber, check_message
from shutin_agent.fallback import RuleBasedFallback, ToolCall, trigger_citation
from shutin_agent.llm import (
    LLMAdapter,
    LLMFactory,
    LLMResult,
    LLMUnavailableError,
    UnavailableLLMAdapter,
    select_llm_adapter,
)
from shutin_agent.prompt import PromptKind, build_prompt
from shutin_agent.report import build_report
from shutin_agent.tools import ToolClient, ToolResult, ToolSpec

__all__ = [
    "CONTEXT_TOOL",
    "DEFAULT_TOOL_BUDGET_S",
    "FallbackReason",
    "Medium",
    "MediumOutcome",
]

logger = logging.getLogger(__name__)

DEFAULT_TOOL_BUDGET_S: Final[float] = 10.0
"""Seconds allowed for all tool calls of one alert or question together."""

CONTEXT_TOOL: Final[str] = "get_replay_state"
"""Fetched as context for a question with an empty tool plan when the LLM may be used."""

FallbackReason: TypeAlias = Literal[
    "llm_unavailable",
    "tools_unavailable",
    "llm_timeout",
    "llm_error",
    "empty_reply",
    "uncited_numbers",
    "unavailable_not_stated",
]

_UNAVAILABLE_RE: Final[re.Pattern[str]] = re.compile(
    r"\bunavailable\b|\bnot\s+available\b", re.IGNORECASE
)
_LOGGED_UNCITED: Final[int] = 5  # at most this many uncited tokens in one log line

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class MediumOutcome:
    """A message and how it was produced (for tests, logs and transcripts).

    ``fallback_reason`` is None exactly when ``message.source == "llm"``. ``llm_text`` is the LLM
    reply (stripped), accepted or rejected, when one arrived. ``tools_s``, ``llm_s`` and
    ``total_s`` are wall-clock durations in seconds; ``llm_s`` is None when the LLM was not called.
    """

    message: MediumMessage
    fallback_reason: FallbackReason | None
    tool_results: tuple[ToolResult, ...]
    llm_text: str | None = None
    uncited: tuple[UncitedNumber, ...] = ()
    tools_s: float = 0.0
    llm_s: float | None = None
    total_s: float = 0.0


def _positive_finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _done_value(task: asyncio.Task[_T] | None) -> _T | None:
    """The task's result if it finished normally, else None."""
    if task is None or not task.done() or task.cancelled() or task.exception() is not None:
        return None
    return task.result()


class Medium:
    """The Medium's orchestrator: tools first, then the LLM, with the rule-based fallback.

    Args:
        tool_client: How the tools are reached (MCP in-process, or a fake in tests).
        llm: The LLM adapter; :class:`~shutin_agent.llm.UnavailableLLMAdapter` means fallback only.
        timeout_s: LLM budget in seconds (``medium.llm_timeout_s``), enforced with
            ``asyncio.wait_for``.
        fallback: The rule-based fallback; default :class:`RuleBasedFallback`.
        tool_budget_s: Budget in seconds for all tool calls of one message; None for no overall
            budget (each call is still bounded by the tool client).

    Raises:
        TypeError: ``tool_client`` or ``llm`` does not implement its protocol.
        ValueError: ``timeout_s`` or ``tool_budget_s`` is not a finite number > 0.
    """

    def __init__(
        self,
        tool_client: ToolClient,
        llm: LLMAdapter,
        *,
        timeout_s: float,
        fallback: RuleBasedFallback | None = None,
        tool_budget_s: float | None = DEFAULT_TOOL_BUDGET_S,
    ) -> None:
        if not isinstance(tool_client, ToolClient):
            raise TypeError("tool_client must implement ToolClient (async call, list_tools)")
        if not isinstance(llm, LLMAdapter):
            raise TypeError("llm must implement LLMAdapter (async complete)")
        if not _positive_finite(timeout_s):
            raise ValueError("timeout_s must be a finite number > 0")
        if tool_budget_s is not None and not _positive_finite(tool_budget_s):
            raise ValueError("tool_budget_s must be a finite number > 0 or None")
        self._tools = tool_client
        self._llm = llm
        self._timeout_s = float(timeout_s)
        self._tool_budget_s = None if tool_budget_s is None else float(tool_budget_s)
        self._fallback = fallback if fallback is not None else RuleBasedFallback()

    @classmethod
    def from_config(
        cls,
        app_cfg: AppConfig,
        tool_client: ToolClient,
        *,
        fallback: RuleBasedFallback | None = None,
        tool_budget_s: float | None = DEFAULT_TOOL_BUDGET_S,
        factories: Mapping[str, LLMFactory] | None = None,
    ) -> Medium:
        """A Medium with the adapter named by ``medium.llm_provider`` and its ``llm_timeout_s``."""
        return cls(
            tool_client,
            select_llm_adapter(app_cfg, factories=factories),
            timeout_s=app_cfg.medium.llm_timeout_s,
            fallback=fallback,
            tool_budget_s=tool_budget_s,
        )

    @property
    def llm(self) -> LLMAdapter:
        return self._llm

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def tool_budget_s(self) -> float | None:
        return self._tool_budget_s

    # ---- Public API -----------------------------------------------------------------------------

    async def handle_alert(self, trigger: AlertTrigger) -> MediumMessage:
        """The alert message for a ``tl_change`` or ``slip_threshold`` trigger (Requirement 9.2)."""
        return (await self.handle_alert_with_outcome(trigger)).message

    async def handle_question(self, req: MediumQuestionRequest) -> MediumMessage:
        """The answer to an operator question, or a plain decline (Requirement 9.3)."""
        return (await self.handle_question_with_outcome(req)).message

    async def handle_alert_with_outcome(self, trigger: AlertTrigger) -> MediumOutcome:
        """:meth:`handle_alert` with the fallback reason, tool results and durations."""
        if not isinstance(trigger, AlertTrigger):
            raise TypeError(f"expected AlertTrigger, got {type(trigger).__name__}")
        return await self._run("alert", trigger)

    async def handle_question_with_outcome(self, req: MediumQuestionRequest) -> MediumOutcome:
        """:meth:`handle_question` with the fallback reason, tool results and durations."""
        if not isinstance(req, MediumQuestionRequest):
            raise TypeError(f"expected MediumQuestionRequest, got {type(req).__name__}")
        return await self._run("question", req)

    async def handle_report(
        self,
        *,
        stage: int,
        t_start_utc: datetime,
        t_end_utc: datetime,
        timeline: Sequence[TimelineEntry],
    ) -> ReportResponse:
        """Draft the post-job report of a stage from tool results and check it (Requirement 12.2).

        The text is rule-based (no LLM call), so it is reproducible and cannot be slowed by a
        provider. A failed tool is stated as unavailable in the report; this never raises for a
        tool problem.
        """
        return await build_report(
            self._tools,
            stage=stage,
            t_start_utc=t_start_utc,
            t_end_utc=t_end_utc,
            timeline=timeline,
        )
    # ---- Orchestration --------------------------------------------------------------------------

    async def _run(
        self, kind: PromptKind, item: AlertTrigger | MediumQuestionRequest
    ) -> MediumOutcome:
        start = time.monotonic()
        required = self._fallback.required_tools(item)
        use_llm = not isinstance(self._llm, UnavailableLLMAdapter)
        calls = list(required)
        if use_llm and not calls and isinstance(item, MediumQuestionRequest):
            calls.append(ToolCall(CONTEXT_TOOL, {"t_utc": item.t_utc, "stage": item.stage}))

        results, specs = await self._fetch(calls, want_specs=use_llm)
        tools_s = time.monotonic() - start
        fallback = self._fallback_message(item, results)

        def finish(
            message: MediumMessage,
            reason: FallbackReason | None,
            *,
            llm_text: str | None = None,
            uncited: tuple[UncitedNumber, ...] = (),
            llm_s: float | None = None,
        ) -> MediumOutcome:
            total_s = time.monotonic() - start
            logger.info(
                "The Medium %s: source=%s reason=%s tools=%.3fs llm=%s total=%.3fs",
                kind,
                message.source,
                reason,
                tools_s,
                "-" if llm_s is None else f"{llm_s:.3f}s",
                total_s,
            )
            return MediumOutcome(
                message=message,
                fallback_reason=reason,
                tool_results=tuple(results),
                llm_text=llm_text,
                uncited=uncited,
                tools_s=tools_s,
                llm_s=llm_s,
                total_s=total_s,
            )

        if not use_llm:
            return finish(fallback, "llm_unavailable")
        if results and not any(r.ok for r in results):
            return finish(fallback, "tools_unavailable")

        prompt = build_prompt(kind, item, results)
        llm_start = time.monotonic()
        try:
            reply = await asyncio.wait_for(
                self._llm.complete(prompt, specs, self._timeout_s), timeout=self._timeout_s
            )
        except TimeoutError:
            logger.warning(
                "The Medium's LLM did not reply within %.1f s; using the rule-based fallback",
                self._timeout_s,
            )
            return finish(fallback, "llm_timeout", llm_s=time.monotonic() - llm_start)
        except LLMUnavailableError:
            return finish(fallback, "llm_unavailable", llm_s=time.monotonic() - llm_start)
        except Exception as exc:  # any provider failure degrades to the fallback
            logger.warning(
                "The Medium's LLM call failed (%s); using the rule-based fallback",
                type(exc).__name__,
            )
            return finish(fallback, "llm_error", llm_s=time.monotonic() - llm_start)
        llm_s = time.monotonic() - llm_start

        raw_text = reply.text if isinstance(reply, LLMResult) else None
        if not isinstance(raw_text, str):
            logger.warning("The Medium's LLM returned no text; using the rule-based fallback")
            return finish(fallback, "llm_error", llm_s=llm_s)
        text = raw_text.strip()
        if not text:
            return finish(fallback, "empty_reply", llm_text=text, llm_s=llm_s)

        message = MediumMessage(
            t_utc=fallback.t_utc,
            severity=fallback.severity,
            text=text,
            citations=_llm_citations(item, results),
            source="llm",
        )
        uncited = tuple(check_message(message))
        if uncited:
            logger.warning(
                "The Medium's LLM reply has %d uncited number(s) (%s); using the rule-based "
                "fallback",
                len(uncited),
                ", ".join(u.text for u in uncited[:_LOGGED_UNCITED]),
            )
            return finish(
                fallback, "uncited_numbers", llm_text=text, uncited=uncited, llm_s=llm_s
            )
        failed = [r.tool for r in results[: len(required)] if not r.ok]
        if failed and not _UNAVAILABLE_RE.search(text):
            logger.warning(
                "The Medium's LLM reply does not say that %s is unavailable; using the "
                "rule-based fallback",
                ", ".join(failed),
            )
            return finish(fallback, "unavailable_not_stated", llm_text=text, llm_s=llm_s)
        return finish(message, None, llm_text=text, llm_s=llm_s)

    def _fallback_message(
        self, item: AlertTrigger | MediumQuestionRequest, results: Sequence[ToolResult]
    ) -> MediumMessage:
        if isinstance(item, AlertTrigger):
            return self._fallback.alert(item, results)
        return self._fallback.answer(item, results)

    # ---- Tools ----------------------------------------------------------------------------------

    async def _fetch(
        self, calls: Sequence[ToolCall], *, want_specs: bool
    ) -> tuple[list[ToolResult], list[ToolSpec]]:
        """Run ``calls`` (and ``list_tools``) concurrently within the tool budget."""
        call_tasks = [asyncio.create_task(self._call(call)) for call in calls]
        spec_task = asyncio.create_task(self._list_specs()) if want_specs else None
        tasks: list[asyncio.Task[Any]] = [*call_tasks]
        if spec_task is not None:
            tasks.append(spec_task)
        if tasks:
            try:
                await asyncio.wait_for(asyncio.gather(*tasks), timeout=self._tool_budget_s)
            except TimeoutError:  # gather cancelled the calls still running
                logger.warning(
                    "The Medium's tool calls exceeded the %.1f s budget", self._tool_budget_s
                )
        results: list[ToolResult] = []
        for call, task in zip(calls, call_tasks, strict=True):
            result = _done_value(task)
            if result is None:
                result = ToolResult.failure(
                    call.tool, f"{call.tool} did not return within the tool budget", call.args
                )
            results.append(result)
        return results, _done_value(spec_task) or []

    async def _call(self, call: ToolCall) -> ToolResult:
        """One tool call; a client that raises (against its protocol) gives a failed result."""
        try:
            result = await self._tools.call(call.tool, call.args)
        except Exception as exc:  # CancelledError still propagates
            logger.warning("Tool client raised for %s (%s)", call.tool, type(exc).__name__)
            return ToolResult.failure(
                call.tool, f"{call.tool} call failed ({type(exc).__name__})", call.args
            )
        if not isinstance(result, ToolResult):
            return ToolResult.failure(call.tool, f"{call.tool} returned no tool result", call.args)
        return result

    async def _list_specs(self) -> list[ToolSpec]:
        try:
            return list(await self._tools.list_tools())
        except Exception as exc:  # the specs are optional context for the LLM
            logger.warning("Tool client could not list tools (%s)", type(exc).__name__)
            return []


def _llm_citations(
    item: AlertTrigger | MediumQuestionRequest, results: Sequence[ToolResult]
) -> list[ToolCitation]:
    """Every ok tool citation in call order, plus the trigger citation for an alert."""
    candidates: list[ToolCitation | None] = [r.citation for r in results if r.ok]
    if isinstance(item, AlertTrigger):
        candidates.append(trigger_citation(item))
    citations: list[ToolCitation] = []
    for citation in candidates:
        if citation is not None and citation not in citations:
            citations.append(citation)
    return citations
