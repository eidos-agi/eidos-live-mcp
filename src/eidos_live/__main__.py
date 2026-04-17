"""Entrypoint for running the eidos-live MCP server over stdio."""

from __future__ import annotations

from .server import mcp


def main() -> None:
    """Run the FastMCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
