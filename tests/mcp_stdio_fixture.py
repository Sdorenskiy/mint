"""Synthetic local MCP server; no external data."""
from mcp.server import MCPServer

fixture_server = MCPServer("MINT synthetic test")


@fixture_server.tool()
def echo_value(value: str) -> str:
    return "echo:" + value


if __name__ == "__main__":
    fixture_server.run()
