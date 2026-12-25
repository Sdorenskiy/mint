# Optional MCP client

MINT works without any MCP server or SDK. The initial client is vendor-neutral,
local stdio, manual only, supports multiple named profiles, discovers tool
schemas and calls one explicitly allowed tool. No model can execute tools or
alter configuration. Streamable HTTP, model-assisted calls and graph integration are future milestones. No changes to base requirements or search.

Install the optional official Python SDK in a compatible Python 3.11+ environment:

```sh
python -m pip install -r requirements-mcp.txt
```

Create a private local JSON file outside the repository (example paths are
synthetic; replace them with an existing trusted server and working directory):

```json
{
  "version": 1,
  "servers": [
    {
      "id": "local_knowledge",
      "transport": "stdio",
      "command": "/absolute/path/to/python",
      "args": ["/absolute/path/to/server.py"],
      "cwd": "/absolute/path/to/server",
      "env_names": ["KNOWLEDGE_API_TOKEN"],
      "allowed_tools": ["lookup"],
      "enabled": true,
      "timeout": 30
    }
  ]
}
```

On Windows use absolute Windows paths and escape backslashes in JSON.
Supply secrets through environment variables, never through arguments or
configuration values. Omit env_names if unnecessary. The SDK may inherit
its own platform defaults; this is not process isolation. Servers are disabled
by default and tool allowlists are empty by default. Only trust servers you
are authorised to run: a stdio process executes with your OS permissions and
can access files/network. Read-only annotations and names do not enforce
permissions; restrict server-side credentials and approve tools independently.
Do not run untrusted downloaded code. Never commit real configs/results.

```sh
python -m mint.mcp_client --config /path/to/private.json --server local_knowledge --confirm-trusted-server list
python -m mint.mcp_client --config /path/to/private.json --server local_knowledge --confirm-trusted-server call --tool lookup --arguments /path/to/arguments.json
```

The arguments file contains a JSON object matching the discovered tool schema.
Each operation opens a separate session. Pagination, configured allowlist,
timeout and accepted payload sizes are bounded; SDK transport buffering and
shutdown are not a hard OS sandbox or memory limit. Server stderr is discarded
and transport exceptions are not printed. Explicit CLI output contains untrusted,
possibly confidential server results, so keep it local. No automatic retries.
The tests simulate session responses; actual SDK/server compatibility needs
a separate authorised local smoke test.

## Local operator UI

Trusted single-user local use only: set `MINT_MCP_UI=1` and `MINT_MCP_CONFIG` to the absolute path of the private JSON profile in the process environment. Bind MINT to localhost; do not enable in shared web deployments. The optional MCP tab reads operator profiles, accepts no executable paths or credentials from the browser, and allows only narrowing of the operator allowlist. Confirm server trust, discover schemas, provide JSON arguments and confirm each manual invocation. The profile and schema are rechecked. Results stay in the session, not sent to the model. SDK v2 Client follows https://py.sdk.modelcontextprotocol.io/client/transports/. The separate optional-mcp-sdk CI installs the SDK and launches a synthetic local server; `python tests/test_mcp_sdk_live.py` runs that test locally after optional SDK installation. Actual external server acceptance is still required.


## Optional MINT Wiki server (E6.1a)

MINT can also act as a local stdio server for OpenCode or another MCP host.
It is independent of the manual client above and not started by ordinary MINT.
Install the same optional SDK in the MINT Python environment (Python 3.11+).
The host launches this command, using the repository's Python environment and
an explicitly chosen existing indexed KB:

```sh
cd /absolute/path/to/mint
/path/to/mint-python -m mint.wiki_mcp --kb-dir /absolute/path/to/knowledge_base
```

The command serves MCP over stdin/stdout; it is meant to be launched by a
client. There is no HTTP port and no need to restart the Streamlit UI.
Use absolute paths, including a private MINT_CONFIG if overriding the default
config. The process reads MINT's own configuration and .env, respecting
existing environment overrides; it does not load the calling project's .env.
It uses the configured trusted gateway for embeddings and reranking, and
normal model-limit discovery. The UI's unsaved session overrides are not
inherited. No new LLM generation, index or stored document copy is created.

