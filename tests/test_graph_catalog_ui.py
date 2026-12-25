"""Real Streamlit widgets with a synthetic graph backend; no network or LLM."""
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    print("Streamlit not installed: graph UI smoke skipped")
    sys.exit(0)

from mint import neo4j_graph_store as db, graph_catalog as catalog, graph_view as view, graph_retrieval as retrieval
from mint.ui.graph_catalog_ui import _catalog_ui_fingerprint, neo4j_catalog_ui_enabled

a, b, s, claim, selection = (letter*64 for letter in "abcde")
cfg = db.GraphSettings("bolt://127.0.0.1:7687", "neo4j", "synthetic", "neo4j", "test")
prefix = "neo4j_catalog_"+_catalog_ui_fingerprint(cfg)[:20]
current = {"id": selection, "selection": selection, "generation": 1, "snapshot_ids": [s],
           "aliases": [], "documents": [{"name": "demo.md", "hash": a}],
           "candidates": [{"id": a, "name_key": "alpha", "resolved_id": a, "claims": 1},
                          {"id": b, "name_key": "beta", "resolved_id": b, "claims": 1}], "provisional": True}
nodes = [{"id": a, "name": "alpha", "aliases": [], "claims": 1},
         {"id": b, "name": "beta", "aliases": [], "claims": 1}]
edge = {"id": claim, "source": a, "target": b, "kind": "data", "object": "events",
        "condition": "", "phase": "current"}
page = {"snapshots": [{"id": s, "signature": a, "documents": current["documents"]}], "next_offset": None}
detail = {"claim": {"id": claim, "kind": "data", "object": "events"},
          "proofs": [{"source": "demo.md", "source_sha256": a, "parsed_sha256": b, "quote": "Alpha sends to Beta."}],
          "review": {"status": "pending", "comment": "", "version": 0}, "generation": 1, "selection": selection}


def read_view(config, *, focus=None, expected_generation=None):
    assert config == cfg and expected_generation == 1
    return {"nodes": nodes, "edges": [edge], "claims": [], "focus": focus, "generation": 1,
            "edges_limited": False, "claims_limited": False}


def preview(config, ids, *, aliases=()):
    assert config == cfg and ids == [s]
    return {**current, "aliases": list(aliases)}


