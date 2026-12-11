"""Synthetic A/B/C generation and revision-bound reference context regression."""
import copy
import json
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mint import draft_graph_context as d, draft_full_context as full
from mint import draft_full_review as review, draft_full_edit as edit
from mint import draft_change_analysis as change
from mint.kb import source_path
from mint.template_draft import DraftError


def reject(fn):
    try:
        fn()
    except (ValueError,d.db.GraphStoreError,DraftError):
        return
    raise AssertionError("Expected rejection")


def test_draft_graph_context():
    with TemporaryDirectory() as tmp:
        cfg=SimpleNamespace(kb_path=Path(tmp)/"kb",max_query_chars=600,cascade_split_chars=600,
                            llm_context_known=True,llm_context_tokens=100000,max_tokens=4000,llm_model="mock")
        config=SimpleNamespace(uri="bolt://127.0.0.1:7687",user="test",database="neo4j",scope="test")
        texts={"base.md":"Target shall receive JSON.","wiki.md":"Target accepts XML.",
               "peer.md":"Target sends data to Peer.","unselected.md":"Not approved."}
        for n,t in texts.items():
            path=source_path(cfg,n)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(t,encoding="utf-8")
        hashes={n:sha256(source_path(cfg,n).read_bytes()).hexdigest() for n in texts}
        prepared={"hashes":{"base.md":hashes["base.md"]},"revisions":{"base.md":full._digest(texts["base.md"])},
                  "markdown":{"base.md":texts["base.md"]},"template":"template","template_hash":"T",
                  "sections":[{"index":1,"title":"Requirements"}]}
        roles={"base.md":"need"}
        ctx={"target":"Target","objective":"","scope":"","participants":""}
        catalogue={"signature":full._signature(prepared,roles),"context":ctx,
                   "functions":{"C1":{"name":"Receive","description":"Receive JSON"}},"diagnostics":{}}
        docs=[{"name":n,"hash":hashes[n]} for n in sorted(texts)]
        current={"generation":1,"selection":"a"*64,"documents":docs}
        sources=["wiki.md","peer.md"]
        selected=[row for row in docs if row["name"] in sources]
        snap=SimpleNamespace(parent_store={str(i):{"source":n,"text":t,"heading_path":"Current"}
                                           for i,(n,t) in enumerate(texts.items())},
                             documents={n:{"source_sha256":h} for n,h in hashes.items()})
        graph={"format":"mint-graph-evidence/1","selection":current["selection"],"generation":1,
               "phase":"all","seed_ids":["target"],"seeds":["target"],
               "rows":[{"id":"G1","claim_id":"b"*64,"claim_type":"connection","phase":"current",
                        "review":"pending","review_version":0,"provisional":True,
                        "source_id":"target","target_id":"peer","source":"target","target":"peer",
                        "original_source":"target","original_target":"peer","kind":"delivery",
                        "object":"data","condition":"","proofs":[{"id":"c"*64,"source":"peer.md",
                        "source_sha256":hashes["peer.md"],"parsed_sha256":"d"*64,
                        "role":"architecture","quote":texts["peer.md"]}]}],
               "documents":selected,"unverified_sources":[],
               "diagnostics":{"seeds_limited":False,"matched_claims":1,"rejected_claims":0,
                              "stale_claims":0,"invalid_claims":0,"candidate_omitted":0,"budget_omitted":0},
               "provisional":True}

        def graph_search(cfg,config,question,**kwargs):
            assert kwargs["sources"]==sources and kwargs["expected_generation"]==1
            return copy.deepcopy(graph)

        queries=[]
        def text_search(query,cfg,**kwargs):
            assert kwargs["allow_sources"]==set(sources)
            assert kwargs["expected_hashes"]=={n:hashes[n] for n in sources}
            queries.append(query)
            return ([{"ids":["1","0","3"]}] if " — peer" not in query else [{"ids":["2","1"]}]),[]

        with patch.object(d.db,"settings",return_value=config), \
                patch.object(d.catalog,"read_graph_catalog",return_value=current), \
                patch.object(d.g,"retrieve_graph_evidence",side_effect=graph_search) as graph_call, \
                patch.object(d.g,"_graph_load_snapshot",return_value=snap), \
                patch.object(d.g,"_graph_text_search",side_effect=text_search), \
                patch.object(d,"_draft_graph_validate_claims") as validate_claims:
            b=d.retrieve_draft_graph_context(cfg,prepared,"Target",["Receive"],sources,"text",
                                             expected_generation=1)
            assert graph_call.call_count==0 and validate_claims.call_count==0
            assert b["queries"]==["Target","Target — Receive"] and queries==b["queries"]
            assert b["graph_rows"]==[] and [r["source"] for r in b["text_rows"]]==["wiki.md"]
            c=d.retrieve_draft_graph_context(cfg,prepared,"Target",["Receive"],sources,"hybrid",
                                             expected_generation=1)
            assert graph_call.call_count==2 and len(c["graph_rows"])==1
            assert c["queries"]==b["queries"] and c["documents"]==b["documents"]
            assert [r for r in c["text_rows"] if r["channel"]=="baseline"]==b["text_rows"]
            assert [r["source"] for r in c["text_rows"]]==["wiki.md","peer.md"]
            assert c["diagnostics"]["text_queries"]==4
            assert d.draft_wiki_rows({"neo4j_context":c})==c["text_rows"]
            assert d.draft_wiki_rows({"neo4j_context":{"text_rows":[],"graph_rows":c["graph_rows"]}})==[]
            assert d._draft_graph_queries(cfg,"Target",["x"*1000]+list("abcde"))==(
                ["Target","Target — a","Target — b","Target — c"],3)

            calls=[]
            def model(system,content,cfg,**kwargs):
                payload=json.loads(content)
                assert payload["documents"]==[{"id":"D1","name":"base.md","role":"need","markdown":texts["base.md"]}]
                assert payload["template"]=="template"
                calls.append(payload)
                return "## Requirements\nReceive JSON."
            def generate(pack=None):
                return full.generate_full_context(cfg,prepared,roles,catalogue,ctx,["C1"],[1],
                                                  neo4j_context=pack)
            with patch.object(full,"ask_llm",side_effect=model):
                a_draft=generate()
                b_draft=generate(b)
                c_draft=generate(c)
                assert "neo4j_context" not in a_draft and "neo4j_context" not in calls[0]
                assert calls[1]["neo4j_context"]==d.draft_graph_wire(b)
                assert calls[2]["neo4j_context"]==d.draft_graph_wire(c)
                assert "database_id" not in calls[2]["neo4j_context"]
                assert c_draft["diagnostics"]["graph_rows"]==1
                assert b_draft["diagnostics"]["reference_mode"]=="text"
                assert c_draft["diagnostics"]["reference_mode"]=="hybrid"
                assert c_draft["diagnostics"]["source_chars"]==a_draft["diagnostics"]["source_chars"]
                assert review.validate_draft(cfg,prepared,roles,c_draft)["neo4j_context"]==c
                reject(lambda: full.generate_full_context(cfg,prepared,roles,catalogue,ctx,["C1"],[1],
                                                         reference_context={},neo4j_context=c))
                forged=copy.deepcopy(c)
                forged["text_rows"][0]["indexed_excerpt"]="Invented"
                reject(lambda:generate(forged))
                forged=copy.deepcopy(c)
                forged["sources"]=["base.md"]
                reject(lambda:generate(forged))
                reject(lambda:d.validate_draft_graph_context(cfg,prepared,c,target="Other"))
                with patch.object(d,"_draft_graph_validate_claims",side_effect=ValueError("review changed")):
                    reject(lambda:generate(c))
                assert len(calls)==3
                # Stored pack must be valid without re-running retrieval, then checked again after LLM.
                text_calls=len(queries)
                assert d.validate_draft_graph_context(cfg,prepared,c)==c
                assert len(queries)==text_calls
                with patch.object(d.catalog,"read_graph_catalog",return_value={**current,"generation":2}):
                    reject(lambda:generate(c))
                assert len(calls)==3

            def edit_model(system,content,cfg,**kwargs):
                payload=json.loads(content)
                assert payload["neo4j_context"]==d.draft_graph_wire(c)
                return json.dumps({"message":"Clarify","edits":[{"old":"Receive JSON.","new":"Accept JSON."}]})
            with patch.object(full,"ask_llm",side_effect=edit_model):
                proposal=edit.propose_edit(cfg,prepared,roles,c_draft,"Clarify")
                revised=edit.apply_edit(cfg,prepared,roles,c_draft,proposal)
            assert revised["neo4j_context"]==c and "Accept JSON." in revised["markdown"]
            project,wiki=change._change_sources(prepared,roles,review.validate_draft(cfg,prepared,roles,revised))
            assert project=={"D1":texts["base.md"]}
            assert wiki=={"W1":texts["wiki.md"],"W2":texts["peer.md"]}
            assert all(not k.startswith("G") for k in wiki)
            # A source changed during a model request: reject the returned draft.
            def changed_during_call(*args,**kwargs):
                source_path(cfg,"wiki.md").write_text("Changed",encoding="utf-8")
                return "## Requirements\nReceive JSON."
            with patch.object(full,"ask_llm",side_effect=changed_during_call):
                reject(lambda:generate(c))
            reject(lambda:review.validate_draft(cfg,prepared,roles,c_draft))


if __name__=="__main__":
    test_draft_graph_context()
    print("Draft graph context checks passed")
