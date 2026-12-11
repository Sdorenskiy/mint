"""Bounded active Neo4j graph view and non-destructive expert review overlay."""
import re

from . import graph_catalog as catalog
from . import neo4j_graph_store as db
from .graph_records import _id

GRAPH_VIEW_LIMIT = 200
GRAPH_CARD_LIMIT = 100
GRAPH_REVIEW_STATUSES = ("pending", "confirmed", "rejected")


def _view_state(tx, config, expected_generation=None):
    state = catalog._catalog_state(tx, config)
    if expected_generation is not None and state["generation"] != expected_generation:
        raise db.GraphStoreError("Catalog changed; refresh the graph")
    plan = catalog._catalog_preview(tx, config, state["snapshot_ids"], state["aliases"])
    if state["selection"] is not None and plan["id"] != state["selection"]:
        raise db.GraphStoreError("Catalog selection digest mismatch")
    return state, plan


def _view_nodes(candidates):
    groups = {}
    for c in candidates:
        root = c["resolved_id"]
        groups.setdefault(root, []).append(c)
    result = []
    for root, members in groups.items():
        name = next(c["name_key"] for c in members if c["id"] == root)
        result.append({"id": root, "name": name,
                       "aliases": sorted(c["name_key"] for c in members if c["id"] != root),
                       "claims": sum(c["claims"] for c in members)})
    return sorted(result, key=lambda n: (n["name"], n["id"]))


def _review_key(scope, selection, claim):
    return _id("graph-claim-review", scope, selection, claim)


def _view_review(row):
    if row is None:
        return {"status": "pending", "comment": "", "version": 0}
    return {"status": row["status"], "comment": row["comment"], "version": row["version"]}


def read_active_graph(config, *, focus=None, expected_generation=None):
    """Read only selected snapshots. Focus queries are not limited by overview truncation."""
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=15) as tx:
                state, plan = _view_state(tx, config, expected_generation)
                nodes = _view_nodes(plan["candidates"])
                mapping = {c["id"]: c["resolved_id"] for c in plan["candidates"]}
                if focus is not None and focus not in {n["id"] for n in nodes}:
                    raise db.GraphStoreError("Unknown active graph system")
                members = [k for k, v in mapping.items() if v == focus]
                rows = tx.run("""MATCH (s:MintSnapshot {scope:$scope})-[:HAS_ASSERTION]->(a:MintAssertion {scope:$scope})
MATCH (a)-[:FROM_SYSTEM]->(x:MintSystem {scope:$scope}), (a)-[:TO_SYSTEM]->(y:MintSystem {scope:$scope})
WHERE s.id IN $ids AND ($all OR x.id IN $members OR y.id IN $members)
RETURN DISTINCT a.id AS id,x.id AS source,y.id AS target,a.kind AS kind,
       a.object AS object,a.condition AS condition,a.phase AS phase
ORDER BY id LIMIT $limit""", scope=config.scope, ids=state["snapshot_ids"], all=focus is None,
                              members=members, limit=GRAPH_VIEW_LIMIT + 1).data()
                claims = []
                if focus is not None:
                    claims = tx.run("""MATCH (s:MintSnapshot {scope:$scope})-[:HAS_ASSERTION]->(a:MintAssertion {scope:$scope})
MATCH (a)-[:ABOUT_SYSTEM]->(n:MintSystem {scope:$scope})
WHERE s.id IN $ids AND n.id IN $members
RETURN DISTINCT a.id AS id,a.name AS name,a.description AS description,a.phase AS phase
ORDER BY id LIMIT $limit""", scope=config.scope, ids=state["snapshot_ids"], members=members,
                                    limit=GRAPH_CARD_LIMIT + 1).data()
                tx.commit()
        edges = [{**e, "original_source": e["source"], "original_target": e["target"],
                  "source": mapping[e["source"]], "target": mapping[e["target"]]}
                 for e in rows[:GRAPH_VIEW_LIMIT]]
        return {**state, "nodes": nodes, "edges": edges, "claims": claims[:GRAPH_CARD_LIMIT],
                "edges_limited": len(rows) > GRAPH_VIEW_LIMIT,
                "claims_limited": len(claims) > GRAPH_CARD_LIMIT, "focus": focus,
                "documents": plan["documents"], "provisional": True}
    except db.GraphStoreError:
        raise
    except Exception:
        raise db.GraphStoreError("Neo4j graph view failed") from None


