"""LLM adapters for The Medium (Requirements 9.1, 9.3, 9.4).

The LLM only composes text from tool results it is given; it never produces physics numbers. The
provider is not decided yet, so the default adapter is :class:`UnavailableLLMAdapter`, which fails
at once and lets the rule-based fallback post the message (Requirement 9.4).

* :class:`LLMAdapter`: ``async complete(prompt, tools, timeout_s) -> LLMResult``. ``prompt`` is
  self-contained (it starts with :data:`shutin_agent.prompt.SYSTEM_PROMPT`; see
  :func:`shutin_agent.prompt.build_prompt`). ``timeout_s`` is the budget the caller will enforce;
  adapters may pass it to their client but need not, because the orchestrator wraps every call in
  ``asyncio.wait_for``. Adapters raise on failure (:class:`LLMError` or any exception); the
  orchestrator turns every failure into the fallback.
* :class:`UnavailableLLMAdapter`: raises :class:`LLMUnavailableError` immediately.
* :class:`ScriptedLLMAdapter`: fixed replies, an optional delay and an optional error, for tests and
  demos.
* :func:`select_llm_adapter`: picks the adapter named by ``medium.llm_provider`` in
  ``config/app.yaml``; it never raises.

Adding a provider (extension point)
-----------------------------------
Write a class with an async ``complete`` that sends ``prompt`` (and, if the provider supports tool
schemas, ``tools``) and returns ``LLMResult(text=..., raw=<provider response>)``. Read credentials
from the environment inside its factory, never from config or code. Register the factory under
its ``llm_provider`` name in :data:`DEFAULT_LLM_FACTORIES`, or pass
``factories={**DEFAULT_LLM_FACTORIES, "name": factory}`` to :func:`select_llm_adapter`. A factory
that raises (for example a missing API key) degrades to :class:`UnavailableLLMAdapter`.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol, TypeAlias, runtime_checkable

from shutin_core.schemas import AppConfig

from shutin_agent.tools import ToolSpec

__all__ = [
    "DEFAULT_LLM_FACTORIES",
    "LLMAdapter",
    "LLMError",
    "LLMFactory",
    "LLMResult",
    "LLMUnavailableError",
    "ScriptedLLMAdapter",
    "ScriptedReply",
    "UnavailableLLMAdapter",
    "select_llm_adapter",
]

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """An LLM adapter could not produce a reply."""


class LLMUnavailableError(LLMError):
    """No LLM is available (none configured, unknown provider, or scripted replies used up)."""


@dataclass(frozen=True, slots=True)
class LLMResult:
    """An LLM reply.

    ``cited_tools`` lists tool names the model says it used, when the provider reports them; the
    orchestrator still builds citations from the tool results and checks every number itself.
    ``raw`` is the provider response, for logs and debugging only.
    """

    text: str
    cited_tools: tuple[str, ...] = ()
    raw: Any = None


@runtime_checkable
class LLMAdapter(Protocol):
    """Composes a message from a self-contained prompt. Raises on any failure."""

    async def complete(
        self, prompt: str, tools: Sequence[ToolSpec], timeout_s: float
    ) -> LLMResult:
        """Return the model's reply to ``prompt``. ``tools`` are the specs the model may see."""
        ...


class UnavailableLLMAdapter:
    """The default while no provider is chosen: every call raises :class:`LLMUnavailableError`."""

    def __init__(
        self, reason: str = "no LLM provider is configured (medium.llm_provider is 'none')"
    ) -> None:
        self.reason = reason

    async def complete(
        self, prompt: str, tools: Sequence[ToolSpec], timeout_s: float
    ) -> LLMResult:
        raise LLMUnavailableError(self.reason)


ScriptedReply: TypeAlias = str | LLMResult
"""A scripted reply: plain text or a full :class:`LLMResult`."""

ReplyFunction: TypeAlias = Callable[[str, Sequence[ToolSpec]], ScriptedReply]


