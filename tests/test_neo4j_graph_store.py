"""Graph identity/provenance tests. --live uses a disposable real Neo4j database."""
import copy
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import graph_records as g, neo4j_graph_store as db, graph_catalog as catalog, graph_view as view, graph_retrieval as retrieval
from mint import draft_graph_context as drafting


def fixture():
    quote = "Source A sends data to Transit B."
    proof = [{"document": "D1", "source": "design.md", "role": "architecture",
              "parsed_sha256": "b"*64, "quote": quote}]
    return {"format": "mint-project-graph/1", "signature": "c"*64,
            "source_hashes": {"design.md": "a"*64, "unused.md": "d"*64},
            "roles": {"design.md": "architecture", "unused.md": "architecture"},
            "nodes": [{"id": "S1", "name": "Source A", "phase": "current",
                       "description": "", "evidence": proof},
                      {"id": "S2", "name": "Transit B", "phase": "current",
                       "description": "", "evidence": proof}],
            "edges": [{"id": "E1", "source": "S1", "target": "S2", "kind": "delivery",
                       "object": "data", "condition": "", "phase": "current", "evidence": proof}],
            "rejected": {"nodes": 0, "edges": 0}, "requires_expert_review": True}


def changed(graph):
    updated = copy.deepcopy(graph)
    updated["edges"][0]["phase"] = "planned"
    updated["source_hashes"]["design.md"] = "e"*64
    updated["signature"] = "f"*64
    return updated


def rejects(fn):
    try:
        fn()
    except (ValueError, db.GraphStoreError):
        return
    raise AssertionError("Expected rejection")


def unit():
    assert view._view_nodes([{"id": "a", "resolved_id": "a", "name_key": "a", "claims": 2},
                             {"id": "b", "resolved_id": "a", "name_key": "b", "claims": 1}]) == [
        {"id": "a", "name": "a", "aliases": ["b"], "claims": 3}]
    rejects(lambda: view.review_active_claim(None, "a", status="invalid", comment="",
                                             expected_generation=1, expected_version=0, confirm=True))
    graph = fixture()
    a = g.graph_records("test", graph)
    assert a == g.graph_records("test", graph)
    b = g.graph_records("test", changed(graph))
    assert a["snapshot"]["id"] != b["snapshot"]["id"]
    assert a["systems"] == b["systems"]
    assert a["assertions"][2]["phase"] == "current" and b["assertions"][2]["phase"] == "planned"
    assert a["assertions"][2]["source"] == a["systems"][0]["id"]
    assert a["assertions"][2]["target"] == a["systems"][1]["id"]
    assert a["proofs"][2]["quote"] == graph["edges"][0]["evidence"][0]["quote"]
    assert len(a["documents"]) == 2
    assert a["proofs"][2]["revision"] != b["proofs"][2]["revision"]
    assert a["systems"][0]["id"] != g.graph_records("other", graph)["systems"][0]["id"]
    rejects(lambda: g.graph_records("../escape", graph))
    with patch.dict(os.environ, {}, clear=True):
        assert not db.enabled()
        rejects(db.settings)
        rejects(lambda: db.save_neo4j_project_graph(None, None, None, None))
    env = {"MINT_NEO4J_ENABLE": "1", "MINT_NEO4J_URI": "bolt://127.0.0.1:7687",
           "MINT_NEO4J_USER": "neo4j", "MINT_NEO4J_PASSWORD": "test-secret",
           "MINT_NEO4J_SCOPE": "test"}
    with patch.dict(os.environ, env, clear=True):
        assert db.settings().scope == "test"
        assert "test-secret" not in repr(db.settings())
        with patch.dict(os.environ, {"MINT_NEO4J_URI": "bolt://example.invalid:7687"}):
            rejects(db.settings)
        with patch.dict(os.environ, {"MINT_NEO4J_URI": "bolt+s://name:secret@host:7687"}):
            rejects(db.settings)
        with patch.dict(os.environ, {"MINT_NEO4J_URI": "bolt+s://host:7687"}):
            assert db.settings().uri == "bolt+s://host:7687"


