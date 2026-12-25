"""Read-only, session-local observations of configured and used Wiki MCPs.

Configuration files are candidates, never an assertion about the effective
OpenCode profile. Tool observations are not a permission/security boundary.
"""
from dataclasses import dataclass, replace
import json
from pathlib import Path
from .agent_diagnostics import WikiSource, ToolObservation
from .mcp_diagnostics import (_digest, _sources, _execute_operation,
                              settled_result, result_payloads, result_quality, _result_error, _safe_error_code, _STATUSES, local_revision, local_wiki_snapshot, result_timing)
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
    manifest_documents: int | None = None
    missing_hash: int | None = None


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
            revisions[candidate.path] = local_wiki_snapshot(candidate.path)
        revision, total, missing = revisions[candidate.path]
        result.append(replace(candidate, revision=revision, manifest_documents=total, missing_hash=missing))
    return tuple(result)


def _operation(tool):
    # Match the more specific name before the legacy "_search" suffix.
    if tool == "graph_search" or tool.endswith(("_graph_search", ".graph_search", "/graph_search", ":graph_search")):
        return ""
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
    confidence, full = None, False
    empty_search = False
    timing, cache_hit = (), None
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
                    if len(relevant) == 1:
                        if _execute_operation(relevant[0]) == op:
                            timing, cache_hit = result_timing(relevant[0])
                        confidence, full = result_quality(relevant[0], op)
                        empty_search = (op == "search" and result_status == "no_matches"
                                        and _execute_operation(relevant[0]) == "search"
                                        and relevant[0]["items"] == [])
            elif not revisions and any(p.get("status") == "error" for p in payloads):
                result_status = "error"
        except (TypeError, ValueError, RecursionError):
            pass
    matches = tuple(dict.fromkeys(c.path for c in candidates if revision and c.revision == revision))
    return ToolObservation(tool, status, op, servers, revision, result_status, sources, matches,
                           low_conf=confidence, full_document=full, empty_search=empty_search,
                           timing_ms=timing, cache_hit=cache_hit)


def _reported_calls(state, candidates):
    """Corporate execute metadata, not independent MCP tracing. No inputs retained."""
    outer = state.get("metadata")
    meta = outer.get("metadata") if isinstance(outer, dict) else None
    if not isinstance(meta, dict) or "toolCalls" not in meta:
        return (), False, False
    rows = meta["toolCalls"]
    incomplete = meta.get("truncated") is not False or not isinstance(rows, list)
    calls = []
    for row in rows if isinstance(rows, list) else ():
        name = row.get("tool") if isinstance(row, dict) else None
        if not isinstance(name, str) or not _ID.fullmatch(name):
            incomplete = True
            continue
        status = row.get("status")
        if status not in ("pending", "running", "completed", "error"):
            status = ""
            incomplete = True
        op = _operation(name)
        calls.append(ToolObservation(name, status, op, _named_servers(name, op, candidates),
                                     "", "", (), (), "execute_call"))
    return tuple(calls), True, incomplete


def _execute_payloads(output, named_map):
    # Only the observed corporate return-map boundary is special. Do not scan
    # arbitrary nested objects, tool inputs, or text for matching signatures.
    if named_map:
        try:
            obj = json.loads(output) if isinstance(output, str) else output
        except (ValueError, RecursionError):
            obj = None
        if settled_result(obj):
            yield from result_payloads(obj)
            return
        if isinstance(obj, dict) and obj.get("status") in ("fulfilled", "rejected"):
            return  # malformed settlement, never inspect its other fields
        if isinstance(obj, dict) and not _result_error(obj) and "kb_revision" not in obj:
            # Existing standard envelopes still work. In the corporate format
            # each top-level member represents one returned value.
            for key, value in obj.items():
                if key in ("value", "reason", "input", "metadata", "rawInput", "providerCall", "providerResult"):
                    continue
                if settled_result(value):
                    yield from result_payloads(value)
                elif key in ("structuredContent", "structured_content", "content", "result",
                           "results", "output", "data"):
                    yield from result_payloads(value)
                elif isinstance(value, dict) and (_result_error(value) or _execute_operation(value)):
                    yield value
            if obj.get("type") == "text":
                yield from result_payloads(obj)
            return
    yield from result_payloads(output)


