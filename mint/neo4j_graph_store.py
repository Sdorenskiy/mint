"""Optional Neo4j storage for explicitly approved project snapshots.

No implicit connection, no base dependency, no LLM-generated Cypher. A scope
is a logical namespace, NOT a security boundary; use a trusted dedicated DB.
"""
import argparse
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .graph_records import graph_records, scope_name


class GraphStoreError(RuntimeError):
    """Redacted error suitable for display."""


@dataclass(frozen=True)
class GraphSettings:
    uri: str
    user: str
    password: str = field(repr=False)
    database: str
    scope: str


def enabled():
    return os.environ.get("MINT_NEO4J_ENABLE") == "1"


def settings():
    if not enabled():
        raise GraphStoreError("Neo4j is disabled")
    uri = os.environ.get("MINT_NEO4J_URI", "")
    user = os.environ.get("MINT_NEO4J_USER", "")
    password = os.environ.get("MINT_NEO4J_PASSWORD", "")
    database = os.environ.get("MINT_NEO4J_DATABASE", "neo4j")
    scope = os.environ.get("MINT_NEO4J_SCOPE", "")
    try:
        parsed = urlsplit(uri)
        if (parsed.scheme not in ("bolt", "bolt+s") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path or parsed.query or parsed.fragment
                or parsed.port is None or not 1 <= parsed.port <= 65535):
            raise ValueError
        if parsed.scheme == "bolt" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError
        if not user.strip() or not password or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", database):
            raise ValueError
        scope_name(scope)
    except ValueError:
        raise GraphStoreError("Invalid Neo4j configuration; use trusted TLS or loopback Bolt") from None
    return GraphSettings(uri, user, password, database, scope)


def _driver(config):
    try:
        from neo4j import GraphDatabase
    except ImportError:
        raise GraphStoreError("Install optional requirements-neo4j.txt") from None
    return GraphDatabase.driver(config.uri, auth=(config.user, config.password),
                                connection_timeout=5, connection_acquisition_timeout=10,
                                max_transaction_retry_time=0, max_connection_pool_size=2)


_CONSTRAINT = """CREATE CONSTRAINT mint_graph_record_id IF NOT EXISTS
FOR (n:MintGraphRecord) REQUIRE n.id IS UNIQUE"""
_HAS_CONSTRAINT = """SHOW CONSTRAINTS YIELD type, labelsOrTypes, properties
WHERE type = 'UNIQUENESS' AND labelsOrTypes = ['MintGraphRecord'] AND properties = ['id']
RETURN count(*) AS n"""


def check(config):
    """Read-only check of connectivity and configured database."""
    try:
        with _driver(config) as driver, driver.session(database=config.database) as session:
            driver.verify_connectivity()
            with session.begin_transaction(timeout=10) as tx:
                record = tx.run("RETURN 1 AS ok").single(strict=True)
                if record["ok"] != 1:
                    raise ValueError
                tx.commit()
    except GraphStoreError:
        raise
    except Exception:
        raise GraphStoreError("Neo4j connection check failed") from None


def initialize(config):
    """Explicit operator-only schema setup. Never invoked on startup."""
    try:
        with _driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=30) as tx:
                tx.run(_CONSTRAINT).consume()
                tx.commit()
    except GraphStoreError:
        raise
    except Exception:
        raise GraphStoreError("Neo4j schema initialization failed") from None


