"""Local graph storage, revision protection and bounded context integration."""
import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import project_graph as g, project_graph_store as s, draft_full_context as full
from mint.kb import source_path


def reject(fn):
    try:
        fn()
    except (ValueError, OSError, TypeError, KeyError):
        return
    raise AssertionError("Expected rejection")


def test():
    text = "Source A sends data to Transit B. Transit B sends data to Store C. Island D is independent."
    roles = {"design.md": "architecture"}
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp)/"kb", llm_context_known=True,
                              llm_context_tokens=100000, max_tokens=4000, llm_model="mock")
        path = source_path(cfg, "design.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        prepared = {"hashes":{"design.md":g.sha256(path.read_bytes()).hexdigest()},
                    "revisions":{"design.md":full._digest(text)}, "markdown":{"design.md":text},
                    "template":"template", "template_hash":"T1",
                    "sections":[{"index":1,"title":"Requirements"}]}
        doc = full._payload(prepared, roles)["documents"][0]
        def proof(quote):
            return [{"document":"D1","quote":quote}]
        def node(i,name):
            return {"id":i,"name":name,"description":"","phase":"planned","evidence":proof(text)}
        def edge(a,b,quote):
            return {"source":a,"target":b,"kind":"delivery","object":"data","condition":"",
                    "phase":"planned","evidence":proof(quote)}
        raw = {"nodes":[node("S1","Source A"),node("S2","Transit B"),node("S3","Store C"),node("S4","Island D")],
               "edges":[edge("S1","S2","Source A sends data to Transit B."),
                        edge("S2","S3","Transit B sends data to Store C.")]}
        graph = {"format":"mint-project-graph/1","signature":g.graph_signature(prepared,roles),
                 "source_hashes":prepared["hashes"],"roles":roles,
                 **g.parse_project_graph(json.dumps(raw),[doc])}
        reject(lambda:s.load_project_graph(cfg,prepared,roles))
        saved = s.save_project_graph(cfg,prepared,roles,graph)
        assert s.load_project_graph(cfg,prepared,roles) == saved
        assert s.load_project_graph(cfg,{**prepared,"template_hash":"T2"},roles) == saved
        bad = copy.deepcopy(graph)
        bad["edges"][0]["evidence"][0]["quote"]="invented"
        reject(lambda:s.save_project_graph(cfg,prepared,roles,bad))
        assert s.load_project_graph(cfg,prepared,roles) == saved
        ctx = s.graph_context(cfg,prepared,roles,graph,"S1")
        assert [n["id"] for n in ctx["nodes"]] == ["S1","S2"]
        assert len(ctx["edges"]) == 1 and ctx["omitted_edges"] == 0
        with patch.object(s,"MAX_CONTEXT_EDGES",1):
            ctx2 = s.graph_context(cfg,prepared,roles,graph,"S2")
            assert len(ctx2["edges"]) == 1 and ctx2["omitted_edges"] == 1
        reject(lambda:s.graph_context(cfg,prepared,roles,graph,"S999"))
        catalogue = {"signature":full._signature(prepared,roles),"context":{"target":"Source A","objective":"","scope":"","participants":""},
                     "functions":{"C1":{"name":"Send","description":"Send data"}},"diagnostics":{}}
        def answer(system, content, cfg, **kw):
            payload=json.loads(content)
            assert payload["documents"] == [doc]
            assert payload["project_graph_context"]["focus"] == "S1"
            assert len(payload["project_graph_context"]["edges"]) == 1
            return "## Requirements\nSend data."
        with patch.object(full,"ask_llm",side_effect=answer):
            result=full.generate_full_context(cfg,prepared,roles,catalogue,catalogue["context"],["C1"],[1],
                                              project_graph=graph,graph_focus="S1")
        assert result["graph_context"]["edges"] == 1
        path.write_text("changed",encoding="utf-8")
        reject(lambda:s.load_project_graph(cfg,prepared,roles))
        reject(lambda:s.graph_context(cfg,prepared,roles,graph,"S1"))


if __name__ == "__main__":
    test()
    print("Project graph storage and context checks passed")
