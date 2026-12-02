"""V3: lossless-to-parsed-text source blocks and one semantic pass.

No target allocation, retrieval, Word edits or semantic approval. Source blocks
remain independent of model answers; coordinates refer to parsed Markdown.
"""
from collections import Counter
import json

from .draft_atomic import (MAX_SAMPLE, MAX_ITEMS, _line_parts, _ordinary_table_rows,
                           _structured_metrics, _record_rejection)
from .draft_registry import KINDS
from .draft_target_analysis import _verify_originals
from .draft_progress import tracked
from .template_draft import DraftError, _candidate_budget, _json, _measure_draft, _numbers_supported
from .draft_pilot_report import safe_stage_metrics
from .version import MINT_VERSION

STAGE = "atomic_semantic"
KINDS = KINDS | {"metric", "data_category", "example", "rejected"}
BATCH_BLOCKS = 3
CONTEXT_BLOCKS = 4
STATUSES = {"analyzed", "context", "uncertain", "partial", "missing", "invalid", "error", "limit"}


def build_source_registry(prepared, selected=None):
    """No gateway calls; retain full fragments, headings and all nonblank lines.

    Tables use the existing deterministic row/metric parser. Their headings,
    separators and captions remain in the fragment and table metadata.
    """
    spans = prepared["spans"]
    ids = list(spans) if selected is None else list(dict.fromkeys(selected))
    if not ids or any(sid not in spans for sid in ids) or (selected is not None and len(ids) > MAX_SAMPLE):
        raise ValueError("Invalid semantic scope")
    chosen = set(ids)
    fragments, blocks = [], []
    for sid, span in spans.items():
        if sid not in chosen:
            continue
        revision = prepared["revisions"][span["source"]]
        fragments.append({**span, "revision": revision})
        parts = _line_parts(span["text"])
        rows = _ordinary_table_rows(span, parts)
        if rows is None:
            rows = [{"quote": p["text"], "start": p["start"], "end": p["end"],
                     "first": p["n"], "last": p["n"], "fields": {}}
                    for p in parts if p["text"].strip()]
        else:
            metrics = _structured_metrics(span, parts)
            by_line = {m["first"]: m["fields"] for m in (metrics or [])}
            for row in rows:
                row["fields"] = by_line.get(row["first"], {})
        for row in rows:
            blocks.append({**row, "id": f'{sid}:L{row["first"]}', "fragment_id": sid,
                           "source": span["source"], "section": span["section"],
                           "section_id": span["section_id"], "revision": revision,
                           "table_context": span.get("table_context", {}),
                           "status": "missing", "provisions": []})
    section_ids = {f["section_id"] for f in fragments}
    return {"format": "mint-semantic/1", "mode": "semantic",
            "scope": "all" if selected is None else "sample",
            "fragments": fragments, "blocks": blocks,
            "sections": {sid: row for sid, row in prepared["sections"].items()
                         if sid in section_ids},
            "source_hashes": dict(prepared["hashes"]),
            "source_read_issues": list(prepared["issues"]),
            "requires_expert_review": True}


def _wire(block):
    out = {"id": block["id"], "text": block["quote"]}
    if block["table_context"]:
        out["header"] = block["table_context"].get("header", "")
        out["caption"] = block["table_context"].get("caption", "")
    if block.get("table_row", {}).get("layout") == "uncertain":
        out["layout"] = "uncertain"
    return out


def _size(payload):
    return len(json.dumps(payload, ensure_ascii=False))


def _payload(batch, neighbors, budget):
    payload = {"section": batch[0]["section"], "blocks": [_wire(b) for b in batch], "context": []}
    if _size(payload) > budget:
        return None, 0
    omitted = 0
    for block in neighbors[:CONTEXT_BLOCKS]:
        payload["context"].append(_wire(block))
        if _size(payload) > budget:
            payload["context"].pop()
            omitted += 1
    return payload, omitted


def _groups(blocks, budget):
    # Keep local groups small and within one original fragment. Never truncate
    # a block; oversize singleton receives an explicit limit status.
    group = []
    for block in blocks:
        if group and (block["fragment_id"] != group[0]["fragment_id"] or
                      len(group) >= BATCH_BLOCKS or _payload(group + [block], [], budget)[0] is None):
            yield group
            group = []
        group.append(block)
    if group:
        yield group


def _validate_provision(raw, primary, evidence):
    if not isinstance(raw, dict) or set(raw) != {"kind", "text", "actor", "refs"}:
        return None
    kind, statement, actor, refs = (raw[k] for k in ("kind", "text", "actor", "refs"))
    if (not isinstance(kind, str) or kind not in KINDS or
            not isinstance(statement, str) or not statement.strip() or len(statement) > 1200 or
            not isinstance(actor, str) or len(actor) > 180 or
            not isinstance(refs, list) or not 1 <= len(refs) <= 5 or
            any(not isinstance(r, str) or r not in evidence for r in refs) or
            len(set(refs)) != len(refs) or primary not in refs):
        return None
    if actor and (not actor.strip() or not any(actor in evidence[r]["quote"] for r in refs)):
        return None
    # This is a numeric grounding guard, NOT proof that a number belongs
    # to the right measure, actor or condition. Expert review remains required.
    if not _numbers_supported(statement, refs, evidence):
        return None
    return {"kind": kind, "text": statement.strip(), "actor": actor, "refs": refs}


