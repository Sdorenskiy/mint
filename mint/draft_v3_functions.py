"""V3 experiment: synthesize a target-system view without re-extracting originals.

Provisions and their original block IDs remain immutable. Classification is a hint,
not a gate. Model decisions are proposals, not independently verified obligations.
"""
from collections import Counter
import json

from .document_context import confirm_context
from .draft_function_analysis import _valid_refs, is_target
from .draft_progress import tracked
from .draft_registry import SOURCE_ROLES
from .draft_target_analysis import _verify_originals
from .requirement_scope import CATEGORIES, DRAFTABLE
from .template_draft import DraftError, _candidate_budget, _candidates, _json, _measure_draft

CODES = CATEGORIES | {"context"}
BATCH = 6


def _size(value):
    return len(json.dumps(value, ensure_ascii=False))


def _text(value, limit=1200):
    return value.strip() if isinstance(value, str) and 0 < len(value.strip()) <= limit else ""


def _batches(rows, budget, base):
    """Bound the actual serialized input; a too-large single item is reported by caller."""
    batch = []
    for row in rows:
        trial = batch + [row]
        if batch and (len(trial) > BATCH or _size({**base, "items": trial}) > budget):
            yield batch
            batch = []
        batch.append(row)
    if batch:
        yield batch


def semantic_rows(semantic, roles):
    if semantic.get("format") != "mint-semantic/2" or semantic.get("scope") != "all":
        raise ValueError("Full V3 semantic registry required")
    blocks = {b["id"]: b for b in semantic["blocks"]}
    if len(blocks) != len(semantic["blocks"]):
        raise ValueError("Duplicate source block")
    names = {b["source"] for b in blocks.values()}
    if set(roles) != names or any(role not in SOURCE_ROLES for role in roles.values()):
        raise ValueError("Every source needs a valid source role")
    rows = {}
    for b in blocks.values():
        candidates = list(b["provisions"])
        # Only code-owned structural exclusions need not be sent a second time.
        structural = b["status"] == "context" and not b.get("input_batch_ids")
        if not structural and (not candidates or b["status"] not in {"analyzed", "context"}):
            candidates.append({"id": b["id"], "text": b["quote"], "kind": "uncertain",
                               "refs": [b["id"]], "topics": [], "actor": "", "warnings": []})
        for p in candidates:
            refs = p["refs"]
            if p["id"] in rows or b["id"] not in refs or any(ref not in blocks for ref in refs):
                raise ValueError("Invalid semantic source links")
            # Original quotes and headers, rather than only a generated paraphrase.
            evidence = [{"id": ref, "source": blocks[ref]["source"], "section": blocks[ref]["section"],
                         "quote": blocks[ref]["quote"],
                         "header": blocks[ref].get("table_context", {}).get("header", "")}
                        for ref in refs]
            rows[p["id"]] = {"id": p["id"], "source": b["source"], "section": b["section"],
                              "source_role": roles[b["source"]], "quote": b["quote"],
                              "text": p["text"], "kind": p["kind"], "actor_hint": p.get("actor", ""),
                              "topics": p.get("topics", []), "warnings": p.get("warnings", []),
                              "block_status": b["status"], "block_refs": refs, "evidence": evidence}
    return rows


def _wire(row):
    return {k: row[k] for k in ("id", "source", "section", "source_role", "text", "kind",
                                "actor_hint", "topics", "block_status", "evidence")}


def _ask(cfg, stage, payload, budget):
    if _size(payload) > budget:
        return None, "context_limit"
    try:
        result = _json(cfg, stage, payload)
    except DraftError:
        return None, "model_error"
    return result, "received"


