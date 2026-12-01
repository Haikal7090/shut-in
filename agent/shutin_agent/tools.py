"""Tool access for The Medium (Requirement 9.1).

The Medium states only numbers that an MCP tool returned. This module gives the agent one way to
call those tools and turns every :class:`~shutin_core.schemas.ToolEnvelope` into the
:class:`~shutin_core.schemas.ToolCitation` that a :class:`~shutin_core.schemas.MediumMessage`
carries (``tool``, ``t_utc`` and the envelope's ``values``, copied unchanged).

* :class:`ToolClient`: the protocol the orchestrator depends on. ``call`` never raises for a tool
  failure; it returns a :class:`ToolResult` with ``ok=False`` and a short ``error``, so the caller
  can say plainly that the value is unavailable.
* :class:`McpToolClient`: calls the SHUT-IN FastMCP server in-process, over the MCP SDK's
  in-memory transport, so The Medium uses exactly the tools (and the loaded data) that Kiro sees.
* :class:`FakeToolClient`: canned results for tests.

McpToolClient lifecycle
-----------------------
* **Per-call sessions (default).** Without ``async with``, every :meth:`McpToolClient.call` and
  :meth:`McpToolClient.list_tools` opens an in-memory session to the server, runs the MCP
  handshake, sends the request and closes the session. No setup or teardown, safe from any task.
* **Shared session.** ``async with McpToolClient(server) as client:`` keeps one session open until
  the block exits; calls from any task reuse it (an MCP session multiplexes concurrent requests).
  The session runs in an anyio task group, so enter and exit the block in the **same task**, for
  example a FastAPI lifespan handler. The API (task 19.1) can host one server and one client this
  way for the life of the process.

Blocking note: FastMCP runs synchronous tool functions directly on the event loop, so a tool call
holds the loop for the duration of its ``shutin_core`` computation, with either lifecycle.

Errors: ``ToolResult.error`` is a short diagnostic (the server's tool-error message, or the
exception type for a client-side failure), truncated and with file-system paths removed. It may
contain numbers that are not tool values, so a message should say the value is unavailable rather
than quote the error text.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol, TypeAlias, runtime_checkable

import mcp.types as mcp_types
from mcp import ClientSession
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import ValidationError
from pydantic_core import to_jsonable_python

from shutin_core.schemas import ToolCitation, ToolEnvelope

__all__ = [
    "CannedResult",
    "FakeToolClient",
    "McpToolClient",
    "ToolClient",
    "ToolResult",
    "ToolSpec",
    "citation_from_envelope",
    "envelope_from_structured",
    "result_from_envelope",
]

logger = logging.getLogger(__name__)

AnyEnvelope: TypeAlias = ToolEnvelope[Any]

_MAX_ERROR_CHARS = 300
# Absolute paths: Windows drive paths (a lone drive letter, so "https://" is not one), UNC paths,
# and POSIX paths with at least two components that start at the beginning of the text or after
# whitespace, a quote, a bracket or "=".
_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s'\"]*"
    r"|\\\\[^\s'\"]+"
    r"|(?:(?<=[\s'\"(\[=])|^)/[^\s'\"/]+/[^\s'\"]*"
)


# ---- Data types -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool as listed by the server: what an LLM adapter may advertise to a provider."""

    name: str
    description: str
    input_schema: Mapping[str, Any]  # JSON Schema of the arguments


@dataclass(frozen=True, slots=True)
class ToolResult:
    """The outcome of one tool call.

    ``ok`` is True exactly when ``envelope`` and ``citation`` are set and ``error`` is None.
    ``citation`` is the envelope's ``tool``, ``t_utc`` and ``values``; ``args`` are the arguments
    the call was made with (as given by the caller, before JSON conversion).
    """

    tool: str
    ok: bool
    envelope: AnyEnvelope | None = None
    citation: ToolCitation | None = None
    error: str | None = None
    args: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        complete = self.envelope is not None and self.citation is not None
        if self.ok and (not complete or self.error is not None):
            raise ValueError("an ok ToolResult needs an envelope and a citation and no error")
        if not self.ok and (
            self.envelope is not None or self.citation is not None or not self.error
        ):
            raise ValueError("a failed ToolResult needs an error and no envelope or citation")

    @classmethod
    def failure(cls, tool: str, error: str, args: Mapping[str, Any] | None = None) -> ToolResult:
        """A failed call: the value is unavailable, ``error`` says why (sanitised, truncated)."""
        return cls(
            tool=tool,
            ok=False,
            error=_safe_error(error) or f"{tool} failed",
            args=dict(args or {}),
        )

    @property
    def values(self) -> Mapping[str, float]:
        """The citable numbers of the result (empty when the call failed)."""
        return self.envelope.values if self.envelope is not None else {}

    @property
    def sources(self) -> Mapping[str, str]:
        """Where the numbers came from (empty when the call failed)."""
        return self.envelope.sources if self.envelope is not None else {}


