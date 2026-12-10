"""Optional, vendor-neutral MCP client. Manual calls only; no model execution.

Configuration is operator-owned local data, never model output. A local server
is trusted executable code, not a sandbox. Tool annotations are not security
guarantees. The caller must explicitly approve the server and tool.
"""
import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from typing import Tuple

MAX_CONFIG = 128 * 1024
MAX_ARGUMENTS = 64 * 1024
MAX_RESULT = 1024 * 1024
MAX_TOOLS = 500
MAX_PAGES = 20


class MCPClientError(ValueError):
    """Safe error message; never include server errors, arguments or secrets."""


def _strings(value, *, limit):
    if (not isinstance(value, list) or len(value) > limit
            or any(not isinstance(x, str) or not x.strip() or len(x) > 4096
                   or "\x00" in x for x in value)):
        raise MCPClientError("Invalid list in MCP configuration")
    return tuple(value)


@dataclass(frozen=True)
class Server:
    id: str
    command: str
    args: Tuple[str, ...]
    cwd: str
    env_names: Tuple[str, ...]
    allowed_tools: Tuple[str, ...]
    timeout: int
    enabled: bool


def parse_config(data):
    """Strict v1 local stdio profile; multiple independent servers, disabled by default."""
    if not isinstance(data, dict) or set(data) != {"version", "servers"} or type(data["version"]) is not int or data["version"] != 1:
        raise MCPClientError("Invalid MCP configuration version")
    rows = data["servers"]
    if not isinstance(rows, list) or len(rows) > 20:
        raise MCPClientError("Invalid MCP server list")
    servers = {}
    for row in rows:
        required = {"id", "transport", "command", "cwd"}
        allowed = required | {"args", "env_names", "allowed_tools", "timeout", "enabled"}
        if (not isinstance(row, dict) or not required <= set(row) or not set(row) <= allowed
                or row["transport"] != "stdio"):
            raise MCPClientError("Invalid or unsupported MCP server profile")
        name = row["id"]
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
                or name in servers):
            raise MCPClientError("Invalid or duplicate MCP server ID")
        command, cwd = row["command"], row["cwd"]
        if any(not isinstance(x, str) or "\x00" in x or not Path(x).is_absolute()
               for x in (command, cwd)):
            raise MCPClientError("MCP executable and working directory must be absolute paths")
        args = _strings(row.get("args", []), limit=64)
        env_names = _strings(row.get("env_names", []), limit=64)
        if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", x) for x in env_names):
            raise MCPClientError("Invalid environment variable name")
        tools = _strings(row.get("allowed_tools", []), limit=MAX_TOOLS)
        if len(set(tools)) != len(tools):
            raise MCPClientError("Duplicate allowed tool")
        timeout = row.get("timeout", 30)
        enabled = row.get("enabled", False)
        if type(timeout) is not int or not 1 <= timeout <= 120 or type(enabled) is not bool:
            raise MCPClientError("Invalid MCP timeout or enabled flag")
        servers[name] = Server(name, command, args, cwd, env_names, tools, timeout, enabled)
    return servers


def load_config(path):
    try:
        with open(path, "rb") as stream:
            raw = stream.read(MAX_CONFIG + 1)
        if len(raw) > MAX_CONFIG:
            raise MCPClientError("MCP configuration too large")
        return parse_config(json.loads(raw))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise MCPClientError("Cannot read MCP configuration") from None


@asynccontextmanager
async def _session(server):
    # Optional SDK: importing MINT or running its ordinary tests needs no MCP.
    try:
        from mcp import Client, StdioServerParameters, stdio_client
    except ImportError:
        raise MCPClientError("Install optional MCP dependencies using requirements-mcp.txt") from None
    # Pass only named variables. SDK may also supply its own safe OS defaults.
    if any(name not in os.environ for name in server.env_names):
        raise MCPClientError("A configured environment variable is missing")
    if not Path(server.command).is_file() or not Path(server.cwd).is_dir():
        raise MCPClientError("MCP executable or working directory does not exist")
    params = StdioServerParameters(command=server.command, args=list(server.args),
                                   cwd=server.cwd,
                                   env={name: os.environ[name] for name in server.env_names})
    # Do not copy server stderr into MINT logs: it can contain private data.
    with open(os.devnull, "w", encoding="utf-8") as stderr:
        async with Client(stdio_client(params, errlog=stderr)) as client:
            yield client


def _dump(value):
    # v2 model fields are snake_case; protocol aliases remain interoperable.
    return value.model_dump(mode="json", by_alias=True, exclude_none=True)


def _bounded(value, limit):
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise MCPClientError("Invalid MCP JSON data") from None
    if len(encoded) > limit:
        raise MCPClientError("MCP data exceeds configured size limit")
    return value


