#!/usr/bin/env python3
"""Minimal mcp_zero example: a server with a single echo tool.

Run it directly to serve over stdio:

    python3 examples/echo_server.py

Or wire it into an MCP client (e.g. Claude Desktop / Claude Code) by pointing
the client at this file as the server command.
"""

import os
import sys

# Make ``mcp_zero`` importable when run from anywhere in the repo.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcp_zero import MCPServer

server = MCPServer("echo-server", "1.0.0")


@server.tool()
def echo(text: str) -> str:
    """Return the text exactly as it was received."""
    return text


@server.tool()
def shout(text: str, repeat: int = 1) -> str:
    """Uppercase the text and repeat it `repeat` times."""
    return " ".join([text.upper()] * repeat)


if __name__ == "__main__":
    server.run()