def independent_graph():
    graph = fixture()
    graph["signature"] = "7"*64
    graph["source_hashes"] = {"another.md": "8"*64}
    graph["roles"] = {"another.md": "architecture"}
    graph["nodes"][1]["name"] = "Transit Alias"
    for row in graph["nodes"] + graph["edges"]:
        for proof in row["evidence"]:
            proof["source"] = "another.md"
            proof["quote"] = "Source A sends data to Transit Alias."
    return graph


def catalog_unit():
    a, b, c = ("a"*64, "b"*64, "c"*64)
    rows = [{"id": a, "documents": [{"name": "a.md", "hash": "1"*64}]},
            {"id": b, "documents": [{"name": "b.md", "hash": "2"*64}]}]
    candidates = [{"id": a, "name_key": "alpha", "claims": 2},
                  {"id": b, "name_key": "beta", "claims": 1},
                  {"id": c, "name_key": "gamma", "claims": 1}]
    plan = catalog._catalog_plan("test", [b, a], rows, candidates, [(b, a)])
    assert plan == catalog._catalog_plan("test", [a, b], rows[::-1], candidates[::-1], [(b, a)])
    assert plan["candidates"][1]["resolved_id"] == a
    assert plan["candidates"][0]["claims"] == 2
    assert plan["snapshot_ids"] == [a, b]
    rejects(lambda: catalog._catalog_plan("test", [a, a], rows, candidates, []))
    rejects(lambda: catalog._catalog_plan("test", [a, c], rows, candidates, []))
    rejects(lambda: catalog._catalog_plan("test", [a, b], rows, candidates, [(a, b), (b, c)]))
    rejects(lambda: catalog._catalog_plan("test", [a, b], rows, candidates, [(a, b), (b, a)]))
    rejects(lambda: catalog._catalog_plan("test", [a, b], rows, candidates, [(a, a)]))
    rejects(lambda: catalog._catalog_plan("test", [a, b], rows, candidates, [(a, "d"*64)]))
    rejects(lambda: catalog._catalog_plan("test", [a, b], rows, candidates, [(a, b), (a, c)]))
    overlap = copy.deepcopy(rows)
    overlap[1]["documents"][0]["name"] = "a.md"
    rejects(lambda: catalog._catalog_plan("test", [a, b], overlap, candidates, []))
    overlap[1]["documents"][0]["hash"] = "1"*64
    rejects(lambda: catalog._catalog_plan("test", [a, b], overlap, candidates, []))
    rejects(lambda: catalog.activate_graph_catalog(None, [a], expected_generation=0))
    rejects(lambda: catalog.activate_graph_catalog(None, [a], expected_generation=True, confirm=True))