def _console_payloads(output, has_meta):
    """Recognize the observed null-return + Logs framing, not arbitrary prose.

    Each labelled line is an independent JSON candidate. Never repair incomplete
    JSON, recover its fields or infer which call produced it. The agent may
    print shortened or malformed JSON even when wrapper metadata says otherwise.
    """
    if not has_meta or not isinstance(output, str):
        return None
    normalized = output.replace("\r\n", "\n")
    header = "null\n\nLogs:\n"
    if not normalized.startswith(header):
        return None
    payloads = []
    incomplete = 0
    for line in normalized[len(header):].split("\n"):
        label, sep, raw = line.partition(":")
        raw = raw.lstrip()
        if (not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_. -]*", label)
                or not raw.startswith(("{", "["))):
            continue
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):
            incomplete += 1
        else:
            payloads.extend(result_payloads(value))
    return payloads, incomplete


def observe_tools(part, candidates):
    """Keep reported calls separate from returned payloads; no positional join."""
    base = observe_tool(part, candidates)
    if base.tool != "execute" or base.state != "completed":
        return (base,)
    state = part.get("state", {})
    output = state.get("output")
    calls, has_meta, incomplete = _reported_calls(state, candidates)
    found = []
    console = _console_payloads(output, has_meta)
    payloads, incomplete_results = console if console is not None else (
        _execute_payloads(output, has_meta), 0)
    for payload in payloads:
        if payload.get("status") == "rejected":
            found.append(replace(base, evidence="execute_rejected"))
            continue
        if _result_error(payload):
            found.append(replace(base, evidence="execute_error", result_status="error",
                                 error_code=_safe_error_code(payload)))
            continue
        op = _execute_operation(payload)
        if not op:
            continue
        revision = _digest(payload.get("kb_revision"))
        matches = tuple(dict.fromkeys(c.path for c in candidates if c.revision == revision))
        reported_status = payload.get("status")
        reported_status = reported_status if isinstance(reported_status, str) and reported_status in _STATUSES else ""
        confidence, full = result_quality(payload, op)
        timing, cache_hit = result_timing(payload)
        found.append(ToolObservation(base.tool, base.state, op, (), revision, reported_status,
                                     _sources(payload, op), matches, "execute_result",
                                     low_conf=confidence,
                                     full_document=full,
                                     timing_ms=timing, cache_hit=cache_hit,
                                     empty_search=(op == "search" and reported_status == "no_matches"
                                                   and payload["items"] == [])))
    # Do not infer error attribution from return order or matching counts:
    # execute may discard, duplicate, or synthesize results. Report errors
    # separately unless an operation is evidenced by the payload itself.
    prefix = list(calls)
    outer = state.get("metadata")
    meta = outer.get("metadata") if isinstance(outer, dict) else None
    if isinstance(meta, dict) and meta.get("truncated") is True:
        prefix.append(replace(base, evidence="execute_truncated"))
    # Keep projected text separate from source evidence. No revision, page
    # bounds or original hash can be inferred from these agent-built rows.
    if calls and all(c.operation == "read_document" for c in calls):
        try:
            rows = json.loads(output) if isinstance(output, str) else output
        except (ValueError, RecursionError):
            rows = None
        for row in rows if isinstance(rows, list) else ():
            if (isinstance(row, dict) and "kb_revision" not in row
                    and isinstance(row.get("source"), str) and isinstance(row.get("text"), str)
                    and row.get("status") in (None, "ok")):
                prefix.append(replace(base, evidence="execute_projected_read"))
    if (calls and any(c.operation == "search" and "." in c.tool for c in calls)
            and not any(o.operation == "search" for o in found)):
        prefix.append(replace(base, evidence="execute_unverified_search"))
    if incomplete:
        prefix.append(replace(base, evidence="execute_metadata_incomplete"))
    # Broken log candidates are observations, not verified Wiki results or
    # tool errors. Their raw labels, text and partial fields are never retained.
    partials = [replace(base, evidence="execute_incomplete_result")
                for _ in range(incomplete_results)]
    slots = len(found) + len(partials)
    if slots and (not has_meta or slots == len(calls)):
        return tuple(prefix + found + partials)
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
    return tuple(prefix + found + partials + [replace(base, evidence="execute_unknown", output_kind=kind, output_schema=schema)])
