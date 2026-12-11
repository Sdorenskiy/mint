"""Deterministic, revision-preserving graph records; no SDK or model dependency."""
import hashlib
import json
import re
import unicodedata

MAX_BYTES = 8 * 1024 * 1024


def scope_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise ValueError("Invalid graph scope")
    return value


def _id(kind, *parts):
    encoded = json.dumps([kind, *parts], ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _name_key(name):
    # Candidate identity only. No fuzzy aliases or cross-scope merges.
    return unicodedata.normalize("NFC", name).casefold()


def graph_records(scope, graph):
    """Convert an already revalidated project snapshot into immutable records.

    The snapshot digest includes claims, not only the source revision. Different
    extractions of the same source can coexist. No snapshot is marked active.
    """
    scope_name(scope)
    if len(json.dumps(graph, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_BYTES:
        raise ValueError("Graph snapshot exceeds size limit")
    if graph["format"] != "mint-project-graph/1" or not graph["nodes"]:
        raise ValueError("Expected nonempty validated project graph")
    sid = _id("snapshot", scope, graph)
    snapshot = {"id": sid, "scope": scope, "signature": graph["signature"],
                "format": graph["format"], "schema_version": 1,
                "rejected_nodes": graph["rejected"]["nodes"],
                "rejected_edges": graph["rejected"]["edges"], "provisional": True}
    systems, documents, assertions, proofs = {}, {}, [], {}
    by_local_id = {}
    for node in graph["nodes"]:
        key = _name_key(node["name"])
        system = _id("system", scope, key)
        by_local_id[node["id"]] = system
        systems[system] = {"id": system, "scope": scope, "name_key": key}
    # Retain source revision for all selected documents, including documents
    # without a model-extracted claim. Parsed revisions are available on proofs.
    for name, raw_hash in graph["source_hashes"].items():
        did = _id("document", scope, name, raw_hash)
        documents[did] = {"id": did, "scope": scope, "name": name, "source_sha256": raw_hash}

    def add(row, kind, endpoints, fields):
        aid = _id("assertion", sid, kind, row["id"])
        assertions.append({"id": aid, "scope": scope, "snapshot": sid, "local_id": row["id"],
                           "claim_type": kind, "phase": row["phase"], "provisional": True,
                           **endpoints, **fields})
        for ref in row["evidence"]:
            did = _id("document", scope, ref["source"], graph["source_hashes"][ref["source"]])
            pid = _id("proof", aid, did, ref)
            proofs[pid] = {"id": pid, "scope": scope, "assertion": aid, "revision": did,
                           "document": ref["document"], "role": ref["role"],
                           "parsed_sha256": ref["parsed_sha256"], "quote": ref["quote"]}

    for n in graph["nodes"]:
        add(n, "system", {"system": by_local_id[n["id"]]},
            {"name": n["name"], "description": n["description"]})
    for e in graph["edges"]:
        add(e, "connection", {"source": by_local_id[e["source"]], "target": by_local_id[e["target"]]},
            {k: e[k] for k in ("kind", "object", "condition")})
    return {"snapshot": snapshot, "systems": list(systems.values()),
            "documents": list(documents.values()), "assertions": assertions,
            "proofs": list(proofs.values())}