# Static, parameterized Cypher. Entity nodes contain only identity; phase,
# direction and model descriptions live on separately evidenced claims.
_QUERIES = (
    ("systems", """UNWIND $rows AS row
MERGE (n:MintGraphRecord:MintSystem {id:row.id}) ON CREATE SET n += row"""),
    ("documents", """MATCH (s:MintGraphRecord:MintSnapshot {id:$sid})
UNWIND $rows AS row
MERGE (n:MintGraphRecord:MintDocumentRevision {id:row.id}) ON CREATE SET n += row
MERGE (s)-[:USES_REVISION]->(n)"""),
    ("assertions", """MATCH (s:MintGraphRecord:MintSnapshot {id:$sid})
UNWIND $rows AS row
MERGE (a:MintGraphRecord:MintAssertion {id:row.id}) ON CREATE SET a += row
MERGE (s)-[:HAS_ASSERTION]->(a)"""),
    ("system_claims", """UNWIND $rows AS row
MATCH (a:MintGraphRecord:MintAssertion {id:row.id}), (n:MintGraphRecord:MintSystem {id:row.system})
MERGE (a)-[:ABOUT_SYSTEM]->(n)"""),
    ("connection_claims", """UNWIND $rows AS row
MATCH (a:MintGraphRecord:MintAssertion {id:row.id}),
      (x:MintGraphRecord:MintSystem {id:row.source}), (y:MintGraphRecord:MintSystem {id:row.target})
MERGE (a)-[:FROM_SYSTEM]->(x)
MERGE (a)-[:TO_SYSTEM]->(y)"""),
    ("proofs", """UNWIND $rows AS row
MATCH (a:MintGraphRecord:MintAssertion {id:row.assertion}),
      (d:MintGraphRecord:MintDocumentRevision {id:row.revision})
MERGE (p:MintGraphRecord:MintEvidence {id:row.id}) ON CREATE SET p += row
MERGE (a)-[:SUPPORTED_BY]->(p)
MERGE (p)-[:FROM_REVISION]->(d)"""),
)


def _persist(config, records):
    """Internal write path for validated records; atomic, idempotent per snapshot."""
    sid = records["snapshot"]["id"]
    rows = {**records,
            "system_claims": [a for a in records["assertions"] if a["claim_type"] == "system"],
            "connection_claims": [a for a in records["assertions"] if a["claim_type"] == "connection"]}
    try:
        with _driver(config) as driver, driver.session(database=config.database) as session:
            with session.begin_transaction(timeout=10) as tx:
                if tx.run(_HAS_CONSTRAINT).single(strict=True)["n"] != 1:
                    raise GraphStoreError("Initialize Neo4j graph schema before saving")
                tx.commit()
            with session.begin_transaction(timeout=30) as tx:
                # Acquire a write lock on this snapshot before merging its links.
                tx.run("""MERGE (s:MintGraphRecord:MintSnapshot {id:$sid})
ON CREATE SET s += $snapshot
SET s.schema_version = 1""", sid=sid, snapshot=records["snapshot"]).consume()
                for name, query in _QUERIES:
                    # All arrays are bounded by the original graph parser.
                    tx.run(query, rows=rows[name], sid=sid).consume()
                tx.commit()
    except GraphStoreError:
        raise
    except Exception:
        raise GraphStoreError("Neo4j snapshot write failed") from None
    return sid


def save_neo4j_project_graph(cfg, prepared, roles, snapshot, *, confirm=False):
    """Only persist current originals after explicit confirmation of data transfer."""
    if confirm is not True:
        raise GraphStoreError("Explicit confirmation is required")
    config = settings()
    from .project_graph_store import validate_project_graph
    from .draft_target_analysis import _verify_originals
    canonical = validate_project_graph(cfg, prepared, roles, snapshot)
    records = graph_records(config.scope, canonical)
    _verify_originals(cfg, prepared)
    return _persist(config, records)


def neo4j_cli_main():
    parser = argparse.ArgumentParser(description="Optional Neo4j operator setup (environment variables)")
    parser.add_argument("action", choices=("check", "init"))
    args = parser.parse_args()
    try:
        config = settings()
        (check if args.action == "check" else initialize)(config)
    except GraphStoreError as exc:
        parser.exit(1, str(exc) + "\n")
    print("Neo4j " + args.action + " OK")


if __name__ == "__main__":
    neo4j_cli_main()
