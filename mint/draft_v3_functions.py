"""V3 experiment: synthesize a target-system view without re-extracting originals.

Provisions and their original block IDs remain immutable. Classification is a hint,
not a gate. Model decisions are proposals, not independently verified obligations.
"""
from collections import Counter
import json

from .document_context import confirm_context, normalize_context, template_outline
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


def catalogue_budget(cfg):
    """A global synthesis request is not a section-planning candidate list."""
    limit = int(getattr(cfg, "llm_context_tokens", 0) or 0)
    if limit <= 0:
        return _candidate_budget(cfg)
    output = min(3800, max(1500, int(cfg.max_tokens)))
    ratio = float(getattr(cfg, "chars_per_token", 0) or 2.5)
    return min(120000, max(1500, int(max(600, limit - output - 1800) * ratio)))


def _compact_rows(rows):
    # IDs, source role and section boundaries are retained; repeated full
    # quotations are sent at the subsequent evidence-based allocation step.
    return [{"id": r["id"], "source": r["source"], "source_role": r["source_role"],
             "section": r["section"].split(" › ")[-1], "kind": r["kind"],
             "actor_hint": r["actor_hint"], "text": r["text"]} for r in rows.values()]


def _pack(items, base, key, budget, count=None):
    part = []
    for item in items:
        trial = part + [item]
        if part and (_size({**base, key: trial}) > budget or
                     (count is not None and len(trial) > count)):
            yield part
            part = []
        part.append(item)
    if part:
        yield part


def _parse_functions(answer, allowed, *, key="refs"):
    valid, rejected = [], Counter()
    raw = answer.get("functions") if isinstance(answer, dict) else None
    if not isinstance(raw, list):
        return [], {"invalid_response": 1}
    for item in raw:
        if not isinstance(item, dict):
            rejected["invalid_shape"] += 1
            continue
        name, description = _text(item.get("name"), 180), _text(item.get("description"), 700)
        if not name or not description:
            rejected["invalid_text"] += 1
            continue
        refs = item.get(key)
        if not isinstance(refs, list) or not refs or any(not isinstance(r, str) for r in refs):
            rejected["invalid_refs"] += 1
            continue
        if any(r not in allowed for r in refs):
            rejected["unknown_ref"] += 1
            continue
        refs = list(dict.fromkeys(refs))
        valid.append({"name": name, "description": description, key: refs})
    return valid, dict(rejected)


def _discover(cfg, part, base, budget, trace, depth=0):
    payload = {**base, "items": part}
    answer, status = _ask(cfg, "v3_function_discovery", payload, budget)
    valid, rejected = _parse_functions(answer, {r["id"] for r in part})
    trace.append({"stage": "discovery", "depth": depth, "items": len(part),
                  "input_chars": _size(payload), "status": status,
                  "accepted": len(valid), "rejections": rejected})
    # A genuinely empty catalogue is a valid answer. Retry only failures, with
    # smaller inputs and bounded depth, never repeat primary extraction.
    if not valid and (answer is None or rejected) and len(part) > 1 and depth < 3:
        middle = len(part) // 2
        return (_discover(cfg, part[:middle], base, budget, trace, depth + 1)
                + _discover(cfg, part[middle:], base, budget, trace, depth + 1))
    code = status if answer is None else "partial" if rejected else "received"
    return [(valid, code)]


def _merge_part(cfg, part, base, budget, trace, depth=0):
    payload = {**base, "functions": [{k: item[k] for k in ("id", "name", "description")} for item in part]}
    answer, status = _ask(cfg, "v3_function_merge", payload, budget)
    allowed = {r["id"] for r in part}
    valid, rejected = _parse_functions(answer, allowed, key="members")
    used = set()
    for item in valid:
        if used.intersection(item["members"]):
            rejected["overlap"] = rejected.get("overlap", 0) + 1
        used.update(item["members"])
    if used != allowed:
        rejected["missing_members"] = len(allowed - used)
    trace.append({"stage": "merge", "depth": depth, "items": len(part),
                  "input_chars": _size(payload), "status": status,
                  "accepted": len(valid), "rejections": rejected})
    if answer is not None and not rejected and used == allowed:
        return valid, True
    if len(part) > 1 and depth < 3:
        middle = len(part) // 2
        left, ok_l = _merge_part(cfg, part[:middle], base, budget, trace, depth + 1)
        right, ok_r = _merge_part(cfg, part[middle:], base, budget, trace, depth + 1)
        # Reduced subsets are not a global consolidation.
        return left + right, False
    # Preserve every unresolved hypothesis rather than dropping it or falsely
    # declaring the local catalogue complete.
    return [{"name": p["name"], "description": p["description"], "members": [p["id"]]}
            for p in part], False