# ---- Envelope conversion --------------------------------------------------------------------------


def envelope_from_structured(data: Mapping[str, Any]) -> AnyEnvelope:
    """Validate a tool's structured output as a :class:`ToolEnvelope`.

    Accepts the envelope object itself or the SDK's ``{"result": <envelope>}`` wrapping.

    Raises:
        pydantic.ValidationError: ``data`` is not an envelope (or a naive ``t_utc``).
    """
    if "tool" not in data and set(data) == {"result"} and isinstance(data["result"], Mapping):
        data = data["result"]
    return ToolEnvelope[Any].model_validate(data)


def citation_from_envelope(envelope: AnyEnvelope) -> ToolCitation:
    """The citation for an envelope: its tool name, ``t_utc`` and ``values`` (copied unchanged)."""
    return ToolCitation(tool=envelope.tool, t_utc=envelope.t_utc, values=dict(envelope.values))


def result_from_envelope(
    tool: str, envelope: AnyEnvelope | Mapping[str, Any], args: Mapping[str, Any] | None = None
) -> ToolResult:
    """Turn a tool's envelope (model or plain mapping) into a :class:`ToolResult`.

    Never raises: an invalid envelope, or one that names a different tool than the one called,
    gives a failed result.
    """
    arguments = dict(args or {})
    if not isinstance(envelope, ToolEnvelope):
        try:
            envelope = envelope_from_structured(envelope)
        except (ValidationError, TypeError, ValueError):
            return ToolResult.failure(
                tool, f"{tool} returned a result that is not a tool envelope", arguments
            )
    if envelope.tool != tool:
        return ToolResult.failure(
            tool, f"{tool} returned an envelope for a different tool ({envelope.tool})", arguments
        )
    return ToolResult(
        tool=tool,
        ok=True,
        envelope=envelope,
        citation=citation_from_envelope(envelope),
        args=arguments,
    )


# ---- Protocol -------------------------------------------------------------------------------------


@runtime_checkable
class ToolClient(Protocol):
    """How The Medium reaches the tools. Implementations never raise for a tool failure."""

    async def call(self, tool: str, args: Mapping[str, Any] | None = None) -> ToolResult:
        """Call ``tool`` with ``args``; a failure comes back as ``ToolResult(ok=False)``."""
        ...

    async def list_tools(self) -> list[ToolSpec]:
        """The tools the client can call (empty if they cannot be listed)."""
        ...


# ---- MCP-backed client ----------------------------------------------------------------------------


class McpToolClient:
    """:class:`ToolClient` over a FastMCP server in the same process (see the module docstring).

    Args:
        server: The FastMCP server, e.g. ``shutin_mcp.create_mcp_server(repository)``.
        call_timeout_s: Per-request read timeout of the MCP session; ``None`` waits indefinitely.
            A synchronous tool cannot be interrupted while it runs, so this guards against a hung
            session rather than a slow computation.
    """

    def __init__(self, server: FastMCP, *, call_timeout_s: float | None = 30.0) -> None:
        if call_timeout_s is not None and not call_timeout_s > 0:
            raise ValueError("call_timeout_s must be positive or None")
        self._server = server
        self._timeout = None if call_timeout_s is None else timedelta(seconds=call_timeout_s)
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._specs: tuple[ToolSpec, ...] | None = None

    async def __aenter__(self) -> McpToolClient:
        if self._stack is not None:
            raise RuntimeError("McpToolClient session is already open")
        stack = AsyncExitStack()
        try:
            self._session = await stack.enter_async_context(self._connect())
        except BaseException:
            self._session = None
            await stack.aclose()
            raise
        self._stack = stack
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        stack, self._stack, self._session = self._stack, None, None
        if stack is not None:
            await stack.aclose()

    @property
    def has_shared_session(self) -> bool:
        """True inside ``async with``: calls reuse one session."""
        return self._session is not None

    def _connect(self) -> Any:
        return create_connected_server_and_client_session(
            self._server, read_timeout_seconds=self._timeout
        )

    @asynccontextmanager
    async def _session_for_request(self) -> AsyncIterator[ClientSession]:
        if self._session is not None:
            yield self._session
            return
        async with self._connect() as session:
            yield session

    async def call(self, tool: str, args: Mapping[str, Any] | None = None) -> ToolResult:
        """Call one MCP tool; never raises for a tool or transport failure (cancellation passes)."""
        arguments = dict(args or {})
        try:
            payload = to_jsonable_python(arguments)
        except Exception:  # report, never raise
            return ToolResult.failure(
                tool, f"{tool}: arguments are not JSON-serialisable", arguments
            )
        try:
            async with self._session_for_request() as session:
                raw = await session.call_tool(tool, payload)
        except Exception as exc:  # CancelledError is not an Exception, so it still propagates
            leaf = _leaf_exception(exc)
            logger.warning("MCP tool %s failed: %s: %s", tool, type(leaf).__name__, leaf)
            return ToolResult.failure(
                tool, f"{tool} call failed ({type(leaf).__name__})", arguments
            )
        return _result_from_call(tool, raw, arguments)

    async def list_tools(self) -> list[ToolSpec]:
        """The server's tools, cached after the first successful listing; ``[]`` on failure."""
        if self._specs is None:
            try:
                specs = await self._fetch_specs()
            except Exception as exc:  # an empty list is a safe answer
                leaf = _leaf_exception(exc)
                logger.warning("MCP list_tools failed: %s: %s", type(leaf).__name__, leaf)
                return []
            self._specs = specs
        return list(self._specs)

    async def _fetch_specs(self) -> tuple[ToolSpec, ...]:
        specs: list[ToolSpec] = []
        async with self._session_for_request() as session:
            cursor: str | None = None
            while True:
                params = None if cursor is None else mcp_types.PaginatedRequestParams(cursor=cursor)
                listed = await session.list_tools(params=params)
                specs.extend(
                    ToolSpec(
                        name=t.name,
                        description=t.description or t.title or t.name,
                        input_schema=dict(t.inputSchema),
                    )
                    for t in listed.tools
                )
                cursor = listed.nextCursor
                if not cursor:
                    break
        return tuple(specs)


