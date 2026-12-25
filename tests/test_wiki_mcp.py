"""[integration] Optional Wiki tools use the real MINT search on synthetic sources."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import kb, search, wiki_mcp
from mint.config import Settings


def rejected(action):
    try:
        action()
    except wiki_mcp.WikiError:
        return
    raise AssertionError("Expected a safe tool error")


def setup_wiki(path):
    cfg = replace(Settings(), kb_dir=str(path), embed_url="", rerank_url="",
                  glossary_path=str(path / "manual.json"))
    docs = {
        "register.md": "# Register\n\n| Route | Status |\n| --- | --- |\n| Green | Pending |\n\nJournal retention is 90 days.\n",
        "other.md": "# Other system\n\nJournal retention is 30 days.\n",
        "long.md": "# Long\n\n" + ("Text for pagination.\n" * 2500),
    }
    with patch.object(kb, "get_query_embeddings_batch", side_effect=lambda texts, c: [[1., 0., 0.]] * len(texts)):
        for name, text in docs.items():
            ok, message = kb.process_and_add_to_kb(name, text.encode("utf-8"), cfg)
            assert ok, message
    return cfg, docs


def file_state(path):
    return {str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*") if p.is_file() and p.name != ".write.lock"}


def test_tool_errors():
    from types import ModuleType

    class FixtureServer:
        def __init__(self, name):
            self.tools = {}

        def tool(self):
            def register(fn):
                self.tools[fn.__name__] = fn
                return fn
            return register

    sdk = ModuleType("mcp.server")
    sdk.MCPServer = FixtureServer
    with TemporaryDirectory() as tmp:
        cfg, _ = setup_wiki(Path(tmp) / "kb")
        access = wiki_mcp.WikiAccess(cfg, sources=["register.md"])
        with patch.dict(sys.modules, {"mcp.server": sdk}):
            server = wiki_mcp.create_wiki_server(access)
            assert "graph_search" not in server.tools
            from mint.draft_full_context import prepare_graph_sources
            from mint.project_graph import parse_project_graph, graph_signature, graph_extraction_payload
            from mint.project_graph_store import save_project_graph
            prepared = prepare_graph_sources(cfg, ["register.md"])
            roles = {"register.md": "architecture"}
            sig = graph_signature(prepared, roles)
            proof = [{"document": "D1", "quote": prepared["markdown"]["register.md"].strip()}]
            nodes = [{"id": key, "name": name, "phase": "planned", "description": "", "evidence": proof}
                     for key, name in (("S1", "Journal"), ("S2", "Register"))]
            edges = [{"source": "S1", "target": "S2", "kind": "delivery", "object": "data",
                      "condition": "", "phase": "planned", "evidence": proof}]
            graph = parse_project_graph(json.dumps({"nodes": nodes, "edges": edges}),
                                        graph_extraction_payload(prepared, roles)["documents"])
            save_project_graph(cfg, prepared, roles, {**graph, "format": "mint-project-graph/1",
                               "signature": sig, "source_hashes": prepared["hashes"], "roles": roles})
            enabled = wiki_mcp.create_wiki_server(access, graph_signature=sig)
            before = file_state(cfg.kb_path)
            assert enabled.tools["graph_search"]("journal")["nodes"][0]["id"] == "S1"
            assert enabled.tools["graph_links"]("S1")["edges"][0]["evidence"][0]["source"] == "register.md"
            assert enabled.tools["graph_links"]("bad")["status"] == "error"
            rejected(lambda: wiki_mcp.WikiAccess(cfg, sources=["other.md"]).graph_lookup(sig, query=""))
            rejected(lambda: access.graph_lookup("../secret", query=""))
            assert file_state(cfg.kb_path) == before
        assert "items[i].indexed_context" in server.tools["search"].__doc__
        assert "documents[]" in server.tools["list_documents"].__doc__
        assert "next_offset until null" in server.tools["read_document"].__doc__
        assert "capped at 4" in server.tools["search"].__doc__
        for name, args, code in (
                ("search", {"query": "", "top_k": 4}, "invalid_argument"),
                ("search", {"query": "journal", "top_k": 0}, "invalid_argument"),
                ("list_documents", {"offset": -1}, "invalid_argument"),
                ("read_document", {"source": "../secret.md"}, "invalid_source"),
                ("read_document", {"source": "other.md"}, "source_unavailable")):
            result = server.tools[name](**args)
            assert result["status"] == "error" and result["error"]["code"] == code
            assert result["error"]["message"]
            assert result["timing_ms"]["total_ms"] >= 0
        with patch.object(access, "search", side_effect=RuntimeError("PRIVATE_TOKEN")):
            result = server.tools["search"]("journal")
            assert result["error"]["code"] == "internal_error"
            assert "PRIVATE_TOKEN" not in json.dumps(result)


def test_independent_interval():
    import os
    import socket
    import subprocess
    from types import ModuleType
    from mint import wiki_metrics

    if wiki_metrics.fcntl is None:
        assert not wiki_metrics.Interval().start()
        return

    # Test the aggregate logic even if this developer sandbox blocks sockets.
    aggregate = wiki_metrics.Interval()
    for offset, length in ((20, 10), (0, 20), (0, 10)):
        payload = wiki_metrics._payload("read_document", {
            "source": "PRIVATE_DOCUMENT", "kb_revision": "PRIVATE_REVISION",
            "source_sha256": "PRIVATE_HASH", "offset": offset, "total_chars": 30,
            "next_offset": offset + length if offset + length < 30 else None,
            "text": "x" * length, "timing_ms": {"conversion_ms": 0, "cache_hit": True}},
            aggregate.key)
        assert "PRIVATE_" not in json.dumps(payload)
        aggregate.record(payload)
    assert aggregate.completed == 3
    assert len(aggregate.pages) == 1
    assert next(iter(aggregate.pages.values()))[1] == [(0, 30)]
    try:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.close()
    except PermissionError:
        if os.environ.get("CI") == "true":
            raise
        print("Local sandbox blocks Unix sockets; cross-process test deferred to CI")
        return

    class FixtureServer:
        def __init__(self, name):
            self.tools = {}

        def tool(self):
            def register(fn):
                self.tools[fn.__name__] = fn
                return fn
            return register

    sdk = ModuleType("mcp.server")
    sdk.MCPServer = FixtureServer
    with TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        cfg, docs = setup_wiki(root / "kb")
        access = wiki_mcp.WikiAccess(cfg)
        with patch.dict(sys.modules, {"mcp.server": sdk}):
            server = wiki_mcp.create_wiki_server(access)
        with patch.object(wiki_metrics, "_directory", return_value=root / "ipc"):
            assert wiki_metrics.begin() is None
            assert not (root / "ipc").exists()
            interval = wiki_metrics.Interval()
            assert interval.start()
            assert not wiki_metrics.Interval().start()
            try:
                server.tools["list_documents"]()
                # Out-of-order and repeated pages must not be double-counted.
                server.tools["read_document"]("long.md", 20000, 20000)
                server.tools["read_document"]("long.md", 0, 20000)
                server.tools["read_document"]("long.md", 0, 20000)
                last = server.tools["read_document"]("long.md", 40000, 20000)
                assert last["next_offset"] is None
                server.tools["read_document"]("register.md", 1, 2)
                server.tools["read_document"]("register.md", -1)
                # Actual cross-process handshake, sending only fixed categories
                # and numeric fields, even though the input has private strings.
                script = """
