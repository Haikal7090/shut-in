"""The Medium routes: alerts and operator questions (Requirements 9.1, 9.2, 9.3, 9.4).

=====================================================  ==========================================
Route                                                  Returns
=====================================================  ==========================================
``POST /medium/alert`` (:class:`AlertTrigger`)         :class:`MediumMessage`: what happened, why
                                                       (numbers + sources), recommended action
``POST /medium/ask`` (:class:`MediumQuestionRequest`)  :class:`MediumMessage`: an answer from the
                                                       tools, or a plain decline
=====================================================  ==========================================

The replay loop forwards each trigger from ``POST /alerts/detect`` to ``POST /medium/alert``;
the operator's free-text questions go to ``POST /medium/ask``. The Medium fetches every number
from the MCP tools first, then lets the LLM (if one is configured) compose the text; otherwise,
or when the LLM is slow, fails or states an uncited number, the rule-based fallback writes a
message of the same shape. ``citations`` lists the tool results behind every number in ``text``.

Contract
--------
* **Never a 500 for an LLM or tool problem.** The Medium always returns a message
  (``source = "llm"`` or ``"fallback"``); a failed tool is stated as "unavailable" in the text.
* **Non-blocking.** The handlers are ``async`` and await The Medium on its own event loop
  (:mod:`shutin_api.medium_host`), so a slow LLM or a tool computation never holds the loop that
  serves the replay routes. A call takes at most about the tool budget (10 s) plus
  ``medium.llm_timeout_s`` (4 s in ``config/app.yaml``); the fallback answers in milliseconds.
* **Errors.** Unknown stage: 404 (checked before The Medium runs). Invalid body: 422 naming the
  field (naive ``t_utc``, unknown ``kind`` or ``scenario``, a question that is empty or longer
  than :data:`~shutin_core.schemas.MEDIUM_QUESTION_MAX_CHARS` characters). Degraded stress
  config: 400. Stage data or The Medium not running yet: 503.
* **Debug headers.** ``X-Medium-Source`` (``llm`` or ``fallback``) and, on a fallback,
  ``X-Medium-Fallback-Reason`` (one of :data:`shutin_agent.medium.FallbackReason`, e.g.
  ``llm_unavailable``). They hold no question text and no numbers.

Traffic-light and slip thresholds are training / calibration settings, not regulatory limits;
the alert text says so.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, Final

from fastapi import APIRouter, HTTPException, Response

from shutin_agent.medium import MediumOutcome
from shutin_core.errors import UnknownStageError
from shutin_core.repository import StageRepository
from shutin_core.schemas import AlertTrigger, MediumMessage, MediumQuestionRequest

from shutin_api.dependencies import MediumDep, RepositoryDep
from shutin_api.errors import ERROR_RESPONSES
from shutin_api.medium_host import MediumNotRunningError

__all__ = ["MEDIUM_FALLBACK_REASON_HEADER", "MEDIUM_SOURCE_HEADER", "router"]

MEDIUM_SOURCE_HEADER: Final[str] = "X-Medium-Source"
"""Response header: ``llm`` or ``fallback`` (the message's ``source``)."""

MEDIUM_FALLBACK_REASON_HEADER: Final[str] = "X-Medium-Fallback-Reason"
"""Response header on fallback messages: why the fallback answered (e.g. ``llm_timeout``)."""

_MESSAGE_RESPONSE: Final[dict[int | str, dict[str, Any]]] = {
    200: {
        "description": "The Medium's message (never an error for an LLM or tool problem)",
        "headers": {
            MEDIUM_SOURCE_HEADER: {
                "description": "'llm' or 'fallback' (same as the body's source)",
                "schema": {"type": "string", "enum": ["llm", "fallback"]},
            },
            MEDIUM_FALLBACK_REASON_HEADER: {
                "description": "Only on fallback messages: why the rule-based fallback answered "
                "(llm_unavailable, tools_unavailable, llm_timeout, llm_error, empty_reply, "
                "uncited_numbers, unavailable_not_stated)",
                "schema": {"type": "string"},
            },
        },
    }
}

router = APIRouter(prefix="/medium", tags=["medium"], responses=ERROR_RESPONSES)


def _require_stage(repo: StageRepository, stage: int) -> None:
    """404 before The Medium runs: its tools would only report the stage as unavailable."""
    loaded = repo.stages()
    if isinstance(stage, bool) or stage not in loaded:
        raise UnknownStageError(stage, available=loaded)


async def _outcome(call: Awaitable[MediumOutcome]) -> MediumOutcome:
    """Await a Medium call; a Medium that is not running (startup, shutdown) is a 503."""
    try:
        return await call
    except MediumNotRunningError:
        raise HTTPException(status_code=503, detail="The Medium is not running") from None


def _message(response: Response, outcome: MediumOutcome) -> MediumMessage:
    message = outcome.message
    response.headers[MEDIUM_SOURCE_HEADER] = message.source
    if outcome.fallback_reason is not None:
        response.headers[MEDIUM_FALLBACK_REASON_HEADER] = outcome.fallback_reason
    return message


@router.post("/alert", response_model=MediumMessage, responses=_MESSAGE_RESPONSE)
async def post_medium_alert(
    trigger: AlertTrigger, repo: RepositoryDep, medium: MediumDep, response: Response
) -> MediumMessage:
    """The Medium's alert for a trigger from ``POST /alerts/detect`` (Req. 9.1, 9.2, 9.4).

    Three lines: ``What:`` happened, ``Why:`` (numbers with their tool sources, the
    training-threshold note, a low-confidence flag when a Boot event drove the change) and
    ``Action:`` (advisory). Severity: a red light is ``critical``; yellow and slip-threshold
    alerts are ``warning``; a return to green is ``info``.
    """
    _require_stage(repo, trigger.stage)
    return _message(response, await _outcome(medium.alert(trigger)))


@router.post("/ask", response_model=MediumMessage, responses=_MESSAGE_RESPONSE)
async def post_medium_ask(
    req: MediumQuestionRequest, repo: RepositoryDep, medium: MediumDep, response: Response
) -> MediumMessage:
    """The Medium's answer to an operator question at a replay instant (Req. 9.1, 9.3, 9.4).

    Answered from the MCP tools (replay state, seismicity, fault planes, slip on a named plane
    at a given pressure), or declined plainly when the data cannot answer it. Severity ``info``.
    """
    _require_stage(repo, req.stage)
    return _message(response, await _outcome(medium.ask(req)))
