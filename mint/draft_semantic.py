"""V3: lossless-to-parsed-text source blocks and one semantic pass.

No target allocation, retrieval, Word edits or semantic approval. Source blocks
remain independent of model answers; coordinates refer to parsed Markdown.
"""
from collections import Counter
import json
import re

from .draft_atomic import (MAX_SAMPLE, MAX_ITEMS, _line_parts, _ordinary_table_rows,
                           _structured_metrics, _record_rejection, _record_role, _METADATA)
from .draft_registry import KINDS
from .draft_target_analysis import _verify_originals
from .draft_progress import tracked
from .template_draft import DraftError, _candidate_budget, _json, _measure_draft, _numbers_supported
from .draft_pilot_report import safe_stage_metrics
from .version import MINT_VERSION

STAGE = "atomic_semantic"
KINDS = KINDS | {"metric", "data_category", "example", "rejected"}
TOPICS = frozenset({"metric", "data_category", "data_content", "security", "interaction"})
# Topics are nonexclusive; old kind values remain readable during migration.
TOPIC_KINDS = {"metric", "data_category"}
_TOC = {"содержание", "оглавление", "contents", "table of contents"}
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
    captions = {(span["source"], span["section_id"], span.get("table_context", {}).get("caption"))
                for span in spans.values() if span.get("table_context", {}).get("caption")}
    front_sources = {span["source"] for span in spans.values()
                     if span.get("fragment") in (1, 2) and not span.get("table_context")
                     and sum(bool(_METADATA.match(line.replace("**", "").strip("* ")))
                             for line in span["text"].splitlines()) >= 2}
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
                           "status": "context" if _structural_context(span, row, captions, front_sources) else "missing",
                           "provisions": []})
    section_ids = {f["section_id"] for f in fragments}
    return {"format": "mint-semantic/2", "mode": "semantic",
            "scope": "all" if selected is None else "sample",
            "fragments": fragments, "blocks": blocks,
            "sections": {sid: row for sid, row in prepared["sections"].items()
                         if sid in section_ids},
            "source_hashes": dict(prepared["hashes"]),
            "source_read_issues": list(prepared["issues"]),
            "requires_expert_review": True}


def _structural_context(span, row, captions, front_sources):
    """Recognize only explicit document furniture, never semantic relevance.

    No blanket skipping of history, examples, definitions, mixed paragraphs or
    arbitrary sections. Every recognized block remains in the source registry.
    """
    if row.get("origin") == "table_row":
        return False
    text = row["quote"].strip()
    heading = span["section"].split("›")[-1].strip().casefold()
    if heading in _TOC and re.search(r"(?:\t|\.{3,}|…{2,})\s*\d+\s*$", text):
        return True
    if (span["source"], span["section_id"], text) in captions:
        return True
    if span["source"] not in front_sources or span.get("fragment") not in (1, 2):
        return False
    # Reuse existing front-matter recognition only within a corroborated front
    # matter span. A mixed paragraph (even starting with 'Date:') is not skipped.
    clean = text.replace("**", "").strip("* ")
    if _METADATA.match(clean):
        # A compact ID, revision or numeric date is structural. Leave free-form
        # metadata values to the model: they can contain substantive clauses.
        label, sep, value = clean.partition(":")
        if not sep:
            return False
        label, value = label.strip().casefold(), value.strip()
        if label in {"статус", "статус документа", "document status"}:
            return value.casefold() in {"проект", "черновик", "согласован", "согласовано",
                                       "утвержден", "утверждён", "утверждено",
                                       "draft", "approved", "final"}
        if label in {"дата", "date"}:
            return bool(re.fullmatch(r"\d{1,4}[-./]\d{1,2}[-./]\d{1,4}", value))
        return bool(re.fullmatch(r"[\w]+(?:[-./][\w]+)*", value))
    if span.get("fragment") == 1 and len([p for p in span["text"].splitlines() if p.strip()]) != 1:
        return False
    if len(clean) > 120 or re.search(r"[.!?;:]", clean):
        return False
    return _record_role(span, row) == "context"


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
        if block["status"] == "context":
            continue
        if group and (block["fragment_id"] != group[0]["fragment_id"] or
                      len(group) >= BATCH_BLOCKS or _payload(group + [block], [], budget)[0] is None):
            yield group
            group = []
        group.append(block)
    if group:
        yield group


