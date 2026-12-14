"""Explicit user-directed draft patches. Original evidence stays read-only."""
import json
import re

from .draft_full_context import _call, _digest, _payload
from .draft_full_review import validate_draft
from .draft_full_word import markdown_headings
from .draft_working_rows import carry_review, pack_review, unpack_review, working_rows
from .i18n import tr
from .template_draft import DraftError


def _target_row(markdown, row_id):
    if row_id is None:
        return None
    row = next((r for r in working_rows(markdown) if r["id"] == row_id), None)
    if row is None:
        raise ValueError("Unknown review item")
    return row


def _outside_item(markdown, start, end):
    """A local replacement must not reparent or absorb neighbouring content."""
    headings = list(markdown_headings(markdown).values())
    other = [r["anchor"] for r in working_rows(markdown) if r["start"] < start or r["end"] > end]
    return headings, other


def _patched(markdown, edits, *, row_id=None):
    if not isinstance(edits, list) or len(edits) > 12:
        raise ValueError("Invalid edits")
    row = _target_row(markdown, row_id)
    lo, hi = (row["start"], row["end"]) if row else (0, len(markdown))
    spans = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"old", "new"}:
            raise ValueError("Invalid edit")
        old, new = edit["old"], edit["new"]
        if (not isinstance(old, str) or not old.strip() or not isinstance(new, str)
                or old == new or old == markdown):
            raise ValueError("Invalid replacement")
        start = markdown.find(old, lo, hi)
        if start < 0 or markdown.find(old, start + 1, hi) >= 0:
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
    if row and _outside_item(markdown, lo, hi) != _outside_item(result, lo, hi + len(result) - len(markdown)):
        raise ValueError("Edit changes structure outside the selected item")
    return result


MAX_DISCUSSION_TURNS = 16
MAX_DISCUSSION_CHARS = 24000


def discussion_context(history):
    """Recent complete turns only; old dialogue is not current evidence."""
    turns = []
    for entry in reversed(history or []):
        if len(turns) >= MAX_DISCUSSION_TURNS:
            break
        item = {k: entry[k] for k in ("instruction", "message", "status", "base_sha256", "row_id")}
        candidate = [item, *turns]
        if len(json.dumps(candidate, ensure_ascii=False)) > MAX_DISCUSSION_CHARS:
            break
        turns = candidate
    return turns


def propose_edit(cfg, prepared, roles, draft, instruction, *, row_id=None, previous=None, history=None):
    """One full-context request; no mutation, no RAG, no independent review."""
    snapshot = validate_draft(cfg, prepared, roles, draft)
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError("Empty instruction")
    payload = _payload(prepared, roles)
    payload.update(context=snapshot["context"], functions=snapshot["functions"],
                   general=snapshot["general"], selected_sections=snapshot["selected_sections"],
                   draft=snapshot["markdown"], instruction=instruction.strip())
    if history:
        history = [turn for turn in history if turn["status"] != "failed"]
        payload["discussion_history"] = discussion_context(history)
        payload["omitted_discussion_turns"] = len(history) - len(payload["discussion_history"])
    row = _target_row(snapshot["markdown"], row_id)
    if row:
        payload["selected_item"] = {k: row[k] for k in ("line", "section", "text")}
    if previous is not None:
        if previous.get("base_sha256") != _digest(snapshot["markdown"]) or previous.get("row_id") != row_id:
            raise ValueError("Stale discussion")
        # One prior turn, without the rest of its history, diagnostics or hidden inputs.
        payload["previous_turn"] = {k: previous[k] for k in ("instruction", "message", "edits")}
    if "reference_context" in snapshot:
        payload["reference_context"] = snapshot["reference_context"]
    if "neo4j_context" in snapshot:
        from .draft_graph_context import draft_graph_wire
        payload["neo4j_context"] = draft_graph_wire(snapshot["neo4j_context"])
    answer, diagnostics = _call(cfg, "draft_full_context_edit", payload, int(cfg.max_tokens))
    validate_draft(cfg, prepared, roles, draft)
    try:
        # One request. Plain Markdown has no authority to mutate the draft.
        # Never downgrade a broken structured proposal to a successful reply.
        if answer.lstrip().startswith("{") or re.match(r"^\s*```(?:json|\s*\{)", answer, re.I):
            raw = json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer.strip(), flags=re.I))
        else:
            raw = {"message": answer.strip(), "edits": []}
        if (not isinstance(raw, dict) or set(raw) != {"message", "edits"}
                or not isinstance(raw["message"], str) or not raw["message"].strip()):
            raise ValueError("Invalid response")
        _patched(snapshot["markdown"], raw["edits"], row_id=row_id)
    except (ValueError, TypeError, KeyError) as exc:
        raise DraftError(tr("Не удалось получить однозначные правки. Черновик не изменён.")) from exc
    return {"base_sha256": _digest(snapshot["markdown"]), "message": raw["message"],
            "edits": raw["edits"], "diagnostics": diagnostics, "row_id": row_id,
            "instruction": instruction.strip()}


def apply_edit(cfg, prepared, roles, draft, proposal):
    """Apply only a confirmed proposal against the exact current revision."""
    snapshot = validate_draft(cfg, prepared, roles, draft)
    if proposal["base_sha256"] != _digest(snapshot["markdown"]) or not proposal["edits"]:
        raise ValueError("Stale or empty proposal")
    revised = _patched(snapshot["markdown"], proposal["edits"], row_id=proposal.get("row_id"))
    original = snapshot["markdown"]
    decisions = unpack_review(original, draft.get("working_review"))
    # All assessment claims depend on the exact draft and source context.
    return {**{k: v for k, v in draft.items() if k != "change_analysis"},
            "markdown": revised, "requires_expert_review": True,
            "working_review": pack_review(revised, carry_review(original, revised, decisions)),
            "last_edit": {"base_sha256": proposal["base_sha256"],
                          "result_sha256": _digest(revised),
                          "diagnostics": proposal["diagnostics"]}}
