# Optional Neo4j graph storage (first stage)

[Русский](ru/NEO4J.md)

MINT continues to work without Neo4j. This stage stores explicitly approved,
revision-validated project maps in an operator-selected, trusted database;
it does not yet build a corpus-wide graph or use Neo4j for retrieval.

Use Neo4j Community 5.26 LTS and the optional Python driver on Python 3.10+.
Install separately into MINT's environment: `python -m pip install -r requirements-neo4j.txt`.
Offline installations need the corresponding driver wheels. No APOC or vector
index is required. Use a dedicated database/server, authentication, restricted
network access and an approved TLS certificate for remote connections. Review
Neo4j licensing, telemetry and operational settings before deployment.
See [official driver manual](https://neo4j.com/docs/python-manual/current/).

Set the following in the application process environment (or private .env for
the UI, restart after changes). Never commit real credentials:

```ini
MINT_NEO4J_ENABLE=1
MINT_NEO4J_URI=bolt://127.0.0.1:7687
MINT_NEO4J_USER=neo4j
MINT_NEO4J_PASSWORD=<private password>
MINT_NEO4J_DATABASE=neo4j
MINT_NEO4J_SCOPE=synthetic-demo
```

Only explicit port direct Bolt is supported: plain Bolt for loopback, bolt+s
for certificate-verified remote connections. The scope is a logical namespace,
not an authorization or tenant isolation mechanism. Do not share one scope
across unrelated system landscapes. Use only approved destinations; source
names and exact quotes are stored in the database.

Operator CLI reads process environment only:
```sh
python -m mint.neo4j_graph_store check
python -m mint.neo4j_graph_store init
```
Check is read-only. Init creates a uniqueness constraint on MintGraphRecord.id;
it requires schema privileges. No startup DB call or automatic write.
In the existing project map, explicitly confirm transfer and save to Neo4j.
A failed connection leaves the local graph and ordinary RAG untouched.

Schema:
- MintSnapshot: immutable extraction, signature, scope, rejected counts.
- MintSystem: candidate identity (scope + NFC casefold exact name), no phase or facts.
- MintDocumentRevision: scope, source filename and original SHA-256.
- MintAssertion: separate system/connection proposals, phase, direction,
  object and condition, linked to snapshot and systems.
- MintEvidence: exact quote, parsed SHA-256, role and document ID, linked to assertion
  and original revision.

Repeat import of the same snapshot is idempotent; changed extractions/revisions
remain separate, with no active revision selected yet. Homonyms and aliases need
review; a matching name is not proof of identity. Every claim remains provisional.
No automated corpus ingestion, alias resolution, revision activation, deletion,
interactive graph editing or GraphRAG retrieval in this stage.
No real documents in CI: the optional-neo4j workflow uses a disposable database
and synthetic records; the normal unit suite needs neither driver nor server.
