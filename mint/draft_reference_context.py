"""Bounded, opt-in local RAG evidence for the documented baseline.

Indexed excerpts are not verbatim quotations or proof of actual deployment.
Only explicitly selected reference files with matching original-byte hashes
are eligible. Full project bases remain separate and unfiltered.
"""
from hashlib import sha256
import json
import math
import re
import time

from .kb import load_kb_snapshot, source_path
from .search import search_parent_child

_MAX_SOURCES = 30
_MAX_QUERIES = 8
_MAX_ROWS = 18
_MAX_BYTES = 48 * 1024
_MAX_ROW_CHARS = 8000


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def reference_signature(prepared, target, functions, sources):
    return sha256(json.dumps({"bases": prepared["hashes"], "parsed": prepared["revisions"],
                              "target": target, "functions": functions, "sources": sources},
                             sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def section_reference_terms(sections):
    """Use selected template headings as search focus, not inferred functions."""
    return list(dict.fromkeys(title for row in sections
                              if (title := row["title"].strip()[:1000])))[:200]


def _reference_inputs(prepared, target, functions, sources):
    if (not isinstance(target, str) or not target.strip() or len(target) > 300
            or not isinstance(functions, list) or len(functions) > 200
            or any(not isinstance(x, str) or not x.strip() or len(x) > 1000 for x in functions)
            or not isinstance(sources, list) or not 1 <= len(sources) <= _MAX_SOURCES
            or any(not isinstance(x, str) or not x or "/" in x or "\\" in x
                   or x in {".", ".."} or x in prepared["hashes"] for x in sources)
            or len(set(sources)) != len(sources)):
        raise ValueError("Invalid reference context scope")


def _file_hash(cfg, name):
    try:
        with source_path(cfg, name).open("rb") as stream:
            digest = sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
            return digest.hexdigest()
    except OSError:
        return None


def _verified_sources(cfg, snapshot, sources):
    if snapshot is None:
        return {}
    indexed = {p.get("source") for p in snapshot.parent_store.values()}
    verified = {}
    for name in sources:
        digest = (snapshot.documents or {}).get(name, {}).get("source_sha256")
        if (name in indexed and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                and _file_hash(cfg, name) == digest):
            verified[name] = digest
    return verified


def _excerpt(snapshot, pid, verified):
    parent = snapshot.parent_store.get(pid, {})
    name = parent.get("source")
    text = parent.get("text")
    if (name not in verified or not isinstance(text, str) or not text.strip()
            or len(text) > _MAX_ROW_CHARS):
        return None
    path = parent.get("heading_path") or parent.get("section") or ""
    if not isinstance(path, str):
        return None
    return {"parent_id": pid, "source": name, "source_sha256": verified[name],
            "section": path, "indexed_excerpt": text}


def retrieve_reference_context(cfg, prepared, target, functions, sources):
    started = time.perf_counter()
    _reference_inputs(prepared, target, functions, sources)
    snapshot = load_kb_snapshot(cfg)
    verified = _verified_sources(cfg, snapshot, sources)
    queries = list(dict.fromkeys([target] + [target + " — " + f for f in functions]))
    chosen = queries[:_MAX_QUERIES]
    limit = min(600, cfg.max_query_chars, cfg.cascade_split_chars)
    if limit <= 0:
        raise ValueError("Invalid query limit")
    results, failures, low = [], 0, 0
    if verified:
        for query in chosen:
            diag = {}
            items, _ = search_parent_child(query[:limit], cfg, k_neighbors=4, return_items=True,
                                           allow_sources=set(verified), expected_hashes=verified,
                                           snapshot=snapshot, quiet=True, diagnostics=diag)
            if not isinstance(items, list):
                failures += 1
                results.append([])
                continue
            low += int(diag.get("low_conf") is True)
            results.append(list(dict.fromkeys(pid for item in items for pid in item["ids"])))
    # Interleave query results so one function cannot occupy the whole budget.
    candidates = list(dict.fromkeys(pids[i] for i in range(max(map(len, results), default=0))
                                    for pids in results if i < len(pids)))
    rows, omitted = [], 0
    for pid in candidates:
        row = _excerpt(snapshot, pid, verified)
        if row is None:
            omitted += 1
            continue
        row["id"] = "W" + str(len(rows) + 1)
        if len(rows) >= _MAX_ROWS or _json_size(rows + [row]) > _MAX_BYTES:
            omitted += 1
            continue
        rows.append(row)
    pack = {"format": "mint-reference-context/1",
            "signature": reference_signature(prepared, target, functions, sources),
            "target": target, "functions": functions, "sources": sources,
            "rows": rows, "unverified_sources": [n for n in sources if n not in verified],
            "queries": len(results), "omitted_queries": len(queries)-len(chosen),
            "failed_queries": failures, "low_confidence_queries": low, "omitted_fragments": omitted}
    pack["seconds"] = round(time.perf_counter() - started, 3)
    return validate_reference_context(cfg, prepared, pack)


def validate_reference_context(cfg, prepared, pack, *, target=None, functions=None):
    """Recheck exact indexed excerpts and revisions before reuse or import."""
    if not isinstance(pack, dict) or pack.get("format") != "mint-reference-context/1":
        raise ValueError("Invalid reference context")
    t, fs, sources = pack["target"], pack["functions"], pack["sources"]
    _reference_inputs(prepared, t, fs, sources)
    if ((target is not None and t != target) or (functions is not None and fs != functions)
            or pack.get("signature") != reference_signature(prepared, t, fs, sources)):
        raise ValueError("Reference context scope changed")
    rows = pack["rows"]
    if not isinstance(rows, list) or len(rows) > _MAX_ROWS or _json_size(rows) > _MAX_BYTES:
        raise ValueError("Reference context too large")
    snapshot = load_kb_snapshot(cfg) if rows else None
    names = list(dict.fromkeys(r["source"] for r in rows))
    if any(n not in sources for n in names):
        raise ValueError("Reference source outside scope")
    verified = _verified_sources(cfg, snapshot, names)
    ids = set()
    for i, row in enumerate(rows, 1):
        pid = row["parent_id"]
        if not isinstance(pid, str) or pid in ids:
            raise ValueError("Invalid reference parent")
        ids.add(pid)
        expected = _excerpt(snapshot, pid, verified) if snapshot is not None else None
        if expected is None or {**expected, "id": "W"+str(i)} != row:
            raise ValueError("Reference index or original changed")
    missing = pack["unverified_sources"]
    if (not isinstance(missing, list) or any(n not in sources or n in names for n in missing)
            or len(set(missing)) != len(missing)):
        raise ValueError("Invalid reference diagnostics")
    counts = {}
    for key in ("queries","omitted_queries","failed_queries","low_confidence_queries","omitted_fragments"):
        value = pack[key]
        if type(value) is not int or not 0 <= value <= 100000:
            raise ValueError("Invalid reference diagnostics")
        counts[key] = value
    timing = {}
    if "seconds" in pack:
        value = pack["seconds"]
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("Invalid reference timing")
        timing["seconds"] = value
    return {"format": pack["format"], "signature": pack["signature"], "target": t,
            "functions": list(fs), "sources": list(sources), "rows": rows,
            "unverified_sources": list(missing), **counts, **timing}
