"""Evidence-bounded section derivation from the V3 function view.

B search is opt-in and supplemental. No independent claim of implementation,
semantic correctness or completeness is made by ID/number validation.
"""
from collections import Counter
from hashlib import sha256
import io
import json
import re

from .draft_v3_functions import (_ask, _batches, _related, _size, _text, _wire,
                                 function_members)
from .draft_function_analysis import _valid_refs
from .draft_progress import tracked
from .draft_section_pilot import _open, _section_targets, _write_section
from .draft_traceability import build_traceability
from .draft_target_analysis import _verify_originals
from .kb import source_path
from .requirement_scope import DRAFTABLE
from .search import search_parent_child
from .template_draft import _candidate_budget, _measure_draft, _numbers_supported

SAFE_SECTION = {"empty", "instruction"}


def _section(template, section_index):
    doc = _open(template)
    target = _section_targets(doc).get(section_index)
    if target is None or target["status"] not in SAFE_SECTION:
        raise ValueError("Section is not writable")
    instructions = [p.text for p in target["remove"]]
    return doc, target, {"title": target["title"], "instructions": instructions}


def _reference_hits(cfg, query, sources, basis, budget, hashes):
    if not sources:
        return [], "disabled"
    try:
        hits, _ = search_parent_child(query[:cfg.max_query_chars], cfg, k_neighbors=5,
                                      return_items=True, allow_sources=tuple(sources),
                                      exclude_sources=tuple(basis), expected_hashes=hashes, quiet=True)
    except Exception:
        return [], "search_error"
    if not isinstance(hits, list):
        return [], "no_hits"
    rows = []
    for hit in hits:
        if hit.get("source") not in sources or hit.get("source") in basis:
            continue
        quote = hit.get("block")
        if not isinstance(quote, str) or not quote.strip():
            continue
        row = {"id": "B" + str(len(rows) + 1), "source": hit["source"],
               "section": str(hit.get("path", "")), "quote": quote,
               "source_role": sources[hit["source"]]}
        if _size(rows + [row]) <= budget:
            rows.append(row)
    return rows, "found" if rows else "no_hits_or_budget"


def _single_line(text):
    return bool(text and not re.search(r"[\r\n\t]|\b(?:F\d+:L\d+(?:\.P\d+)?|[BCHP]\d+)\b", text))


def _claim(item, allowed, evidence, b_refs):
    if not isinstance(item, dict):
        return None
    text = _text(item.get("text"), 2400)
    needs = _valid_refs(item, "need_refs", allowed)
    refs = _valid_refs(item, "basis_refs", set(evidence))
    refs_b = _valid_refs(item, "reference_refs", set(b_refs))
    if not _single_line(text) or not needs or not refs or refs_b is None or not set(needs) <= set(refs):
        return None
    originals = {ref["id"]: ref for rid in refs for ref in evidence[rid]["evidence"]}
    quotes = {**originals, **{rid: b_refs[rid] for rid in refs_b}}
    warnings = [] if _numbers_supported(text, list(quotes), quotes) else ["number_not_literal"]
    return {"text": text, "need_refs": needs, "basis_refs": refs, "block_refs": list(originals),
            "reference_refs": refs_b, "warnings": warnings}


