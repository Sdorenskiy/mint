"""Independent, bidirectional review of a fixed full-context Markdown draft.

No generation, allocation, RAG, repair or Word writing. All source blocks,
all semantic proposals and all nonblank draft lines have explicit dispositions.
Model judgements, including validly linked ones, are not verified facts.
"""
from collections import Counter
import json
import re
import time

from .document_context import confirm_context
from .draft_full_context import ContextBudgetError, _call, _digest, _payload
from .draft_progress import tracked
from .draft_semantic import analyze_source_blocks, restore_semantic
from .draft_target_analysis import _verify_originals
from .template_draft import DraftError

FORWARD = frozenset({"covered", "partial", "missing", "distorted", "not_applicable", "uncertain"})
REVERSE = frozenset({"supported", "partial", "unsupported", "distorted", "out_of_scope", "context", "uncertain"})


def registry_input(prepared):
    """Use the very same parsed originals as the generator, not a second parser."""
    return {"hashes": prepared["hashes"], "revisions": prepared["revisions"],
            "spans": prepared["spans"], "sections": prepared["source_sections"],
            "issues": prepared["issues"]}


def validate_draft(cfg, prepared, roles, snapshot):
    """A local draft import is a candidate, never authenticated model output."""
    _verify_originals(cfg, prepared)
    _payload(prepared, roles)
    if not isinstance(snapshot, dict) or snapshot.get("format") != "mint-full-context/1":
        raise ValueError("Full-context draft required")
    for key, value in (("source_hashes", prepared["hashes"]),
                       ("parsed_hashes", prepared["revisions"]),
                       ("template_hash", prepared["template_hash"]), ("roles", roles)):
        if snapshot.get(key) != value:
            raise ValueError("Draft and originals differ")
    markdown = snapshot.get("markdown")
    if not isinstance(markdown, str) or not markdown.strip():
        raise ValueError("Empty draft")
    context = confirm_context(snapshot.get("context"))
    sections = snapshot.get("selected_sections")
    options = {r["index"]: r["title"] for r in prepared["sections"]}
    if (not isinstance(sections, list) or not sections
            or any(not isinstance(r, dict) or type(r.get("index")) is not int
                   or r["index"] not in options or r.get("title") != options[r["index"]]
                   for r in sections)
            or len({r["index"] for r in sections}) != len(sections)):
        raise ValueError("Invalid draft sections")
    selected, functions = snapshot.get("selected"), snapshot.get("functions")
    if (not isinstance(selected, list) or any(not isinstance(f, str) for f in selected)
            or len(set(selected)) != len(selected) or not isinstance(functions, list)
            or any(not isinstance(f, dict) or not isinstance(f.get("id"), str)
                   or not isinstance(f.get("name"), str) or not f["name"].strip()
                   or not isinstance(f.get("description"), str) for f in functions)
            or [f["id"] for f in functions] != selected
            or type(snapshot.get("general")) is not bool
            or not (selected or snapshot["general"])):
        raise ValueError("Invalid draft scope")
    references = None
    reference_scope = snapshot.get("reference_scope")
    if "reference_scope" in snapshot and (reference_scope != "sections" or functions or selected
                                          or not snapshot["general"] or "reference_context" not in snapshot):
        raise ValueError("Invalid direct reference scope")
    if "reference_context" in snapshot:
        from .draft_reference_context import section_reference_terms, validate_reference_context
        terms = section_reference_terms(sections) if reference_scope == "sections" else [f["name"] for f in functions]
        references = validate_reference_context(cfg, prepared, snapshot["reference_context"],
                                                target=context["target"], functions=terms)
        if reference_scope == "sections" and not references["rows"]:
            raise ValueError("No verified reference excerpts")
    neo4j = None
    if "neo4j_context" in snapshot:
        if "reference_context" in snapshot or "graph_context" in snapshot:
            raise ValueError("Mixed reference contexts")
        from .draft_graph_context import validate_draft_graph_context
        neo4j = validate_draft_graph_context(cfg, prepared, snapshot["neo4j_context"],
                                            target=context["target"], functions=[f["name"] for f in functions])
    return {"format": snapshot["format"], "markdown": markdown, "context": context,
            **({"neo4j_context": neo4j} if neo4j is not None else {}),
            **({"reference_context": references} if references is not None else {}),
            **({"reference_scope": reference_scope} if reference_scope is not None else {}),
            "source_hashes": dict(prepared["hashes"]), "parsed_hashes": dict(prepared["revisions"]),
            "template_hash": prepared["template_hash"], "roles": dict(roles),
            "functions": [{k: f[k] for k in ("id", "name", "description")} for f in functions],
            "selected": list(selected), "selected_sections": [
                {"index": r["index"], "title": r["title"]} for r in sections],
            "general": snapshot["general"], "model": str(snapshot.get("model", ""))}