def catalog_live(cfg, a, b):
    first, revised = a["snapshot"]["id"], b["snapshot"]["id"]
    other = g.graph_records(cfg.scope, independent_graph())
    extra = db._persist(cfg, other)
    assert catalog.read_graph_catalog(cfg)["generation"] == 0
    assert catalog.read_graph_catalog(cfg)["snapshot_ids"] == []
    page = catalog.list_graph_snapshots(cfg)
    assert {s["id"] for s in page["snapshots"]} == {first, revised, extra}
    assert page["next_offset"] is None
    assert catalog.list_graph_snapshots(cfg, offset=3)["snapshots"] == []
    preview = catalog.preview_graph_catalog(cfg, [extra, first])
    assert len(preview["documents"]) == 3
    names = {c["name_key"]: c for c in preview["candidates"]}
    assert len(names) == 3 and names["source a"]["claims"] == 2
    alias = (names["transit alias"]["id"], names["transit b"]["id"])
    assert catalog.read_graph_catalog(cfg)["generation"] == 0
    rejects(lambda: catalog.activate_graph_catalog(cfg, [first, revised], expected_generation=0, confirm=True))
    rejects(lambda: catalog.activate_graph_catalog(cfg, ["0"*64], expected_generation=0, confirm=True))
    assert catalog.read_graph_catalog(cfg)["generation"] == 0
    selected = catalog.activate_graph_catalog(cfg, [first, extra], aliases=[alias],
                                              expected_generation=0, confirm=True)
    assert selected["generation"] == 1
    assert catalog.read_graph_catalog(cfg) == selected
    assert next(c for c in selected["candidates"] if c["id"] == alias[0])["resolved_id"] == alias[1]
    overview = view.read_active_graph(cfg, expected_generation=1)
    assert len(overview["nodes"]) == 2 and len(overview["edges"]) == 2
    assert {e["target"] for e in overview["edges"]} == {alias[1]}
    assert {e["original_target"] for e in overview["edges"]} == set(alias)
    assert next(n for n in overview["nodes"] if n["id"] == alias[1])["aliases"] == ["transit alias"]
    focus = view.read_active_graph(cfg, focus=alias[1], expected_generation=1)
    assert len(focus["claims"]) == 2 and len(focus["edges"]) == 2
    with patch.object(view, "GRAPH_VIEW_LIMIT", 1):
        limited = view.read_active_graph(cfg, focus=alias[1], expected_generation=1)
        assert len(limited["edges"]) == 1 and limited["edges_limited"]
    claim_id = a["assertions"][2]["id"]
    detail = view.read_active_claim(cfg, claim_id, expected_generation=1)
    assert detail["proofs"][0]["quote"] == fixture()["edges"][0]["evidence"][0]["quote"]
    assert detail["proofs"][0]["source_sha256"] == "a"*64
    assert detail["review"] == {"status": "pending", "comment": "", "version": 0}
    rejects(lambda: view.review_active_claim(cfg, claim_id, status="confirmed", comment="",
                                             expected_generation=1, expected_version=0))
    review = view.review_active_claim(cfg, claim_id, status="confirmed", comment="checked",
                                      expected_generation=1, expected_version=0, confirm=True)
    assert review == {"status": "confirmed", "comment": "checked", "version": 1}
    rejects(lambda: view.review_active_claim(cfg, claim_id, status="rejected", comment="stale",
                                             expected_generation=1, expected_version=0, confirm=True))
    saved = view.read_active_claim(cfg, claim_id, expected_generation=1)
    assert saved["review"] == review and saved["claim"] == detail["claim"] and saved["proofs"] == detail["proofs"]
    rejects(lambda: view.read_active_claim(cfg, b["assertions"][2]["id"], expected_generation=1))
    rejects(lambda: view.read_active_graph(cfg, focus=alias[0], expected_generation=1))
    hashes = {"design.md": "a"*64, "unused.md": "d"*64, "another.md": "8"*64}
    with patch.object(retrieval, "_graph_file_hash", side_effect=lambda cfg,name: hashes.get(name)):
        pack = retrieval.retrieve_graph_search(None,cfg,"Transit Alias",mode="graph",expected_generation=1)
        evidence = pack["graph"]
        assert pack["text"] is None and evidence["seed_ids"] == [alias[1]]
        assert len(evidence["rows"]) == 4 and evidence["diagnostics"]["matched_claims"] == 4
        returned = next(row for row in evidence["rows"] if row["claim_id"] == claim_id)
        assert returned["review"] == "confirmed" and returned["phase"] == "current"
        assert returned["target_id"] == alias[1] and returned["proofs"][0]["quote"] == detail["proofs"][0]["quote"]
        assert retrieval._graph_expanded_queries("Transit Alias",evidence,600) == ["Transit Alias — source a"]
        no_match = retrieval.retrieve_graph_evidence(None,cfg,"Transit Aliases",expected_generation=1)
        assert not no_match["rows"] and not no_match["seed_ids"]
        focused = retrieval.retrieve_graph_evidence(None,cfg,"unknown",focus=alias[1],expected_generation=1)
        assert len(focused["rows"]) == 4
        planned = retrieval.retrieve_graph_evidence(None,cfg,"Transit Alias",phase="planned",expected_generation=1)
        assert not planned["rows"]
        scoped = retrieval.retrieve_graph_evidence(None,cfg,"Transit Alias",expected_generation=1,
                                                    sources=["design.md"])
        assert len(scoped["rows"]) == 2
        assert {p["source"] for row in scoped["rows"] for p in row["proofs"]} == {"design.md"}
        rejects(lambda: retrieval.retrieve_graph_evidence(None,cfg,"Transit Alias",
                       expected_generation=1,sources=["not-active.md"]))
        prepared = {"hashes":{"base.md":"1"*64},"revisions":{"base.md":"2"*64}}
        conf = SimpleNamespace(max_query_chars=600,cascade_split_chars=600)
        empty_text = {"rows":[],"queries":[],"unverified_sources":["design.md"],
                      "failed_queries":0,"low_confidence_queries":0,"omitted_fragments":0}
        with patch.object(retrieval,"_graph_text_retrieval",return_value=empty_text):
            packet = drafting.retrieve_draft_graph_context(
                conf,prepared,"Transit Alias",[],["design.md"],"hybrid",
                expected_generation=1,config=cfg)
        assert len(packet["graph_rows"]) == 2 and not packet["text_rows"]
        assert drafting.validate_draft_graph_context(conf,prepared,packet,config=cfg) == packet
        forged = copy.deepcopy(packet)
        forged["graph_rows"][0]["proofs"][0]["quote"] = "Invented"
        rejects(lambda: drafting.validate_draft_graph_context(conf,prepared,forged,config=cfg))
        view.review_active_claim(cfg,claim_id,status="confirmed",comment="rechecked",
                                 expected_generation=1,expected_version=1,confirm=True)
        rejects(lambda: drafting.validate_draft_graph_context(conf,prepared,packet,config=cfg))
        hashes["design.md"] = "f"*64
        stale = retrieval.retrieve_graph_evidence(None,cfg,"Transit Alias",expected_generation=1)
        assert stale["diagnostics"]["stale_claims"] == 2 and len(stale["rows"]) == 2
        hashes["design.md"] = "a"*64
        view.review_active_claim(cfg,claim_id,status="rejected",comment="incorrect",
                                 expected_generation=1,expected_version=2,confirm=True)
        rejected = retrieval.retrieve_graph_evidence(None,cfg,"Transit Alias",expected_generation=1)
        assert rejected["diagnostics"]["rejected_claims"] == 1 and len(rejected["rows"]) == 3
        assert claim_id not in {row["claim_id"] for row in rejected["rows"]}
    repeated = catalog.activate_graph_catalog(cfg, [extra, first], aliases=[alias],
                                              expected_generation=1, confirm=True)
    assert repeated == selected
    rejects(lambda: catalog.activate_graph_catalog(cfg, [revised, extra],
                                                    expected_generation=0, confirm=True))
    rejects(lambda: catalog.activate_graph_catalog(cfg, [first], aliases=[alias],
                                                    expected_generation=1, confirm=True))
    assert catalog.read_graph_catalog(cfg) == selected
    updated = catalog.activate_graph_catalog(cfg, [revised, extra], aliases=[alias],
                                             expected_generation=1, confirm=True)
    assert updated["generation"] == 2
    assert next(d for d in updated["documents"] if d["name"] == "design.md")["hash"] == "e"*64
    assert first not in updated["snapshot_ids"]
    rejects(lambda: view.read_active_graph(cfg, expected_generation=1))
    rejects(lambda: view.read_active_claim(cfg, claim_id, expected_generation=2))
    rejects(lambda: view.review_active_claim(cfg, claim_id, status="rejected", comment="stale",
                                             expected_generation=1, expected_version=1, confirm=True))
    updated_view = view.read_active_graph(cfg, expected_generation=2)
    assert claim_id not in {e["id"] for e in updated_view["edges"]}
    revised_detail = view.read_active_claim(cfg, b["assertions"][2]["id"], expected_generation=2)
    assert revised_detail["review"]["version"] == 0
    assert revised_detail["proofs"][0]["source_sha256"] == "e"*64
    hashes["design.md"] = "e"*64
    with patch.object(retrieval, "_graph_file_hash", side_effect=lambda cfg,name: hashes.get(name)):
        revised_search = retrieval.retrieve_graph_evidence(None,cfg,"Transit Alias",expected_generation=2,phase="planned")
        assert [row["claim_id"] for row in revised_search["rows"]] == [b["assertions"][2]["id"]]
        assert revised_search["rows"][0]["review"] == "pending"
        rejects(lambda: retrieval.retrieve_graph_evidence(None,cfg,"Transit Alias",expected_generation=1))
    assert {s["id"] for s in catalog.list_graph_snapshots(cfg)["snapshots"]} == {first, revised, extra}
    with db._driver(cfg) as driver, driver.session(database=cfg.database) as session:
        assert session.run("""MATCH (:MintGraphCatalog {scope:$scope})-[:HAS_SELECTION]->(v:MintGraphSelection)
RETURN count(v) AS n""", scope=cfg.scope).single()["n"] == 2
        assert session.run("""MATCH (v:MintGraphSelection {id:$id})-[:SELECTS]->(s:MintSnapshot)
RETURN count(s) AS n""", id=updated["selection"]).single()["n"] == 2
    with patch.dict(os.environ, {"MINT_NEO4J_SCOPE": cfg.scope + "-other"}):
        foreign = db.settings()
        foreign_id = db._persist(foreign, g.graph_records(foreign.scope, fixture()))
        rejects(lambda: catalog.preview_graph_catalog(cfg, [foreign_id]))
        assert catalog.read_graph_catalog(foreign)["generation"] == 0
    cleared = catalog.activate_graph_catalog(cfg, [], expected_generation=2, confirm=True)
    assert cleared["generation"] == 3 and cleared["snapshot_ids"] == []
    assert catalog.read_graph_catalog(cfg) == cleared
    assert view.read_active_graph(cfg, expected_generation=3)["nodes"] == []


