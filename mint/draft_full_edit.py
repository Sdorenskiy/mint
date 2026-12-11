"""Explicit user-directed draft patches. Original evidence stays read-only."""
import json
import re

from .draft_full_context import _call, _digest, _payload
from .draft_full_review import validate_draft
from .i18n import tr
from .template_draft import DraftError


def _patched(markdown, edits):
    if not isinstance(edits, list) or len(edits) > 12:
        raise ValueError("Invalid edits")
    spans = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"old", "new"}:
            raise ValueError("Invalid edit")
        old, new = edit["old"], edit["new"]
        if (not isinstance(old, str) or not old.strip() or not isinstance(new, str)
                or old == new or old == markdown):
            raise ValueError("Invalid replacement")
        start = markdown.find(old)
        if start < 0 or markdown.find(old, start + 1) >= 0:
            raise ValueError("Missing or ambiguous anchor")
        spans.append((start, start + len(old), new))
    spans.sort()
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
        raise ValueError("Overlapping edits")
    result = markdown
    for start, end, new in reversed(spans):
        result = result[:start] + new + result[end:]
    if not result.strip():
        raise ValueError("Empty draft")
    return result


def propose_edit(cfg, prepared, roles, draft, instruction):
    """One full-context request; no mutation, no RAG, no independent review."""
    snapshot = validate_draft(cfg, prepared, roles, draft)
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError("Empty instruction")
    payload = _payload(prepared, roles)
    payload.update(context=snapshot["context"], functions=snapshot["functions"],
                   general=snapshot["general"], selected_sections=snapshot["selected_sections"],
                   draft=snapshot["markdown"], instruction=instruction.strip())
    if "reference_context" in snapshot:
        payload["reference_context"] = snapshot["reference_context"]
    if "neo4j_context" in snapshot:
        from .draft_graph_context import draft_graph_wire
        payload["neo4j_context"] = draft_graph_wire(snapshot["neo4j_context"])
    answer, diagnostics = _call(cfg, "draft_full_context_edit", payload, int(cfg.max_tokens))
    validate_draft(cfg, prepared, roles, draft)
    try:
        raw = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer.strip(), flags=re.I))
        if (not isinstance(raw, dict) or set(raw) != {"message", "edits"}
                or not isinstance(raw["message"], str) or not raw["message"].strip()):
            raise ValueError("Invalid response")
        _patched(snapshot["markdown"], raw["edits"])
    except (ValueError, TypeError, KeyError) as exc:
        raise DraftError(tr("Не удалось получить однозначные правки. Черновик не изменён.")) from exc
    return {"base_sha256": _digest(snapshot["markdown"]), "message": raw["message"],
            "edits": raw["edits"], "diagnostics": diagnostics}


def apply_edit(cfg, prepared, roles, draft, proposal):
    """Apply only a confirmed proposal against the exact current revision."""
    snapshot = validate_draft(cfg, prepared, roles, draft)
    if proposal["base_sha256"] != _digest(snapshot["markdown"]) or not proposal["edits"]:
        raise ValueError("Stale or empty proposal")
    revised = _patched(snapshot["markdown"], proposal["edits"])
    # All assessment claims depend on the exact draft and source context.
    return {**{k: v for k, v in draft.items() if k != "change_analysis"},
            "markdown": revised, "requires_expert_review": True,
            "last_edit": {"base_sha256": proposal["base_sha256"],
                          "result_sha256": _digest(revised),
                          "diagnostics": proposal["diagnostics"]}}