def prepare_review_registry(cfg, prepared, snapshot=None, progress=None):
    original = registry_input(prepared)
    if snapshot is not None:
        return restore_semantic(cfg, original, snapshot)
    return analyze_source_blocks(cfg, original, progress=progress)


def draft_lines(markdown):
    """Exact line anchors. Even headings, table rows and notes remain visible.

    The model sees the complete ordered set, not isolated sentences; a
    multi-line obligation can cite several anchors. No semantic prefilter.
    """
    return {f"L{i}": {"id": f"L{i}", "line": i, "text": line}
            for i, line in enumerate(markdown.splitlines(), 1) if line.strip()}


def source_items(registry, roles):
    blocks, items = {}, {}
    for b in registry["blocks"]:
        bid = b["id"]
        if bid in blocks:
            raise ValueError("Duplicate source block")
        blocks[bid] = {"id": bid, "source": b["source"], "role": roles[b["source"]],
                       "section": b["section"], "section_id": b["section_id"], "quote": b["quote"],
                       "header": b.get("table_context", {}).get("header", "")}
        items[bid] = {"id": bid, "kind": "original_block", "text": b["quote"],
                      "source_refs": [bid], "block_status": b["status"]}
        for p in b["provisions"]:
            if p["id"] in items:
                raise ValueError("Duplicate provision")
            items[p["id"]] = {"id": p["id"], "kind": "semantic_proposal",
                              "text": p["text"], "source_refs": list(p["refs"]),
                              "block_status": b["status"], "extraction_kind": p["kind"]}
    if any(ref not in blocks for row in items.values() for ref in row["source_refs"]):
        raise ValueError("Unknown original block")
    return blocks, items


def _refs(value, allowed):
    if (not isinstance(value, list) or any(not isinstance(r, str) or r not in allowed for r in value)
            or len(set(value)) != len(value)):
        return None
    return value


def _parse(answer, batch, direction, blocks, lines):
    expected = {r["id"]: r for r in batch}
    records = {}
    diagnostics = Counter()
    try:
        raw = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer.strip(), flags=re.I))
        rows = raw.get("items") if isinstance(raw, dict) else None
    except (ValueError, TypeError):
        rows = None
    if not isinstance(rows, list):
        return {rid: {"review_status": "invalid_response"} for rid in expected}, {"invalid_response": 1}
    seen = set()
    for r in rows:
        rid = r.get("id") if isinstance(r, dict) else None
        if not isinstance(rid, str) or rid not in expected:
            diagnostics["unknown_id"] += 1
            continue
        if rid in seen:
            records[rid] = {"review_status": "duplicate_response"}
            diagnostics["duplicate_response"] += 1
            continue
        seen.add(rid)
        status = r.get("status")
        source_refs = _refs(r.get("source_refs"), blocks)
        draft_refs = _refs(r.get("draft_refs"), lines)
        reason = r.get("reason")
        valid = (isinstance(status, str) and status in (FORWARD if direction == "forward" else REVERSE)
                 and source_refs is not None and draft_refs is not None
                 and isinstance(reason, str) and 0 < len(reason.strip()) <= 500)
        if valid and direction == "forward":
            # Always anchor the assessed original; positive/mixed claims need draft evidence.
            valid = (expected[rid]["source_refs"][0] in source_refs
                     and (status not in {"covered", "partial", "distorted"} or bool(draft_refs))
                     and (status != "missing" or not draft_refs))
        if valid and direction == "reverse":
            valid = (rid in draft_refs
                     and (status not in {"supported", "partial", "distorted"} or bool(source_refs)))
        if not valid:
            records[rid] = {"review_status": "invalid_response"}
            diagnostics["invalid_response"] += 1
        else:
            records[rid] = {"review_status": "received", "status": status,
                            "source_refs": source_refs, "draft_refs": draft_refs,
                            "reason": reason.strip()}
    for rid in expected:
        if rid not in records:
            records[rid] = {"review_status": "missing_response"}
            diagnostics["missing_response"] += 1
    return records, dict(diagnostics)