def _apply_reply(reply, batch, payload, counts, trace):
    allowed = {b["id"]: b for b in batch}
    evidence = {b["id"]: {"quote": b["text"] + "\n" + b.get("header", "")}
                for b in payload["blocks"] + payload["context"]}

    def reject(code, raw=None):
        counts[code] += 1
        _record_rejection(trace, counts, code, raw=raw)

    if not isinstance(reply, dict) or set(reply) != {"items"} or not isinstance(reply["items"], list):
        reject("invalid_payload", reply)
        for b in batch:
            b["status"] = "invalid"
        return
    answers = {}
    for row in reply["items"]:
        rid = row.get("id") if isinstance(row, dict) else None
        if not isinstance(rid, str) or rid not in allowed:
            reject("invalid_range", row)
            continue
        answers.setdefault(rid, []).append(row)
    total = 0
    for rid, block in allowed.items():
        rows = answers.get(rid, [])
        if not rows:
            counts["missing_response"] += 1
            continue
        if len(rows) != 1:
            reject("duplicate", rows)
            block["status"] = "invalid"
            continue
        row = rows[0]
        if (set(row) != {"id", "status", "provisions"} or
                not isinstance(row["status"], str) or row["status"] not in {"analyzed", "context", "uncertain"} or
                not isinstance(row["provisions"], list) or
                (row["status"] == "analyzed" and not row["provisions"]) or
                (row["status"] == "context" and row["provisions"])):
            reject("invalid_shape", row)
            block["status"] = "invalid"
            continue
        block["status"] = row["status"]
        seen = set()
        for raw in row["provisions"]:
            total += 1
            if total > MAX_ITEMS:
                block["status"] = "partial"
                continue
            provision = _validate_provision(raw, rid, evidence)
            if provision is None:
                reject("invalid_field", raw)
                block["status"] = "partial"
                continue
            key = (provision["kind"], provision["text"], provision["actor"])
            if key in seen:
                reject("duplicate", raw)
                block["status"] = "partial"
                continue
            seen.add(key)
            provision["id"] = f'{rid}.P{len(block["provisions"]) + 1}'
            block["provisions"].append(provision)
        if block.get("table_row", {}).get("layout") == "uncertain" and block["status"] in {"analyzed", "context"}:
            block["status"] = "uncertain"
    if total >= MAX_ITEMS:
        counts["response_limit"] += 1
        # At the cap the response may have silently omitted provisions.
        for block in batch:
            if block["status"] in {"analyzed", "context"}:
                block["status"] = "partial"


@_measure_draft
def analyze_source_blocks(cfg, prepared, selected=None, progress=None, *, extended=False):
    _verify_originals(cfg, prepared)
    result = build_source_registry(prepared, selected)
    blocks = result["blocks"]
    budget = _candidate_budget(cfg)
    groups = list(_groups(blocks, budget))
    counts = Counter(fragments_total=len(prepared["spans"]), fragments_selected=len(result["fragments"]),
                     source_count=len(prepared["hashes"]), source_read_errors=len(prepared["issues"]),
                     blocks_total=len(blocks), batches_total=len(groups))
    trace_budget = {"events": 0, "extended": bool(extended), "private_events": 0,
                    "private_chars": 0, "private_omitted": 0}
    by_section, positions = {}, {}
    for block in blocks:
        key = (block["source"], block["section_id"])
        section = by_section.setdefault(key, [])
        positions[block["id"]] = (key, len(section))
        section.append(block)
    diagnostics, private = [], []
    for ordinal, batch in enumerate(tracked(progress or (lambda *_: None), STAGE, groups), 1):
        key, first = positions[batch[0]["id"]]
        _, last = positions[batch[-1]["id"]]
        section = by_section[key]
        neighbors = []
        for distance in range(1, CONTEXT_BLOCKS + 1):
            for index in (first - distance, last + distance):
                if 0 <= index < len(section):
                    neighbors.append(section[index])
        payload, omitted = _payload(batch, neighbors, budget)
        counts["context_omitted"] += omitted
        trace = {"windows": 1, "rejections": [], "private": [], "budget": trace_budget}
        if payload is None:
            counts["context_limit"] += 1
            for block in batch:
                block["status"] = "limit"
        else:
            counts["model_windows"] += 1
            for block in batch:
                block["input_context_ids"] = [row["id"] for row in payload["context"]]
                block["input_batch_ids"] = [row["id"] for row in payload["blocks"]]
            try:
                reply = _json(cfg, STAGE, payload)
            except DraftError:
                counts["batch_error"] += 1
                for block in batch:
                    block["status"] = "error"
            else:
                _apply_reply(reply, batch, payload, counts, trace)
        diagnostics.append({"batch": ordinal, "blocks": len(batch),
                            "statuses": dict(Counter(b["status"] for b in batch)),
                            "rejections": trace["rejections"]})
        if trace["private"]:
            private.append({"batch": ordinal, "input": payload, "rejections": trace["private"]})
    _verify_originals(cfg, prepared)
    result["counts"] = dict(counts)
    result["status_counts"] = dict(Counter(b["status"] for b in blocks))
    result["kind_counts"] = dict(Counter(p["kind"] for b in blocks for p in b["provisions"]))
    result["batch_diagnostics"] = diagnostics
    if extended:
        result["private_diagnostics"] = {"format": "mint-semantic-diagnostics/1",
                                         "fragments": private, "omitted": trace_budget["private_omitted"]}
    return result


def semantic_diagnostics(result):
    """Only code-owned counts and batch ordinals, no source/model text or IDs."""
    metrics = result.get("metrics", {})
    return {"format": "mint-semantic-analysis/1", "mint": MINT_VERSION, "mode": "semantic",
            "scope": result["scope"], "cold_run": True, "requires_expert_review": True,
            "counts": result["counts"], "status_counts": result["status_counts"],
            "kind_counts": result["kind_counts"], "batch_diagnostics": result["batch_diagnostics"],
            "total_seconds": metrics.get("total_seconds", 0),
            "stages": safe_stage_metrics(metrics, (STAGE,))}