def run_smoke():
    script = """
from mint.ui.graph_catalog_ui import render_neo4j_catalog
render_neo4j_catalog(object())
"""
    with patch.dict(os.environ, {"MINT_NEO4J_ENABLE": "1", "MINT_NEO4J_UI": "1"}), \
            patch.object(db, "settings", return_value=cfg), \
            patch.object(catalog, "read_graph_catalog", return_value=current) as read, \
            patch.object(catalog, "list_graph_snapshots", return_value=page), \
            patch.object(catalog, "preview_graph_catalog", side_effect=preview) as plan, \
            patch.object(catalog, "activate_graph_catalog", return_value=current) as activate, \
            patch.object(view, "read_active_graph", side_effect=read_view) as load_view, \
            patch.object(view, "read_active_claim", return_value=detail) as read_claim, \
            patch.object(retrieval, "retrieve_graph_search", return_value={"generation": 1,
                "graph": {"seeds":["alpha"],"rows":[{"id":"G1","claim_id":claim,"claim_type":"connection",
                    "source":"alpha","target":"beta","kind":"data","object":"events","condition":"",
                    "phase":"current","review":"pending","proofs":detail["proofs"]}],
                    "unverified_sources":[],"diagnostics":{"matched_claims":1,"rejected_claims":0,
                        "stale_claims":0,"invalid_claims":0,"candidate_omitted":0,"budget_omitted":0,
                        "seeds_limited":False}},
                "text":{"rows":[{"id":"W1","source":"demo.md","section":"Architecture","channel":"baseline",
                    "source_sha256":a,"parent_id":"P1","indexed_excerpt":"Alpha sends to Beta."}],
                    "queries":["alpha"],"failed_queries":0,"low_confidence_queries":0,
                    "omitted_fragments":0,"unverified_sources":[]}}) as search, \
            patch.object(view, "review_active_claim", return_value={"status": "confirmed", "comment": "ok", "version": 1}) as save:
        assert neo4j_catalog_ui_enabled()
        with patch.dict(os.environ, {"MINT_NEO4J_UI": "0"}):
            assert not neo4j_catalog_ui_enabled()
        at = AppTest.from_string(script, default_timeout=30).run()
        assert not at.exception and read.call_count == 0
        at.checkbox(key=prefix+"_trust").set_value(True).run()
        assert not at.exception and read.call_count == 0
        at.button(key=prefix+"_load").click().run()
        assert not at.exception and read.call_count == 1 and load_view.call_count == 1
        at.run()
        assert not at.exception and read.call_count == 1
        assert search.call_count == 0 and at.button(key=prefix+"_search_run").disabled
        at.text_input(key=prefix+"_search_question").set_value("alpha").run()
        assert search.call_count == 0
        at.button(key=prefix+"_search_run").click().run()
        assert not at.exception and search.call_count == 1
        assert search.call_args.kwargs == {"mode":"hybrid","expected_generation":1,"focus":None,"phase":"all"}
        assert at.selectbox(key=prefix+"_graph_result").value == "G1"
        assert at.selectbox(key=prefix+"_text_result").value == "W1"
        at.radio(key=prefix+"_search_mode").set_value("text").run()
        assert not at.exception and "search_result" not in at.session_state["neo4j_catalog_state"]["data"]
        at.button(key=prefix+"_search_run").click().run()
        assert not at.exception and search.call_count == 2
        assert search.call_args.kwargs["mode"] == "text"
        at.button(key=prefix+"_focus").click().run()
        assert not at.exception and load_view.call_count == 2
        at.button(key=prefix+"_claim").click().run()
        assert not at.exception and read_claim.call_count == 1
        review_key = prefix+"_review_"+claim[:16]+"_1_0"
        assert at.button(key=review_key+"_save").disabled
        at.selectbox(key=review_key+"_status").set_value("confirmed").run()
        at.text_area(key=review_key+"_comment").set_value("ok").run()
        at.checkbox(key=review_key+"_confirm").set_value(True).run()
        at.button(key=review_key+"_save").click().run()
        assert not at.exception and save.call_count == 1
        assert save.call_args.kwargs == {"status": "confirmed", "comment": "ok", "expected_generation": 1,
                                        "expected_version": 0, "confirm": True}
        at.button(key=prefix+"_preview").click().run()
        assert not at.exception and plan.call_count == 1 and activate.call_count == 0
        action = prefix+"_activate_"+selection[:16]+"_1"
        assert at.button(key=action).disabled
        at.checkbox(key=action+"_confirm").set_value(True).run()
        at.button(key=action).click().run()
        assert not at.exception and activate.call_count == 1
        assert activate.call_args.kwargs == {"aliases": [], "expected_generation": 1, "confirm": True}
        at.checkbox(key=prefix+"_trust").set_value(False).run()
        assert not at.exception and at.session_state["neo4j_catalog_state"]["data"] == {}
    print("Graph UI smoke passed")


def run_draft_graph_smoke():
    from mint import draft_graph_context as drafting
    from mint.ui import draft_graph_context_ui as ui
    prepared={"hashes":{"base.md":"1"*64},"revisions":{"base.md":"2"*64}}
    key="fixture_draft"
    p=key+"_draft_neo4j_"+drafting.draft_graph_database_id(cfg)[:16]
    cat={**current,"documents":[{"name":"demo.md","hash":a},{"name":"base.md","hash":b}]}
    def prepare_packet(_cfg,bases,target,functions,sources,mode,**kwargs):
        assert sources==["demo.md"] and mode=="hybrid"
        assert kwargs=={"focus":None,"expected_generation":1,"config":cfg}
        return {"signature":drafting.draft_graph_signature(bases,target,functions,sources,mode,None),
                "graph_rows":[{"id":"G1","claim_type":"system","name":"Alpha","phase":"current",
                               "review":"pending","description":"Fixture",
                               "proofs":[{"source":"demo.md","source_sha256":a,
                                          "parsed_sha256":b,"quote":"Alpha sends to Beta."}]}],
                "text_rows":[{"id":"W1","source":"demo.md","section":"Current","channel":"baseline",
                              "source_sha256":a,"indexed_excerpt":"Alpha sends to Beta."}],
                "diagnostics":{"seconds":1},"queries":["Alpha"]}
    script="""
import streamlit as st
from mint.ui.draft_graph_context_ui import render_draft_graph_context
mode=st.radio("mode",["hybrid","text"],key="fixture_mode")
render_draft_graph_context(object(),{"hashes":{"base.md":"1"*64},"revisions":{"base.md":"2"*64}},
                           "Alpha",[],["base.md","demo.md"],"fixture_draft",mode)
"""
    with patch.object(db,"settings",return_value=cfg), \
            patch.object(catalog,"read_graph_catalog",return_value=cat) as read, \
            patch.object(ui,"retrieve_draft_graph_context",side_effect=prepare_packet) as retrieve:
        at=AppTest.from_string(script).run()
        assert not at.exception and read.call_count==0
        at.checkbox(key=p+"_trust").set_value(True).run()
        assert read.call_count==0
        at.button(key=p+"_load").click().run()
        assert not at.exception and read.call_count==1
        assert at.multiselect(key=p+"_sources").options==["demo.md"]
        assert at.button(key=p+"_find").disabled
        at.multiselect(key=p+"_sources").set_value(["demo.md"]).run()
        assert retrieve.call_count==0 and not at.button(key=p+"_find").disabled
        at.button(key=p+"_find").click().run()
        assert not at.exception and retrieve.call_count==1
        assert at.session_state["full_neo4j_context"]["pack"]["graph_rows"][0]["id"]=="G1"
        at.run()
        assert read.call_count==1 and retrieve.call_count==1
        at.radio(key="fixture_mode").set_value("text").run()
        assert not at.exception and at.session_state["full_neo4j_context"]["pack"] is None
        at.checkbox(key=p+"_trust").set_value(False).run()
        assert at.session_state["full_neo4j_context"]["catalog"] is None
    print("Draft graph UI smoke passed")