def live():
    # CI disposable server only; no destructive commands or real user data.
    scope = "ci-" + uuid4().hex
    with patch.dict(os.environ, {"MINT_NEO4J_SCOPE": scope}):
        cfg = db.settings()
        db.check(cfg)
        db.initialize(cfg)
        db.initialize(cfg)
        a = g.graph_records(scope, fixture())
        b = g.graph_records(scope, changed(fixture()))
        assert db._persist(cfg, a) == a["snapshot"]["id"]
        assert db._persist(cfg, a) == a["snapshot"]["id"]
        db._persist(cfg, b)
        with db._driver(cfg) as driver, driver.session(database=cfg.database) as session:
            counts = session.run("""MATCH (n:MintGraphRecord {scope:$scope})
RETURN labels(n) AS labels, count(n) AS n""", scope=scope).data()
            by_label = {next(l for l in row["labels"] if l != "MintGraphRecord"):row["n"] for row in counts}
            assert by_label == {"MintSnapshot": 2, "MintSystem": 2,
                                "MintDocumentRevision": 3, "MintAssertion": 6, "MintEvidence": 6}, by_label
            rows = session.run("""MATCH (s:MintSnapshot {scope:$scope})-[:HAS_ASSERTION]->(a:MintAssertion)
MATCH (a)-[:FROM_SYSTEM]->(x:MintSystem), (a)-[:TO_SYSTEM]->(y:MintSystem)
MATCH (a)-[:SUPPORTED_BY]->(p:MintEvidence)-[:FROM_REVISION]->(d:MintDocumentRevision)
RETURN a.phase AS phase,x.name_key AS source,y.name_key AS target,p.quote AS quote,
d.source_sha256 AS hash ORDER BY phase""", scope=scope).data()
            assert len(rows) == 2, rows
            assert [r["phase"] for r in rows] == ["current", "planned"]
            assert [r["hash"] for r in rows] == ["a"*64, "e"*64]
            assert all(r["source"] == "source a" and r["target"] == "transit b"
                       and r["quote"] == "Source A sends data to Transit B." for r in rows)
        # Force a real transaction failure after the first successful write.
        broken = copy.deepcopy(g.graph_records(scope + "-rollback", {**fixture(), "signature": "9"*64}))
        broken["systems"][0]["unsupported"] = {"nested": "map property"}
        rejects(lambda: db._persist(cfg, broken))
        with db._driver(cfg) as driver, driver.session(database=cfg.database) as session:
            assert session.run("MATCH (s:MintSnapshot {id:$id}) RETURN count(s) AS n",
                               id=broken["snapshot"]["id"]).single()["n"] == 0
            assert session.run("MATCH (n:MintGraphRecord {scope:$scope}) RETURN count(n) AS n",
                               scope=scope + "-rollback").single()["n"] == 0
        catalog_live(cfg, a, b)


if __name__ == "__main__":
    unit()
    catalog_unit()
    if "--live" in sys.argv:
        live()
    print("Neo4j graph checks passed")
