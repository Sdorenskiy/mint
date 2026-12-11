"""Synthetic tests of graph matching, revision filters, bounded and comparable hybrid retrieval."""
import copy
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mint import graph_retrieval as g
from mint.kb import source_path


def rejects(fn, errors=(ValueError,g.db.GraphStoreError)):
    try:
        fn()
    except errors:
        return
    raise AssertionError("Expected failure")


def test_graph_matching():
    candidates = [{"id":"a","resolved_id":"a","name_key":"source a"},
                  {"id":"b","resolved_id":"a","name_key":"источник"},
                  {"id":"c","resolved_id":"c","name_key":"transit"}]
    assert g._graph_seeds("ИСТОЧНИК и Transit",candidates,None)==(["a","c"],False)
    assert g._graph_seeds("source ab transitory",candidates,None)==([],False)
    assert g._graph_seeds("unknown",candidates,"a")==(["a"],False)
    rejects(lambda:g._graph_seeds("unknown",candidates,"b"))
    with patch.object(g,"MAX_GRAPH_SEARCH_SEEDS",1):
        assert g._graph_seeds("Source A and transit",candidates,None)==(["a"],True)
    claim={"id":"claim","claim_type":"connection","source":"a","target":"c",
           "phase":"planned","kind":"transfer","object":"events","condition":""}
    rows=[{"claim":claim,"status":"pending"}]
    proof={"id":"proof","source":"a.md","source_sha256":"a"*64,
           "parsed_sha256":"b"*64,"role":"architecture","quote":"Source A sends to transit."}
    verified={"a.md":"a"*64}
    mapping={"a":"a","c":"c"}
    names={"a":"source a","c":"transit"}
    found,stale,invalid,omitted=g._graph_claim_rows(rows,{"claim":[proof]},verified,mapping,names)
    assert found[0]["proofs"]==[proof] and found[0]["id"]=="G1"
    assert (stale,invalid,omitted)==(0,0,0)
    stale_proof={**proof,"source_sha256":"c"*64}
    assert g._graph_claim_rows(rows,{"claim":[proof,stale_proof]},verified,mapping,names)==([],1,0,0)
    assert g._graph_claim_rows(rows,{},verified,mapping,names)==([],0,1,0)
    with patch.object(g,"MAX_GRAPH_SEARCH_BYTES",1):
        assert g._graph_claim_rows(rows,{"claim":[proof]},verified,mapping,names)==([],0,0,1)


def test_hybrid_retrieval():
    with TemporaryDirectory() as temp:
        cfg=SimpleNamespace(kb_path=Path(temp)/"kb",max_query_chars=600,cascade_split_chars=600)
        files={"a.md":"Source A sends data.", "b.md":"Transit accepts events.",
               "stale.md":"Revised file.", "unindexed.md":"Not indexed.", "other.md":"Not selected."}
        for name, text in files.items():
            path=source_path(cfg,name)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(text,encoding="utf-8")
        hashes={name:sha256(source_path(cfg,name).read_bytes()).hexdigest() for name in files}
        docs=[{"name":name,"hash":("0"*64 if name=="stale.md" else hashes[name])}
              for name in files if name!="other.md"]
        parents={str(i):{"source":name,"text":text,"heading_path":"Architecture"}
                 for i,(name,text) in enumerate(files.items())}
        snap=SimpleNamespace(parent_store=parents,documents={name:{"source_sha256":h}
                             for name,h in hashes.items() if name!="unindexed.md"})
        current={"generation":2,"selection":"selection","documents":docs}
        graph={"selection":"selection","generation":2,"documents":docs,"seed_ids":["a"],
               "seeds":["source a"],"rows":[{"id":"G1","claim_type":"connection",
                   "source_id":"a","target_id":"b","source":"source a","target":"transit",
                   "proofs":[{"source":"a.md","source_sha256":hashes["a.md"]}]}],
               "diagnostics":{"stale_claims":0},"unverified_sources":["stale.md"]}
        queries=[]
        def search(query,conf,**kwargs):
            assert kwargs["allow_sources"]=={"a.md","b.md"}
            assert kwargs["expected_hashes"]=={n:hashes[n] for n in ("a.md","b.md")}
            assert kwargs["snapshot"] is snap and kwargs["quiet"]
            queries.append(query)
            return ([{"ids":["0","2","3","4"]}] if query=="Source A" else [{"ids":["1","0"]}]),[]
        with patch.object(g.catalog,"read_graph_catalog",return_value=current), \
                patch.object(g,"retrieve_graph_evidence",side_effect=lambda *args,**kwargs:copy.deepcopy(graph)) as graph_call, \
                patch.object(g,"_graph_load_snapshot",return_value=snap), \
                patch.object(g,"_graph_text_search",side_effect=search):
            baseline=g.retrieve_graph_search(cfg,None,"Source A",mode="text",expected_generation=2)
            assert graph_call.call_count==0 and baseline["graph"] is None
            assert queries==["Source A"]
            assert baseline["text"]["unverified_sources"]==["stale.md","unindexed.md"]
            assert baseline["text"]["omitted_fragments"]==3
            hybrid=g.retrieve_graph_search(cfg,None,"Source A",mode="hybrid",expected_generation=2)
            assert queries==["Source A","Source A","Source A — transit"]
            assert hybrid["text"]["rows"][:1]==baseline["text"]["rows"]
            assert [r["channel"] for r in hybrid["text"]["rows"]]==["baseline","expansion"]
            assert [r["source"] for r in hybrid["text"]["rows"]]==["a.md","b.md"]
            assert hybrid["graph"]["rows"][0]["id"]=="G1"
            graph_only=g.retrieve_graph_search(cfg,None,"Source A",mode="graph",expected_generation=2)
            assert graph_only["text"] is None and len(queries)==3
            rejects(lambda:g.retrieve_graph_search(cfg,None,"Source A",mode="text",expected_generation=1))
            source_path(cfg,"a.md").write_text("Edited",encoding="utf-8")
            graph_only=g.retrieve_graph_search(cfg,None,"Source A",mode="graph",expected_generation=2)
            assert not graph_only["graph"]["rows"] and graph_only["graph"]["diagnostics"]["stale_claims"]==1
        with patch.object(g.catalog,"read_graph_catalog",side_effect=[current,{**current,"generation":3}]), \
                patch.object(g,"_graph_text_retrieval",return_value={"rows":[]}):
            rejects(lambda:g.retrieve_graph_search(cfg,None,"Source A",mode="text",expected_generation=2))


if __name__=="__main__":
    test_graph_matching()
    test_hybrid_retrieval()
    print("Graph retrieval checks passed")
