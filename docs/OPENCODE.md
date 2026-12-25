# OpenCode (experimental)

## Corporate CLI — preferred experimental route

The operator's installed CLI returned JSON-lines step_start, text, step_finish with reason=stop and usage for a public OK prompt. The experimental `OpenCodeCliBackend` now processes arbitrarily many correlated steps, text, reasoning and tool events; the actual corporate multi-step contract still needs live validation. OpenCode owns its agent loop. MINT does not set model, token, answer, line, event or step limits. The transport reads stdout incrementally, preserves all text (including whitespace), and aggregates reported per-step usage; reasoning and tool payloads are not included in the answer. Unknown event types are counted and do not interrupt transport; malformed known events, incompatible IDs, CLI errors, nonzero exits and incomplete terminal steps still fail explicitly. No time limit is imposed unless the caller sets a positive timeout; manual cancellation remains available. A complete result is kept in memory, so available host RAM and OS input limits still apply. No automatic retries.

The public diagnostic is separate: `bash Проверка.sh --cli-pilot` opts in to exactly one synthetic OK request. It uses the approved existing corporate CLI without version/help preflight, model selection, configuration changes, extra server, `--auto`, `--standalone`, `--file` or credential flags. The fixed prompt and OK comparison live in the smoke tool, not the transport. Observed tools or unknown events make the pilot unverified even if the answer is OK; they do not terminate the process. This is observation, not a permission boundary. The temporary directory is not a sandbox. The CLI can retain an archived session, and local cancellation does not establish remote cancellation. The diagnostic remains synthetic and public. The same CLI adapter passes the exact UTF-8 prompt through stdin (not argv); this was confirmed with a synthetic OK prompt on the corporate Astra Linux host. The experimental Wiki UI in Consultant is described below.

The terminal report retains the last 64 sanitized event records with absolute ordinal, phase, fixed type and status, plus total/omitted/tool/unknown counts. These report limits never stop execution. Raw text/reasoning, IDs, arbitrary labels, arguments and error payloads are not exported. Review the JSON before sharing. Token counters represent the sum of reported step components (overlap unknown), not independent billing. Model identity and tool permissions remain unverified. Default offline diagnosis and legacy HTTP V1 are unchanged. Tests use fictional IDs and local Python child processes, not corporate runtime. The original unexpected event remains unidentified.

## Experimental Wiki questions in ordinary MINT (PR122)

