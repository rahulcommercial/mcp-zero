#!/usr/bin/env python3
"""A small calculator MCP server built with mcp_zero.

Demonstrates numeric tools, optional parameters, and raising MCPError to return
a clean error to the client.

    python3 examples/calculator_server.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcp_zero import MCPServer, MCPError

server = MCPServer("calculator", "1.0.0", instructions="A basic arithmetic server.")


@server.tool()
def add(a: float, b: float) -> float:
    """Add two numbers."""
    return a + b


@server.tool()
def divide(a: float, b: float) -> float:
    """Divide a by b. Errors if b is zero."""
    if b == 0:
        raise MCPError("Cannot divide by zero")
    return a / b


@server.tool()
def stats(numbers: list) -> dict:
    """Return count, sum, min, max, and mean of a list of numbers."""
    if not numbers:
        raise MCPError("Provide at least one number")
    total = sum(numbers)
    return {
        "count": len(numbers),
        "sum": total,
        "min": min(numbers),
        "max": max(numbers),
        "mean": total / len(numbers),
    }


if __name__ == "__main__":
    server.run()
