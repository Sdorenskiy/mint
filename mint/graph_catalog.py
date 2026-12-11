"""Explicit, versioned selection of previously validated Neo4j graph snapshots.

Active means selected by an operator, not independently verified deployment.
The catalog is a logical namespace, not an authorization boundary.
"""
import argparse
import json
import re

from . import neo4j_graph_store as db
from .graph_records import _id, scope_name

MAX_CATALOG_SNAPSHOTS = 32
MAX_CATALOG_PAGE = 100
MAX_CATALOG_ALIASES = 128


def _catalog_ids(values):
    if not isinstance(values, (list, tuple)) or len(values) > MAX_CATALOG_SNAPSHOTS:
        raise db.GraphStoreError("Invalid catalog snapshot selection")
    if any(not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v) for v in values):
        raise db.GraphStoreError("Invalid catalog snapshot ID")
    if len(set(values)) != len(values):
        raise db.GraphStoreError("Duplicate catalog snapshot ID")
    return sorted(values)


def _catalog_plan(scope, ids, rows, candidates, aliases):
    """Reject overlapping source sets; retain candidate identity and explicit aliases."""
    scope_name(scope)
    ids = _catalog_ids(ids)
    if sorted(row["id"] for row in rows) != ids:
        raise db.GraphStoreError("Unknown snapshot in this scope")
    documents = {}
    for row in rows:
        if not row["documents"]:
            raise db.GraphStoreError("Snapshot has no document revisions")
        for doc in row["documents"]:
            if doc["name"] in documents:
                raise db.GraphStoreError("Overlapping source sets; rebuild or select disjoint snapshots")
            documents[doc["name"]] = doc["hash"]
    if not isinstance(aliases, (list, tuple)) or len(aliases) > MAX_CATALOG_ALIASES:
        raise db.GraphStoreError("Invalid catalog aliases")
    known = {c["id"] for c in candidates}
    mapping = {}
    for pair in aliases:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise db.GraphStoreError("Invalid catalog alias pair")
        source, target = pair
        if (not isinstance(source, str) or not isinstance(target, str)
                or source not in known or target not in known or source == target or source in mapping):
            raise db.GraphStoreError("Invalid or duplicate catalog alias")
        mapping[source] = target
    if set(mapping) & set(mapping.values()):
        raise db.GraphStoreError("Alias chains and cycles are not allowed")
    pairs = [[source, mapping[source]] for source in sorted(mapping)]
    return {"id": _id("catalog-selection", scope, ids, pairs),
            "snapshot_ids": ids, "aliases": pairs,
            "documents": [{"name": name, "hash": documents[name]} for name in sorted(documents)],
            "candidates": [{**c, "resolved_id": mapping.get(c["id"], c["id"])}
                           for c in sorted(candidates, key=lambda c: c["id"])],
            "provisional": True}


_SNAPSHOT_ROWS = """MATCH (s:MintSnapshot {scope:$scope})
WHERE s.id IN $ids
OPTIONAL MATCH (s)-[:USES_REVISION]->(d:MintDocumentRevision {scope:$scope})
RETURN s.id AS id, collect(CASE WHEN d IS NULL THEN null
  ELSE {name:d.name, hash:d.source_sha256} END) AS documents ORDER BY id"""
_CANDIDATE_ROWS = """MATCH (s:MintSnapshot {scope:$scope})-[:HAS_ASSERTION]->(a:MintAssertion {scope:$scope})
  -[:ABOUT_SYSTEM]->(n:MintSystem {scope:$scope})
WHERE s.id IN $ids
RETURN n.id AS id, n.name_key AS name_key, count(DISTINCT a) AS claims ORDER BY id"""
_STATE = """MATCH (c:MintGraphCatalog {id:$cid, scope:$scope})
OPTIONAL MATCH (v:MintGraphSelection {scope:$scope})
WHERE v.id = c.active_selection
RETURN c.generation AS generation, v.id AS selection,
       v.snapshot_ids AS snapshot_ids, v.aliases_json AS aliases_json"""


def _catalog_key(config):
    return _id("catalog", scope_name(config.scope))


def _catalog_state(tx, config):
    row = tx.run(_STATE, cid=_catalog_key(config), scope=config.scope).single()
    if row is None:
        return {"generation": 0, "selection": None, "snapshot_ids": [], "aliases": []}
    if row["generation"] and row["selection"] is None:
        raise db.GraphStoreError("Catalog selection is missing")
    return {"generation": row["generation"], "selection": row["selection"],
            "snapshot_ids": row["snapshot_ids"] or [],
            "aliases": json.loads(row["aliases_json"] or "[]")}


def _catalog_preview(tx, config, ids, aliases):
    ids = _catalog_ids(ids)
    rows = tx.run(_SNAPSHOT_ROWS, scope=config.scope, ids=ids).data()
    candidates = tx.run(_CANDIDATE_ROWS, scope=config.scope, ids=ids).data()
    return _catalog_plan(config.scope, ids, rows, candidates, aliases)


def read_graph_catalog(config):
    """Read the immutable selected snapshot set and candidate groups."""
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=15) as tx:
                state = _catalog_state(tx, config)
                plan = _catalog_preview(tx, config, state["snapshot_ids"], state["aliases"])
                tx.commit()
        if state["selection"] is not None and state["selection"] != plan["id"]:
            raise db.GraphStoreError("Catalog selection digest mismatch")
        return {**plan, **state}
    except db.GraphStoreError:
        raise
    except Exception:
        raise db.GraphStoreError("Neo4j catalog read failed") from None


