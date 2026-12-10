"""MCP policy tests, no SDK/network or real external services required."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import mcp_client as m


def profile(**changes):
    row = {"id": "demo", "transport": "stdio", "command": sys.executable,
           "cwd": str(Path(__file__).resolve().parent), "allowed_tools": ["lookup"],
           "enabled": True}
    row.update(changes)
    return m.parse_config({"version": 1, "servers": [row]})["demo"]


def reject(fn):
    try:
        fn()
    except m.MCPClientError:
        return
    raise AssertionError("Expected policy rejection")


class Result:
    def __init__(self, value):
        self.value = value

    def model_dump(self, **kw):
        return self.value


class Session:
    def __init__(self):
        self.calls = []

    async def list_tools(self, cursor=None):
        if cursor is None:
            return Result({"tools": [{"name": "lookup", "inputSchema": {"type": "object"}}],
                           "nextCursor": "page2"})
        assert cursor == "page2"
        return Result({"tools": [{"name": "update", "inputSchema": {"type": "object"}}]})

    async def call_tool(self, tool, arguments):
        self.calls.append((tool, arguments))
        return Result({"content": [{"type": "text", "text": "synthetic evidence"}]})


def main():
    print("[unit] local configuration and deny-by-default")
    assert not profile(enabled=False).enabled
    reject(lambda: profile(transport="http"))
    reject(lambda: profile(command="relative"))
    reject(lambda: profile(env_names=["KEY=value"]))
    reject(lambda: profile(allowed_tools=["lookup", "lookup"]))
    reject(lambda: profile(timeout=0))
    reject(lambda: profile(secret="not allowed"))
    s = Session()
    opened = []

    @asynccontextmanager
    async def session(server):
        opened.append(server.id)
        yield s

    with patch.object(m, "_session", session):
        reject(lambda: asyncio.run(m.discover(profile(enabled=False))))
        reject(lambda: asyncio.run(m.call(profile(), "update", {})))
        reject(lambda: asyncio.run(m.call(profile(), "lookup", [])))
        reject(lambda: asyncio.run(m.call(profile(), "lookup", {"value": "x" * (m.MAX_ARGUMENTS + 1)})))
        assert not opened
        tools = asyncio.run(m.discover(profile()))
        assert [t["name"] for t in tools] == ["lookup", "update"]
        assert not s.calls
        result = asyncio.run(m.call(profile(), "lookup", {"query": "synthetic"}))
        assert result["content"][0]["text"] == "synthetic evidence"
        assert s.calls == [("lookup", {"query": "synthetic"})]
        reject(lambda: asyncio.run(m.call(profile(allowed_tools=["absent"]), "absent", {})))
        assert len(s.calls) == 1

        async def tool_error(*args, **kwargs):
            return Result({"isError": True, "content": [{"text": "PRIVATE"}]})

        with patch.object(s, "call_tool", tool_error):
            reject(lambda: asyncio.run(m.call(profile(), "lookup", {})))

        async def large(*args, **kwargs):
            return Result({"content": [{"text": "x" * (m.MAX_RESULT + 1)}]})

        with patch.object(s, "call_tool", large):
            reject(lambda: asyncio.run(m.call(profile(), "lookup", {})))

        async def slow(*args, **kwargs):
            await asyncio.sleep(5)

        with patch.object(s, "list_tools", slow):
            reject(lambda: asyncio.run(m.discover(profile(timeout=1))))
    print("ИТОГ: MCP policy tests passed")


if __name__ == "__main__":
    main()
