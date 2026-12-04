"""Run The Medium and the in-process MCP server on their own event loop (Requirement 9.4).

Why a separate event loop
-------------------------
FastMCP runs synchronous tool functions directly on the event loop that serves the MCP session,
and every in-memory session handshake is Python work on that loop too. If The Medium ran on the
API's event loop, each tool call (tens of milliseconds of ``shutin_core`` work and MCP framing)
would hold the loop that accepts and dispatches every other request, including the replay's
``GET /replay/state`` polls. :class:`MediumHost` therefore owns a daemon thread with its own
asyncio loop. The ``/medium`` route handlers are ``async`` and only await a future bridged from
that loop (``asyncio.run_coroutine_threadsafe`` + ``asyncio.wrap_future``), so:

* a slow LLM (an ``await`` on the Medium's loop) costs the API loop nothing;
* tool computations block only the Medium's loop: concurrent Medium calls may wait on each
  other, never on the REST routes, which run in FastAPI's worker threads;
* the Medium's own bounds still apply: ``tool_budget_s`` for the tool calls and ``timeout_s``
  (``medium.llm_timeout_s``) for the LLM, after which the rule-based fallback answers.

The tool work still shares the GIL with the worker threads, so a REST request can wait a few
interpreter switch intervals (5 ms each by default) while a tool computes. It never waits for the
LLM.

The Medium reaches the tools through :class:`~shutin_agent.tools.McpToolClient` with per-call
in-memory sessions (no shared session to keep alive or recover), against the same
:class:`~mcp.server.fastmcp.FastMCP` instance and the same loaded
:class:`~shutin_core.repository.StageRepository` as the REST routes.

Lifecycle
---------
``create_app``'s lifespan builds one host after the stage repository loads
(:meth:`MediumHost.build`), calls :meth:`MediumHost.start`, and calls :meth:`MediumHost.close`
at shutdown. ``close`` cancels the Medium calls still running, stops the loop and joins the
thread. A call made before ``start`` or after ``close`` raises :class:`MediumNotRunningError`,
which the routes answer with a 503.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Coroutine, Sequence
from datetime import datetime
from typing import Any, Final, TypeVar

from mcp.server.fastmcp import FastMCP

from shutin_agent.llm import LLMAdapter
from shutin_agent.medium import Medium, MediumOutcome
from shutin_agent.tools import McpToolClient
from shutin_core.repository import StageRepository
from shutin_core.schemas import (
    AlertTrigger,
    MediumQuestionRequest,
    ReportResponse,
    TimelineEntry,
)
from shutin_mcp import create_mcp_server

__all__ = ["DEFAULT_CLOSE_TIMEOUT_S", "MediumHost", "MediumNotRunningError"]

logger = logging.getLogger("shutin_api.medium")

DEFAULT_CLOSE_TIMEOUT_S: Final[float] = 5.0
"""Seconds :meth:`MediumHost.close` waits for cancelled calls and for the thread to stop."""

_START_TIMEOUT_S: Final[float] = 5.0
_THREAD_NAME: Final[str] = "shutin-medium"

_T = TypeVar("_T")


class MediumNotRunningError(RuntimeError):
    """The Medium's event loop is not running (not started yet, or shut down)."""