def _related(rows, batch, context, budget, excluded=()):
    """Prefer architecture/normative evidence across documents, not merely actor strings."""
    blocked = {r["id"] for r in batch} | set(excluded)
    pool = {k: v for k, v in rows.items() if k not in blocked}
    query = context["target"] + " " + " ".join(r["text"] for r in batch)
    arch = {k: v for k, v in pool.items() if v["source_role"] in {"architecture", "mixed", "normative"}}
    picked = {}
    for lane, cap in ((arch, budget // 2), (pool, budget)):
        for row in _candidates(query, lane, size=cap):
            wire = _wire(row)
            if row["id"] not in picked and _size(list(picked.values()) + [wire]) <= budget:
                picked[row["id"]] = wire
    return list(picked.values())


def _functions(cfg, rows, context, emit, budget):
    proposals, diagnostics = {}, []
    base = {"context": context}
    batches = list(_batches([_wire(r) for r in rows.values()], budget // 2, base))
    for n, batch in enumerate(tracked(emit, "v3_function_discovery", batches), 1):
        emit("v3_function_discovery", n)
        payload = {**base, "items": batch}
        payload["related"] = _related(rows, batch, context, max(0, budget - _size(payload) - 100))
        answer, status = _ask(cfg, "v3_function_discovery", payload, budget)
        allowed = {r["id"] for r in batch + payload["related"]}
        received = answer.get("functions") if answer else None
        invalid = 0
        if not isinstance(received, list):
            diagnostics.append("invalid_response" if answer is not None else status)
            continue
        for item in received:
            if not isinstance(item, dict):
                invalid += 1
                continue
            name, description = _text(item.get("name"), 180), _text(item.get("description"), 700)
            refs = _valid_refs(item, "refs", allowed)
            if not name or not description or not refs or not set(refs) & {r["id"] for r in batch}:
                invalid += 1
                continue
            pid = "H" + str(len(proposals) + 1)
            proposals[pid] = {"id": pid, "name": name, "description": description, "refs": refs}
        diagnostics.append("partial" if invalid else "received")
    if not proposals:
        return {}, proposals, diagnostics, ("merged" if all(x == "received" for x in diagnostics) else "empty")
    # Merge compact hypotheses, not duplicated source quotes. If a global call
    # cannot fit, reduce in bounded groups, then reconcile across all groups.
    current = {pid: {**p, "members": [pid]} for pid, p in proposals.items()}
    for level in range(6):
        def wire(item):
            return {k: item[k] for k in ("id", "name", "description")}
        payload = {**base, "functions": [wire(x) for x in current.values()]}
        global_pass = _size(payload) <= budget and len(current) <= 45
        parts, part = [], []
        for item in current.values():
            trial = part + [wire(item)]
            if part and (len(trial) > 45 or _size({**base, "functions": trial}) > budget):
                parts.append(part)
                part = []
            part.append(wire(item))
        if part:
            parts.append(part)
        merged = {}
        for part in parts:
            allowed = {p["id"] for p in part}
            answer, status = _ask(cfg, "v3_function_merge", {**base, "functions": part}, budget)
            used = set()
            raw = answer.get("functions") if answer else None
            if not isinstance(raw, list):
                return {}, proposals, diagnostics, status if answer is None else "invalid_merge"
            for item in raw:
                if not isinstance(item, dict):
                    return {}, proposals, diagnostics, "invalid_merge"
                name, description = _text(item.get("name"), 180), _text(item.get("description"), 700)
                refs = _valid_refs(item, "members", allowed)
                if not name or not description or not refs or used.intersection(refs):
                    return {}, proposals, diagnostics, "invalid_merge"
                used.update(refs)
                fid = ("C" if global_pass else "M" + str(level) + "_") + str(len(merged) + 1)
                members = [h for ref in refs for h in current[ref]["members"]]
                merged[fid] = {"id": fid, "name": name, "description": description, "members": members,
                               "refs": list(dict.fromkeys(r for h in members for r in proposals[h]["refs"]))}
            if used != allowed:
                return {}, proposals, diagnostics, "invalid_merge"
        if global_pass:
            return merged, proposals, diagnostics, "merged"
        if len(merged) >= len(current):
            return {}, proposals, diagnostics, "merge_context_limit"
        current = merged
    return {}, proposals, diagnostics, "merge_context_limit"


@_measure_draft
def assemble_functions(cfg, semantic, roles, context, progress=None):
    context = confirm_context(context)
    _verify_originals(cfg, {"hashes": semantic["source_hashes"]})
    rows = semantic_rows(semantic, roles)
    emit = progress or (lambda *_: None)
    budget = _candidate_budget(cfg)
    functions, proposals, discovery, merge_status = _functions(cfg, rows, context, emit, budget)
    base = {"context": context, "functions": [
        {k: f[k] for k in ("id", "name", "description")} for f in functions.values()]}
    decisions = {rid: {"category": "uncertain", "status": "missing_response", "function_ids": [],
                       "refs": [], "reason": "", "actor": ""} for rid in rows}
    if merge_status == "merged":
        batches = list(_batches([_wire(r) for r in rows.values()], max(1, budget * 2 // 3), base))
        for n, batch in enumerate(tracked(emit, "v3_allocation", batches), 1):
            emit("v3_allocation", n)
            payload = {**base, "items": batch}
            payload["related"] = _related(rows, batch, context, max(0, budget - _size(payload) - 100))
            answer, status = _ask(cfg, "v3_allocation", payload, budget)
            allowed = {r["id"] for r in batch}
            evidence = allowed | {r["id"] for r in payload["related"]}
            raw = answer.get("items") if answer else None
            if not isinstance(raw, list):
                for rid in allowed:
                    decisions[rid]["status"] = "invalid_response" if answer is not None else status
                continue
            seen = set()
            for item in raw:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                rid = item["id"]
                if rid not in allowed:
                    continue
                if rid in seen:
                    decisions[rid] = {"category": "uncertain", "status": "duplicate_response",
                                      "function_ids": [], "refs": [], "reason": "", "actor": ""}
                    continue
                seen.add(rid)
                category = item.get("category")
                refs = _valid_refs(item, "refs", evidence)
                links = _valid_refs(item, "function_ids", set(functions))
                actor, reason = _text(item.get("actor"), 180), _text(item.get("reason"))
                if (not isinstance(category, str) or category not in CODES or not refs or rid not in refs
                        or links is None or not reason or (category in DRAFTABLE and not actor)):
                    decisions[rid]["status"] = "invalid_response"
                    continue
                # Raw uncertain layout/partial source cannot silently become an approved duty.
                if category in DRAFTABLE and (rows[rid]["block_status"] not in {"analyzed", "context"}
                                              or not is_target(actor, context["target"])):
                    category = "uncertain"
                decisions[rid] = {"category": category, "status": "proposed", "function_ids": links,
                                  "refs": refs, "reason": reason, "actor": actor}
    else:
        for decision in decisions.values():
            decision["status"] = "catalogue_unresolved"
    _verify_originals(cfg, {"hashes": semantic["source_hashes"]})
    return {"format": "mint-v3-functions/1", "context": context, "roles": dict(roles),
            "source_hashes": dict(semantic["source_hashes"]), "source_read_issues": semantic.get("source_read_issues", []),
            "rows": rows, "functions": functions, "local_proposals": proposals,
            "discovery_statuses": discovery, "merge_status": merge_status, "decisions": decisions,
            "counts": dict(Counter(d["category"] for d in decisions.values())),
            "requires_expert_review": True}


def function_members(analysis, selected, *, general=False):
    """Stable selection; external/uncertain records cannot enter derivation as duties."""
    selected = set(selected)
    if not selected <= set(analysis["functions"]):
        raise ValueError("Unknown function")
    return {rid: row for rid, row in analysis["rows"].items()
            if analysis["decisions"][rid]["category"] in DRAFTABLE
            and analysis["decisions"][rid]["status"] == "proposed"
            and (selected.intersection(analysis["decisions"][rid]["function_ids"])
                 or general and not analysis["decisions"][rid]["function_ids"])}