def _validate_provision(raw, primary, evidence, inherited_refs=None):
    """Hard checks protect structure and traceability, not semantic judgement.

    Preserve a model's meaningful text with a visible warning if a lexical
    heuristic fails. Never certify its meaning or silently change its wording.
    """
    if not isinstance(raw, dict) or not {"kind", "text"} <= set(raw):
        return None
    if set(raw) - {"kind", "text", "actor", "refs", "topics"}:
        return None
    kind, statement = raw["kind"], raw["text"]
    actor, refs = raw.get("actor", ""), raw.get("refs", inherited_refs)
    if (not isinstance(kind, str) or kind not in KINDS or
            not isinstance(statement, str) or not statement.strip() or len(statement) > 1200 or
            not isinstance(actor, str) or len(actor) > 180 or
            not isinstance(refs, list) or not 1 <= len(refs) <= 5 or
            any(not isinstance(r, str) or r not in evidence for r in refs) or
            len(set(refs)) != len(refs) or primary not in refs):
        return None
    warnings = []
    if "refs" not in raw:
        warnings.append("inherited_refs")
    # Actor is an optional model suggestion, not an established assignment.
    actor = actor.strip()
    if actor and not any(actor.casefold() in evidence[r]["quote"].casefold() for r in refs):
        warnings.append("actor_not_literal")
    if not _numbers_supported(statement, refs, evidence):
        warnings.append("number_not_literal")
    topics = raw.get("topics", [])
    if not isinstance(topics, list) or any(not isinstance(t, str) or t not in TOPICS for t in topics):
        topics = []
        warnings.append("invalid_topics")
    # Do not overwrite a legacy type. Tags are an additional filter dimension.
    topics = sorted(set(topics) | ({kind} if kind in TOPIC_KINDS else set()))
    return {"kind": kind, "text": statement.strip(), "actor": actor, "refs": refs,
            "topics": topics, "warnings": warnings}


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
        if (not {"id", "status", "provisions"} <= set(row) or
                set(row) - {"id", "status", "provisions", "refs"} or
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
            provision = _validate_provision(raw, rid, evidence, row.get("refs"))
            if provision is None:
                reject("invalid_field", raw)
                block["status"] = "partial"
                continue
            # The existing strict table parser already knows this row contains
            # a metric. Add a topic to substantive requirements without
            # changing their role or treating examples as obligations.
            if (block.get("fields", {}).get("metric_value") and
                    provision["kind"] in {"functional", "nonfunctional", "constraint", "metric"}):
                provision["topics"] = sorted(set(provision["topics"]) | {"metric"})
            for warning in provision["warnings"]:
                counts[warning] += 1
            key = (provision["kind"], provision["text"], provision["actor"], tuple(provision["refs"]))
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
                     blocks_total=len(blocks), batches_total=len(groups),
                     structural_context=sum(b["status"] == "context" for b in blocks))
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
        batch_ids = {b["id"] for b in batch}
        neighbors = [b for b in section[first:last + 1] if b["id"] not in batch_ids]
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
    result["topic_counts"] = dict(Counter(t for b in blocks for p in b["provisions"] for t in p["topics"]))
    result["warning_counts"] = dict(Counter(w for b in blocks for p in b["provisions"] for w in p["warnings"]))
    result["batch_diagnostics"] = diagnostics
    if extended:
        result["private_diagnostics"] = {"format": "mint-semantic-diagnostics/1",
                                         "fragments": private, "omitted": trace_budget["private_omitted"]}
    return result


