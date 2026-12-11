# Optional Neo4j graph storage and active catalog

[Русский](ru/NEO4J.md)

MINT continues to work without Neo4j. This implementation stores explicitly approved,
revision-validated project maps in an operator-selected, trusted database;
it supports bounded retrieval from explicitly selected snapshots, not a corpus-wide graph.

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
remain independent. No automatic corpus ingestion, fuzzy matching,
homonym splitting or multi-hop inference yet.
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
Reviews are not proof of deployment. Rejected claims are excluded in explicit graph search and in the optional draft reference packet.
Changing selection invalidates the old view; reselecting an identical immutable set
can restore its existing reviews. Homonym splitting and correction of claim text are
not provided; record a rejection/comment or save a revised extraction instead.


## Retrieval comparison (graph and existing text RAG)

In the System graph tab, open **Graph and text RAG search**, enter a question,
select text only, graph only, or hybrid, and explicitly run the search. All three
operate over the same active source set. Text search requires an indexed original
whose manifest and file hashes both equal the selected revision. Graph claims
require every original proof source to match its selected revision on disk;
the original quote was validated against parsed text when the map was saved.
Unavailable/stale originals and rejected claims are reported, not used as evidence.

Graph mode matches complete token sequences of system names and explicit aliases,
or uses an explicitly selected system. It retrieves its own system claims and
one-hop incoming/outgoing connections, independent of the displayed map. It
does not infer transitive relations or ask a model to resolve unknown entities.
Optional phase filtering applies to graph claims only. Candidates are ordered
by both endpoints matching, lexical overlap, expert status and stable ID.
Up to 6 seed systems, 64 candidate claims and 16 evidence rows (48 KiB) are used;
limits and omissions are reported. Each claim retains its original ID,
provisional status, phase, expert decision and all exact proof quotes with hashes.
Expert comments are not evidence. An empty result is not proof of absence.

Text mode uses the existing dense/BM25/RRF/reranker pipeline on the original query.
Hybrid preserves that baseline and can add up to two bounded queries using
neighbor system names from returned graph connections. Text results are
deduplicated by parent ID and remain separate from the graph channel (G/W IDs).
At most 12 baseline and 6 expansion rows, with a shared 48 KiB text budget.
Text excerpts are indexed fragments, not necessarily verbatim quotes.
No generated Cypher, no answer synthesis, no automatic transfer of retrieved
evidence to the LLM. Text query/expansion uses the configured embedding/reranker
services as before. Search fails if catalog generation changes during retrieval;
original hashes are rechecked. Results reflect search-time expert decisions;
rerun after external reviews or source changes. No claims of retrieval quality
until measured against a real-document benchmark. Ordinary chat and consultant are unchanged. The separate full-context drafting experiment can explicitly prepare a reference packet as described below.


## Full-context drafting experiment A/B/C

With both Neo4j enable flags set, use Document drafting → Full context experiment.
Read complete project bases and template, confirm the target and selected functions
and sections, then choose A (bases only), B (bases + text RAG), or C (bases + text
RAG + graph evidence). The previous local graph and independent wiki reference
settings remain available as a separate legacy mode; they cannot be mixed with B/C.

B and C require the same explicit reference source selection (up to 30 active
catalog documents outside the project bases). Trust and load the catalog, select
the documents, prepare and inspect the evidence, then generate. C can optionally
select a graph system explicitly. Neither B nor C automatically searches all
of Wiki. A does not need an active Neo4j catalog or any retrieval.
Without Neo4j UI enabled the previous full-context controls remain.

B and C use the same target and up to three additional bounded target/function
queries. All complete bases and template are unchanged. The graph can add G-ID
claims and expand text retrieval by up to two neighbor queries per base query.
Only graph claims whose entire proof set belongs to the approved reference
sources are eligible. Global candidate name/alias identity is operator-managed;
no extra source quotes may enter. Each channel has a 48 KiB budget: up to 16 graph
claims and 18 indexed text excerpts. Original-query text is merged before
graph-expanded text, with round-robin per query and parent-ID deduplication.
If no valid evidence is found, generation with B/C is blocked; choose A or revise
the reference selection. A C packet may contain only one successful channel;
inspect diagnostics, do not treat an empty graph as a successful quality gain.

The local packet retains exact G-ID proofs, W-ID indexed excerpts, selected
document revisions, catalog generation, selection identity, review versions,
query limits, counts and preparation time. Before and after generation or
model edits, the original hashes, selected catalog, current claims/proofs and
expert versions, and indexed text are validated without repeating retrieval.
Imported drafts, applied edits and Word export use the same validation.
A changed selected claim/review or generation blocks reuse; explicitly prepare
a new packet and regenerate. This is a snapshot, not live synchronization;
downloaded artifacts remain historical. No graph credentials are sent to the LLM;
only the validated evidence and mode are included. Input/output budget still
applies without silent truncation. The generation diagnostics include reference
mode and counts, input estimate, model calls and elapsed time. Save each draft
report separately for comparison.

The generator/edit prompts distinguish full D-ID project bases from G/W
reference evidence. A graph claim or an expert decision is not proof of
deployment or grounds for new mandatory requirements. The independent
bidirectional review still evaluates project bases only; the AS IS/TO BE
assessment uses only D and W text evidence, not graph assertions as proof.
No automatic requirement exclusion or change of the default V2/V3 workflows.
Quality and latency on the target model and actual corpus are unmeasured.

## Standalone graph extraction

In the System graph tab, select wiki documents and roles, read them and build the map without a Word template. Local extraction does not require Neo4j. The separate output budget defaults to at least 8000 and at most 32768 tokens; reduce it to match gateway limits if needed. Diagnostics distinguish unknown context, budget overflow, incomplete/truncated answer, invalid JSON/schema and source changes. The diagnostic export contains counters and a code, not quotations; actual gateway token usage is not measured. A single unambiguous fenced JSON block is supported; partial or competing answers are not reconstructed. The optional catalog can test connectivity before any snapshot is saved.