async def _discover(session):
    tools, seen = {}, set()
    cursor = None
    for _ in range(MAX_PAGES):
        page = _dump(await session.list_tools(cursor=cursor)) if cursor else _dump(await session.list_tools())
        rows = page.get("tools")
        if not isinstance(rows, list):
            raise MCPClientError("Invalid MCP tool list")
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("name"), str)
                    or not row["name"] or row["name"] in tools
                    or not isinstance(row.get("inputSchema"), dict)):
                raise MCPClientError("Invalid or duplicate MCP tool description")
            tools[row["name"]] = row
            if len(tools) > MAX_TOOLS:
                raise MCPClientError("MCP tool list too large")
        cursor = page.get("nextCursor")
        if cursor is None:
            return _bounded(list(tools.values()), MAX_RESULT)
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise MCPClientError("Invalid MCP pagination")
        seen.add(cursor)
    raise MCPClientError("MCP pagination limit exceeded")


def _enabled(server):
    if not isinstance(server, Server) or not server.enabled:
        raise MCPClientError("MCP server is disabled")


async def _run(server, tool=None, arguments=None, expected_schema=None):
    _enabled(server)
    if tool is not None:
        if not isinstance(tool, str) or tool not in server.allowed_tools:
            raise MCPClientError("MCP tool is not explicitly allowed")
        if not isinstance(arguments, dict):
            raise MCPClientError("MCP arguments must be a JSON object")
        _bounded(arguments, MAX_ARGUMENTS)
    try:
        async with _session(server) as session:
            tools = await _discover(session)
            if tool is None:
                return tools
            advertised = {row["name"]: row for row in tools}
            if tool not in advertised:
                raise MCPClientError("Allowed MCP tool is not currently advertised")
            if expected_schema is not None and advertised[tool]["inputSchema"] != expected_schema:
                raise MCPClientError("MCP tool schema changed; discover again")
            result = _dump(await session.call_tool(tool, arguments=arguments))
            if result.get("isError") is True:
                raise MCPClientError("MCP tool reported an error")
            return _bounded(result, MAX_RESULT)
    except MCPClientError:
        raise
    except Exception:
        # SDK transport errors may contain URLs, paths or credentials.
        raise MCPClientError("MCP connection or tool call failed") from None


async def discover(server):
    """Return advertised schemas, not permission to execute the tools."""
    try:
        return await asyncio.wait_for(_run(server), timeout=server.timeout)
    except asyncio.TimeoutError:
        raise MCPClientError("MCP request timed out") from None


async def call(server, tool, arguments, *, expected_schema=None):
    """One explicit allowed call; no sampling, model routing or application retries."""
    if not isinstance(tool, str) or not tool.strip():
        raise MCPClientError("MCP tool name is required")
    try:
        return await asyncio.wait_for(_run(server, tool, arguments, expected_schema), timeout=server.timeout)
    except asyncio.TimeoutError:
        raise MCPClientError("MCP request timed out") from None


def _cli_main(argv=None):
    parser = argparse.ArgumentParser(description="Manual optional MCP stdio client")
    parser.add_argument("--config", required=True, help="Local operator-owned JSON profile")
    parser.add_argument("--server", required=True)
    parser.add_argument("action", choices=["list", "call"])
    parser.add_argument("--tool")
    parser.add_argument("--arguments", help="JSON object file (avoid private arguments on command line)")
    parser.add_argument("--confirm-trusted-server", action="store_true",
                        help="A local MCP server executes with your OS permissions")
    args = parser.parse_args(argv)
    try:
        if not args.confirm_trusted_server:
            raise MCPClientError("Explicit trusted-server confirmation is required")
        server = load_config(args.config).get(args.server)
        if server is None:
            raise MCPClientError("Unknown MCP server")
        if args.action == "list":
            if args.tool or args.arguments:
                raise MCPClientError("Tool arguments are only valid for call")
            result = asyncio.run(discover(server))
        else:
            if not args.tool or not args.arguments:
                raise MCPClientError("Call requires a tool and a JSON arguments file")
            try:
                with open(args.arguments, "rb") as stream:
                    raw = stream.read(MAX_ARGUMENTS + 1)
                if len(raw) > MAX_ARGUMENTS:
                    raise MCPClientError("MCP arguments too large")
                arguments = json.loads(raw)
            except (OSError, UnicodeError, json.JSONDecodeError):
                raise MCPClientError("Cannot read MCP arguments") from None
            result = asyncio.run(call(server, args.tool, arguments))
        # Explicit local stdout only. Results are untrusted and may be confidential.
        print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))
        return 0
    except MCPClientError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(_cli_main())
