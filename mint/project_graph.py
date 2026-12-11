"""Source-linked, project-local architecture map; no external graph or MCP.

Exact quotes establish provenance, not semantic truth. Extraction is one
bounded full-context request, with no silent truncation and no inference
that an unmentioned system or connection does not exist.
"""
import json
import re
from hashlib import sha256
from html import escape
from math import cos, sin, pi

from .draft_full_context import ContextBudgetError, _call, _digest, _payload, full_context_budget
from .template_draft import DraftError
from .draft_target_analysis import _verify_originals

_PHASES = {"current", "planned", "unknown"}
_MAX_NODES = 60
_MAX_EDGES = 180


def _graph_text(value, limit, optional=False):
    if not isinstance(value, str) or len(value) > limit or (not optional and not value.strip()):
        raise ValueError("Invalid graph text")
    return value.strip()


def _graph_evidence(value, documents):
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        raise ValueError("Evidence is required")
    result = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"document", "quote"}:
            raise ValueError("Invalid evidence")
        doc = documents.get(item["document"])
        quote = item["quote"]
        if (not doc or not isinstance(quote, str) or not quote.strip()
                or len(quote) > 4000 or quote not in doc["markdown"]):
            raise ValueError("Quote not present in source")
        ref = {"document": item["document"], "source": doc["name"], "role": doc["role"],
               "quote": quote, "parsed_sha256": _digest(doc["markdown"])}
        if ref not in result:
            result.append(ref)
    return result


def _phase(value):
    if not isinstance(value, str) or value not in _PHASES:
        raise ValueError("Invalid architecture phase")
    return value


def parse_project_graph(answer, documents):
    # Prefer strict JSON or a whole fenced JSON block. Accept a single fenced
    # JSON block surrounded by commentary only if no competing braces/blocks exist.
    cleaned = re.sub(r"^\s*~~~(?:json)?\s*|\s*~~~\s*$|^\s*\x60{3}(?:json)?\s*|\s*\x60{3}\s*$",
                     "", answer.strip(), flags=re.I)
    try:
        raw = json.loads(cleaned)
    except json.JSONDecodeError:
        blocks = list(re.finditer(r"(\x60{3}|~~~)(?:json)?[ \t]*\r?\n(.*?)\r?\n\1",
                                  answer, re.I | re.S))
        if len(blocks) != 1:
            raise
        match = blocks[0]
        outside = answer[:match.start()] + answer[match.end():]
        if any(mark in outside for mark in ("{", "}", "\x60\x60\x60", "~~~")):
            raise
        raw = json.loads(match.group(2))
    if not isinstance(raw, dict) or set(raw) != {"nodes", "edges"}:
        raise ValueError("Invalid graph schema")
    if (not isinstance(raw["nodes"], list) or len(raw["nodes"]) > _MAX_NODES
            or not isinstance(raw["edges"], list) or len(raw["edges"]) > _MAX_EDGES):
        raise ValueError("Graph size exceeds limit")
    docs = {d["id"]: d for d in documents}
    nodes, edges, names, invalid = {}, [], set(), {"nodes": 0, "edges": 0}
    for row in raw["nodes"]:
        try:
            if not isinstance(row, dict) or set(row) != {"id", "name", "description", "phase", "evidence"}:
                raise ValueError("Invalid node")
            key = row["id"]
            if not isinstance(key, str) or not re.fullmatch(r"S[1-9][0-9]{0,3}", key) or key in nodes:
                raise ValueError("Invalid node ID")
            name = _graph_text(row["name"], 160)
            evidence = _graph_evidence(row["evidence"], docs)
            if name.casefold() in names or not any(name.casefold() in r["quote"].casefold() for r in evidence):
                raise ValueError("Duplicate or unsupported system name")
            nodes[key] = {"id": key, "name": name,
                          "description": _graph_text(row["description"], 2000, optional=True),
                          "phase": _phase(row["phase"]), "evidence": evidence}
            names.add(name.casefold())
        except (ValueError, TypeError, KeyError):
            invalid["nodes"] += 1
    seen = set()
    for row in raw["edges"]:
        try:
            if not isinstance(row, dict) or set(row) != {"source", "target", "kind", "object", "condition", "phase", "evidence"}:
                raise ValueError("Invalid edge")
            a, b = row["source"], row["target"]
            if a not in nodes or b not in nodes or a == b:
                raise ValueError("Unknown edge endpoint")
            evidence = _graph_evidence(row["evidence"], docs)
            quotes = "\n".join(r["quote"] for r in evidence).casefold()
            if any(nodes[k]["name"].casefold() not in quotes for k in (a, b)):
                raise ValueError("Both system names need source evidence")
            kind = _graph_text(row["kind"], 180)
            obj = _graph_text(row["object"], 500, optional=True)
            condition = _graph_text(row["condition"], 500, optional=True)
            phase = _phase(row["phase"])
            key = (a, b, kind, obj, condition, phase)
            if key in seen:
                raise ValueError("Duplicate edge")
            seen.add(key)
            edges.append({"id": "E" + str(len(edges) + 1), "source": a, "target": b, "kind": kind,
                          "object": obj, "condition": condition, "phase": phase, "evidence": evidence})
        except (ValueError, TypeError, KeyError):
            invalid["edges"] += 1
    return {"nodes": list(nodes.values()), "edges": edges, "rejected": invalid,
            "requires_expert_review": True}