def run_standalone_smoke():
    from mint.ui import graph_operator_ui as operator, project_graph_ui as ui
    from mint.project_graph import GraphBuildError
    prepared = {"hashes": {"demo.md": a}, "revisions": {"demo.md": b},
                "markdown": {"demo.md": "Alpha sends to Beta."}, "template": "", "sections": []}
    script = """
from mint.config import Settings
from mint.ui.graph_operator_ui import render_graph_operator
render_graph_operator(Settings(kb_dir="/synthetic", max_tokens=1500,
                                      llm_context_known=True, llm_context_tokens=100000,
                                      llm_model="fixture", chars_per_token=2.5))
"""
    failure = GraphBuildError("invalid_json", {"response_chars": 12, "request_sent": True,
                                               "output_tokens_reserved": 8000})
    with patch.dict(os.environ, {"MINT_NEO4J_ENABLE": "0", "MINT_NEO4J_UI": "0"}), \
            patch.object(operator, "list_kb_documents", return_value=(["demo.md"], 1)), \
            patch.object(operator, "_signature", return_value=("synthetic", ())), \
            patch.object(operator, "prepare_graph_sources", return_value=prepared) as prepare, \
            patch.object(ui, "build_project_graph", side_effect=failure) as build, \
            patch.object(db, "check") as db_check:
        at = AppTest.from_string(script).run()
        assert not at.exception and prepare.call_count == 0
        at.multiselect(key="graph_operator_sources").set_value(["demo.md"]).run()
        next(b for b in at.button if b.key.endswith("_prepare")).click().run()
        assert not at.exception and prepare.call_count == 1
        assert not at.get("file_uploader")
        next(b for b in at.button if b.key.endswith("_build")).click().run()
        assert not at.exception and build.call_count == 1 and db_check.call_count == 0
        assert build.call_args.kwargs == {"output_tokens": 8000}
        assert at.session_state["graph_operator_result_diagnostics"][1]["error_code"] == "invalid_json"
        assert len(at.error) == 1
        at.run()
        assert not at.exception and len(at.error) == 1 and build.call_count == 1
        unknown = script.replace("llm_context_known=True", "llm_context_known=False")
        with patch.object(ui, "load_window", return_value=None):
            at = AppTest.from_string(unknown).run()
            at.multiselect(key="graph_operator_sources").set_value(["demo.md"]).run()
            next(b for b in at.button if b.key.endswith("_prepare")).click().run()
            assert next(b for b in at.button if b.key.endswith("_build")).disabled
            next(n for n in at.number_input if "_window_" in n.key).set_value(100000).run()
            assert next(b for b in at.button if b.key.endswith("_build")).disabled
            next(c for c in at.checkbox if "_confirm_" in c.key).check().run()
            next(b for b in at.button if b.key.endswith("_build")).click().run()
            assert not at.exception and build.call_count == 2
            assert build.call_args.args[0].llm_context_known
            assert build.call_args.args[0].llm_context_tokens == 100000
    print("Standalone graph UI smoke passed")


if __name__ == "__main__":
    run_standalone_smoke()
    run_smoke()
    run_draft_graph_smoke()
