"""
mcp_zero — a zero-dependency Model Context Protocol (MCP) server framework.

Pure Python standard library only. No pip installs, no third-party packages,
no network egress required. Drop this single file into any project and build an
MCP server that Claude Desktop, Claude Code, or any MCP client can talk to.

Why this exists
---------------
Most MCP frameworks (FastMCP, the official SDK, mcp-use, ...) require installing
packages from PyPI and a build toolchain. In a locked-down corporate
environment that is often impossible. ``mcp_zero`` needs nothing but Python 3.9+
and its standard library, so it can be copied into an air-gapped machine and run
as-is.

What it gives you
-----------------
  * Correct JSON-RPC 2.0 + MCP handshake over **stdio** (the transport Claude
    Desktop / Claude Code use) and a simple **Streamable HTTP** transport.
  * Tools are plain Python functions. Their JSON Schema is inferred from type
    hints and the docstring becomes the tool description.
  * Single file, ~400 lines, easy to read and audit.

Quick start
-----------
    from mcp_zero import MCPServer

    server = MCPServer("my-server", "1.0.0")

    @server.tool()
    def add(a: float, b: float) -> float:
        '''Add two numbers and return the sum.'''
        return a + b

    if __name__ == "__main__":
        server.run()            # stdio transport (default)
        # server.run_http()     # Streamable HTTP on 127.0.0.1:8000

Then point a client at it (e.g. Claude Desktop config):

    {
      "mcpServers": {
        "my-server": { "command": "python3", "args": ["/abs/path/server.py"] }
      }
    }
"""

from __future__ import annotations

import inspect
import json
import sys
import typing

# The MCP revision this server defaults to when a client does not request one.
# The server echoes back whatever version the client asks for during the
# initialize handshake, so it stays compatible across revisions.
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

# JSON-RPC 2.0 error codes (see https://www.jsonrpc.org/specification).
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


_PY_TO_JSON = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def _type_to_schema(annotation) -> dict:
    """Best-effort conversion of a Python type hint to a JSON Schema fragment."""
    if annotation is inspect.Parameter.empty or annotation is typing.Any:
        return {}
    if annotation in _PY_TO_JSON:
        return {"type": _PY_TO_JSON[annotation]}

    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    if origin in (list, typing.List):  # type: ignore[attr-defined]
        item = _type_to_schema(args[0]) if args else {}
        return {"type": "array", "items": item}
    if origin in (dict, typing.Dict):  # type: ignore[attr-defined]
        return {"type": "object"}
    if origin is typing.Union:
        # Optional[X] == Union[X, None]: unwrap to the non-None member.
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1:
            return _type_to_schema(non_none[0])
    return {}


def _build_input_schema(func) -> dict:
    """Derive a JSON Schema ``object`` for a tool function's parameters."""
    sig = inspect.signature(func)
    properties: dict = {}
    required: list = []
    for name, param in sig.parameters.items():
        if name == "self" or param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        properties[name] = _type_to_schema(param.annotation)
        if param.default is inspect.Parameter.empty:
            required.append(name)
    schema: dict = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


