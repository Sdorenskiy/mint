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