def _result_from_call(
    tool: str, raw: mcp_types.CallToolResult, args: Mapping[str, Any]
) -> ToolResult:
    if raw.isError:
        return ToolResult.failure(tool, _text_of(raw) or f"{tool} returned an error", args)
    data: Any = raw.structuredContent
    if data is None:  # older servers: the envelope as JSON text
        try:
            data = json.loads(_text_of(raw))
        except ValueError:
            data = None
    if not isinstance(data, Mapping):
        return ToolResult.failure(tool, f"{tool} returned no structured result", args)
    return result_from_envelope(tool, data, args)


def _text_of(raw: mcp_types.CallToolResult) -> str:
    return " ".join(
        block.text.strip() for block in raw.content if isinstance(block, mcp_types.TextContent)
    ).strip()


def _leaf_exception(exc: BaseException) -> BaseException:
    """The single exception inside (nested) one-member exception groups, else ``exc``."""
    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        exc = exc.exceptions[0]
    return exc


def _safe_error(text: str) -> str:
    """One short line with file-system paths removed (error bodies never carry paths)."""
    line = " ".join(str(text).split())
    line = _PATH_RE.sub("<path>", line)
    if len(line) > _MAX_ERROR_CHARS:
        line = line[: _MAX_ERROR_CHARS - 1].rstrip() + "…"
    return line


# ---- Fake client for tests ------------------------------------------------------------------------

CannedResult: TypeAlias = (
    AnyEnvelope
    | Mapping[str, Any]
    | ToolResult
    | Exception
    | Callable[[Mapping[str, Any]], "AnyEnvelope | Mapping[str, Any] | ToolResult"]
)
"""A canned answer: an envelope (model or mapping), a ready :class:`ToolResult`, an exception to
report as a failure, or a callable that receives the call's arguments and returns one of those."""


class FakeToolClient:
    """:class:`ToolClient` with canned results, for tests (no server, no data).

    Calls are recorded in :attr:`calls` as ``(tool, args)``. A tool without a canned result, an
    exception (canned or raised by a callable) and an invalid envelope all give ``ok=False``.

    Args:
        results: Tool name -> :data:`CannedResult`.
        specs: What :meth:`list_tools` returns; default one minimal spec per canned tool.
    """

    def __init__(
        self,
        results: Mapping[str, CannedResult],
        *,
        specs: Sequence[ToolSpec] | None = None,
    ) -> None:
        self._results = dict(results)
        self._specs = (
            tuple(specs)
            if specs is not None
            else tuple(
                ToolSpec(name=name, description=f"fake {name}", input_schema={"type": "object"})
                for name in self._results
            )
        )
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, tool: str, args: Mapping[str, Any] | None = None) -> ToolResult:
        arguments = dict(args or {})
        self.calls.append((tool, arguments))
        if tool not in self._results:
            return ToolResult.failure(tool, f"unknown tool: {tool}", arguments)
        canned = self._results[tool]
        try:
            if callable(canned) and not isinstance(canned, (ToolEnvelope, ToolResult)):
                canned = canned(arguments)
            if isinstance(canned, Exception):
                raise canned
        except Exception as exc:  # a canned failure is reported, never raised
            return ToolResult.failure(tool, str(exc) or type(exc).__name__, arguments)
        if isinstance(canned, ToolResult):
            return canned
        return result_from_envelope(tool, canned, arguments)

    async def list_tools(self) -> list[ToolSpec]:
        return list(self._specs)
