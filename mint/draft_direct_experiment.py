"""Small controlled full-context experiment: no function discovery or retrieval.

A2 is a direct draft. A3 is one fresh review-and-revision request on that
exact A2 draft. Both remain candidates; no claim of verified completeness.
"""
from .document_context import confirm_context
from .draft_full_context import _call, _digest, _payload
from .draft_target_analysis import _verify_originals
from .draft_full_word import markdown_headings, suggested_mapping, word_ranges
from .draft_working_rows import word_rows
from .version import MINT_VERSION


def _input(cfg, prepared, roles, target, sections):
    _verify_originals(cfg, prepared)
    context = confirm_context({"target": target})
    options = {r["index"]: r["title"] for r in prepared["sections"]
               if r["status"] in {"empty", "instruction"}}
    sections = list(dict.fromkeys(sections))
    if not sections or any(type(i) is not int or i not in options for i in sections):
        raise ValueError("Invalid selected sections")
    payload = _payload(prepared, roles)
    # Section list is an explicit user selection, not a model summary.
    payload.pop("sections", None)
    payload.update(context=context, selected_sections=[{"index": i, "title": options[i]} for i in sections])
    return payload


def direct_draft(cfg, prepared, roles, target, sections, *, trace=None, system_prompt=None):
    payload = _input(cfg, prepared, roles, target, sections)
    answer, diag = _call(cfg, "draft_direct_generate", payload, int(cfg.max_tokens), trace=trace,
                         system_prompt=system_prompt)
    _verify_originals(cfg, prepared)
    return {"format": "mint-full-context/1", "mint": MINT_VERSION, "model": str(cfg.llm_model),
            "context": payload["context"], "roles": dict(roles),
            "source_hashes": dict(prepared["hashes"]), "parsed_hashes": dict(prepared["revisions"]),
            "template_hash": prepared["template_hash"], "selected": [], "functions": [],
            "selected_sections": payload["selected_sections"], "general": True,
            "markdown": answer, "diagnostics": {**diag, "reference_mode": "base", "experiment": "A2"},
            "requires_expert_review": True}


class IncompleteRevision(ValueError):
    """The revised Markdown cannot supply all requested Word sections."""


def _check_sections(markdown, selected, sections):
    mapping = suggested_mapping(selected, markdown_headings(markdown))
    if len(mapping) != len(selected) or len(set(mapping.values())) != len(selected):
        raise IncompleteRevision("Missing or ambiguous heading")
    ranges = word_ranges(markdown, mapping, sections)
    lines = {row["line"] - 1 for row in word_rows(markdown, ranges)}
    if any(not any(start < i < end for i in lines) for start, end in ranges.values()):
        raise IncompleteRevision("Empty selected section")


def review_direct_draft(cfg, prepared, roles, initial, *, trace=None, system_prompt=None):
    from .draft_full_review import validate_draft
    fixed = validate_draft(cfg, prepared, roles, initial)
    if (initial.get("diagnostics", {}).get("experiment") != "A2"
            or fixed["model"] != str(cfg.llm_model) or fixed["functions"] or not fixed["general"]):
        raise ValueError("A3 requires an A2 draft from the same model")
    payload = _input(cfg, prepared, roles, fixed["context"]["target"],
                     [s["index"] for s in fixed["selected_sections"]])
    payload["draft"] = fixed["markdown"]
    answer, diag = _call(cfg, "draft_direct_review", payload, int(cfg.max_tokens), trace=trace,
                         system_prompt=system_prompt)
    _verify_originals(cfg, prepared)
    _check_sections(answer, fixed["selected_sections"], prepared["sections"])
    return {**initial, "markdown": answer,
            "diagnostics": {**diag, "reference_mode": "base", "experiment": "A3",
                            "total_application_calls": 2,
                            "initial_draft_sha256": _digest(fixed["markdown"]),
                            "initial_generation": dict(initial["diagnostics"])},
            "requires_expert_review": True}