Example for OpenCode v2 (adapt this to the installed version; v1 configurations
place the server directly under `mcp` instead of `mcp.servers`):

```json
{
  "mcp": {
    "servers": {
      "mint": {
        "type": "local",
        "command": [
          "/absolute/path/to/mint-python", "-m", "mint.wiki_mcp",
          "--kb-dir", "/absolute/path/to/knowledge_base"
        ],
        "environment": {"PYTHONPATH": "/absolute/path/to/mint"}
      }
    }
  }
}
```

Use a separate trusted OpenCode project/profile; check `opencode mcp list`.
Remove unrelated MCP servers and use the approved LLM provider only. Limit
agent file/shell/network permissions separately. The host and agent may see
the returned document contents; do not expose this service or real data
outside the authorised environment.

| Tool | Behaviour |
| --- | --- |
| list_documents | Sorted, paginated indexed filenames, recorded original hash, format and indexing date. Default 50, max 100. |
| search | Existing search_parent_child pipeline (no multi-query LLM), ranked context, parent IDs, source hash and diagnostics. Default top-k 4; operator can set --top-k up to 12. |
| read_document | Verified original Markdown or existing DOCX/PDF/TXT-to-Markdown conversion, including available tables. Up to 20,000 characters per page, next_offset continues until null. |

A positive requested top_k above the operator limit is capped, not rejected; the response reports requested_top_k, effective_top_k, max_top_k and a top_k_capped warning. The tool description exposes the configured limit. Invalid arguments, unavailable originals, revision changes and internal failures return a logical status=error with error.code and a safe error.message (not a raw traceback). Check status before treating the response as evidence. Protocol/schema errors can still be reported by the host.

The agent may choose direct reading for a small set or search and then read
relevant originals. Search excerpts are not necessarily verbatim and absence
from results is not evidence of absence. List metadata alone does not prove
the original is current. Search checks hashes of returned originals and
omits stale/missing originals with diagnostics; legacy no-hash entries are
not eligible. Read checks the exact source bytes before conversion. Images,
scans and layout details may be absent in extracted text.

The server binds the manifest and index revision at startup; if the KB
changes, restart the MCP session. File operations use MINT's existing lock
(the lock file may be created), while missing auxiliary BM25/glossary data is
built in memory. No index/source writes are allowed through tools.
Do not index concurrently while using this experimental server, especially on
Windows where MINT has no cross-process file lock. The operator may repeat
`--source filename.md` to narrow the manifest allowlist; omitted means all
supported manifest documents. A source name is not a filesystem path.
This scope is for document results and reads, not multi-tenant enforcement
or an OS sandbox; the common index/glossary are trusted. The original size
limit is 64 MiB, query limit 2,000 characters (or lower configured limit),
returned search context bounded to about 128 KiB. Conversion is on demand;
large Word/PDF files may take time and be parsed again for later pages.
Only trusted MINT indices (including existing pickle files) are supported.

Tests: `python tests/test_wiki_mcp.py` (synthetic, normal suite);
`python tests/test_wiki_mcp_live.py` after installing the SDK (local real stdio,
synthetic data/BM25 fallback). An actual OpenCode/gateway session is a separate
acceptance step. No document generation UI or agent runner is added yet.

## Optional saved system map

Read sources in the graph workspace. Enter and confirm the gateway owner's context window if unknown, inspect remaining budget and save locally. The operator may opt in to that map with --graph-signature followed by the displayed 64-character lowercase hexadecimal ID. Without it the original three tools remain. graph_search(query) matches node names by substring (empty lists all), graph_links(node_id) returns neighbors, edges and quotations. Each call revalidates all document permissions, original hashes and evidence. Rebuild on revision changes. Direction and meaning require expert review. Ordinary search never incorporates the graph.
