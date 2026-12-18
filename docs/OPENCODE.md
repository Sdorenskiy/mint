# OpenCode E6.2d (experimental)

V1 health and experimental session lifecycle are implemented. V2 is not supported. Experimental prompt transport is available only with a separate opt-in. No automatic launch. Operator must run a trusted V1 server bound to loopback with password authentication and set process environment:

- MINT_OPENCODE_ENABLED=1
- MINT_OPENCODE_URL=http://127.0.0.1:4096
- MINT_OPENCODE_VERSION=exact installed V1 version (1.x.y)
- OPENCODE_SERVER_PASSWORD=local secret
- OPENCODE_SERVER_USERNAME=opencode (default)

Run from MINT root: `python -c "from mint.opencode_client import probe; print(probe())"`.

Do not expose the server to other users or networks. No credentials in Git. The health probe does not establish model/MCP compatibility or validate agent permissions. Live validation with the actual installed version is required before enabling agent execution. Tests use mocked HTTP only.

E6.2b lifecycle: `Session()` checks health and creates a session; `status()` returns idle/busy/retry; `abort()` requests cancellation. These routes are provisional V1 contracts tested with mocks, not a verified live server. Use a dedicated trusted server; status reads the server-wide status response but returns only the created session status. No UI integration.

## Experimental transport (not approved for production)

Only in an isolated test server with synthetic data, no external network access, no sensitive files or credentials except the test gateway, and independently enforced server permissions, set MINT_OPENCODE_EXPERIMENTAL_EXECUTION=1, MINT_OPENCODE_PROVIDER and MINT_OPENCODE_MODEL. Session.submit(text) uses provisional V1 prompt_async; Session.messages() returns a bounded raw snapshot. A wildcard tools=false request is a hint, NOT a security boundary; no MCP allowlist is implemented yet. Do not enable in the bank environment until live version-specific permissions and isolation tests pass. Use `run_text(prompt, timeout=120, cancel=event)` for a managed call. The optional threading.Event interrupts polling. Cancellation is checked between operations. An HTTP exchange has a five-second response watchdog. The 1–1800 second deadline covers creation, submission and polling. Late replies are discarded. On failure after a submission attempt the client requests abort, then attempts deletion even if abort fails. Cleanup runs outside the deadline and can raise its own error. If creation times out before returning an ID the operator must check for orphan sessions. Direct Session users own cancellation and close(). No automatic retries or token budget yet.

One prompt per Session handle, including ambiguous POST failures. submit returns a provisional V1 messageID. result() returns text only for a correlated single completed assistant reply with finish=stop and idle status; otherwise None or a safe error. This is a text-only experiment, not agent/tool completion. The messageID and completion fields require live contract validation.