@_measure_draft
def derive_section(cfg, analysis, template, section_index, selected, *, general=False,
                   reference_sources=None, excluded=(), accept_provisional=False, progress=None):
    """Generate reviewable paragraphs. Every selected input has an explicit disposition."""
    _, _, section = _section(template, section_index)
    members = function_members(analysis, selected, general=general)
    excluded = set(excluded)
    if not excluded <= set(members):
        raise ValueError("Invalid excluded duty")
    members = {k: v for k, v in members.items() if k not in excluded}
    sources = dict(reference_sources or {})
    basis = set(analysis["roles"])
    if set(sources) & basis or any(role not in {"reference", "normative"} for role in sources.values()):
        raise ValueError("Invalid supplementary source roles")
    if analysis["merge_status"] != "merged" and not (analysis["merge_status"] == "provisional" and accept_provisional):
        raise ValueError("Unresolved function catalogue")
    reference_hashes = {name: sha256(source_path(cfg, name).read_bytes()).hexdigest() for name in sources}
    _verify_originals(cfg, {"hashes": analysis["source_hashes"], "reference_hashes": reference_hashes})
    rows = {rid: r for rid, r in analysis["rows"].items() if rid not in excluded}
    decisions = analysis["decisions"]
    budget = _candidate_budget(cfg)
    context = analysis["context"]
    emit = progress or (lambda *_: None)
    selected = list(dict.fromkeys(selected))
    # Assign each duty to one selected processing lane without losing its other
    # links. Cross-cutting duties get their own lane. Prevent duplicate generation.
    lanes = {}
    for rid in members:
        linked = decisions[rid]["function_ids"]
        lane = next((fid for fid in selected if fid in linked), "general")
        lanes.setdefault(lane, []).append(rid)
    tasks = []
    for lane, ids in lanes.items():
        function = analysis["functions"].get(lane, {})
        base = {"context": context, "section": section, "function": {
            "name": function.get("name", ""), "description": function.get("description", "")}}
        items = [{**_wire(rows[rid]), "allocation": decisions[rid]} for rid in ids]
        tasks.extend((lane, base, batch) for batch in _batches(items, budget // 2, base))
    dispositions = dict.fromkeys(members, "missing_response")
    claims, references, diagnostics = [], {}, []
    for ordinal, (lane, base, batch) in enumerate(tracked(emit, "v3_derivation", tasks), 1):
        emit("v3_derivation", ordinal)
        payload = {**base, "items": batch}
        allowed = {r["id"] for r in batch}
        # Only confirmed allocation evidence, then related original A items.
        remaining = max(0, budget - _size(payload) - 400)
        evidence_budget = remaining * (2 if sources else 3) // 3
        related = []
        needed = dict.fromkeys(ref for r in batch for ref in r["allocation"]["refs"] if ref not in allowed)
        for rid in needed:
            if rid not in rows:
                continue
            row = _wire(rows[rid])
            if _size(related + [row]) <= evidence_budget:
                related.append(row)
        available = allowed | {r["id"] for r in related}
        unsupported = {r["id"] for r in batch if not set(r["allocation"]["refs"]) <= available}
        if unsupported:
            for rid in unsupported:
                dispositions[rid] = "allocation_evidence_limit"
            batch = [r for r in batch if r["id"] not in unsupported]
            allowed -= unsupported
            if not batch:
                diagnostics.append({"batch": ordinal, "status": "allocation_evidence_limit", "search": "disabled"})
                continue
            # Some remaining items may cite one of the skipped items as evidence.
            related = [r for r in related if r["id"] not in allowed]
            for rid in unsupported:
                if any(rid in r["allocation"]["refs"] for r in batch):
                    related.append(_wire(rows[rid]))
            payload["items"] = batch
        extra = _related(rows, batch, context, max(0, evidence_budget - _size(related)),
                         excluded=[r["id"] for r in related])
        payload["related"] = related + extra
        search_budget = max(0, budget - _size(payload) - 200)
        query = " ".join([context["target"], section["title"], base["function"]["name"]]
                         + [r["text"] for r in batch])
        hits, search_status = _reference_hits(cfg, query, sources, basis, search_budget, reference_hashes)
        for hit in hits:
            hit["id"] = "B" + str(len(references) + 1)
            references[hit["id"]] = hit
        payload["reference"] = hits
        answer, status = _ask(cfg, "v3_derivation", payload, budget)
        local = {r["id"]: rows[r["id"]] for r in batch + payload["related"]}
        if not isinstance(answer, dict):
            for rid in allowed:
                dispositions[rid] = status
            diagnostics.append({"batch": ordinal, "status": status, "search": search_status})
            continue
        raw, raw_status = answer.get("claims"), answer.get("dispositions")
        if not isinstance(raw, list) or not isinstance(raw_status, list):
            for rid in allowed:
                dispositions[rid] = "invalid_response"
            diagnostics.append({"batch": ordinal, "status": "invalid_response", "search": search_status})
            continue
        seen = set()
        for item in raw_status:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            rid = item["id"]
            if rid not in allowed:
                continue
            code = item.get("status")
            if rid in seen:
                dispositions[rid] = "duplicate_response"
            elif code in ("out_of_section", "unresolved", "proposed"):
                dispositions[rid] = code
            else:
                dispositions[rid] = "invalid_response"
            seen.add(rid)
        accepted = []
        invalid = 0
        for item in raw:
            claim = _claim(item, allowed, local, {r["id"]: r for r in hits})
            if not claim or any(dispositions[rid] != "proposed" for rid in claim["need_refs"]):
                invalid += 1
                continue
            claim["id"] = "P" + str(len(claims) + 1)
            claim["function_id"] = lane
            claims.append(claim)
            accepted.append(claim)
        covered = {rid for c in accepted for rid in c["need_refs"] if not c["warnings"]}
        for rid in allowed:
            if dispositions[rid] == "proposed":
                dispositions[rid] = "candidate" if rid in covered else "coverage_gap"
        diagnostics.append({"batch": ordinal, "status": "partial" if invalid else "received",
                            "invalid_claims": invalid, "search": search_status})
    _verify_originals(cfg, {"hashes": analysis["source_hashes"], "reference_hashes": reference_hashes})
    return {"format": "mint-v3-section/1", "analysis_hash": _analysis_hash(analysis),
            "reference_hashes": reference_hashes, "excluded": sorted(excluded),
            "accepted_provisional_catalogue": analysis["merge_status"] == "provisional", "template_hash": sha256(template).hexdigest(),
            "section_index": section_index, "section": section["title"], "selected": selected,
            "general": general, "reference_sources": sources, "references": references,
            "claims": claims, "dispositions": dispositions, "batches": diagnostics,
            "requires_expert_review": True}


def _analysis_hash(analysis):
    return sha256(json.dumps(analysis, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def render_section(cfg, template, analysis, derived, approved):
    """Write only explicitly selected, structurally valid proposals; never fixed text."""
    _verify_originals(cfg, {"hashes": analysis["source_hashes"], "reference_hashes": derived["reference_hashes"]})
    if _analysis_hash(analysis) != derived["analysis_hash"]:
        raise ValueError("Analysis changed")
    if sha256(template).hexdigest() != derived["template_hash"]:
        raise ValueError("Template changed")
    doc, target, _ = _section(template, derived["section_index"])
    claims = {c["id"]: c for c in derived["claims"]}
    chosen = set(approved)
    if not chosen or not chosen <= set(claims) or any(claims[k]["warnings"] for k in chosen):
        raise ValueError("Select valid reviewed proposals")
    rows, decisions = analysis["rows"], analysis["decisions"]
    permitted = function_members(analysis, derived["selected"], general=derived["general"])
    permitted = {k: v for k, v in permitted.items() if k not in derived["excluded"]}
    texts, results = {}, []
    for claim in derived["claims"]:
        if claim["id"] not in chosen:
            continue
        if not set(claim["need_refs"]) <= set(permitted):
            raise ValueError("Selection no longer matches analysis")
        text = claim["text"]
        if not _single_line(text):
            raise ValueError("Unsafe paragraph")
        # Identical paragraphs are printed once; retain every evidence link.
        texts.setdefault(text, None)
        results.append({"section": target["title"], "field": claim["id"], "kind": "paragraph",
                        "text": text, "status": "draft", "refs": claim["basis_refs"],
                        "confirmed_refs": [], "block_refs": claim["block_refs"],
                        "reference_refs": claim["reference_refs"], "need_refs": claim["need_refs"]})
    _write_section(target, doc, list(texts))
    stream = io.BytesIO()
    doc.save(stream)
    requirements = [{**row, "applicability": decisions[rid]} for rid, row in rows.items()]
    report = {"format": "mint-v3-word-review/1", "requires_expert_review": True,
              "template_hash": derived["template_hash"], "section": target["title"],
              "results": results, "requirements": requirements,
              "section_plan": {target["title"]: {"selected_ids": list(permitted)}},
              "references": derived["references"], "dispositions": derived["dispositions"],
              "approved_claims": sorted(chosen),
              "accepted_provisional_catalogue": derived.get("accepted_provisional_catalogue", False)}
    # An exact written paragraph is not proof of semantic coverage. Existing
    # traceability code deliberately reports cited_without_anchor here.
    report["traceability"] = build_traceability(report)
    report["written_need_ids"] = list(dict.fromkeys(rid for r in results for rid in r["need_refs"]))
    report["unwritten_need_ids"] = [rid for rid in permitted if rid not in report["written_need_ids"]]
    report["counts"] = dict(Counter(report["dispositions"].values()))
    report["excluded_need_ids"] = derived["excluded"]
    _verify_originals(cfg, {"hashes": analysis["source_hashes"], "reference_hashes": derived["reference_hashes"]})
    return stream.getvalue(), report
