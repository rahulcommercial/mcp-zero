#!/usr/bin/env python3
"""Tests for mcp_zero, using only the standard-library `unittest`.

Run from the repo root:

    python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mcp_zero import MCPServer, MCPError, _build_input_schema, _wrap_tool_result


def build_server():
    server = MCPServer("test-server", "9.9.9")

    @server.tool()
    def add(a: float, b: float) -> float:
        """Add two numbers."""
        return a + b

    @server.tool()
    def greet(name: str, excited: bool = False) -> str:
        """Greet someone."""
        return f"Hello {name}{'!' if excited else ''}"

    @server.tool()
    def boom() -> str:
        """Always raises."""
        raise ValueError("kaboom")

    @server.tool()
    def guarded() -> str:
        """Raises a structured MCPError."""
        raise MCPError("not allowed", code=-32001)

    return server


class SchemaInferenceTests(unittest.TestCase):
    def test_infers_types_and_required(self):
        def f(a: int, b: str = "x", c: float = 1.0):
            pass

        schema = _build_input_schema(f)
        self.assertEqual(schema["properties"]["a"], {"type": "integer"})
        self.assertEqual(schema["properties"]["b"], {"type": "string"})
        self.assertEqual(schema["properties"]["c"], {"type": "number"})
        self.assertEqual(schema["required"], ["a"])

    def test_list_and_optional(self):
        import typing

        def f(items: list, maybe: typing.Optional[int] = None):
            pass

        schema = _build_input_schema(f)
        self.assertEqual(schema["properties"]["items"]["type"], "array")
        self.assertEqual(schema["properties"]["maybe"], {"type": "integer"})
        self.assertNotIn("maybe", schema.get("required", []))


class WrapResultTests(unittest.TestCase):
    def test_string(self):
        self.assertEqual(
            _wrap_tool_result("hi"), {"content": [{"type": "text", "text": "hi"}]}
        )

    def test_dict_adds_structured_content(self):
        out = _wrap_tool_result({"x": 1})
        self.assertEqual(out["structuredContent"], {"x": 1})
        self.assertIn('"x": 1', out["content"][0]["text"])

    def test_passthrough_content(self):
        payload = {"content": [{"type": "text", "text": "pre-shaped"}]}
        self.assertIs(_wrap_tool_result(payload), payload)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.server = build_server()

    def call(self, method, params=None, msg_id=1):
        msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
        if params is not None:
            msg["params"] = params
        return self.server._handle_message(msg)

    def test_initialize_echoes_protocol_version(self):
        resp = self.call("initialize", {"protocolVersion": "2099-01-01"})
        self.assertEqual(resp["result"]["protocolVersion"], "2099-01-01")
        self.assertEqual(resp["result"]["serverInfo"]["name"], "test-server")
        self.assertIn("tools", resp["result"]["capabilities"])

    def test_tools_list(self):
        resp = self.call("tools/list")
        names = {t["name"] for t in resp["result"]["tools"]}
        self.assertEqual(names, {"add", "greet", "boom", "guarded"})
        add = next(t for t in resp["result"]["tools"] if t["name"] == "add")
        self.assertEqual(add["description"], "Add two numbers.")
        self.assertEqual(add["inputSchema"]["required"], ["a", "b"])

    def test_tools_call_success(self):
        resp = self.call("tools/call", {"name": "add", "arguments": {"a": 2, "b": 3}})
        self.assertEqual(resp["result"]["content"][0]["text"], "5")

    def test_tools_call_optional_default(self):
        resp = self.call("tools/call", {"name": "greet", "arguments": {"name": "Ada"}})
        self.assertEqual(resp["result"]["content"][0]["text"], "Hello Ada")

    def test_tools_call_unhandled_exception_is_tool_error(self):
        resp = self.call("tools/call", {"name": "boom", "arguments": {}})
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("kaboom", resp["result"]["content"][0]["text"])

    def test_tools_call_mcperror_is_jsonrpc_error(self):
        resp = self.call("tools/call", {"name": "guarded", "arguments": {}})
        self.assertEqual(resp["error"]["code"], -32001)
        self.assertEqual(resp["error"]["message"], "not allowed")

    def test_unknown_tool(self):
        resp = self.call("tools/call", {"name": "nope", "arguments": {}})
        self.assertEqual(resp["error"]["code"], -32602)

    def test_unknown_method(self):
        resp = self.call("does/not/exist")
        self.assertEqual(resp["error"]["code"], -32601)

    def test_notification_returns_nothing(self):
        msg = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        self.assertIsNone(self.server._handle_message(msg))

    def test_ping(self):
        self.assertEqual(self.call("ping")["result"], {})

    def test_invalid_jsonrpc(self):
        resp = self.server._handle_message({"id": 1, "method": "ping"})
        self.assertEqual(resp["error"]["code"], -32600)


class StdioIntegrationTest(unittest.TestCase):
    """Drive the echo example end-to-end over a real stdio subprocess."""

    def test_echo_server_over_stdio(self):
        script = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "examples",
            "echo_server.py",
        )
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "echo", "arguments": {"text": "ping"}},
            },
        ]
        stdin = "\n".join(json.dumps(r) for r in requests) + "\n"
        proc = subprocess.run(
            [sys.executable, script],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=15,
        )
        lines = [json.loads(l) for l in proc.stdout.splitlines() if l.strip()]
        by_id = {m.get("id"): m for m in lines}
        self.assertIn("serverInfo", by_id[1]["result"])
        self.assertEqual(len(by_id[2]["result"]["tools"]), 2)
        self.assertEqual(by_id[3]["result"]["content"][0]["text"], "ping")


if __name__ == "__main__":
    unittest.main()
