"""Provisional AS IS / TO BE assessment of exact current draft fragments.

A model judgement is not a deployment fact. Never exclude requirements or
modify the document automatically. Both project and baseline evidence are
required for a substantive verdict; absence of retrieval is not a gap.
"""
import json
import re

from .draft_full_context import _call, _digest, _payload
from .draft_full_review import validate_draft
from .draft_working_rows import working_rows
from .draft_graph_context import draft_wiki_rows

MAX_CHANGE_ROWS = 20
CHANGE_VERDICTS = ("implemented", "configuration", "development", "clarify", "not_requirement", "outside_scope")
_SUBSTANTIVE = frozenset(CHANGE_VERDICTS[:3])


def _change_signature(prepared, roles, snapshot):
    return _digest(json.dumps({"draft": snapshot["markdown"], "context": snapshot["context"],
                              "functions": snapshot["functions"], "general": snapshot["general"],
                              "sections": snapshot["selected_sections"],
                              "documents": _payload(prepared, roles)["documents"],
                              "reference_context": snapshot.get("reference_context"),
                              **({"neo4j_context": snapshot["neo4j_context"]} if "neo4j_context" in snapshot else {})},
                             sort_keys=True, ensure_ascii=False))


def _change_sources(prepared, roles, snapshot):
    docs = _payload(prepared, roles)["documents"]
    return ({d["id"]: d["markdown"] for d in docs},
            {r["id"]: r["indexed_excerpt"] for r in draft_wiki_rows(snapshot)})


def _change_proofs(value, allowed):
    if not isinstance(value, list) or len(value) > 6:
        raise ValueError("Invalid proof list")
    proofs = []
    for row in value:
        if not isinstance(row, dict) or set(row) != {"source", "quote"}:
            raise ValueError("Invalid proof")
        source, quote = row["source"], row["quote"]
        if (not isinstance(source, str) or source not in allowed
                or not isinstance(quote, str) or not quote.strip() or len(quote) > 2000
                or quote not in allowed[source]):
            raise ValueError("Proof is not in selected source")
        if row not in proofs:
            proofs.append(dict(row))
    return proofs


def _change_record(record, project, wiki):
    if not isinstance(record, dict) or set(record) != {
            "id", "verdict", "as_is", "to_be", "change", "reason", "project", "wiki"}:
        raise ValueError("Invalid change record")
    if record["verdict"] not in CHANGE_VERDICTS:
        raise ValueError("Invalid change verdict")
    out = dict(record)
    for key in ("as_is", "to_be", "change", "reason"):
        value = record[key]
        if not isinstance(value, str) or len(value) > 2500:
            raise ValueError("Invalid change description")
        out[key] = value.strip()
    if not out["reason"]:
        raise ValueError("Missing rationale")
    out["project"] = _change_proofs(record["project"], project)
    out["wiki"] = _change_proofs(record["wiki"], wiki)
    if out["verdict"] in _SUBSTANTIVE and (
            not out["project"] or not out["wiki"] or
            not all(out[key] for key in ("as_is", "to_be", "change"))):
        raise ValueError("Substantive verdict without both sources and descriptions")
    return out


def _unresolved_change(row_id, technical_status):
    return {"id": row_id, "technical_status": technical_status, "verdict": "clarify",
            "as_is": "", "to_be": "", "change": "", "reason": "", "project": [], "wiki": []}


def parse_change_analysis(answer, requested, project, wiki):
    raw = json.loads(re.sub(r"^\s*\x60{3}(?:json)?\s*|\s*\x60{3}\s*$", "", answer.strip(), flags=re.I))
    if not isinstance(raw, dict) or set(raw) != {"items"} or not isinstance(raw["items"], list):
        raise ValueError("Invalid change response")
    if len(raw["items"]) > 2 * MAX_CHANGE_ROWS:
        raise ValueError("Too many change records")
    expected = set(requested)
    rows = {rid: _unresolved_change(rid, "missing") for rid in requested}
    seen = set()
    unknown = 0
    for record in raw["items"]:
        rid = record.get("id") if isinstance(record, dict) else None
        if not isinstance(rid, str) or rid not in expected:
            unknown += 1
            continue
        if rid in seen:
            rows[rid] = _unresolved_change(rid, "duplicate")
            continue
        seen.add(rid)
        try:
            rows[rid] = {**_change_record(record, project, wiki), "technical_status": "proposed"}
        except (ValueError, TypeError, KeyError):
            rows[rid] = _unresolved_change(rid, "invalid")
    return rows, unknown