def _review_direction(cfg, direction, rows, base, blocks, lines, progress):
    # Smaller batches for small configured output limits. No model truncation
    # or removal of original evidence to force a request into the window.
    output = int(cfg.max_tokens)
    size = max(1, min(24, output // 200))
    values = list(rows.values())
    batches = [values[i:i + size] for i in range(0, len(values), size)]
    results, metrics = {}, []
    stage = "draft_full_review_" + direction

    def request(batch, retry=False):
        payload = {**base, "items": batch}
        started = time.perf_counter()
        calls = 0
        try:
            answer, diag = _call(cfg, stage, payload, output)
            calls = 1
        except ContextBudgetError:
            return {r["id"]: {"review_status": "context_limit"} for r in batch}, {
                "rows": len(batch), "application_calls": 0, "status": "context_limit", "retry": retry}
        except DraftError:
            return {r["id"]: {"review_status": "model_error"} for r in batch}, {
                "rows": len(batch), "application_calls": 1, "status": "model_error",
                "seconds": round(time.perf_counter() - started, 3), "retry": retry}
        parsed, issues = _parse(answer, batch, direction, blocks, lines)
        return parsed, {**diag, "rows": len(batch), "application_calls": calls,
                        "status": "received", "issues": issues, "retry": retry}

    for batch in tracked(progress, stage, batches):
        parsed, diag = request(batch)
        metrics.append(diag)
        # One bounded repair round for malformed/missing rows, not semantic
        # disagreements. Keep valid answers; never retry a failed gateway.
        pending = [r for r in batch if parsed[r["id"]]["review_status"] in
                   {"invalid_response", "missing_response", "duplicate_response", "context_limit"}]
        if pending and (diag["status"] != "context_limit" or len(batch) > 1):
            half = max(1, size // 2)
            for i in range(0, len(pending), half):
                smaller = pending[i:i + half]
                repaired, retry_diag = request(smaller, retry=True)
                metrics.append(retry_diag)
                parsed.update(repaired)
        results.update(parsed)
    return results, metrics


def review_full_context(cfg, prepared, roles, draft, semantic, progress=None, *, imported=False):
    """Review all input units in both directions; keep failures and exact anchors."""
    started = time.perf_counter()
    draft = validate_draft(cfg, prepared, roles, draft)
    # Validate snapshots and newly extracted registry against current source map.
    registry = restore_semantic(cfg, registry_input(prepared), semantic)
    blocks, items = source_items(registry, roles)
    lines = draft_lines(draft["markdown"])
    if not blocks or not lines:
        raise ValueError("Empty review scope")
    base = _payload(prepared, roles)
    # Keep exact text and anchors, but do not repeat long file names and
    # hierarchical section paths on every source row in every request.
    document_ids = {d["name"]: d["id"] for d in base["documents"]}
    source_sections = [{"id": sid, "document_id": document_ids[s["source"]],
                        "section": s["section"]} for sid, s in registry["sections"].items()]
    wire_blocks = [{"id": b["id"], "section_id": b["section_id"], "quote": b["quote"],
                    **({"header": b["header"]} if b["header"] else {})}
                   for b in blocks.values()]
    base.update(context=draft["context"], functions=draft["functions"],
                selected_sections=draft["selected_sections"], general=draft["general"],
                source_sections=source_sections, source_blocks=wire_blocks,
                draft_lines=list(lines.values()))
    emit = progress or (lambda *_: None)
    forward, fm = _review_direction(cfg, "forward", items, base, blocks, lines, emit)
    reverse, rm = _review_direction(cfg, "reverse", lines, base, blocks, lines, emit)
    _verify_originals(cfg, prepared)

    def counts(rows):
        return {"total": len(rows), "technical": dict(Counter(r["review_status"] for r in rows.values())),
                "judgements": dict(Counter(r["status"] for r in rows.values() if r["review_status"] == "received"))}

    technical_complete = all(r["review_status"] == "received"
                             for rows in (forward, reverse) for r in rows.values())
    return {"format": "mint-full-review/1", "draft_sha256": _digest(draft["markdown"]),
            "source_hashes": dict(prepared["hashes"]), "parsed_hashes": dict(prepared["revisions"]),
            "template_hash": prepared["template_hash"], "roles": dict(roles),
            "context": draft["context"], "functions": draft["functions"],
            "selected_sections": draft["selected_sections"], "general": draft["general"],
            "draft_model": draft["model"], "review_model": str(cfg.llm_model), "imported_draft": bool(imported),
            "registry_statuses": dict(Counter(b["status"] for b in registry["blocks"])),
            "source_blocks": blocks, "source_items": items, "draft_lines": lines,
            "forward": forward, "reverse": reverse,
            "counts": {"forward": counts(forward), "reverse": counts(reverse),
                       "forward_blocks": counts({rid: r for rid, r in forward.items()
                                                 if items[rid]["kind"] == "original_block"}),
                       "forward_proposals": counts({rid: r for rid, r in forward.items()
                                                    if items[rid]["kind"] == "semantic_proposal"})},
            "diagnostics": {"forward": fm, "reverse": rm,
                            "application_calls": sum(m["application_calls"] for m in fm + rm),
                            "seconds": round(time.perf_counter() - started, 3)},
            "technical_complete": technical_complete, "requires_expert_review": True}