def _functions(cfg, rows, context, emit, budget, trace=None):
    trace = [] if trace is None else trace
    proposals, diagnostics = {}, []
    base = {"context": context}
    parts = list(_pack(_compact_rows(rows), base, "items", budget))
    for n, part in enumerate(tracked(emit, "v3_function_discovery", parts), 1):
        emit("v3_function_discovery", n)
        for valid, code in _discover(cfg, part, base, budget, trace):
            diagnostics.append(code)
            for item in valid:
                pid = "H" + str(len(proposals) + 1)
                proposals[pid] = {"id": pid, **item}
    if not proposals:
        return {}, proposals, diagnostics, "empty"

    def catalogue(items):
        return {f"C{i}": {**p, "id": f"C{i}"} for i, p in enumerate(items, 1)}

    current = {pid: {**p, "members": [pid]} for pid, p in proposals.items()}
    # A successful whole-registry answer already is a global catalogue. No
    # mandatory second LLM call to repeat the same decision.
    if len(parts) == 1 and len(diagnostics) == 1:
        return catalogue(current.values()), proposals, diagnostics, ("merged" if diagnostics[0] == "received" else "provisional")
    # Large inputs or bounded recovery: consolidate in groups with small
    # response contracts. At each level every original hypothesis survives.
    for level in range(6):
        merge_parts = list(_pack(list(current.values()), base, "functions", budget, count=16))
        merged = {}
        complete = len(merge_parts) == 1
        for part in merge_parts:
            valid, ok = _merge_part(cfg, part, base, budget, trace)
            complete = complete and ok
            for item in valid:
                fid = f"M{level}_{len(merged) + 1}"
                members = [h for ref in item["members"] for h in current[ref]["members"]]
                merged[fid] = {"id": fid, "name": item["name"], "description": item["description"],
                               "members": members, "refs": list(dict.fromkeys(
                                   rid for h in members for rid in proposals[h]["refs"]))}
        if complete:
            return catalogue(merged.values()), proposals, diagnostics, ("merged" if all(x == "received" for x in diagnostics) else "provisional")
        if len(merged) >= len(current):
            return catalogue(merged.values()), proposals, diagnostics, "provisional"
        current = merged
    return catalogue(current.values()), proposals, diagnostics, "provisional"


def infer_v3_context(cfg, semantic, roles, template=None, current=None):
    """Suggest context from the registry and optional template; user confirms."""
    _verify_originals(cfg, {"hashes": semantic["source_hashes"]})
    rows = semantic_rows(semantic, roles)
    base = {"template": template_outline(template) if template else {},
            "current": normalize_context(current or {})}
    budget = catalogue_budget(cfg)
    parts = list(_pack(_compact_rows(rows), base, "items", budget))
    if not parts:
        return normalize_context(current or {})
    candidates = []
    for part in parts:
        answer, _ = _ask(cfg, "v3_context", {**base, "items": part}, budget)
        if isinstance(answer, dict):
            candidates.append(normalize_context(answer))
    if not candidates:
        raise DraftError("Context unavailable")
    existing = base["current"]
    if len(candidates) == 1 and len(parts) == 1:
        return {k: existing[k] or candidates[0][k] for k in existing}
    # Do not infer a single target from a majority of partial answers.
    if len(candidates) == len(parts):
        return {k: existing[k] or (candidates[0][k] if all(c[k] == candidates[0][k] for c in candidates) else "")
                for k in existing}
    return normalize_context(current or {})


@_measure_draft
def assemble_functions(cfg, semantic, roles, context, progress=None):
    context = confirm_context(context)
    _verify_originals(cfg, {"hashes": semantic["source_hashes"]})
    rows = semantic_rows(semantic, roles)
    emit = progress or (lambda *_: None)
    budget = _candidate_budget(cfg)
    trace = []
    functions, proposals, discovery, merge_status = _functions(cfg, rows, context, emit, catalogue_budget(cfg), trace)
    base = {"context": context, "functions": [
        {k: f[k] for k in ("id", "name", "description")} for f in functions.values()]}
    decisions = {rid: {"category": "uncertain", "status": "missing_response", "function_ids": [],
                       "refs": [], "reason": "", "actor": ""} for rid in rows}
    if merge_status in {"merged", "provisional"}:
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
            "catalogue_diagnostics": trace,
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
