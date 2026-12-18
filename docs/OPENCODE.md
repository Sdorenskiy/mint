# OpenCode E6.2e (experimental)

V1 health and experimental session lifecycle are implemented. V2 is not supported. Experimental prompt transport is available only with a separate opt-in. No automatic launch. Operator must run a trusted V1 server bound to loopback with password authentication and set process environment:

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

## Portable test kit (E6.2f)

The experimental Windows x64 kit is built by the OpenCode experimental Windows smoke kit workflow. It is not a MINT release or production installer. Use the artifact only on an isolated disposable test VM, with gateway-only egress and an independently enforced quota. Place a test opencode.json beside the BAT, run it, confirm the independently verified endpoint and isolation, and share only the generated diagnostic.json after checking it. See tools/opencode_smoke/README.txt. Offline checks are simulated; live cancellation, network isolation and hard quotas are not established by the kit. No MCP or production data.