def graph_signature(prepared, roles):
    # Document IDs are order-sensitive; a different Word template is not.
    return _digest(json.dumps({"hashes": prepared["hashes"], "revisions": prepared["revisions"],
                               "order": list(prepared["markdown"]), "roles": roles},
                              sort_keys=True, ensure_ascii=False))


class GraphBuildError(ValueError):
    """Only safe stage codes and numeric diagnostics; no raw response or filenames."""
    def __init__(self, code, diagnostics):
        super().__init__(code)
        self.code = code
        self.diagnostics = dict(diagnostics)


def graph_extraction_payload(prepared, roles):
    payload = _payload(prepared, roles)
    payload["template"] = ""
    payload.pop("sections", None)
    return payload


def graph_extraction_budget(cfg, prepared, roles, output_tokens):
    return full_context_budget(cfg, "project_graph_extract",
                               graph_extraction_payload(prepared, roles), output_tokens)


def build_project_graph(cfg, prepared, roles, *, output_tokens=None):
    diagnostics = {"application_calls": 0, "request_sent": False, "response_chars": 0}
    try:
        _verify_originals(cfg, prepared)
    except (DraftError, OSError, ValueError):
        raise GraphBuildError("source_changed", diagnostics) from None
    tokens = int(cfg.max_tokens if output_tokens is None else output_tokens)
    try:
        payload = graph_extraction_payload(prepared, roles)
        diagnostics.update(graph_extraction_budget(cfg, prepared, roles, tokens))
    except (ValueError, TypeError, KeyError):
        raise GraphBuildError("invalid_input", diagnostics) from None
    try:
        answer, meta = _call(cfg, "project_graph_extract", payload, tokens, diagnostic=diagnostics)
    except ContextBudgetError:
        raise GraphBuildError("context_unknown" if not diagnostics.get("context_known") else "context_budget",
                              diagnostics) from None
    except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
        raise GraphBuildError("response_truncated" if diagnostics.get("response_truncated") else "model_error",
                              diagnostics) from None
    diagnostics.update(meta)
    try:
        graph = parse_project_graph(answer, payload["documents"])
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        # Do not salvage arbitrary fragments or silently rewrite citations.
        code = "invalid_json" if isinstance(exc, json.JSONDecodeError) else "invalid_schema"
        raise GraphBuildError(code, diagnostics) from None
    try:
        _verify_originals(cfg, prepared)
    except (DraftError, OSError, ValueError):
        raise GraphBuildError("source_changed", diagnostics) from None
    return {"format": "mint-project-graph/1", "signature": graph_signature(prepared, roles),
            "source_hashes": dict(prepared["hashes"]), "roles": dict(roles),
            **graph, "diagnostics": diagnostics}


