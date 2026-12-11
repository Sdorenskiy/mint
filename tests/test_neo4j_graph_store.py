"""Graph identity/provenance tests. --live uses a disposable real Neo4j database."""
import copy
import os
import sys
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import graph_records as g, neo4j_graph_store as db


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


if __name__ == "__main__":
    unit()
    if "--live" in sys.argv:
        live()
    print("Neo4j graph checks passed")