def _selected_claim(tx, config, state, claim_id):
    if not isinstance(claim_id, str) or not re.fullmatch(r"[0-9a-f]{64}", claim_id):
        raise db.GraphStoreError("Invalid claim ID")
    row = tx.run("""MATCH (s:MintSnapshot {scope:$scope})-[:HAS_ASSERTION]->(a:MintAssertion {id:$claim,scope:$scope})
WHERE s.id IN $ids
RETURN DISTINCT properties(a) AS claim""", scope=config.scope, ids=state["snapshot_ids"], claim=claim_id).single()
    if row is None:
        raise db.GraphStoreError("Claim is not in the active selection")
    return row["claim"]


def read_active_claim(config, claim_id, *, expected_generation):
    """Return one selected assertion and original revision-linked proofs."""
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=15) as tx:
                state, _ = _view_state(tx, config, expected_generation)
                claim = _selected_claim(tx, config, state, claim_id)
                proofs = tx.run("""MATCH (a:MintAssertion {id:$claim,scope:$scope})-[:SUPPORTED_BY]->
(p:MintEvidence {scope:$scope})-[:FROM_REVISION]->(d:MintDocumentRevision {scope:$scope})
RETURN p.id AS id,p.quote AS quote,p.parsed_sha256 AS parsed_sha256,p.role AS role,
d.name AS source,d.source_sha256 AS source_sha256 ORDER BY id LIMIT 9""",
                                claim=claim_id, scope=config.scope).data()
                if not proofs or len(proofs) > 8:
                    raise db.GraphStoreError("Invalid claim evidence")
                review = tx.run("""MATCH (r:MintGraphClaimReview {id:$id,scope:$scope})
RETURN r.status AS status,r.comment AS comment,r.version AS version""",
                                id=_review_key(config.scope, state["selection"], claim_id),
                                scope=config.scope).single()
                tx.commit()
        return {"claim": claim, "proofs": proofs, "review": _view_review(review),
                "generation": state["generation"], "selection": state["selection"]}
    except db.GraphStoreError:
        raise
    except Exception:
        raise db.GraphStoreError("Neo4j claim read failed") from None


def review_active_claim(config, claim_id, *, status, comment, expected_generation,
                        expected_version, confirm=False):
    """Edit only an expert overlay; never alter claims, topology or citations."""
    if (confirm is not True or status not in GRAPH_REVIEW_STATUSES
            or not isinstance(comment, str) or len(comment) > 500
            or type(expected_generation) is not int or expected_generation < 1
            or type(expected_version) is not int or expected_version < 0):
        raise db.GraphStoreError("Invalid or unconfirmed graph review")
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=30) as tx:
                # Same catalog lock order as activation; guard selection and review version.
                lock = tx.run("""MATCH (c:MintGraphCatalog {id:$id,scope:$scope})
SET c.lock_version=c.lock_version+1 RETURN c.id AS id""",
                              id=catalog._catalog_key(config), scope=config.scope).single()
                if lock is None:
                    raise db.GraphStoreError("No active graph catalog")
                state, _ = _view_state(tx, config, expected_generation)
                _selected_claim(tx, config, state, claim_id)
                rid = _review_key(config.scope, state["selection"], claim_id)
                row = tx.run("""MERGE (r:MintGraphRecord:MintGraphClaimReview {id:$id})
ON CREATE SET r.scope=$scope,r.selection=$selection,r.claim=$claim,r.version=0,
              r.status='pending',r.comment=''
RETURN r.version AS version""", id=rid, scope=config.scope, selection=state["selection"],
                             claim=claim_id).single(strict=True)
                if row["version"] != expected_version:
                    raise db.GraphStoreError("Review changed; reload the claim")
                version = expected_version + 1
                tx.run("""MATCH (r:MintGraphClaimReview {id:$id,scope:$scope})
SET r.status=$status,r.comment=$comment,r.version=$version""", id=rid, scope=config.scope,
                       status=status, comment=comment, version=version).consume()
                tx.commit()
                return {"status": status, "comment": comment, "version": version}
    except db.GraphStoreError:
        raise
    except Exception:
        raise db.GraphStoreError("Neo4j review write failed") from None
