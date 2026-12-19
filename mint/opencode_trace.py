"""Read-only, session-local observations of configured and used Wiki MCPs.

Configuration files are candidates, never an assertion about the effective
OpenCode profile. Tool observations are not a permission/security boundary.
"""
from dataclasses import dataclass, replace
import json
from pathlib import Path
from .agent_diagnostics import WikiSource, ToolObservation
from .mcp_diagnostics import (_digest, _sources, _execute_operation,
                              result_payloads, _result_error, _safe_error_code, _STATUSES, local_revision)
import re

_OPERATIONS = ("list_documents", "read_document", "search")
_ID = re.compile(r"[A-Za-z0-9_.:/-]+")


@dataclass(frozen=True)
class WikiCandidate:
    server: str
    path: str
    config: str
    enabled: bool
    revision: str = ""


def _candidate_files(cwd, env):
    # Do not infer config precedence, merge settings or query the runtime.
    home = env.get("HOME") or env.get("USERPROFILE")
    if env.get("XDG_CONFIG_HOME"):
        root = Path(env["XDG_CONFIG_HOME"]) / "opencode"
    elif home:
        root = Path(home) / ".config" / "opencode"
    else:
        root = None
    roots = [Path(cwd)]
    if root is not None:
        roots.append(root)
    if env.get("OPENCODE_CONFIG_DIR"):
        roots.append(Path(env["OPENCODE_CONFIG_DIR"]))
    paths = [root / name for root in roots for name in ("opencode.json", "opencode.jsonc")]
    if env.get("OPENCODE_CONFIG"):
        explicit = Path(env["OPENCODE_CONFIG"])
        paths.append(explicit if explicit.is_absolute() else Path(cwd) / explicit)
    return tuple(dict.fromkeys(p for p in paths if p.is_absolute()))


def _kb_path(entry):
    command = entry.get("command")
    if not isinstance(command, list) or not all(isinstance(x, str) for x in command):
        return None
    if not any(a == "-m" and b == "mint.wiki_mcp" for a, b in zip(command, command[1:])):
        return None
    paths = []
    for i, arg in enumerate(command):
        if arg == "--kb-dir" and i + 1 < len(command):
            paths.append(command[i + 1])
        elif arg.startswith("--kb-dir="):
            paths.append(arg.split("=", 1)[1])
    if len(paths) != 1 or not Path(paths[0]).is_absolute():
        return None
    return str(Path(paths[0]))


def configured_wikis(cwd, env):
    """Read only recognizable server names/absolute KB paths, not secrets.

    JSONC with comments, plugins, dynamic/remote/global services and override
    precedence are not resolved. Missing candidates never block a request.
    """
    records = []
    unavailable = False
    for path in _candidate_files(cwd, env):
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            mcp = data.get("mcp", {}) if isinstance(data, dict) else {}
            if not isinstance(mcp, dict):
                unavailable = True
                continue
            maps = [{k: v for k, v in mcp.items() if k != "servers"}]
            if isinstance(mcp.get("servers"), dict):
                maps.append(mcp["servers"])
            for entries in maps:
                for name, entry in entries.items():
                    if not isinstance(entry, dict) or not _ID.fullmatch(name):
                        continue
                    kb = _kb_path(entry)
                    if kb:
                        record = WikiCandidate(name, kb, str(path), entry.get("enabled") is not False)
                        if record not in records:
                            records.append(record)
        except (OSError, ValueError, UnicodeError, RecursionError):
            unavailable = True
    return tuple(records), unavailable


def with_revisions(candidates):
    revisions = {}
    result = []
    for candidate in candidates:
        if candidate.path not in revisions:
            revisions[candidate.path] = local_revision(candidate.path)
        result.append(replace(candidate, revision=revisions[candidate.path]))
    return tuple(result)


def _operation(tool):
    for op in _OPERATIONS:
        if tool == op or any(tool.endswith(sep + op) for sep in ("_", ".", "/", ":", "__")):
            return op
    return ""


