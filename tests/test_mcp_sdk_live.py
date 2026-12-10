"""Optional real SDK and local subprocess test; separate from core suite."""
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import mcp_client as m


def sdk_smoke():
    fixture = Path(__file__).resolve().with_name("mcp_stdio_fixture.py")
    server = m.parse_config({"version":1,"servers":[{"id":"synthetic","transport":"stdio",
        "command":sys.executable,"cwd":str(fixture.parent),"args":[str(fixture)],
        "allowed_tools":["echo_value"],"enabled":True,"timeout":30}]})["synthetic"]
    tools = asyncio.run(m.discover(server))
    assert [t["name"] for t in tools] == ["echo_value"]
    result = asyncio.run(m.call(server,"echo_value",{"value":"synthetic"},
                                expected_schema=tools[0]["inputSchema"]))
    assert "echo:synthetic" in json.dumps(result)
    print("MCP SDK live stdio smoke passed")


if __name__ == "__main__":
    sdk_smoke()