def graph_neighbors(graph, node_id):
    ids = {n["id"] for n in graph["nodes"]}
    if node_id not in ids:
        raise ValueError("Unknown graph node")
    edges = [e for e in graph["edges"] if node_id in (e["source"], e["target"])]
    peers = {node_id}
    for e in edges:
        peers.update((e["source"], e["target"]))
    return [n for n in graph["nodes"] if n["id"] in peers], edges


def _svg_label(value, limit):
    value = " ".join(value.split())
    return escape(value if len(value) <= limit else value[:limit-1] + "…")


def graph_svg(graph, focus=None):
    """Safe local SVG, compact overview or one-hop focus. Never render model markup.

    Direction is encoded by arrows; parallel connections aggregate by direction.
    Full edge descriptions are displayed separately. No external resources.
    """
    if focus is not None:
        nodes, edges = graph_neighbors(graph, focus)
    else:
        nodes, edges = graph["nodes"], graph["edges"]
    # Keep the drawing readable. The caller exposes all nodes in its selector
    # and uses focus/edge list for omitted nodes.
    visible = nodes[:12] if focus is None else (
        [n for n in nodes if n["id"] == focus] + [n for n in nodes if n["id"] != focus][:11])
    ids = [n["id"] for n in visible]
    width, height = 900, 620
    points = {}
    ring = [n for n in visible if n["id"] != focus]
    if focus in ids:
        points[focus] = (450, 310)
    for i, node in enumerate(ring):
        angle = -pi/2 + 2*pi*i/max(1, len(ring))
        points[node["id"]] = (450 + 355*cos(angle), 310 + 248*sin(angle))
    if len(visible) == 1:
        points[ids[0]] = (450, 310)
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 620" width="900" height="620">',
             '<rect width="900" height="620" rx="12" fill="#f5f7fa"/>',
             '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10Z" fill="#476b92"/></marker></defs>']
    directions = {}
    for e in edges:
        a, b = e["source"], e["target"]
        if a in points and b in points:
            directions[(a,b)] = directions.get((a,b), 0) + 1
    for (a,b), count in directions.items():
        x1,y1 = points[a]
        x2,y2 = points[b]
        dx,dy = x2-x1,y2-y1
        norm = (dx*dx+dy*dy)**0.5
        if not norm:
            continue
        ux,uy = dx/norm,dy/norm
        # Intersect rectangular node boundary instead of drawing under the card.
        margin = min(83/max(abs(ux), 0.0001), 28/max(abs(uy), 0.0001))
        offset = 8 if (b,a) in directions else 0
        sx,sy = x1+ux*margin-uy*offset,y1+uy*margin+ux*offset
        ex,ey = x2-ux*(margin+4)-uy*offset,y2-uy*(margin+4)+ux*offset
        parts.append(f'<path d="M{sx:.1f} {sy:.1f} L{ex:.1f} {ey:.1f}" stroke="#476b92" stroke-width="2" fill="none" marker-end="url(#arrow)"/>')
        if count > 1:
            parts.append(f'<text x="{(sx+ex)/2:.1f}" y="{(sy+ey)/2-5:.1f}" font-size="12" fill="#294968">{count}</text>')
    for node in visible:
        x,y = points[node["id"]]
        fill = "#d0e9dc" if node["id"] == focus else "#e0eaf5"
        parts.append(f'<rect x="{x-83:.1f}" y="{y-28:.1f}" width="166" height="56" rx="9" fill="{fill}" stroke="#7893ae"/>')
        parts.append(f'<text x="{x:.1f}" y="{y+4:.1f}" text-anchor="middle" font-family="sans-serif" font-size="13" font-weight="600" fill="#18344e">{_svg_label(node["name"], 22)}</text>')
    parts.append("</svg>")
    return "".join(parts), len(nodes)-len(visible)