def _named_servers(tool, op, candidates):
    return tuple(dict.fromkeys(candidate.server for candidate in candidates
                              if op and (tool in {candidate.server + sep + op
                                                 for sep in ("_", ".", "/", ":", "__")}
                                         or tool == "mcp__" + candidate.server + "__" + op)))


def observe_tool(part, candidates):
    """Only correlated tool_use events reach this function; never retain input,
    raw output, documents, error messages or reasoning. Display exact IDs.
    """
    name = part.get("tool")
    tool = name if isinstance(name, str) and _ID.fullmatch(name) else ""
    state = part.get("state")
    state = state if isinstance(state, dict) else {}
    status = state.get("status")
    status = status if status in ("pending", "running", "completed", "error") else ""
    op = _operation(tool)
    servers = _named_servers(tool, op, candidates)
    revision, result_status, sources = "", "", ()
    if op and status == "completed":
        try:
            payloads = list(result_payloads(state.get("output")))
            # An error envelope cannot certify a snapshot or its sources.
            error = next((p for p in payloads if _result_error(p)), None)
            if error is not None:
                return ToolObservation(tool, status, op, servers, "", "error", (), (),
                                       error_code=_safe_error_code(error))
            revisions = {_digest(p.get("kb_revision")) for p in payloads} - {""}
            # Conflicting results in one tool output are ambiguous.
            if len(revisions) == 1:
                revision = next(iter(revisions))
                relevant = [p for p in payloads if _digest(p.get("kb_revision")) == revision]
                states = {p.get("status") for p in relevant
                          if isinstance(p.get("status"), str) and p["status"] in _STATUSES}
                result_status = next(iter(states)) if len(states) == 1 else ""
                if "error" not in states:
                    sources = tuple(dict.fromkeys(source for p in relevant for source in _sources(p, op)))
            elif not revisions and any(p.get("status") == "error" for p in payloads):
                result_status = "error"
        except (TypeError, ValueError, RecursionError):
            pass
    matches = tuple(dict.fromkeys(c.path for c in candidates if revision and c.revision == revision))
    return ToolObservation(tool, status, op, servers, revision, result_status, sources, matches)


def observe_tools(part, candidates):
    """Direct tool observation or zero/multiple structured results from execute.

    A wrapper result is reported evidence, not a verified direct MCP call.
    Unknown/empty output remains unconfirmed without affecting the response.
    """
    base = observe_tool(part, candidates)
    if base.tool != "execute" or base.state != "completed":
        return (base,)
    state = part.get("state", {})
    output = state.get("output")
    found = []
    for payload in result_payloads(output):
        if _result_error(payload):
            item = replace(base, evidence="execute_error", result_status="error",
                           error_code=_safe_error_code(payload))
            if item not in found:
                found.append(item)
            continue
        op = _execute_operation(payload)
        if not op:
            continue
        revision = _digest(payload.get("kb_revision"))
        matches = tuple(dict.fromkeys(c.path for c in candidates if c.revision == revision))
        reported_status = payload.get("status")
        reported_status = reported_status if isinstance(reported_status, str) and reported_status in _STATUSES else ""
        item = ToolObservation(base.tool, base.state, op, (), revision, reported_status,
                               _sources(payload, op), matches, "execute_result")
        if item not in found:
            found.append(item)
    if found:
        return tuple(found)
    kind = ("missing" if output is None else "text" if isinstance(output, str)
            else "object" if isinstance(output, dict) else "array" if isinstance(output, list) else "other")
    fields = ("output", "metadata", "result", "results", "data", "content", "structuredContent")
    schema = tuple(key + ":" + ("object" if isinstance(state[key], dict)
                                else "array" if isinstance(state[key], list)
                                else "text" if isinstance(state[key], str)
                                else "other")
                   for key in fields if key in state)
    if isinstance(output, str) and "kb_revision" in output:
        schema += ("kb_revision:marker",)
    return (replace(base, evidence="execute_unknown", output_kind=kind, output_schema=schema),)