Update MINT as usual, without new dependencies or a separate diagnostic kit.
On the trusted single-user local host, use the **existing** approved OpenCode
project where [MINT Wiki MCP](MCP.md#optional-mint-wiki-server-e61a) has already been
configured and tested. Confirm the intended indexed KB and corporate tool
permissions outside MINT. MINT cannot verify the project configuration, model,
provider or MCP permissions. Do not enable on a shared web server.

From the existing MINT installation directory on Linux (substitute the real
absolute OpenCode project directory used in the previous MCP test):

```sh
MINT_OPENCODE_UI=1 MINT_OPENCODE_CWD=/absolute/approved/project \
  bash run_mint.sh --server.address 127.0.0.1 --server.port 8503
```

Use an existing separate local MINT instance for the pilot. Open http://127.0.0.1:8503 (or choose another free port; the launcher may open its default URL). On Windows set the
same two environment variables before running run_mint.bat. No change to
opencode.json, model selection or KB is required. The process must find the
approved native CLI on PATH; project and tool configuration remain wholly
operator-owned. Values loaded by MINT from its own .env are excluded from the CLI child environment; existing shell variables are retained. MCP uses its approved project configuration and its own MINT environment. The variable MINT_OPENCODE_CWD is mandatory and cannot be
provided by the browser. Without the opt-in the executor selector is absent (except to keep an existing session result accessible).

Open **Consultant**, select **OpenCode (experimental)** as the request executor, enter a Wiki question permitted by corporate policy, optionally edit/reset the instruction under OpenCode settings, inspect the exact prompt,
confirm the profile and submit. Each new chat starts a fresh archived CLI session; follow-ups use its explicit ID (PR133), no automated retries, one in-flight OpenCode request per UI session. The CLI keeps its corporate defaults and existing MCP configuration.
MINT displays streamed text, event counts and reported usage; tool events are
not independent evidence of Wiki calls, permissions or citation accuracy.
The “Which Wiki was used: MCP events” panel separates discovered settings
from observed tool results. It reads recognizable local JSON project/user
configuration (including explicit OPENCODE_CONFIG and OPENCODE_CONFIG_DIR)
without modifying it. Only explicit absolute --kb-dir paths for
`python -m mint.wiki_mcp` are matched. Configuration precedence, comments
in JSONC, plugins and remote/dynamic configuration are not resolved.
The panel shows actual tool identifiers, reported kb_revision, matching local
snapshot paths and document names/hashes from recognized results. Local
fingerprints are captured before the request using the existing wiki_mcp
snapshot formula; no index opening or extra tool calls. Multiple matches,
missing/unrecognized results or no tool invocation are not treated as proof
of a selected database. Verify the actual corporate tool event format and
sources in the OpenCode session; synthetic tests are not live validation.
No tool inputs, full tool outputs or configuration secrets are added to
diagnostics; observed metadata is session-local.
Cancellation kills the local CLI but does not establish background task
cancellation. Closing the browser does not guarantee cancellation; use the
explicit cancel button and inspect the corporate runtime if uncertain.
MINT sends the prompt as UTF-8 bytes through an anonymous stdin pipe (EOF after the full prompt);
no prompt in process arguments or a temporary file, no fallback to argv.
A failed pipe write is an explicit error, not a retry. Input writing and output reading
are concurrent so long prompts and responses do not block each other.
This removes the earlier test-only restriction, not corporate data/permission rules.
Final text-only stop steps are displayed as Markdown; earlier steps are shown
as progress. Ambiguous step boundaries fall back to the complete text. The
original answer is available unchanged. Raw HTML is not enabled and Markdown
image syntax is neutralized to avoid automatic external image requests.
Completed execute tool outputs may contain JSON Wiki results, including multiple
results in known envelopes or JSON lines. MINT checks the existing search/list/read
result signatures and matches revision fingerprints; it does not interpret tool
input or infer a direct MCP call from wrapper results. Unknown formats show
only fixed field/type hints, never raw inputs or outputs. The actual corporate
execute result contract still requires acceptance in the target environment.
Results stay in MINT session memory, not automatic MINT logs or feedback;
OpenCode itself may persist its archived session and stdin does not provide process isolation.
No mandatory deadline or answer cap. Standard chat, RAG, MCP and Word
remain independent. The synthetic OK pilot also uses stdin; it is not required to use the UI.

## Legacy HTTP V1 route (E6.2e)

V1 HTTP health and experimental session lifecycle are implemented. V2 HTTP is not supported. Experimental prompt transport is available only with a separate opt-in. No automatic launch. Operator must run a trusted V1 server bound to loopback with password authentication and set process environment:

- MINT_OPENCODE_ENABLED=1
- MINT_OPENCODE_URL=http://127.0.0.1:4096
- MINT_OPENCODE_VERSION=exact installed V1 version (1.x.y)
- OPENCODE_SERVER_PASSWORD=local secret
- OPENCODE_SERVER_USERNAME=opencode (default)

Run from MINT root: `python -c "from mint.opencode_client import probe; print(probe())"`.

Do not expose the server to other users or networks. No credentials in Git. The health probe does not establish model/MCP compatibility or validate agent permissions. Live validation with the actual installed version is required before enabling agent execution. Tests use mocks and a synthetic HTTP peer.

E6.2b lifecycle: `Session()` checks health and creates a session; `status()` returns idle/busy/retry; `abort()` requests cancellation. These routes are provisional V1 contracts tested with mocks, not a verified live server. Use a dedicated trusted server; status reads the server-wide status response but returns only the created session status. No UI integration.

## Experimental transport (not approved for production)

Only in an isolated test server with synthetic data, no external network access, no sensitive files or credentials except the test gateway, and independently enforced server permissions, set MINT_OPENCODE_EXPERIMENTAL_EXECUTION=1, MINT_OPENCODE_PROVIDER and MINT_OPENCODE_MODEL. Session.submit(text) uses provisional V1 prompt_async; Session.messages() returns a bounded raw snapshot. A wildcard tools=false request is a hint, NOT a security boundary; the first text-only check allows zero MCP tools. Do not enable in the bank environment until live version-specific permissions and isolation tests pass. Use `run_text(prompt, timeout=120, cancel=event)` for a managed call. The optional threading.Event interrupts polling. Cancellation is checked between operations. An HTTP exchange has a five-second response watchdog. The 1–1800 second deadline covers creation, submission and polling. Late replies are discarded. On failure after a submission attempt the client requests abort, then attempts deletion even if abort fails. Cleanup runs outside the deadline and can raise its own error. If creation times out before returning an ID the operator must check for orphan sessions. Direct Session users own cancellation and close(). MINT never resubmits a prompt.

## First technical check

Use a dedicated isolated V1 instance. Deny filesystem and process access outside the disposable test environment, enforce outbound access only to the trusted gateway and configure a hard quota there. Keep all secrets in the local environment. Do not share the /config response. It can contain credentials.

Set MINT_OPENCODE_GATEWAY_URL to the exact trusted HTTPS base URL and MINT_OPENCODE_TOKEN_BUDGET to a positive integer (for example 8192). Configure the server with these settings, substituting the operator's provider, model and endpoint locally:

```json
{
  "enabled_providers": ["gateway"],
  "model": "gateway/test",
  "small_model": "gateway/test",
  "permission": {"*": "deny"},
  "provider": {"gateway": {
    "npm": "@ai-sdk/openai-compatible",
    "options": {"baseURL": "https://example.invalid/v1"},
    "models": {"test": {"name": "Test"}}
  }}
}
```

Disable MCP servers and plugins in all configuration layers. The client checks the reported configuration before sending text. This detects configuration drift but cannot verify network routing, sandboxing, server honesty or provider billing. The client rejects tool parts, unexpected models, extra assistant replies, missing usage and usage above the operator limit. Session.tokens_used tracks the maximum of reported total and summed input, output, reasoning and cache counts. This conservative estimate can double-count overlapping fields. It covers the visible reply only and can arrive after generation. Separate requests such as title generation require gateway-side accounting.

First run the health probe above. Then from the project root run:

```sh
python -c "from mint.opencode_client import run_text; print(run_text('Reply with MINT_OK only', timeout=60))"
```

Expect MINT_OK, one submitted prompt and no remaining test session. Confirm destination, usage and absence of tool calls independently in the isolated environment. Stop on mismatch. The API contract is provisional.

One prompt per Session handle, including ambiguous POST failures. submit returns a provisional V1 messageID. result() returns text only for a correlated single completed assistant reply with finish=stop and idle status; otherwise None or a safe error. This is a text-only experiment, not agent/tool completion. The messageID and completion fields require live contract validation.

## Existing corporate OpenCode diagnostic kit (E6.2f)

Use the source-only Windows artifact from the OpenCode experimental Windows smoke kit workflow with existing Python 3.10+. No OpenCode or Python binaries, no corporate configuration. Run the BAT and enter the approved already-running local API address and local server credentials if available. Otherwise skip the health check. The tool does not launch a server, execute OpenCode, read or rewrite its configuration, access MCP or invoke an LLM. Only authenticated HTTP loopback GET /global/health is supported. Version discovery never pins or enables execution. Share only the reviewed diagnostic.json if permitted. A V1 version is a candidate, not a confirmed contract. Coordinate remote service access, authentication and the actual agent experiment with the corporate owners; do not bypass the existing execution policy above.

### Local post-answer verification
A completed execute may contain a structured tool error: the UI reports its indicator separately from completion (without private messages). Plain opaque outputs remain unrecognized. The running indicator persists across UI polling. After the agent completes, MINT checks explicit filenames in a single matched local snapshot and uses existing WikiAccess to read only originals with an unambiguous observed source hash. Recognizable quotes explicitly associated with a filename (same line or adjacent quote block) are compared literally with whitespace/typographic normalization. An unchecked or nonmatching quote is not proof of a false fact; sections, semantics, other sources and completeness are not verified. Multiple/changed/unmatched snapshots cannot be verified. Cancel the local check without losing the answer. No changes to the prompt, model, transport, RAG or MCP, no extra model calls or automatic retries.

## Optional diagnostic capture (synthetic Wiki only)

Before submitting a question, opt into raw tool-event capture only for authorised synthetic data. MINT retains accepted correlated tool-use stdout JSON lines in the current job's memory; it does not capture other stdout events, prompts separately, environment or stderr. Tool data itself can contain prompts, document text, code, identifiers, credentials or other private data. It is **not anonymized**. No background disk writes or upload by MINT. After completion or failure, explicitly prepare and download the JSONL file; discard it or clear the job when no longer needed. The opt-in resets for the next request. Streamlit manages prepared download data in memory; the browser can save it to disk. Never commit real traces or send them outside the approved boundary. Raw capture is not required for normal operation.

Agent-neutral diagnostic types and summary live in `mint/agent_diagnostics.py`; MINT Wiki result signatures and snapshot fingerprint utilities in `mint/mcp_diagnostics.py`; OpenCode correlation, config discovery and adapter-specific execute evidence remain in OpenCode modules. `mint/source_verification.py` checks hash-bound originals independently of the agent. It recognizes explicit filenames, exact Markdown titles and recognizable document IDs/revisions from observed originals; alias lookup uses only search/read sources, not the whole manifest. Unknown or conflicting references remain unchecked. This does not verify semantic correctness, sections, completeness, retrieval or permissions. Ordinary OpenCode and other agents need separate compatibility tests. No changes to the model, prompt, RAG, MCP, corporate configuration, response or runtime limits.

### Corporate execute diagnostics
The adapter observes reported names and statuses from `state.metadata.metadata.toolCalls` separately from recognized Wiki result envelopes in the named return map of `state.output`. The duplicated metadata content is not counted. These are reports from OpenCode, not independently verified MCP calls. Result order does not prove correlation: unnamed errors remain unattributed, call-status errors are counted separately, and incomplete metadata or incomplete recognition remains visible. Search low-confidence flags and distinct complete single-page reads are reported from results, not quality or coverage scores. The existing local source checker uses recognized snapshot fingerprints and source hashes. No prompt, model, execution, RAG, MCP configuration, output limits or retries change.

The observed corporate console format uses a null return followed by `Logs:` and labelled single-line JSON. With reported call metadata, MINT recognizes complete envelopes through the same result parser. Invalid or incomplete JSON candidates are counted separately (possible agent-side truncation, even if wrapper metadata says truncated=false); no raw labels, partial fields, source hashes or error attribution are recovered from them. Other formats or unmatched slot counts remain unresolved. Zero detected errors does not prove success, and low-confidence counts have a denominator of results with reported confidence. No code, prompt or execution change; this cannot undo truncation or independently establish its cause.

### Reading tool diagnostics

Wiki search returns `items[].indexed_context`, list returns `documents[].source`, and read returns `text` (continue at `next_offset` until null). Missing items or agent-built results do not establish an empty search. Only recognized no_matches with empty items is counted. The descriptions clarify the existing dict contract without requiring SDK structured output.

Reported calls/errors are grouped by tool prefix, without attributing anonymous results. OpenCode truncation is reported separately. Fulfilled values still need a recognized payload. Rejected promises are counted without their reasons. Text rows without page metadata are counted separately, never used to verify sources or added to distinct full reads. Counts of batches, rows and distinct documents cannot be summed.

### Wiki MCP reading and timing (PR130)

Each WikiAccess instance keeps a memory-only LRU of converted Markdown (64 MiB text-memory budget). Every page still checks the pinned KB revision, allowed source and full SHA-256 of the original bytes, including cache hits. Changed, missing or invalid originals never return cached text. Large conversions not fitting the cache are served normally without retention; cache eviction never limits output. Restarting MCP discards the cache. No persistent cache, agent limit, retrieval change or automatic retry.

MCP results include additive numeric `timing_ms`: `total_ms` (tool handler including lock wait, excluding SDK/agent transport), `verify_original_ms`, `conversion_ms` and `cache_hit` for reads; `snapshot_ms`, `retrieval_ms` and source verification for search, where performed. Recognized result timing is displayed in the existing diagnostics; an agent may omit or transform it, so absent measurements do not mean zero time. List/search report documents lacking a valid indexed hash across the operator-selected scope. The UI warns from the whole local candidate manifest before submission; this is not a check of original file accessibility, actual active configuration or effective scope. Refresh the index if hashes are missing and reconnect MCP to the new revision.

To compare conversion time locally without invoking an agent, use the following operator test from the MINT directory, substituting your local paths (no text, names or hashes printed):

```sh
.venv/bin/python - <<'PY'
from dataclasses import replace
from time import perf_counter
from mint.wiki_mcp import WikiAccess, load_settings
cfg, _ = load_settings()
access = WikiAccess(replace(cfg, kb_dir="/absolute/path/to/knowledge_base"))
source = "example.docx"
for _ in range(2):
    start = perf_counter()
    page = access.read_document(source)
    print(page["timing_ms"], "elapsed_ms", round((perf_counter()-start)*1000, 3))
PY
```

### Aggregate diagnostic report (PR131)

After completion, failure or cancellation, download `mint-diagnostics.json` from Consultant with OpenCode selected. Technical details and local source checks are collapsed by default; actionable warnings and the answer remain visible. The report uses a versioned allowlist of aggregate numeric metrics and fixed categories, without prompts, answers, document names, paths, hashes, session IDs, tool/server/model names or arbitrary error messages. Nothing is written to disk automatically. Review the report and corporate disclosure rules before sharing; even aggregate metrics may be sensitive. Raw synthetic event export remains separate and opt-in.

Reported nested call counts, transport tool events and recognized result counts are separate and must not be added. Timings are grouped by recognized operation, with a reported-value count and sum (null if absent or not representable); sums may overlap, do not represent end-to-end time and are not independent MCP tracing. Cache hits/misses and missing cache metadata are separate; zero hits with no metadata does not prove no caching. Model token/cache totals and agent time are from the completed agent result, null when unavailable. Job time includes setup and local verification. Source/quote verification counts are not semantic quality scores. The report contains no proof of actual model or runtime permissions. No prompt, model, RAG, MCP or execution policy changes.

### Independent Wiki MCP interval metrics (PR132)

For a controlled local Unix experiment, select **Measure Wiki MCP operations in a controlled interval** before submitting the question. Keep the usual approved OpenCode profile, agent instruction and configuration. Both the running Wiki MCP server and MINT UI must use this updated installation under the same OS user and share its local /tmp namespace. Restart the existing Wiki MCP by its normal operator procedure after updating; an already running older server cannot send measurements.

MINT temporarily listens on a private Unix-domain socket (owner-only directory, exclusive lease). No TCP connection, new dependency, prompt change or tool contract change. The handler measures completed operations before returning them to the SDK; the report aggregates page ranges with per-interval in-memory keyed identities, so overlapping or repeated pages do not inflate distinct complete documents. The report counts returned pages, not delivery to the model, images omitted in conversion or semantic understanding. No document identity, source hash, path, query, text or raw error is exported or written to a log. Empty socket directory/lease files may remain; the receiver closes on completion, cancellation, error or process exit. The checkbox resets for the next question.

Download the existing JSON report (schema 2). `wiki_mcp_interval` is independent of agent stdout, but is **not request-correlated**: it covers instrumented calls admitted and completed during the interval from this installation, across all its Wiki MCP processes. Avoid other calls during the experiment. In-flight or unrecorded admitted calls are counted separately; calls outside the interval, rejected before the handler, or unable to connect are not measured. A status of no_observations is not proof of no MCP use. If local Unix sockets are unavailable, an older/different installation is used, or a second capture overlaps, measurement may be unavailable or empty; normal execution continues. No model or agent timeout is added. Reported nested calls are also grouped by operation and configured Wiki prefix, not independent server authentication. Verification indicates completion separately from evidence confirmed.


### Conversational Wiki mode (PR133)

The first question creates a new archived session as before. After a successful answer, type a follow-up in the same tab; MINT passes the same explicit OpenCode session identifier via `--session` and sends only the current editable instruction and question through stdin. No history replay, `--continue`, automatic retry, new model or permission settings. The JSON stream must match the requested session from its first correlated event. Session identity does not independently certify retention or completeness of the remote conversation (the corporate CLI may recreate a missing session with the same ID). Test actual recall in the installed runtime.

Questions and answers are held in the current Streamlit session only, with diagnostics and optional raw capture for the latest turn; download a report before asking a follow-up if needed. New chat clears local history and begins a new OpenCode session on the next request; it does not delete the previous remote session. Page reload or browser reconnection may lose local chat state. OpenCode's own persistence follows its policy. A failed or cancelled turn cannot be resumed automatically; check that the previous remote task has stopped before starting a new chat. Continuation checks the working directory and agent environment selectors; it cannot detect all runtime or on-disk configuration changes. Start a new chat when changing the profile or Wiki. Local citation checks remain per-turn, not cross-turn.


### Consultant integration (PR134 and PR136)

The standalone experimental tab is replaced by an explicit request-executor selector in Consultant when the existing opt-in is active. The knowledge base chat opens by default. Analysis and diagrams and optional OpenCode are available alongside it. After navigation, the menu still offers cancellation for active OpenCode tasks. Return to Consultant for the answer. Conversations keep separate session-local history; switching the executor neither copies messages nor triggers a request or automatic fallback. The selector is disabled during OpenCode execution and local verification, including if the opt-in is removed while a job is running. New chat clears only the selected conversation. The existing OpenCode instruction, stdin transport, metrics, source checks and cancellation are reused. Prompts and optional captures are under OpenCode settings; the exact input remains inspectable.

The MINT knowledge base path and enabled paths discovered in the OpenCode MCP configuration are shown separately. These are configuration candidates, not verified connections. Switching the executor does not select, rewrite or filter an MCP server or its base. Use the already approved corporate configuration to change the OpenCode Wiki, then start a new chat. Verify actual snapshots in the per-turn diagnostics. A database selector that changes agent routing is not implemented in this PR; no corporate configuration or RAG/MCP changes.

### Document review (PR137)

With MINT_OPENCODE_UI enabled, select Document review → OpenCode (experimental). MINT remains the default. Upload a file, set the criteria and focus, and inspect the exact prompt. Settings allow replacing and resetting the instruction. Check tables and the end of the document. Extraction may miss scans, images or layout. Confirm that the current profile may receive this document before starting. OpenCode may store the session.

The first request sends the complete extracted text via stdin. Follow-ups use the explicit ID of this separate session. The agent decides when to use Wiki MCP. Check the diagnostics for each turn for tool evidence and failures. Earlier reports remain downloadable in the conversation. Wiki verification does not validate findings about the uploaded file. Cancel from the review screen or the menu on other pages. No automatic retries. Download the report and replies as Markdown before starting a new review or reloading. Start a new review for another revision. The original file, native reviews and finding statuses remain unchanged.

### Complete file experiment in Consultant (PR138)

With the existing OpenCode opt-in enabled, choose **Consultant → OpenCode → Output format**: Chat answer (unchanged) or Markdown. DOCX delivery is reserved for the Documents workflow. Describe the task in the existing question field; keep or replace the editable instruction as before. The exact request preview includes the additional explicit file-delivery contract and the actual unique local output path. Confirm the approved profile and submit. No new model, MCP, permission, project directory or agent configuration is selected.

Each file request reserves a new private temporary output folder and expects only `result.md` or `result.docx` there, not a path mentioned by the agent. The existing configured OpenCode working directory is preserved. The approved agent must be able to write to the temporary folder; if its tools or policy refuse, MINT reports a missing file and never retries or changes permissions. This folder is **not a process sandbox**. It cannot constrain the corporate agent, its background service, or another process with the same OS privileges.

After a successful correlated CLI completion, MINT snapshots the expected regular file without following links, rejects changes observed during reading, checks Markdown UTF-8 or a regular macro-free Word package (no archive extraction onto disk, DTD, embedded objects, linked external resources or unsafe fields; ordinary web/mail hyperlinks are preserved but not opened), and uses the exact accepted bytes for download. A successful text notification alone is not file delivery. Missing/incorrect/unsafe/incomplete files are not downloaded; cancelled/failed requests never deliver partial files. The temporary folder is removed best-effort after capture or failure; any observed cleanup failure is shown locally. Crashes, abandoned browser sessions and continuing remote work can leave files, and OpenCode may retain its own session. Use only an approved trusted local single-user environment.

Markdown is rendered without remote images; Word has a text preview of paragraphs, tables in reading order, and supported headers/footers/notes, not exact visual layout or all drawing content. Source verification uses the extracted full file text, not the agent notification. Neither archive validation nor source/quote correspondence proves malware absence, semantic or visual completeness. Review the downloaded original in approved software. The full accepted file stays in memory for download across follow-up turns until New chat; a later file request creates another folder without overwriting the earlier copy. This is the E10 artifact experiment, not yet the template/Word revision workflow (PR139). No permanent history or automatic save in MINT. Diagnostic JSON adds only format, status, size and cleanup result, never paths, hashes or document contents.

### Documents — optional OpenCode executor

Choose **Documents → OpenCode** (existing opt-in); the default MINT generator is unchanged.
Specify the task and edit the dedicated two-part document prompt (the shared MCP instruction plus drafting guidance). With no attachments, name Wiki documents directly in the task; OpenCode uses its existing MCP profile. Optional Word template and local PDF, DOCX, Markdown or text supporting files are transferred as complete original-byte copies at generated paths, not indexed. Names and roles are visible in the exact request preview, alongside the output contract. Copies are written only on explicit approved submission and removed best-effort after completion or error; OpenCode may retain its own session and may require permission to access the files. Do not grant broader permissions to make this work. MINT accepts a validated DOCX, not just a claimed success. The actual formatting/template fidelity and source coverage must be reviewed.

After the first successful document, use clarification or Word revision. A continuing request sends the new question, an editable action-specific instruction and paths to fresh immutable copies of the current Word, original assignment and optional attachments. The initial generation instruction is not repeated; an explicit new session supplies it again with the original assignment attached. The current file supersedes any version mentioned in history. Session compaction or restart may lose discussion context. Every successful validated Word result automatically becomes the current version; earlier versions are downloadable, restorable and comparable by extracted text. Clarifications, failed and cancelled requests never replace the current bytes. All versions and MINT chat history are session-memory only. Download before reloading or starting a new document. Every turn has a technical report.

The Documents workspace displays one conversation with a compact Word card at every successful generation or edit. The current version is downloadable without opening it. Open any card or history entry to view the structured body preview in the same workspace; return to chat without a new request. The preview shows headings, paragraphs, emphasis, lists and tables, with approximate numbering and cell merges. Exact page layout, drawings and supplementary Word parts are not rendered. The full extracted text is available separately. Download always returns the original validated bytes, including if the structured preview fails. A comparison uses the source revision of that edit and is a text diff, not a Word layout diff. No new renderer dependency or external resources.

The shared prompt library in OpenCode's Consultant, Documents and Audit forms stores two editable fields (instruction + task, or instruction + criteria for Audit) on explicit Save only. JSON under the current user's home directory, `~/.mint/prompt-library`, is outside the application and Wiki; it is not encrypted. Save as new, update the loaded profile, import into fields without submitting, export or explicitly delete. Never include secrets or distribute private prompts; no automatic loading or overwriting of the shipped prompts. For single-user trusted local use; update MINT does not touch this directory. Native MINT prompt settings remain independent.

### OpenCode MCP servers (PR142)

Selecting OpenCode in Consultant, Audit or Documents first runs `opencode mcp list` with the agent environment and working directory. This may start configured servers. The timestamped session snapshot is shared across these views. Refresh after configuration changes. Only the status probe has a ten-second timeout. Failure does not block requests.

Wiki paths come from configuration. Request diagnostics match terminal tool names against server names captured at submission, including failed calls. This is indirect evidence. Opaque execute events can hide calls. Neither raw output nor the inventory is added to the downloadable report.

Documents has a dedicated editable default covering sources, templates and verification. Loading a saved pair still replaces both fields. Consultant and Audit defaults are unchanged.

## Consultant and connections in 21.4.65

The visible general instruction can be replaced with the previous Wiki instruction. Import/export individual UTF-8 TXT, MD or version 1 JSON fields (instruction or task, criteria for Audit). Use the original library for pairs. Downloads follow browser settings. Explicit personal defaults in ~/.mint/prompt-library/defaults apply per language and workspace to fresh sessions. Reset edits the current field, remove the default separately. Tasks are not autosaved. Inspect the actual request before submission.

✅ denotes connected according to OpenCode. The overall indicator requires a complete nonempty all-connected snapshot. ○ denotes uncertainty and ⚠️ indicates failure or incomplete output. Snapshots expire on rerender after five minutes. Refresh manually. Configuration and connectivity do not prove rights or use.

For the existing GitLab MCP, first confirm read-only permissions and operations with its owner. Compare two known tags, SHAs, changes and MRs against GitLab. Check pipeline, artifact and deployment evidence separately, including a missing deployment record. Compare impact against the Wiki and test partial pages and permission errors. Do not paste tokens. Only Wiki originals are locally checked. Ordered passages with explicit omissions require manual review. Unidentified sources, insufficient evidence, revision conflicts and missing text are distinct. Meaning, completeness, GitLab and Expert are not automatically verified.

## Pilot interface (21.4.66)

Consultant, Audit and Documents show the selected MINT Wiki and recognizable enabled OpenCode Wiki configurations. Different paths are a warning, not a block or a profile change. Names are compact; full paths are under MCP servers. After execution, a separate warning compares agent-reported fingerprints with the current local snapshot. An identical fingerprint does not prove a physical path or direct MCP access; unknown or ambiguous evidence is identified as such.

Elapsed time starts with the job and includes local verification. Cancellation remains available while working; completion, cancellation and errors are distinct. Technical counters are collapsed; the current report remains directly downloadable, and text-chat diagnostic reports remain available in session history. No new response limits or changes to agent prompts, model, RAG or MCP.
