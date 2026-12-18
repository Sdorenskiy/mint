# OpenCode E6.2a (experimental)

Only the V1 GET /global/health contract is implemented. V2 is not supported. No agent, session, model request or automatic launch. Operator must run a trusted V1 server bound to loopback with password authentication and set process environment:

- MINT_OPENCODE_ENABLED=1
- MINT_OPENCODE_URL=http://127.0.0.1:4096
- MINT_OPENCODE_VERSION=exact installed V1 version (1.x.y)
- OPENCODE_SERVER_PASSWORD=local secret
- OPENCODE_SERVER_USERNAME=opencode (default)

Run from MINT root: `python -c "from mint.opencode_client import probe; print(probe())"`.

Do not expose the server to other users or networks. No credentials in Git. The health probe does not establish model/MCP compatibility or validate agent permissions. Live validation with the actual installed version is required before E6.2b. Tests use mocked HTTP only.