class ScriptedLLMAdapter:
    """Fixed replies for tests and demos; ignores ``timeout_s`` (the caller enforces it).

    Each call records the prompt in :attr:`prompts`, sleeps ``delay_s`` with ``asyncio.sleep`` (so
    ``asyncio.wait_for`` can cancel it), raises ``error`` if one is set, and otherwise returns the
    next reply. With a list of replies, a call after the last one raises
    :class:`LLMUnavailableError`; with a function, the function is called with
    ``(prompt, tools)`` every time.

    Args:
        replies: The replies in order (a single string counts as one reply), or a function.
        delay_s: Seconds to wait before replying (finite, >= 0).
        error: Exception to raise after the delay instead of replying.
    """

    def __init__(
        self,
        replies: Sequence[ScriptedReply] | ReplyFunction = (),
        *,
        delay_s: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        if not (math.isfinite(delay_s) and delay_s >= 0.0):
            raise ValueError("delay_s must be a finite number >= 0")
        self.delay_s = float(delay_s)
        self.error = error
        self._function: ReplyFunction | None = None
        self._replies: tuple[ScriptedReply, ...] = ()
        if callable(replies):
            self._function = replies
        elif isinstance(replies, (str, LLMResult)):
            self._replies = (replies,)
        else:
            self._replies = tuple(replies)
        self._next = 0
        self.prompts: list[str] = []

    async def complete(
        self, prompt: str, tools: Sequence[ToolSpec], timeout_s: float
    ) -> LLMResult:
        self.prompts.append(prompt)
        await asyncio.sleep(self.delay_s)
        if self.error is not None:
            raise self.error
        if self._function is not None:
            reply = self._function(prompt, tools)
        elif self._next < len(self._replies):
            reply = self._replies[self._next]
            self._next += 1
        else:
            raise LLMUnavailableError("scripted replies exhausted")
        return reply if isinstance(reply, LLMResult) else LLMResult(text=reply, raw=reply)


# ---- Selection from config ------------------------------------------------------------------------

LLMFactory: TypeAlias = Callable[[AppConfig], LLMAdapter]
"""Builds an adapter from the app config (credentials come from the environment)."""


def _no_provider(app_cfg: AppConfig) -> LLMAdapter:
    return UnavailableLLMAdapter()


DEFAULT_LLM_FACTORIES: Mapping[str, LLMFactory] = MappingProxyType({"none": _no_provider})
"""``medium.llm_provider`` name -> adapter factory. Provider adapters are added here once chosen."""


def select_llm_adapter(
    app_cfg: AppConfig, *, factories: Mapping[str, LLMFactory] | None = None
) -> LLMAdapter:
    """The adapter for ``app_cfg.medium.llm_provider`` (case-insensitive). Never raises.

    ``"none"`` (or an empty name) gives :class:`UnavailableLLMAdapter`. An unknown name, or a
    factory that raises, also gives :class:`UnavailableLLMAdapter` and logs a warning, so a config
    mistake degrades to the rule-based fallback instead of stopping the app.

    Args:
        app_cfg: Loaded ``config/app.yaml``.
        factories: Provider name (lower case) -> factory; default :data:`DEFAULT_LLM_FACTORIES`.
    """
    table = DEFAULT_LLM_FACTORIES if factories is None else factories
    provider = app_cfg.medium.llm_provider.strip().lower() or "none"
    factory = table.get(provider)
    if factory is None:
        if provider == "none":
            return UnavailableLLMAdapter()
        logger.warning(
            "unknown medium.llm_provider %r; The Medium will use the rule-based fallback", provider
        )
        return UnavailableLLMAdapter(reason=f"unknown LLM provider {provider!r}")
    try:
        return factory(app_cfg)
    except Exception as exc:  # a broken provider must not stop the app
        logger.warning(
            "LLM provider %r could not be created (%s); The Medium will use the rule-based "
            "fallback",
            provider,
            type(exc).__name__,
        )
        return UnavailableLLMAdapter(reason=f"LLM provider {provider!r} could not be created")
