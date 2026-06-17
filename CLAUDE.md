# Building MCP servers with mcp-zero

You are an AI assistant. This file tells you how to build a working MCP server
using **only** the `mcp_zero.py` framework in this repository and the Python
standard library. Follow it without needing any external documentation or
network access.

## Hard constraints (do not violate)

1. **No external dependencies.** Use only the Python standard library and
   `mcp_zero`. Never add `import` statements for third-party packages
   (no `mcp`, `fastmcp`, `pydantic`, `requests`, `httpx`, `aiohttp`, ...).
   If you are tempted to `pip install` anything, stop — solve it with stdlib.
2. **No network egress** unless the user explicitly asks for it. Default to
   purely local behavior.
3. **stdout is sacred.** Over stdio, `stdout` carries JSON-RPC only. Never
   `print()` to stdout from a tool. For diagnostics, print to `stderr`.
4. **Keep it one importable module plus `mcp_zero.py`.** Don't introduce a
   package, a build step, or a config framework.

## How to create a new server

1. Copy or import `mcp_zero.py` (it lives at the repo root).
2. Create a new file, e.g. `server.py`:

   ```python
   from mcp_zero import MCPServer, MCPError

   server = MCPServer("<server-name>", "<version>",
                      instructions="<one line on what this server does>")

   @server.tool()
   def my_tool(arg1: str, count: int = 1) -> str:
       """One-sentence description of what this tool does (becomes the
       tool description the client/LLM sees)."""
       ...
       return "result"

   if __name__ == "__main__":
       server.run()        # stdio; use server.run_http() only if asked
   ```

3. Tell the user how to register it (Claude Desktop / Claude Code config):

   ```json
   {
     "mcpServers": {
       "<server-name>": {
         "command": "python3",
         "args": ["/absolute/path/to/server.py"]
       }
     }
   }
   ```

## Rules for writing tools

- **Name + signature + docstring are the contract.** The function name is the
  tool name, the type hints define the input JSON Schema, and the docstring is
  the description shown to the model. Write clear, specific docstrings — the
  calling LLM relies on them.
- **Supported type hints:** `str`, `int`, `float`, `bool`, `list` / `List[T]`,
  `dict`, `Optional[T]`. A parameter with no default is `required`; one with a
  default is optional. For richer schemas, register imperatively:
  `server.add_tool(func, input_schema={...})`.
- **Return values:** return a `str` for text, or a `dict`/`list` for structured
  data (the framework pretty-prints it and attaches `structuredContent`). To
  fully control the result, return `{"content": [{"type": "text", "text": ...}]}`.
- **Errors the user could cause** (bad input, missing file, divide-by-zero):
  `raise MCPError("clear message")`. Use the `code=` argument for a specific
  JSON-RPC error code if relevant.
- **Unexpected errors** don't need handling — the framework catches them and
  returns `isError: true` so one bad call never kills the server.
- **Validate and sandbox.** If a tool touches the filesystem, resolve paths and
  confirm they stay inside an allowed root (see `examples/files_server.py` for
  the pattern). Never let a tool read or write outside its intended scope.

## What NOT to do

- Don't implement the JSON-RPC loop, the `initialize` handshake, or stdio
  framing yourself — `mcp_zero` already does it correctly. Just register tools.
- Don't reach for async / `asyncio` unless a tool genuinely needs it; the
  framework is synchronous and that's fine for almost everything.
- Don't add logging libraries; `print(..., file=sys.stderr)` is enough.
- Don't expand scope to resources/prompts unless asked. Tools cover most needs.

## Verifying your work

Before telling the user it's done, run the test suite and a quick smoke test
using only stdlib:

```bash
python3 -m unittest discover -s tests -v          # framework still green
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | python3 server.py
```

The second command should print a JSON line listing your tools. If it does, the
server is wired correctly.