def restore_semantic(cfg, prepared, snapshot):
    """Restore a local full registry only against freshly parsed original bytes.

    No LLM calls and no imported raw diagnostics. The saved model wording is
    still a proposal: revision validation is not semantic verification.
    """
    _verify_originals(cfg, prepared)
    result = build_source_registry(prepared)
    if not isinstance(snapshot, dict) or snapshot.get("format") != result["format"] or snapshot.get("scope") != "all":
        raise ValueError("Full semantic registry required")
    for key in ("source_hashes", "fragments", "sections", "source_read_issues"):
        if snapshot.get(key) != result[key]:
            raise ValueError("Saved registry differs from current originals")
    old = snapshot.get("blocks")
    if not isinstance(old, list) or len(old) != len(result["blocks"]):
        raise ValueError("Invalid block registry")
    blocks = {b["id"]: b for b in result["blocks"]}
    seen = set()
    statuses = {"analyzed", "context", "uncertain", "invalid", "missing", "partial", "error", "limit"}
    warning_codes = {"inherited_refs", "actor_not_literal", "number_not_literal", "invalid_topics"}
    for saved in old:
        if not isinstance(saved, dict) or not isinstance(saved.get("id"), str) or saved["id"] not in blocks or saved["id"] in seen:
            raise ValueError("Invalid block identity")
        bid = saved["id"]
        seen.add(bid)
        block = blocks[bid]
        for key, value in block.items():
            if key not in {"status", "provisions"} and saved.get(key) != value:
                raise ValueError("Changed source block")
        status, provisions = saved.get("status"), saved.get("provisions")
        if not isinstance(status, str) or status not in statuses or not isinstance(provisions, list):
            raise ValueError("Invalid saved model status")
        primary = saved.get("input_batch_ids", [])
        nearby = saved.get("input_context_ids", [])
        for ids in (primary, nearby):
            if (not isinstance(ids, list) or any(not isinstance(r, str) or r not in blocks for r in ids)
                    or len(ids) != len(set(ids))):
                raise ValueError("Invalid original request links")
        if primary and bid not in primary or set(primary) & set(nearby):
            raise ValueError("Invalid original request scope")
        if block["status"] == "context" and (status != "context" or primary or provisions):
            raise ValueError("Changed structural context")
        if (status == "analyzed" and not provisions or status == "context" and provisions
                or provisions and not primary):
            raise ValueError("Inconsistent saved provisions")
        evidence = {rid: {"quote": blocks[rid]["quote"] + "\\n" +
                           blocks[rid].get("table_context", {}).get("header", "")}
                    for rid in primary + nearby}
        restored = []
        for n, provision in enumerate(provisions, 1):
            if not isinstance(provision, dict) or provision.get("id") != f"{bid}.P{n}":
                raise ValueError("Invalid saved provision identity")
            warnings = provision.get("warnings")
            if not isinstance(warnings, list) or any(not isinstance(w, str) or w not in warning_codes for w in warnings):
                raise ValueError("Invalid saved warnings")
            raw = {k: v for k, v in provision.items() if k not in {"id", "warnings"}}
            validated = _validate_provision(raw, bid, evidence)
            if validated is None:
                raise ValueError("Invalid saved provision")
            validated["warnings"] = list(dict.fromkeys(warnings + validated["warnings"]))
            validated["id"] = provision["id"]
            restored.append(validated)
        block["status"] = status
        block["provisions"] = restored
        if primary:
            block["input_batch_ids"] = list(primary)
            block["input_context_ids"] = list(nearby)
    _verify_originals(cfg, prepared)
    result.update(restored=True,
                  counts={"fragments_total": len(result["fragments"]),
                          "fragments_selected": len(result["fragments"]),
                          "source_count": len(result["source_hashes"]),
                          "source_read_errors": len(result["source_read_issues"]),
                          "blocks_total": len(blocks)},
                  status_counts=dict(Counter(b["status"] for b in blocks.values())),
                  kind_counts=dict(Counter(p["kind"] for b in blocks.values() for p in b["provisions"])),
                  topic_counts=dict(Counter(t for b in blocks.values() for p in b["provisions"] for t in p["topics"])),
                  warning_counts=dict(Counter(w for b in blocks.values() for p in b["provisions"] for w in p["warnings"])),
                  batch_diagnostics=[])
    return result


def semantic_diagnostics(result):
    """Only code-owned counts and batch ordinals, no source/model text or IDs."""
    metrics = result.get("metrics", {})
    return {"format": "mint-semantic-analysis/2", "mint": MINT_VERSION, "mode": "semantic",
            "scope": result["scope"], "cold_run": not result.get("restored", False), "requires_expert_review": True,
            "counts": result["counts"], "status_counts": result["status_counts"],
            "kind_counts": result["kind_counts"], "topic_counts": result.get("topic_counts", {}),
            "warning_counts": result.get("warning_counts", {}), "batch_diagnostics": result["batch_diagnostics"],
            "total_seconds": metrics.get("total_seconds", 0),
            "stages": safe_stage_metrics(metrics, (STAGE,))}
