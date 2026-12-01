"""SHUT-IN MCP server: thin MCP tools over ``shutin_core`` (tech.md, "MCP tools").

The same server instance backs The Medium inside the app and the Kiro agent at development time.
Build it with :func:`create_mcp_server`; run it over stdio with ``python -m shutin_mcp``.
"""

from shutin_mcp.server import (
    TOOL_NAMES,
    create_mcp_server,
    load_default_repository,
)

__version__ = "0.1.0"

__all__ = ["TOOL_NAMES", "__version__", "create_mcp_server", "load_default_repository"]