import sys
from pathlib import Path
from mint import wiki_metrics
wiki_metrics._directory = lambda: Path(sys.argv[1])
observation = wiki_metrics.begin()
assert observation is not None
observation.finish("search", {"status":"ok", "text":"PRIVATE_SENTINEL",
                              "timing_ms":{"total_ms":12, "retrieval_ms":8}})
"""
                subprocess.run([sys.executable, "-c", script, str(root / "ipc")],
                               cwd=str(Path(__file__).resolve().parents[1]), check=True, timeout=10)
                pending = wiki_metrics.begin()
                assert pending is not None
            finally:
                report = interval.finish()
            # A result arriving after the interval cannot be included.
            pending.finish("search", {"status": "ok"})
            assert wiki_metrics.begin() is None
            assert report["started"] == 9 and report["completed"] == 8, report
            assert report["unfinished_or_unrecorded"] == 1
            assert report["distinct_documents_with_pages"] == 2
            assert report["distinct_documents_fully_returned"] == 1
            read = report["by_operation"]["read_document"]
            assert read["calls"] == 6
            assert read["cache"] == {"hits": 3, "misses": 2, "not_reported": 1}
            assert read["error_codes"] == {"invalid_argument": 1}
            assert read["timing"]["conversion_ms"]["reported"] == 5
            assert report["by_operation"]["search"]["timing"]["retrieval_ms"]["sum_ms"] == 8
            raw = json.dumps(report)
            for private in ("long.md", "register.md", "PRIVATE_SENTINEL", str(root), access.revision):
                assert private not in raw
            assert not report["attributed_to_agent_request"]
            assert not (root / "ipc" / "metrics.sock").exists()
            second = wiki_metrics.Interval()
            assert second.start()
            assert second.finish()["status"] == "no_observations"
            assert not (root / "ipc" / "metrics.sock").exists()



def test_converted_documents():
    from io import BytesIO
    from docx import Document
    from reportlab.pdfgen.canvas import Canvas

    with TemporaryDirectory() as tmp:
        cfg = replace(Settings(), kb_dir=str(Path(tmp) / "kb"), embed_url="", rerank_url="")
        d = Document()
        d.add_heading("Route registry", level=1)
        table = d.add_table(rows=2, cols=2)
        for i, values in enumerate((("Route", "Status"), ("Green", "Pending"))):
            for j, value in enumerate(values):
                table.cell(i, j).text = value
        docx_buf = BytesIO()
        d.save(docx_buf)
        pdf_buf = BytesIO()
        canvas = Canvas(pdf_buf)
        canvas.drawString(72, 720, "Journal retention is ninety days.")
        canvas.drawString(72, 700, "The operator reviews records daily and preserves required audit evidence.")
        canvas.drawString(72, 680, "Only authorized users can access the journal or export records.")
        canvas.save()
        with patch.object(kb, "get_query_embeddings_batch", side_effect=lambda texts, c: [[1., 0., 0.]] * len(texts)):
            for name, buf in (("registry.docx", docx_buf), ("policy.pdf", pdf_buf)):
                ok, message = kb.process_and_add_to_kb(name, buf.getvalue(), cfg)
                assert ok, message
        access = wiki_mcp.WikiAccess(cfg)
        with patch.object(wiki_mcp, "document_to_markdown", wraps=wiki_mcp.document_to_markdown) as convert:
            word = access.read_document("registry.docx")
            hit = access.read_document("registry.docx", offset=2, limit=10)
            assert hit["text"] == word["text"][2:12]
            assert convert.call_count == 1
            assert word["timing_ms"]["cache_hit"] is False
            assert hit["timing_ms"]["cache_hit"] is True
            assert hit["timing_ms"]["conversion_ms"] == 0
            assert hit["timing_ms"]["verify_original_ms"] >= 0
        assert "Green" in word["text"] and "Pending" in word["text"] and "|" in word["text"]
        pdf = access.read_document("policy.pdf")
        assert "ninety days" in pdf["text"] and pdf["representation"] == "extracted_markdown"


def test_read_cache():
    with TemporaryDirectory() as tmp:
        cfg, docs = setup_wiki(Path(tmp) / "kb")
        access = wiki_mcp.WikiAccess(cfg, sources=["long.md", "register.md"])
        before = file_state(cfg.kb_path)
        with patch.object(wiki_mcp, "document_to_markdown", wraps=wiki_mcp.document_to_markdown) as convert:
            pages, offset = [], 0
            while offset is not None:
                page = access.read_document("long.md", offset, 12000)
                assert page["timing_ms"]["cache_hit"] == bool(pages)
                pages.append(page["text"])
                offset = page["next_offset"]
            assert "".join(pages) == docs["long.md"] and convert.call_count == 1
            original = kb.source_path(cfg, "long.md")
            data = original.read_bytes()
            original.write_bytes(b"X" + data[1:])  # same length, different hash
            rejected(lambda: access.read_document("long.md"))
            assert convert.call_count == 1
            original.write_bytes(data)
            assert not access.read_document("long.md")["timing_ms"]["cache_hit"]
            assert convert.call_count == 2
            original.unlink()
            rejected(lambda: access.read_document("long.md"))
            original.write_bytes(data)
            assert file_state(cfg.kb_path) == before
            # A separate access session must not reuse another instance's cache.
            other = wiki_mcp.WikiAccess(cfg, sources=["long.md"])
            assert not other.read_document("long.md")["timing_ms"]["cache_hit"]
            # An original over the memory budget is still returned normally.
            with patch.object(wiki_mcp, "_READ_CACHE_BYTES", 1):
                assert not access.read_document("long.md")["timing_ms"]["cache_hit"]
                assert not access.read_document("long.md")["timing_ms"]["cache_hit"]
            # Eviction, rather than output truncation, keeps the cache bounded.
            with patch.object(wiki_mcp, "_READ_CACHE_BYTES", sys.getsizeof(docs["long.md"])):
                access.read_document("long.md")
                access.read_document("register.md")
                assert access._read_cache_bytes <= wiki_mcp._READ_CACHE_BYTES
                assert not access.read_document("long.md")["timing_ms"]["cache_hit"]
            (cfg.kb_path / kb.KB_MANIFEST).write_bytes(b'{"documents":{}}')
            rejected(lambda: access.read_document("long.md"))
            assert not access._read_cache and access._read_cache_bytes == 0
    with TemporaryDirectory() as tmp:
        cfg, _ = setup_wiki(Path(tmp) / "kb")
        access = wiki_mcp.WikiAccess(cfg)
        with patch.object(wiki_mcp, "document_to_markdown", side_effect=ValueError("private")):
            rejected(lambda: access.read_document("register.md"))
        assert not access.read_document("register.md")["timing_ms"]["cache_hit"]


def test():
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "kb"
        cfg, docs = setup_wiki(path)
        before = file_state(path)
        access = wiki_mcp.WikiAccess(cfg, sources=["register.md", "long.md"])
        first = access.list_documents(limit=1)
        assert first["total"] == 2 and first["next_offset"] == 1
        assert access.list_documents(offset=1)["documents"][0]["source"] == "register.md"
        row = access.read_document("register.md")
        assert row["text"] == docs["register.md"] and "| Green | Pending |" in row["text"]
        assert row["source_sha256"] == hashlib.sha256(docs["register.md"].encode()).hexdigest()
        parts, offset = [], 0
        while offset is not None:
            page = access.read_document("long.md", offset=offset, limit=15000)
            parts.append(page["text"])
            offset = page["next_offset"]
        assert "".join(parts) == docs["long.md"]
        for bad in ("other.md", "../other.md", "..\\other.md", "/etc/passwd", "C:other.md"):
            rejected(lambda: access.read_document(bad))
        rejected(lambda: access.read_document("register.md", limit=0))
        rejected(lambda: access.list_documents(offset=-1))
        rejected(lambda: access.search("x" * 2001))
        for invalid in (0, -1, True, 1.5):
            rejected(lambda: access.search("journal", top_k=invalid))
        rejected(lambda: wiki_mcp.WikiAccess(cfg, sources=["missing.md"]))

        hashes = {n: hashlib.sha256(docs[n].encode()).hexdigest() for n in access.allowed}
        with patch.object(search, "get_query_embedding", return_value=[1., 0., 0.]):
            snap = kb.load_kb_snapshot(cfg)
            direct, _ = search.search_parent_child("journal retention", cfg, k_neighbors=4,
                return_items=True, snapshot=snap, allow_sources=set(hashes), expected_hashes=hashes,
                quiet=True)
            result = access.search("journal retention")
            assert result["items"] and result["diagnostics"]["dense"]
            assert result["requested_top_k"] == result["effective_top_k"] == result["max_top_k"] == 4
            assert not result["warnings"]
            with patch.object(wiki_mcp, "search_parent_child", wraps=search.search_parent_child) as call:
                capped = access.search("journal retention", top_k=10)
                assert call.call_args.kwargs["k_neighbors"] == 4
            assert capped["requested_top_k"] == 10 and capped["effective_top_k"] == 4
            assert capped["warnings"][0]["code"] == "top_k_capped"
            assert capped["items"] == result["items"]
            more = wiki_mcp.WikiAccess(cfg, sources=["register.md", "long.md"], top_k=12)
            with patch.object(wiki_mcp, "search_parent_child", wraps=search.search_parent_child) as call:
                larger = more.search("journal retention", top_k=10)
                assert call.call_args.kwargs["k_neighbors"] == 10
            assert larger["effective_top_k"] == 10 and not larger["warnings"]
            assert file_state(path) == before
            assert [r["parent_ids"] for r in result["items"]] == [r["ids"] for r in direct]
            assert [r["indexed_context"] for r in result["items"]] == [r["block"] for r in direct]
            assert all(r["source"] != "other.md" for r in result["items"])
            assert file_state(path) == before
            outside = next(pid for pid, p in snap.parent_store.items() if p["source"] == "other.md")
            with patch.object(wiki_mcp, "search_parent_child", return_value=([{
                    "source": "other.md", "ids": [outside]}], [])):
                rejected(lambda: access.search("journal retention"))

            # A changed original must never be returned as current evidence.
            source = kb.source_path(cfg, "register.md")
            source.write_text("changed", encoding="utf-8")
            rejected(lambda: access.read_document("register.md"))
            result = access.search("journal retention")
            assert "register.md" in result["unavailable_sources"]
            assert all(r["source"] != "register.md" for r in result["items"])
            source.write_bytes(docs["register.md"].encode())
            # Derivative files may be missing in an old or partially restored KB.
            for name in (kb.KB_BM25, kb.AUTO_GLOSSARY_FILE):
                (path / name).unlink()
            rejected(lambda: access.list_documents())  # pinned revision changed
            access = wiki_mcp.WikiAccess(cfg, sources=["register.md"])
            before = file_state(path)
            result = access.search("journal retention")
            assert result["items"] and file_state(path) == before
            assert not (path / kb.KB_BM25).exists()
            assert not (path / kb.AUTO_GLOSSARY_FILE).exists()

        # No hash means no verified original or returned retrieval evidence.
        manifest = path / kb.KB_MANIFEST
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["documents"]["register.md"].pop("source_sha256")
        manifest.write_text(json.dumps(data), encoding="utf-8")
        access = wiki_mcp.WikiAccess(cfg, sources=["register.md"])
        listing = access.list_documents()
        assert not listing["documents"][0]["hash_recorded"]
        assert listing["unverified_documents"] == 1
        assert listing["warnings"][0]["code"] == "missing_source_hash"
        rejected(lambda: access.read_document("register.md"))
        no_index = access.search("journal")
        assert no_index["status"] == "no_searchable_index"
        assert no_index["warnings"][0]["code"] == "missing_source_hash"
        # A symlink is not an original, even if its bytes and hash match.
        if sys.platform != "win32":
            source = kb.source_path(cfg, "other.md")
            outside = path.parent / "outside.md"
            outside.write_bytes(source.read_bytes())
            source.unlink()
            source.symlink_to(outside)
            access = wiki_mcp.WikiAccess(cfg, sources=["other.md"])
            rejected(lambda: access.read_document("other.md"))


if __name__ == "__main__":
    test()
    test_tool_errors()
    test_independent_interval()
    test_converted_documents()
    test_read_cache()
    print("Wiki MCP scope, revisions, read-only search and pagination passed")
