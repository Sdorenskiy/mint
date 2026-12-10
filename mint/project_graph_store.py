"""Private, revision-bound graph snapshots and deterministic neighborhood retrieval."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .draft_full_context import _digest, _payload
from .draft_target_analysis import _verify_originals
from .project_graph import graph_signature, parse_project_graph

MAX_GRAPH_BYTES = 8 * 1024 * 1024
MAX_CONTEXT_BYTES = 48 * 1024
MAX_CONTEXT_EDGES = 24


def validate_project_graph(cfg, prepared, roles, snapshot):
    """Revalidate untrusted persisted data, including every exact quote and source ID."""
    _verify_originals(cfg, prepared)
    payload = _payload(prepared, roles)
    if (not isinstance(snapshot, dict) or snapshot.get("format") != "mint-project-graph/1"
            or snapshot.get("signature") != graph_signature(prepared, roles)
            or snapshot.get("source_hashes") != prepared["hashes"]
            or snapshot.get("roles") != roles):
        raise ValueError("Graph source revisions or roles changed")
    documents = {d["id"]: d for d in payload["documents"]}

    def refs(evidence):
        if not isinstance(evidence, list):
            raise ValueError("Invalid graph evidence")
        rows = []
        for item in evidence:
            d = documents.get(item["document"])
            if (not d or item["source"] != d["name"] or item["role"] != d["role"]
                    or item["parsed_sha256"] != _digest(d["markdown"])):
                raise ValueError("Graph evidence source mismatch")
            rows.append({"document": item["document"], "quote": item["quote"]})
        return rows

    raw = {"nodes": [], "edges": []}
    for n in snapshot["nodes"]:
        raw["nodes"].append({**{k: n[k] for k in ("id","name","description","phase")},
                             "evidence": refs(n["evidence"])})
    for e in snapshot["edges"]:
        raw["edges"].append({**{k: e[k] for k in ("source","target","kind","object","condition","phase")},
                             "evidence": refs(e["evidence"])})
    parsed = parse_project_graph(json.dumps(raw, ensure_ascii=False), payload["documents"])
    if (any(parsed["rejected"].values()) or parsed["nodes"] != snapshot["nodes"]
            or parsed["edges"] != snapshot["edges"]):
        raise ValueError("Graph snapshot invalid")
    rejected = snapshot.get("rejected")
    if (not isinstance(rejected, dict) or set(rejected) != {"nodes","edges"}
            or any(type(v) is not int or not 0 <= v <= 10000 for v in rejected.values())):
        raise ValueError("Invalid graph diagnostics")
    return {"format": snapshot["format"], "signature": snapshot["signature"],
            "source_hashes": dict(prepared["hashes"]), "roles": dict(roles),
            "nodes": parsed["nodes"], "edges": parsed["edges"], "rejected": rejected,
            "requires_expert_review": True}


def _graph_path(cfg, prepared, roles):
    return Path(cfg.kb_path) / ".mint_project_graphs" / (graph_signature(prepared, roles) + ".json")


def save_project_graph(cfg, prepared, roles, snapshot):
    canonical = validate_project_graph(cfg, prepared, roles, snapshot)
    encoded = json.dumps(canonical, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_GRAPH_BYTES:
        raise ValueError("Graph snapshot too large")
    path = _graph_path(cfg, prepared, roles)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".graph-", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(encoded)
        _verify_originals(cfg, prepared)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return canonical


def load_project_graph(cfg, prepared, roles):
    _verify_originals(cfg, prepared)
    path = _graph_path(cfg, prepared, roles)
    with path.open("rb") as stream:
        raw = stream.read(MAX_GRAPH_BYTES + 1)
    if len(raw) > MAX_GRAPH_BYTES:
        raise ValueError("Graph snapshot too large")
    return validate_project_graph(cfg, prepared, roles, json.loads(raw))


def graph_context(cfg, prepared, roles, snapshot, focus):
    """Return bounded one-hop source-linked context; never replace original documents.

    Explicit focus avoids guessing aliases. Keep all edges to the focus up to
    a hard budget, with omission counts. Descriptions/phase/direction are
    proposed by a model, not verified facts.
    """
    graph = validate_project_graph(cfg, prepared, roles, snapshot)
    nodes = {n["id"]: n for n in graph["nodes"]}
    if focus not in nodes:
        raise ValueError("Unknown graph focus")
    candidates = [e for e in graph["edges"] if focus in (e["source"], e["target"])]
    # Keep provenance but avoid sending full duplicate quotes in the context:
    # complete documents are already in the generation payload.
    def compact(item):
        return {**{k:v for k,v in item.items() if k != "evidence"},
                "evidence": [{"document": r["document"], "quote": r["quote"]}
                             for r in item["evidence"]]}

    root = compact(nodes[focus])
    out = {"focus": focus, "nodes": [root], "edges": [],
           "omitted_edges": len(candidates), "provisional": True}
    def size(value):
        return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))

    if size(out) > MAX_CONTEXT_BYTES:
        raise ValueError("Graph focus exceeds context budget")
    used = {focus}
    for e in candidates:
        if len(out["edges"]) >= MAX_CONTEXT_EDGES:
            break
        peer = e["target"] if e["source"] == focus else e["source"]
        proposed = {**out, "nodes": out["nodes"] + ([compact(nodes[peer])] if peer not in used else []),
                    "edges": out["edges"] + [compact(e)],
                    "omitted_edges": out["omitted_edges"] - 1}
        if size(proposed) > MAX_CONTEXT_BYTES:
            continue
        out = proposed
        used.add(peer)
    return out
