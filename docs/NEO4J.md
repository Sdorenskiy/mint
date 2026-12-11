# Optional Neo4j graph storage and active catalog

[Русский](ru/NEO4J.md)

MINT continues to work without Neo4j. This implementation stores explicitly approved,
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
remain separate. The optional catalog explicitly selects snapshots for a logical scope.
A matching name is only a candidate, not proof of identity. Every claim remains provisional.

## Controlled multi-source catalog

Save maps for explicitly selected documents using the existing UI. Each save revalidates
source hashes and quotes before transfer. Save independent document sets separately;
then use the operator CLI (process environment only):

```sh
python -m mint.graph_catalog list
python -m mint.graph_catalog status
python -m mint.graph_catalog preview --snapshot <id1> --snapshot <id2>
python -m mint.graph_catalog activate --snapshot <id1> --snapshot <id2> --expected-generation 0 --confirm
```

Use the generation returned by status, not a fixed zero for later updates. The preview
lists documents and identity candidates; optional repeated `--alias SOURCE_ID=TARGET_ID`
explicitly groups candidates in the selected view without modifying claims or evidence.
No alias chains, self-mapping or unknown candidates; homonyms are not disambiguated yet.
Selection is a replacement of the whole active set, not an append. Use disjoint document
sets (up to 32 snapshots): even same-revision overlap is rejected, not silently deduplicated.
For an updated source, save a new map for its set, preview the complete replacement set,
then activate it with the expected current generation. Old snapshots and selections remain.
To deactivate all, explicitly use `activate --clear --expected-generation N --confirm`.
There is no automatic activation, deletion, or assertion that a selected revision is the
latest on disk or deployed. Selection does not re-read source files; original validation
occurs at save time. CLI output contains source names; keep it private.

MintGraphCatalog points to an immutable MintGraphSelection (selected snapshot IDs and
explicit alias mapping). A transaction and generation check prevent stale overwrites.
Exact-name candidates share the existing identity key within a scope; claims and citations
remain independent. No automatic corpus ingestion, fuzzy matching, homonym splitting,
homonym splitting or GraphRAG retrieval yet.
No real documents in CI: the optional-neo4j workflow uses a disposable database
and synthetic records; the normal unit suite needs neither driver nor server.


## Optional system graph interface

For a trusted single-user MINT process, set `MINT_NEO4J_UI=1` in addition to
`MINT_NEO4J_ENABLE=1`. The separate System graph tab is hidden by default;
no database read is triggered on startup or unrelated reruns. Confirm the
configured database and explicitly load/refresh the view. Do not enable this
operator interface in a shared deployment.

The active graph groups exact-name candidates and explicitly selected aliases;
claims remain individual. Open a system card to see its original descriptions,
AS IS / TO BE proposals, directed connections and select a claim for exact
quotes and original/parsed revision hashes. The local SVG shows at most 12 nodes;
queries return at most 200 connection claims and 100 system claims per focus,
with limit warnings. Focus reads are independent of the truncated overview.

Configure the complete active snapshot set in the same tab: add/remove snapshots,
page through the history, preview candidates, add/remove alias pairs, preview again,
and explicitly confirm activation. The same generation guard as CLI prevents stale
activation. No source extraction or automatic database write is introduced.

Expert review records (`MintGraphClaimReview`) store a pending/confirmed/rejected
decision and up to 500 characters of comment, scoped to the immutable selection
and assertion. Explicit save uses both catalog generation and review version checks.
Original claims, citations and topology are not rewritten or removed by a decision.
Reviews are not proof of deployment and are not yet used for retrieval or generation.
Changing selection invalidates the old view; reselecting an identical immutable set
can restore its existing reviews. Homonym splitting and correction of claim text are
not provided; record a rejection/comment or save a revised extraction instead.
