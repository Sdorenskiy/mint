# OpenCode (experimental)

## Corporate CLI — preferred experimental route

The operator's installed CLI returned JSON-lines step_start, text, step_finish with reason=stop and usage for a public OK prompt. The experimental `OpenCodeCliBackend` now processes arbitrarily many correlated steps, text, reasoning and tool events; the actual corporate multi-step contract still needs live validation. OpenCode owns its agent loop. MINT does not set model, token, answer, line, event or step limits. The transport reads stdout incrementally, preserves all text (including whitespace), and aggregates reported per-step usage; reasoning and tool payloads are not included in the answer. Unknown event types are counted and do not interrupt transport; malformed known events, incompatible IDs, CLI errors, nonzero exits and incomplete terminal steps still fail explicitly. No time limit is imposed unless the caller sets a positive timeout; manual cancellation remains available. A complete result is kept in memory, so available host RAM and OS input limits still apply. No automatic retries.

The public diagnostic is separate: `bash Проверка.sh --cli-pilot` opts in to exactly one synthetic OK request. It uses the approved existing corporate CLI without version/help preflight, model selection, configuration changes, extra server, `--auto`, `--standalone`, `--file` or credential flags. The fixed prompt and OK comparison live in the smoke tool, not the transport. Observed tools or unknown events make the pilot unverified even if the answer is OK; they do not terminate the process. This is observation, not a permission boundary. The temporary directory is not a sandbox. The CLI can retain an archived session, and local cancellation does not establish remote cancellation. Only approved non-sensitive prompts may be used; the experimental adapter accepts caller text via argv, which can be visible locally. No production UI, private input or MCP connection is enabled.

The terminal report retains the last 64 sanitized event records with absolute ordinal, phase, fixed type and status, plus total/omitted/tool/unknown counts. These report limits never stop execution. Raw text/reasoning, IDs, arbitrary labels, arguments and error payloads are not exported. Review the JSON before sharing. Token counters represent the sum of reported step components (overlap unknown), not independent billing. Model identity and tool permissions remain unverified. Default offline diagnosis and legacy HTTP V1 are unchanged. Tests use fictional IDs and local Python child processes, not corporate runtime. The original unexpected event remains unidentified.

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
