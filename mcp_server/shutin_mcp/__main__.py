"""Stdio entry point: ``python -m shutin_mcp`` (or the ``shutin-mcp`` script).

Used by Kiro through ``.kiro/settings/mcp.json``. Stdout carries the MCP protocol, so logging goes
to stderr only.
"""

import logging
import sys

from shutin_mcp.server import create_mcp_server, load_default_repository


def main() -> None:
    """Load the default repository and serve the SHUT-IN tools over stdio."""
    logging.basicConfig(
        level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s"
    )
    create_mcp_server(load_default_repository()).run("stdio")


if __name__ == "__main__":
    main()