class _Tool:
    __slots__ = ("name", "description", "input_schema", "func")

    def __init__(self, name, description, input_schema, func):
        self.name = name
        self.description = description
        self.input_schema = input_schema
        self.func = func

    def definition(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class MCPError(Exception):
    """Raise inside a tool to return a structured JSON-RPC error to the client."""

    def __init__(self, message, code=INTERNAL_ERROR, data=None):
        super().__init__(message)
        self.code = code
        self.data = data


class MCPServer:
    """A minimal, dependency-free MCP server.

    Register tools with the :meth:`tool` decorator, then call :meth:`run` for
    stdio or :meth:`run_http` for Streamable HTTP.
    """

    def __init__(self, name: str, version: str = "0.1.0", instructions: str = ""):
        self.name = name
        self.version = version
        self.instructions = instructions
        self._tools: dict[str, _Tool] = {}

    # ------------------------------------------------------------------ tools

    def tool(self, name: str | None = None, description: str | None = None):
        """Decorator that registers a function as an MCP tool.

        The tool name defaults to the function name, the description to the
        function's docstring, and the input schema is inferred from type hints.
        """

        def decorator(func):
            tool_name = name or func.__name__
            tool_desc = description or (inspect.getdoc(func) or "").strip()
            schema = _build_input_schema(func)
            self._tools[tool_name] = _Tool(tool_name, tool_desc, schema, func)
            return func

        return decorator

    def add_tool(self, func, name=None, description=None, input_schema=None):
        """Register a tool imperatively (useful when not using the decorator)."""
        tool_name = name or func.__name__
        tool_desc = description or (inspect.getdoc(func) or "").strip()
        schema = input_schema or _build_input_schema(func)
        self._tools[tool_name] = _Tool(tool_name, tool_desc, schema, func)
        return func

    # -------------------------------------------------------------- dispatch

    def _handle_message(self, msg):
        """Route one parsed JSON-RPC message. Returns a response dict or None.

        Notifications (no ``id``) and a list of messages are both handled.
        """
        if isinstance(msg, list):
            responses = [r for r in (self._handle_message(m) for m in msg) if r]
            return responses or None

        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return self._error(None, INVALID_REQUEST, "Invalid JSON-RPC request")

        method = msg.get("method")
        msg_id = msg.get("id")
        is_notification = "id" not in msg

        try:
            result = self._dispatch(method, msg.get("params") or {})
        except MCPError as exc:
            return None if is_notification else self._error(
                msg_id, exc.code, str(exc), exc.data
            )
        except Exception as exc:  # noqa: BLE001 - surface as JSON-RPC error
            self._log(f"error handling {method!r}: {exc!r}")
            return None if is_notification else self._error(
                msg_id, INTERNAL_ERROR, f"Internal error: {exc}"
            )

        if is_notification:
            return None
        if result is _NO_RESULT:
            return self._error(msg_id, METHOD_NOT_FOUND, f"Method not found: {method}")
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _dispatch(self, method, params):
        if method == "initialize":
            return self._on_initialize(params)
        if method == "ping":
            return {}
        if method in ("notifications/initialized", "notifications/cancelled"):
            return {}  # acknowledged; ignored for notifications
        if method == "tools/list":
            return {"tools": [t.definition() for t in self._tools.values()]}
        if method == "tools/call":
            return self._on_tools_call(params)
        return _NO_RESULT

    def _on_initialize(self, params):
        requested = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
        result = {
            "protocolVersion": requested,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": self.name, "version": self.version},
        }
        if self.instructions:
            result["instructions"] = self.instructions
        return result

    def _on_tools_call(self, params):
        name = params.get("name")
        arguments = params.get("arguments") or {}
        tool = self._tools.get(name)
        if tool is None:
            raise MCPError(f"Unknown tool: {name}", INVALID_PARAMS)
        if not isinstance(arguments, dict):
            raise MCPError("'arguments' must be an object", INVALID_PARAMS)
        try:
            value = tool.func(**arguments)
        except MCPError:
            raise
        except TypeError as exc:
            raise MCPError(f"Invalid arguments for {name}: {exc}", INVALID_PARAMS)
        except Exception as exc:  # noqa: BLE001 - report as tool error, not crash
            return {
                "content": [{"type": "text", "text": f"Error: {exc}"}],
                "isError": True,
            }
        return _wrap_tool_result(value)

    # -------------------------------------------------------------- helpers

    @staticmethod
    def _error(msg_id, code, message, data=None):
        err = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": msg_id, "error": err}

    @staticmethod
    def _log(message):
        # stdout is reserved for JSON-RPC; all logging goes to stderr.
        print(f"[mcp_zero] {message}", file=sys.stderr, flush=True)

    # ------------------------------------------------------------ transports

    def run(self):
        """Serve over stdio using newline-delimited JSON-RPC (the MCP default)."""
        self._log(f"{self.name} v{self.version} serving on stdio")
        out = sys.stdout.buffer
        for raw in sys.stdin.buffer:
            line = raw.decode("utf-8").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self._write(out, self._error(None, PARSE_ERROR, "Parse error"))
                continue
            response = self._handle_message(msg)
            if response is not None:
                self._write(out, response)

    @staticmethod
    def _write(out, payload):
        out.write((json.dumps(payload) + "\n").encode("utf-8"))
        out.flush()

    def run_http(self, host: str = "127.0.0.1", port: int = 8000):
        """Serve a simplified MCP Streamable HTTP endpoint at ``/`` (POST).

        Clients POST a JSON-RPC message; the server replies with a single
        ``application/json`` response, or ``202 Accepted`` for notifications.
        Uses only ``http.server`` from the standard library.
        """
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # route access logs to stderr
                server._log("http " + (fmt % args))

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8") if length else ""
                try:
                    msg = json.loads(body)
                except json.JSONDecodeError:
                    return self._send_json(
                        server._error(None, PARSE_ERROR, "Parse error")
                    )
                response = server._handle_message(msg)
                if response is None:
                    self.send_response(202)
                    self.end_headers()
                    return
                self._send_json(response)

            def do_GET(self):
                self.send_response(405)
                self.end_headers()

            def _send_json(self, payload):
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        httpd = ThreadingHTTPServer((host, port), Handler)
        self._log(f"{self.name} v{self.version} serving on http://{host}:{port}")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            httpd.shutdown()


# Sentinel distinguishing "method returned no value" from "unknown method".
_NO_RESULT = object()


def _wrap_tool_result(value) -> dict:
    """Normalize a tool's return value into an MCP ``tools/call`` result."""
    if isinstance(value, dict) and "content" in value:
        return value  # tool returned a fully-formed result
    if isinstance(value, str):
        content = [{"type": "text", "text": value}]
    elif value is None:
        content = [{"type": "text", "text": ""}]
    else:
        content = [{"type": "text", "text": json.dumps(value, default=str, indent=2)}]
    result = {"content": content}
    if isinstance(value, (dict, list)):
        result["structuredContent"] = value
    return result