class MediumHost:
    """The Medium on a dedicated event loop in a daemon thread (see the module docstring).

    Args:
        medium: The orchestrator to run.
        mcp_server: The MCP server instance the Medium's tool client talks to (kept for
            ``app.state.mcp_server``; ``None`` when an injected Medium uses other tools).
        thread_name: Name of the loop thread (shows up in logs and debuggers).
    """

    def __init__(
        self,
        medium: Medium,
        *,
        mcp_server: FastMCP | None = None,
        thread_name: str = _THREAD_NAME,
    ) -> None:
        if not isinstance(medium, Medium):
            raise TypeError(f"expected a Medium, got {type(medium).__name__}")
        self._medium = medium
        self._mcp_server = mcp_server
        self._thread_name = thread_name
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._closing = False

    @classmethod
    def build(
        cls,
        repository: StageRepository,
        *,
        medium: Medium | None = None,
        llm: LLMAdapter | None = None,
    ) -> MediumHost:
        """The MCP server over ``repository`` and The Medium that uses it.

        Args:
            repository: The loaded stages, shared with the REST routes.
            medium: A ready Medium (tests); used as is. Mutually exclusive with ``llm``.
            llm: An LLM adapter (tests, e.g. a delayed ``ScriptedLLMAdapter``) for a Medium
                over the MCP server, with ``medium.llm_timeout_s`` from ``config/app.yaml``.

        Without ``medium`` or ``llm`` the adapter comes from ``medium.llm_provider``
        (:meth:`Medium.from_config <shutin_agent.medium.Medium.from_config>`); ``"none"`` means
        the rule-based fallback answers every call.

        Raises:
            ValueError: Both ``medium`` and ``llm`` were given.
        """
        if medium is not None and llm is not None:
            raise ValueError("pass either medium or llm, not both")
        server = create_mcp_server(repository)
        if medium is None:
            tool_client = McpToolClient(server)
            app_cfg = repository.app_cfg
            medium = (
                Medium.from_config(app_cfg, tool_client)
                if llm is None
                else Medium(tool_client, llm, timeout_s=app_cfg.medium.llm_timeout_s)
            )
        return cls(medium, mcp_server=server)

    # ---- Properties -----------------------------------------------------------------------------

    @property
    def medium(self) -> Medium:
        return self._medium

    @property
    def mcp_server(self) -> FastMCP | None:
        return self._mcp_server

    @property
    def running(self) -> bool:
        """True between :meth:`start` and :meth:`close`."""
        loop = self._loop
        return loop is not None and not self._closing and loop.is_running()

    # ---- Lifecycle ------------------------------------------------------------------------------

    def start(self) -> None:
        """Start the loop thread and wait until the loop runs.

        Raises:
            RuntimeError: Already started, or the loop did not come up in time.
        """
        with self._lock:
            if self._thread is not None:
                raise RuntimeError("MediumHost is already started")
            loop = asyncio.new_event_loop()
            ready = threading.Event()
            thread = threading.Thread(
                target=_serve, args=(loop, ready), name=self._thread_name, daemon=True
            )
            self._loop, self._thread = loop, thread
            thread.start()
        if not ready.wait(_START_TIMEOUT_S):
            self.close()
            raise RuntimeError("The Medium's event loop did not start")
        logger.info(
            "The Medium is running on its own event loop (thread %s, LLM %s, timeout %.1f s)",
            self._thread_name,
            type(self._medium.llm).__name__,
            self._medium.timeout_s,
        )

    def close(self, timeout_s: float = DEFAULT_CLOSE_TIMEOUT_S) -> None:
        """Cancel running calls, stop the loop and join the thread. Safe to call twice."""
        with self._lock:
            if self._closing or self._loop is None or self._thread is None:
                self._closing = True
                return
            self._closing = True
            loop, thread = self._loop, self._thread
        if loop.is_running():
            future = asyncio.run_coroutine_threadsafe(_cancel_pending(), loop)
            try:
                future.result(timeout_s)
            except Exception as exc:  # a stuck call must not stop the shutdown
                logger.warning(
                    "The Medium's calls did not stop cleanly (%s)", type(exc).__name__
                )
        try:  # queued even if the loop is not running yet, so run_forever exits at once
            loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:  # the loop is already closed
            pass
        thread.join(timeout_s)
        if thread.is_alive():
            logger.warning("The Medium's event loop thread did not stop within %.1f s", timeout_s)
        else:
            logger.info("The Medium's event loop stopped")

    # ---- Calls (from the API's event loop) ------------------------------------------------------

    async def alert(self, trigger: AlertTrigger) -> MediumOutcome:
        """:meth:`Medium.handle_alert_with_outcome` on the Medium's loop."""
        return await self._run(lambda: self._medium.handle_alert_with_outcome(trigger))

    async def ask(self, req: MediumQuestionRequest) -> MediumOutcome:
        """:meth:`Medium.handle_question_with_outcome` on the Medium's loop."""
        return await self._run(lambda: self._medium.handle_question_with_outcome(req))

    async def report(
        self,
        *,
        stage: int,
        t_start_utc: datetime,
        t_end_utc: datetime,
        timeline: Sequence[TimelineEntry],
    ) -> ReportResponse:
        """:meth:`Medium.handle_report` on the Medium's loop."""
        return await self._run(
            lambda: self._medium.handle_report(
                stage=stage, t_start_utc=t_start_utc, t_end_utc=t_end_utc, timeline=timeline
            )
        )
    async def _run(self, make: Callable[[], Coroutine[Any, Any, _T]]) -> _T:
        """Run ``make()`` on the Medium's loop and await its result from the caller's loop.

        Cancelling the caller cancels the call on the Medium's loop too.

        Raises:
            MediumNotRunningError: The loop is not running, or :meth:`close` cancelled the call.
        """
        with self._lock:  # close() cannot slip in between the check and the submission
            loop = self._loop
            if loop is None or self._closing or not loop.is_running():
                raise MediumNotRunningError("The Medium is not running")
            coro = make()
            try:
                future = asyncio.run_coroutine_threadsafe(coro, loop)
            except RuntimeError:  # the loop closed under us
                coro.close()
                raise MediumNotRunningError("The Medium is not running") from None
        try:
            return await asyncio.wrap_future(future)
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if self._closing and (task is None or task.cancelling() == 0):
                # Cancelled by close(), not by our caller: report it as "not running".
                raise MediumNotRunningError("The Medium shut down during the call") from None
            raise


def _serve(loop: asyncio.AbstractEventLoop, ready: threading.Event) -> None:
    """Thread body: run ``loop`` until :meth:`MediumHost.close` stops it, then close it."""
    asyncio.set_event_loop(loop)
    loop.call_soon(ready.set)
    try:
        loop.run_forever()
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            asyncio.set_event_loop(None)
            loop.close()


async def _cancel_pending() -> None:
    """Cancel every other task on the running loop and wait for them to finish."""
    current = asyncio.current_task()
    tasks = [task for task in asyncio.all_tasks() if task is not current]
    for task in tasks:
        task.cancel()
    if tasks:
        logger.info("cancelling %d running Medium task(s) at shutdown", len(tasks))
        await asyncio.gather(*tasks, return_exceptions=True)
