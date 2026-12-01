"""Unit tests for :mod:`shutin_agent.tools` (Requirement 9.1).

The MCP client is exercised against a small in-test FastMCP server, so no data slices are needed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from mcp.server.fastmcp import FastMCP

from shutin_core.schemas import ToolEnvelope, UtcDatetime

from shutin_agent.tools import FakeToolClient, McpToolClient, ToolClient, ToolResult

T_UTC = datetime(2022, 4, 21, 15, 51, 17, tzinfo=UTC)


def _envelope(tool: str, t_utc: datetime = T_UTC) -> ToolEnvelope[dict[str, Any]]:
    return ToolEnvelope[dict[str, Any]](
        tool=tool,
        t_utc=t_utc,
        result={"level": "yellow", "p_treat_psi": 6817.0},
        sources={"p_treat_psi": "GDR 1379 .FPA Stage 3"},
        values={"p_treat_psi": 6817.0, "window_mw_max": 0.62},
    )


@pytest.fixture
def server() -> FastMCP:
    mcp = FastMCP(name="test-shutin")

    @mcp.tool(name="get_replay_state", structured_output=True)
    def get_replay_state(
        t_utc: UtcDatetime, stage: int | None = None
    ) -> ToolEnvelope[dict[str, Any]]:
        """Replay state (test double)."""
        return _envelope("get_replay_state", t_utc)

    @mcp.tool(name="assess_slip", structured_output=True)
    def assess_slip(plane_id: str, p_bh_psi: float) -> ToolEnvelope[dict[str, Any]]:
        """Always fails like an unknown plane."""
        raise ValueError(f"plane {plane_id!r} is not fitted for stage 3")

    return mcp


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_mcp_call_turns_the_envelope_into_a_citation(server: FastMCP) -> None:
    client = McpToolClient(server)
    assert isinstance(client, ToolClient)

    result = await client.call("get_replay_state", {"t_utc": T_UTC, "stage": 3})

    assert result.ok and result.error is None
    assert result.citation is not None
    assert result.citation.tool == "get_replay_state"
    assert result.citation.t_utc == T_UTC
    assert result.citation.values == {"p_treat_psi": 6817.0, "window_mw_max": 0.62}
    assert result.sources == {"p_treat_psi": "GDR 1379 .FPA Stage 3"}
    assert result.args == {"t_utc": T_UTC, "stage": 3}


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_mcp_tool_errors_come_back_as_failed_results(server: FastMCP) -> None:
    client = McpToolClient(server)

    failed = await client.call("assess_slip", {"plane_id": "Fault-9", "p_bh_psi": 7000.0})
    unknown = await client.call("no_such_tool", {})
    naive = await client.call("get_replay_state", {"t_utc": "2022-04-21T15:51:17"})

    for result in (failed, unknown, naive):
        assert not result.ok
        assert result.envelope is None and result.citation is None
        assert result.error
    assert "Fault-9" in (failed.error or "")


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_shared_session_lists_tools_and_calls(server: FastMCP) -> None:
    async with McpToolClient(server) as client:
        assert client.has_shared_session
        specs = await client.list_tools()
        first = await client.call("get_replay_state", {"t_utc": "2022-04-21T15:51:17Z"})
        second = await client.call("get_replay_state", {"t_utc": "2022-04-21T15:51:18Z"})
    assert not client.has_shared_session

    assert {s.name for s in specs} == {"get_replay_state", "assess_slip"}
    replay = next(s for s in specs if s.name == "get_replay_state")
    assert "t_utc" in replay.input_schema["properties"]
    assert first.ok and second.ok


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_fake_client_returns_canned_results_and_failures() -> None:
    client = FakeToolClient(
        {
            "get_replay_state": _envelope("get_replay_state"),
            "get_fault_planes": _envelope("get_replay_state"),  # wrong tool name in the envelope
            "assess_slip": RuntimeError("slip unavailable"),
            "get_seismicity": lambda args: _envelope("get_seismicity"),
        }
    )

    ok = await client.call("get_replay_state", {"stage": 3})
    mismatched = await client.call("get_fault_planes", {"stage": 3})
    raised = await client.call("assess_slip", {})
    from_callable = await client.call("get_seismicity", {})
    missing = await client.call("forecast_seismicity", {})

    assert ok.ok and ok.citation is not None and ok.citation.values["p_treat_psi"] == 6817.0
    assert from_callable.ok
    assert not mismatched.ok and not raised.ok and not missing.ok
    assert raised.error == "slip unavailable"
    assert [name for name, _ in client.calls][:2] == ["get_replay_state", "get_fault_planes"]
    assert {s.name for s in await client.list_tools()} >= {"get_replay_state", "assess_slip"}


def test_failure_errors_are_short_and_carry_no_paths() -> None:
    result = ToolResult.failure(
        "get_replay_state",
        "cannot read D:\\data\\processed\\stage3\\events.parquet or /srv/app/data/x.json "
        + "x" * 500,
    )
    assert result.error is not None
    assert "D:\\" not in result.error and "/srv/" not in result.error
    assert "<path>" in result.error
    assert len(result.error) <= 300
    with pytest.raises(ValueError):
        ToolResult(tool="get_replay_state", ok=True)