def validate_change_analysis(cfg, prepared, roles, draft, analysis):
    """Revalidate imported or reused assessment against the exact working draft."""
    snapshot = validate_draft(cfg, prepared, roles, draft)
    if (not isinstance(analysis, dict) or analysis.get("format") != "mint-change-analysis/1"
            or analysis.get("signature") != _change_signature(prepared, roles, snapshot)):
        raise ValueError("Change assessment is stale")
    project, wiki = _change_sources(prepared, roles, snapshot)
    allowed = {r["id"] for r in working_rows(snapshot["markdown"])}
    rows = analysis.get("rows")
    if not isinstance(rows, dict) or not set(rows) <= allowed:
        raise ValueError("Invalid assessment anchors")
    canonical = {}
    for rid, row in rows.items():
        if not isinstance(row, dict) or row.get("id") != rid:
            raise ValueError("Invalid assessment row")
        technical = row.get("technical_status")
        if technical == "proposed":
            canonical[rid] = {**_change_record({k: v for k, v in row.items() if k != "technical_status"},
                                                project, wiki), "technical_status": technical}
        elif technical in ("missing", "duplicate", "invalid") and row == _unresolved_change(rid, technical):
            canonical[rid] = row
        else:
            raise ValueError("Invalid assessment status")
    unknown = analysis.get("unknown_ids")
    if type(unknown) is not int or not 0 <= unknown <= 100000:
        raise ValueError("Invalid assessment diagnostics")
    return {"format": analysis["format"], "signature": analysis["signature"],
            "rows": canonical, "unknown_ids": unknown, "requires_expert_review": True}


def assess_draft_changes(cfg, prepared, roles, draft, row_ids):
    """One explicitly requested bounded batch; retain every requested row."""
    snapshot = validate_draft(cfg, prepared, roles, draft)
    rows = {r["id"]: r for r in working_rows(snapshot["markdown"])}
    if (not isinstance(row_ids, list) or not 1 <= len(row_ids) <= MAX_CHANGE_ROWS
            or any(not isinstance(rid, str) or rid not in rows for rid in row_ids)
            or len(set(row_ids)) != len(row_ids)):
        raise ValueError("Invalid change assessment scope")
    signature = _change_signature(prepared, roles, snapshot)
    prior = {}
    unknown = 0
    if draft.get("change_analysis") is not None:
        old = validate_change_analysis(cfg, prepared, roles, draft, draft["change_analysis"])
        prior, unknown = old["rows"], old["unknown_ids"]
    payload = _payload(prepared, roles)
    payload["template"] = ""  # template is not proof of implementation
    payload.update(context=snapshot["context"], functions=snapshot["functions"],
                   selected_sections=snapshot["selected_sections"], general=snapshot["general"],
                   draft=snapshot["markdown"],
                   reference_context=(snapshot.get("reference_context", {"rows": []})
                                      if "neo4j_context" not in snapshot else {"rows": draft_wiki_rows(snapshot)}),
                   items=[{"id": rid, "section": rows[rid]["section"], "text": rows[rid]["text"]}
                          for rid in row_ids])
    answer, diagnostics = _call(cfg, "draft_change_assessment", payload, int(cfg.max_tokens))
    project, wiki = _change_sources(prepared, roles, snapshot)
    parsed, extra = parse_change_analysis(answer, row_ids, project, wiki)
    result = {"format": "mint-change-analysis/1", "signature": signature,
              "rows": {**prior, **parsed}, "unknown_ids": min(100000, unknown + extra),
              "requires_expert_review": True}
    return validate_change_analysis(cfg, prepared, roles, draft, result), diagnostics