def list_graph_snapshots(config, *, offset=0):
    """Bounded history page, including inactive snapshots; no quotes."""
    if type(offset) is not int or not 0 <= offset <= 1000000:
        raise db.GraphStoreError("Invalid catalog page offset")
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=15) as tx:
                rows = tx.run("""MATCH (s:MintSnapshot {scope:$scope})
WITH s ORDER BY s.id SKIP $offset LIMIT $limit
OPTIONAL MATCH (s)-[:USES_REVISION]->(d:MintDocumentRevision {scope:$scope})
RETURN s.id AS id, s.signature AS signature, collect({name:d.name, hash:d.source_sha256}) AS documents
ORDER BY id""", scope=config.scope, offset=offset, limit=MAX_CATALOG_PAGE + 1).data()
                tx.commit()
        return {"snapshots": rows[:MAX_CATALOG_PAGE],
                "next_offset": offset + MAX_CATALOG_PAGE if len(rows) > MAX_CATALOG_PAGE else None}
    except Exception:
        raise db.GraphStoreError("Neo4j snapshot listing failed") from None


def preview_graph_catalog(config, snapshot_ids, *, aliases=()):
    """Read-only explicit selection preview; no changes to the current catalog."""
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=15) as tx:
                plan = _catalog_preview(tx, config, snapshot_ids, aliases)
                tx.commit()
        return plan
    except db.GraphStoreError:
        raise
    except Exception:
        raise db.GraphStoreError("Neo4j catalog preview failed") from None


def activate_graph_catalog(config, snapshot_ids, *, expected_generation, aliases=(), confirm=False):
    """Replace selection atomically; generation guards against stale operator edits."""
    if confirm is not True or type(expected_generation) is not int or expected_generation < 0:
        raise db.GraphStoreError("Explicit confirmation and expected generation are required")
    ids = _catalog_ids(snapshot_ids)
    try:
        with db._driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=30) as tx:
                if tx.run(db._HAS_CONSTRAINT).single(strict=True)["n"] != 1:
                    raise db.GraphStoreError("Initialize Neo4j graph schema before activation")
                # Incrementing a property acquires a write lock before checking the generation.
                tx.run("""MERGE (c:MintGraphRecord:MintGraphCatalog {id:$cid})
ON CREATE SET c.scope=$scope, c.generation=0, c.lock_version=0
SET c.lock_version=c.lock_version+1""", cid=_catalog_key(config), scope=config.scope).consume()
                old = _catalog_state(tx, config)
                if old["generation"] != expected_generation:
                    raise db.GraphStoreError("Catalog generation changed; review again")
                plan = _catalog_preview(tx, config, ids, aliases)
                if old["selection"] == plan["id"]:
                    tx.commit()
                    return {**plan, "selection": plan["id"], "generation": expected_generation}
                generation = expected_generation + 1
                tx.run("""MATCH (c:MintGraphCatalog {id:$cid, scope:$scope})
MERGE (v:MintGraphRecord:MintGraphSelection {id:$vid})
ON CREATE SET v.scope=$scope, v.snapshot_ids=$ids, v.aliases_json=$aliases, v.provisional=true
MERGE (c)-[:HAS_SELECTION]->(v)
SET c.active_selection=v.id, c.generation=$generation
WITH v
UNWIND $ids AS sid
MATCH (s:MintSnapshot {id:sid, scope:$scope})
MERGE (v)-[:SELECTS]->(s)""", cid=_catalog_key(config), scope=config.scope,
                       vid=plan["id"], ids=ids, aliases=json.dumps(plan["aliases"]),
                       generation=generation).consume()
                tx.commit()
                return {**plan, "selection": plan["id"], "generation": generation}
    except db.GraphStoreError:
        raise
    except Exception:
        raise db.GraphStoreError("Neo4j catalog activation failed") from None


def graph_catalog_cli_main():
    parser = argparse.ArgumentParser(description="Explicit Neo4j graph catalog management")
    commands = parser.add_subparsers(dest="action", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--offset", type=int, default=0)
    commands.add_parser("status")
    for action in ("preview", "activate"):
        command = commands.add_parser(action)
        group = command.add_mutually_exclusive_group(required=True)
        group.add_argument("--snapshot", action="append")
        group.add_argument("--clear", action="store_true")
        command.add_argument("--alias", action="append", default=[], metavar="SOURCE=TARGET")
        if action == "activate":
            command.add_argument("--expected-generation", type=int, required=True)
            command.add_argument("--confirm", action="store_true")
    args = parser.parse_args()
    try:
        config = db.settings()
        if args.action == "list":
            result = list_graph_snapshots(config, offset=args.offset)
        elif args.action == "status":
            result = read_graph_catalog(config)
        else:
            aliases = [pair.split("=") for pair in args.alias]
            if args.action == "preview":
                result = preview_graph_catalog(config, args.snapshot or [], aliases=aliases)
            else:
                result = activate_graph_catalog(config, args.snapshot or [], aliases=aliases,
                                                expected_generation=args.expected_generation,
                                                confirm=args.confirm)
    except db.GraphStoreError as exc:
        parser.exit(1, str(exc) + "\n")
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    graph_catalog_cli_main()
