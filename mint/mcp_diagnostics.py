"""Read-only parsers for MINT Wiki MCP result envelopes, independent of agent.
Not a permission boundary; opaque payloads are not interpreted as evidence.
"""
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from .agent_diagnostics import WikiSource

_HASH = re.compile(r"[0-9a-f]{64}")
_STATUSES = {"ok", "partial", "no_matches", "no_searchable_index",
             "search_unavailable", "error"}


def local_wiki_snapshot(path):
    """Read one local manifest with the existing revision formula. Counts apply
    to the whole eligible manifest, not an effective runtime server scope.
    No index loading, lock creation, gateway call or original file inspection.
    """
    try:
        from .wiki_mcp import KB_MANIFEST, _REVISION_FILES, _stat_token, _name_ok, _source_hash
        root = Path(path).resolve(strict=True)
        before = tuple(_stat_token(root / name) for name in _REVISION_FILES)
        raw = (root / KB_MANIFEST).read_bytes()
        docs = json.loads(raw).get("documents")
        if not isinstance(docs, dict):
            return "", None, None
        entries = [entry for name, entry in docs.items()
                   if _name_ok(name) and isinstance(entry, dict)]
        after = tuple(_stat_token(root / name) for name in _REVISION_FILES)
        if before == after:
            return (sha256(raw + repr(before).encode("utf-8")).hexdigest(),
                    len(entries), sum(_source_hash(entry) is None for entry in entries))
    except Exception:
        # Optional observation only. No raw paths/exception messages in logs.
        pass
    return "", None, None


def local_revision(path):
    return local_wiki_snapshot(path)[0]


def result_timing(payload):
    """Keep only known finite nonnegative numeric timing fields, not raw data."""
    timing = payload.get("timing_ms")
    if not isinstance(timing, dict):
        return (), None
    values = []
    for key in ("total_ms", "verify_original_ms", "conversion_ms", "snapshot_ms", "retrieval_ms"):
        value = timing.get(key)
        if type(value) in (int, float):
            try:
                if math.isfinite(value) and value >= 0:
                    values.append((key, value))
            except OverflowError:
                pass
    hit = timing.get("cache_hit")
    return tuple(values), hit if type(hit) is bool else None


def _digest(value):
    return value if isinstance(value, str) and _HASH.fullmatch(value) else ""


def _sources(payload, operation):
    rows = ([payload] if operation == "read_document" else
            payload.get("documents" if operation == "list_documents" else "items", []))
    if not isinstance(rows, list):
        return ()
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("source")
        if (not isinstance(name, str) or not name or name in (".", "..")
                or any(c in name for c in "/\\:") or any(ord(c) < 32 for c in name)):
            continue
        source = WikiSource(name, _digest(row.get("source_sha256")))
        if source not in result:
            result.append(source)
    return tuple(result)


def _execute_operation(payload):
    """Recognize full existing WikiAccess result signatures, not agent prose."""
    if not _digest(payload.get("kb_revision")):
        return ""
    if (isinstance(payload.get("items"), list)
            and isinstance(payload.get("diagnostics"), dict)
            and all(type(payload.get(key)) is int for key in
                    ("requested_top_k", "effective_top_k", "max_top_k"))
            and isinstance(payload.get("status"), str)
            and payload["status"] in _STATUSES):
        return "search"
    if (isinstance(payload.get("documents"), list)
            and type(payload.get("total")) is int and "next_offset" in payload):
        return "list_documents"
    if (isinstance(payload.get("source"), str)
            and _digest(payload.get("source_sha256"))
            and isinstance(payload.get("text"), str)
            and type(payload.get("offset")) is int and type(payload.get("total_chars")) is int
            and "next_offset" in payload
            and payload.get("representation") in ("original_markdown", "extracted_markdown")):
        return "read_document"
    return ""


def _result_error(value):
    return (value.get("isError") is True or value.get("is_error") is True
            or value.get("status") == "error")


def _safe_error_code(value):
    error = value.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    # Only existing WikiAccess codes; arbitrary remote error text is private.
    return code if code in ("wiki_error", "source_unavailable", "source_changed",
                            "source_too_large", "conversion_failed", "invalid_source",
                            "invalid_argument", "kb_changed", "scope_violation",
                            "internal_error") else ""


def settled_result(item):
    """Only the two observed settlement shapes, optionally carrying an index."""
    if not isinstance(item, dict) or ("i" in item and type(item["i"]) is not int):
        return False
    keys = item.keys() - {"i"}
    return ((item.get("status") == "fulfilled" and keys == {"status", "value"})
            or (item.get("status") == "rejected" and keys == {"status", "reason"}))


def result_payloads(value):
    """Only structured output/known result envelopes, never tool input or prose.

    A JSON document or JSON lines may contain several Wiki results. Iterative
    traversal inspects envelope values only; no arbitrary substrings of text.
    """
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            try:
                parsed = json.loads(item)
            except (ValueError, RecursionError):
                # A wrapper can print separate serialized results on lines.
                for line in reversed(item.splitlines()):
                    if line.lstrip().startswith(("{", "[")):
                        try:
                            stack.append(json.loads(line))
                        except (ValueError, RecursionError):
                            continue
            else:
                if isinstance(parsed, (dict, list)):
                    stack.append(parsed)
        elif isinstance(item, list):
            stack.extend(reversed(item))
        elif isinstance(item, dict):
            if settled_result(item):
                if item["status"] == "fulfilled":
                    stack.append(item["value"])
                else:
                    yield {"status": "rejected"}  # never inspect the reason
                continue
            if item.get("status") in ("fulfilled", "rejected"):
                continue
            if _result_error(item):
                yield item
                continue
            if "kb_revision" in item:
                # Never descend into a Wiki result's text, sources or diagnostics.
                yield item
            elif item.get("type") == "text":
                stack.append(item.get("text"))
            else:
                for key in reversed(("structuredContent", "structured_content", "content",
                                     "result", "results", "output", "data")):
                    if key in item:
                        stack.append(item[key])


def result_quality(payload, operation):
    """Reported search confidence and complete single-page document reads."""
    diag = payload.get("diagnostics")
    confidence = diag.get("low_conf") if isinstance(diag, dict) else None
    text = payload.get("text")
    full = (operation == "read_document" and isinstance(text, str)
            and type(payload.get("offset")) is int and payload["offset"] == 0
            and "next_offset" in payload and payload["next_offset"] is None
            and type(payload.get("total_chars")) is int and len(text) == payload["total_chars"])
    return confidence if operation == "search" and type(confidence) is bool else None, full
