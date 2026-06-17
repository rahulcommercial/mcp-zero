#!/usr/bin/env python3
"""A read-only local-filesystem MCP server built with mcp_zero.

A realistic template for the kind of internal tool you might build at work:
let an AI list and read files under one sandboxed root directory, with no
write access and no network. Set the root with the MCP_ROOT environment
variable (defaults to the current working directory).

    MCP_ROOT=/path/to/docs python3 examples/files_server.py

Security note: every path is resolved and checked to stay inside the root, so
the AI cannot escape the sandbox with "../" or absolute paths.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcp_zero import MCPServer, MCPError

ROOT = Path(os.environ.get("MCP_ROOT", os.getcwd())).resolve()
MAX_BYTES = 200_000  # refuse to read very large files

server = MCPServer(
    "files",
    "1.0.0",
    instructions=f"Read-only access to files under {ROOT}.",
)


def _safe_path(relative: str) -> Path:
    """Resolve `relative` under ROOT, refusing anything that escapes it."""
    candidate = (ROOT / relative).resolve()
    if candidate != ROOT and ROOT not in candidate.parents:
        raise MCPError(f"Path escapes the sandbox root: {relative}")
    return candidate


@server.tool()
def list_files(subdir: str = ".") -> list:
    """List file and directory names under `subdir` (relative to the root)."""
    target = _safe_path(subdir)
    if not target.is_dir():
        raise MCPError(f"Not a directory: {subdir}")
    return sorted(
        p.name + ("/" if p.is_dir() else "") for p in target.iterdir()
    )


@server.tool()
def read_file(path: str) -> str:
    """Read and return the UTF-8 text contents of a file under the root."""
    target = _safe_path(path)
    if not target.is_file():
        raise MCPError(f"Not a file: {path}")
    if target.stat().st_size > MAX_BYTES:
        raise MCPError(f"File too large (> {MAX_BYTES} bytes): {path}")
    return target.read_text(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    server.run()
