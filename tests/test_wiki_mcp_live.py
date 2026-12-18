"""Optional real MCP SDK v2 subprocess test for the Wiki server."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness
from test_wiki_mcp import setup_wiki, file_state
from mint import mcp_client


async def exercise(server):
    tools = await mcp_client.discover(server)
    schemas = {t["name"]: t["inputSchema"] for t in tools}
    assert set(schemas) == {"list_documents", "read_document", "search"}
    async def run(tool, arguments):
        return json.dumps(await mcp_client.call(server, tool, arguments,
                          expected_schema=schemas[tool]), ensure_ascii=False)
    assert "register.md" in await run("list_documents", {})
    assert "other.md" not in await run("list_documents", {})
    assert "Green" in await run("read_document", {"source": "register.md"})
    assert "register.md" in await run("search", {"query": "Journal retention"})
    capped = await run("search", {"query": "Journal retention", "top_k": 10})
    assert "register.md" in capped and "top_k_capped" in capped and "effective_top_k" in capped
    for name, arguments, code in (
            ("search", {"query": "Journal retention", "top_k": 0}, "invalid_argument"),
            ("read_document", {"source": "../other.md"}, "invalid_source"),
            ("list_documents", {"offset": -1}, "invalid_argument")):
        result = await run(name, arguments)
        assert code in result and "message" in result


def main():
    work = harness.make_project(prefix="mint_wiki_mcp_sdk_")
    try:
        cfg, _ = setup_wiki(work / "kb")
        # Deliberately mismatched embedding profile: no model or network needed.
        # The real server exercises the existing BM25 fallback.
        (work / ".env").write_text("EMBED_MODEL=different-fixture-model\n", encoding="utf-8")
        (work / "offline.yaml").write_text("{}\n", encoding="utf-8")
        before = file_state(cfg.kb_path)
        with patch.dict(os.environ, {"PYTHONPATH": harness.child_pythonpath(work),
                                    "MINT_CONFIG": str(work / "offline.yaml")}):
            server = mcp_client.parse_config({"version": 1, "servers": [{
                "id": "wiki", "transport": "stdio", "command": sys.executable,
                "cwd": str(work), "args": ["-m", "mint.wiki_mcp", "--kb-dir", str(cfg.kb_path),
                                           "--source", "register.md"],
                "env_names": ["PYTHONPATH", "MINT_CONFIG"],
                "allowed_tools": ["list_documents", "read_document", "search"],
                "enabled": True, "timeout": 30}]})["wiki"]
            asyncio.run(exercise(server))
        assert file_state(cfg.kb_path) == before
    finally:
        shutil.rmtree(work)
    print("Wiki MCP SDK live stdio smoke passed")


if __name__ == "__main__":
    main()
