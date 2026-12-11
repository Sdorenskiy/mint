"""Synthetic graph provenance and direction tests, no external graph or MCP."""
import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import project_graph as graph, draft_full_context as full
from mint.kb import source_path


def test():
    text = "Source A sends reports to Transit B. Transit B forwards reports to Store C. Store C returns receipts to Transit B."
    doc = {"id": "D1", "name": "design.md", "role": "architecture", "markdown": text}
    def node(i, name, quote):
        return {"id": i, "name": name, "description": "", "phase": "planned",
                "evidence": [{"document": "D1", "quote": quote}]}
    def edge(a, b, quote):
        return {"source": a, "target": b, "kind": "delivery", "object": "reports",
                "condition": "", "phase": "planned", "evidence": [{"document": "D1", "quote": quote}]}
    raw = {"nodes": [node("S1", "Source A", text), node("S2", "Transit B", text), node("S3", "Store C", text)],
           "edges": [edge("S1","S2", "Source A sends reports to Transit B."),
                     edge("S2","S3", "Transit B forwards reports to Store C."),
                     edge("S3","S2", "Store C returns receipts to Transit B.")]}
    result = graph.parse_project_graph(json.dumps(raw), [doc])
    assert len(result["nodes"]) == 3 and len(result["edges"]) == 3
    fenced = "Result:\n" + chr(96)*3 + "json\n" + json.dumps(raw) + "\n" + chr(96)*3
    assert graph.parse_project_graph(fenced, [doc]) == result
    for invalid in (fenced + "\n" + fenced, "{bad", "{\"nodes\": []}"):
        try:
            graph.parse_project_graph(invalid, [doc])
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid graph accepted")
    assert result["rejected"] == {"nodes": 0, "edges": 0}
    assert [(e["source"], e["target"]) for e in result["edges"]] == [("S1","S2"),("S2","S3"),("S3","S2")]
    assert result["edges"][0]["evidence"][0]["quote"] in text
    assert result["edges"][0]["evidence"][0]["parsed_sha256"] == full._digest(text)
    assert len(graph.graph_neighbors(result, "S1")[0]) == 2
    svg, hidden = graph.graph_svg(result, "S2")
    assert hidden == 0 and svg.count('marker-end=') == 3 and "Transit B" in svg
    altered = copy.deepcopy(raw)
    altered["edges"][0]["evidence"][0]["quote"] = "invented"
    altered["edges"][1]["target"] = "S999"
    altered["edges"].append(edge("S1","S3", "Source A sends reports to Transit B."))
    altered["nodes"].append(node("S4", "Imaginary", text))
    bad = graph.parse_project_graph(json.dumps(altered), [doc])
    assert bad["rejected"] == {"nodes":1,"edges":3} and len(bad["edges"]) == 1
    unsafe = copy.deepcopy(result)
    unsafe["nodes"][0]["name"] = "<script>alert(1)</script>"
    assert "<script>" not in graph.graph_svg(unsafe)[0]
    # Full-context input and source revisions are checked before and after the call.
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp)/"kb", llm_context_known=True,
                              llm_context_tokens=100000, max_tokens=4000, llm_model="mock")
        p = source_path(cfg, "design.md")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        prepared = {"hashes": {"design.md": graph.sha256(p.read_bytes()).hexdigest()},
                    "revisions": {"design.md": full._digest(text)},
                    "markdown": {"design.md": text}, "template": "not evidence",
                    "template_hash": "template", "sections": []}
        def model(system, content, cfg, **kw):
            payload = json.loads(content)
            assert payload["documents"] == [doc] and payload["template"] == ""
            return json.dumps(raw)
        with patch.object(full, "ask_llm", side_effect=model):
            built = graph.build_project_graph(cfg, prepared, {"design.md": "architecture"})
        assert built["format"] == "mint-project-graph/1" and len(built["edges"]) == 3
        roles = {"design.md": "architecture"}
        with patch.object(full, "prepare_atomic_sources", return_value={
                "hashes": prepared["hashes"], "revisions": prepared["revisions"],
                "markdown": prepared["markdown"], "sections": [], "spans": [], "issues": []}):
            standalone = full.prepare_graph_sources(cfg, ["design.md"])
        assert standalone["template"] == "" and graph.graph_signature(standalone, roles) == graph.graph_signature(prepared, roles)
        for response, expected in (("broken {", "invalid_json"), ('{"nodes":[]}', "invalid_schema"),
                                   ("⚠️ Ответ обрезан", "response_truncated"), ("❌ private body", "model_error")):
            with patch.object(full, "ask_llm", return_value=response):
                try:
                    graph.build_project_graph(cfg, standalone, roles, output_tokens=8000)
                except graph.GraphBuildError as exc:
                    assert exc.code == expected and exc.diagnostics["request_sent"]
                    assert exc.diagnostics["output_tokens_reserved"] == 8000
                    assert response not in json.dumps(exc.diagnostics, ensure_ascii=False)
                else:
                    raise AssertionError("Missing graph failure")
        with patch.object(full, "ask_llm") as call:
            cfg.llm_context_known = False
            try:
                graph.build_project_graph(cfg, standalone, roles)
            except graph.GraphBuildError as exc:
                assert exc.code == "context_unknown" and not exc.diagnostics["request_sent"]
            else:
                raise AssertionError("Missing context failure")
            call.assert_not_called()
            cfg.llm_context_known = True
        p.write_text("changed", encoding="utf-8")
        try:
            graph.build_project_graph(cfg, prepared, {"design.md": "architecture"})
        except (ValueError, OSError):
            pass
        else:
            raise AssertionError("Stale originals accepted")


if __name__ == "__main__":
    test()
    print("Project graph checks passed")
