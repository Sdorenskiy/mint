"""Explicit user-directed draft patches. Original evidence stays read-only."""
import json
import re

from .chat import chat_history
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


MAX_SAVED_DISCUSSION_BYTES = 2 * 1024 * 1024
MAX_SAVED_DISCUSSION_TURNS = 500
_SAVED_STATUSES = {"answered", "archived", "superseded", "applied", "rejected", "undone", "failed"}


def _discussion_binding(draft):
    fields = ("source_hashes", "parsed_hashes", "template_hash", "roles", "context",
              "selected", "functions", "selected_sections", "general",
              "reference_context", "reference_scope", "neo4j_context")
    values = {k: draft.get(k) for k in fields}
    # The ordinary draft validator drops catalogue-only metadata on import.
    if isinstance(values["functions"], list):
        values["functions"] = [{k: f[k] for k in ("id", "name", "description")} for f in values["functions"]]
    if isinstance(values["selected_sections"], list):
        values["selected_sections"] = [{k: r[k] for k in ("index", "title")} for r in values["selected_sections"]]
    return _digest(json.dumps(values, sort_keys=True, ensure_ascii=False))


def pack_discussion(draft, history):
    """Archive dialogue only, never executable patches, undo state or gateway traces."""
    rows = []
    for entry in history:
        item = {k: entry[k] for k in ("instruction", "message", "status", "base_sha256", "row_id")}
        item["mode"] = entry.get("mode", "dialog")
        if item["status"] == "pending":
            item["status"] = "archived"
        rows.append(item)
    archive = {"format": "mint-document-discussion/1", "draft_sha256": _digest(draft["markdown"]),
               "binding": _discussion_binding(draft), "history": rows}
    unpack_discussion(draft, archive)
    return archive


def unpack_discussion(draft, archive):
    """Fail closed on malformed, oversized or unrelated archives."""
    if (not isinstance(archive, dict) or set(archive) != {"format", "draft_sha256", "binding", "history"}
            or archive["format"] != "mint-document-discussion/1"
            or archive["draft_sha256"] != _digest(draft["markdown"])
            or archive["binding"] != _discussion_binding(draft)
            or not isinstance(archive["history"], list)
            or len(archive["history"]) > MAX_SAVED_DISCUSSION_TURNS
            or len(json.dumps(archive, ensure_ascii=False).encode("utf-8")) > MAX_SAVED_DISCUSSION_BYTES):
        raise ValueError("Invalid discussion archive")
    restored = []
    for row in archive["history"]:
        if (not isinstance(row, dict) or set(row) != {"instruction", "message", "status", "base_sha256", "row_id", "mode"}
                or any(not isinstance(row[k], str) or not row[k].strip() for k in ("instruction", "message"))
                or not isinstance(row["status"], str) or row["status"] not in _SAVED_STATUSES
                or not isinstance(row["mode"], str) or row["mode"] not in ("dialog", "edit")
                or not isinstance(row["base_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", row["base_sha256"])
                or (row["row_id"] is not None and not isinstance(row["row_id"], str))):
            raise ValueError("Invalid discussion turn")
        restored.append({**row, "restored": True})
    return restored


def _discussion_request(cfg, prepared, roles, draft, instruction, *, stage, row_id=None,
                        previous=None, history=None, system_prompt=None, trace=None):
    """Current evidence once; prior turns in ordinary alternating API messages."""
    snapshot = validate_draft(cfg, prepared, roles, draft)
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError("Empty instruction")
    payload = _payload(prepared, roles)
    payload.update(context=snapshot["context"], functions=snapshot["functions"],
                   general=snapshot["general"], selected_sections=snapshot["selected_sections"],
                   draft=snapshot["markdown"])
    successful = [turn for turn in (history or []) if turn["status"] != "failed"]
    turns = discussion_context(successful)
    row = _target_row(snapshot["markdown"], row_id)
    if row:
        payload["selected_item"] = {k: row[k] for k in ("line", "section", "text")}
    if previous is not None:
        if previous.get("base_sha256") != _digest(snapshot["markdown"]):
            raise ValueError("Stale discussion")
        if stage == "draft_full_context_edit" and previous.get("row_id") != row_id:
            raise ValueError("Stale discussion scope")
        payload["previous_turn"] = {k: previous[k] for k in ("instruction", "message", "edits")}
    if "reference_context" in snapshot:
        payload["reference_context"] = snapshot["reference_context"]
    if "neo4j_context" in snapshot:
        from .draft_graph_context import draft_graph_wire
        payload["neo4j_context"] = draft_graph_wire(snapshot["neo4j_context"])
    messages, included = [], []
    for t in turns:
        pair = chat_history([
            {"role": "user", "content": t["instruction"]},
            {"role": "assistant", "content": t["message"]}],
            1, answer_chars=MAX_DISCUSSION_CHARS)
        if pair:
            messages.extend(pair)
            included.append(t)
    payload["history_statuses"] = [{k: t[k] for k in ("status", "base_sha256", "row_id")} for t in included]
    payload["omitted_discussion_turns"] = len(successful) - len(included)
    # The first user message carries the evidence and first question together.
    # This preserves alternation on gateways with strict chat templates without
    # inventing a synthetic assistant acknowledgement or duplicating the evidence.
    if messages:
        payload["instruction"] = messages[0]["content"]
        messages[0] = {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}
        user = instruction.strip()
    else:
        payload["instruction"] = instruction.strip()
        user = json.dumps(payload, ensure_ascii=False)
    answer, diagnostics = _call(cfg, stage, payload, int(cfg.max_tokens), history=messages,
                                user_content=user, system_prompt=system_prompt, trace=trace)
    validate_draft(cfg, prepared, roles, draft)
    diagnostics.update(discussion_turns=len(messages)//2,
                       omitted_discussion_turns=payload["omitted_discussion_turns"])
    return answer, diagnostics, snapshot


def discuss_draft(cfg, prepared, roles, draft, instruction, *, row_id=None, previous=None,
                  history=None, system_prompt=None, trace=None):
    """Read-only analytical dialogue. Even JSON-looking output cannot create a patch."""
    answer, diagnostics, snapshot = _discussion_request(
        cfg, prepared, roles, draft, instruction, stage="draft_document_dialog",
        row_id=row_id, previous=previous, history=history, system_prompt=system_prompt, trace=trace)
    return {"base_sha256": _digest(snapshot["markdown"]), "message": answer.strip(),
            "edits": [], "diagnostics": diagnostics, "row_id": row_id,
            "instruction": instruction.strip()}


def propose_edit(cfg, prepared, roles, draft, instruction, *, row_id=None, previous=None,
                 history=None, system_prompt=None, trace=None):
    """Explicit patch mode; only a validated JSON envelope can propose edits."""
    answer, diagnostics, snapshot = _discussion_request(
        cfg, prepared, roles, draft, instruction, stage="draft_full_context_edit",
        row_id=row_id, previous=previous, history=history, system_prompt=system_prompt, trace=trace)
    try:
        raw = json.loads(re.sub(r"^\s*\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60\s*$", "", answer.strip(), flags=re.I))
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
