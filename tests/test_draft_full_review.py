"""Offline bidirectional review: complete enumeration, exact anchors, failure visibility."""
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_full_context as full
from mint import draft_full_review as review
from mint.draft_semantic import build_source_registry
from mint.kb import source_path
from mint.template_draft import DraftError


def rejected(fn):
    try:
        fn()
    except (DraftError, ValueError):
        return
    raise AssertionError("Expected rejection")


def scenario():
    doc = Document()
    doc.add_heading("Requirements", 1)
    doc.add_heading("Functions", 2)
    doc.add_paragraph("[Describe functions.]")
    buf = io.BytesIO()
    doc.save(buf)
    template = buf.getvalue()
    roles = {"needs.md": "need", "design.md": "architecture"}
    text = {"needs.md": "# Needs\n\nX transports packets.\n\n| Field | Required |\n| --- | --- |\n| id | Yes |\n\n## Appendix\nNever include private attributes in logs.",
            "design.md": "# Design\n\nX forwards packets. Y calculates sums.\n\nWindow is 08:00–20:00."}
    cfg = SimpleNamespace(llm_context_known=True, llm_context_tokens=200000, max_tokens=8000,
                          chars_per_token=2.5, llm_model="mock")
    with TemporaryDirectory() as tmp:
        cfg.kb_path = Path(tmp) / "kb"
        for name, content in text.items():
            p = source_path(cfg, name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        with patch.object(full, "document_to_markdown", return_value="# Requirements\n## Functions\n[Describe functions.]"):
            prepared = full.prepare_full_context(cfg, list(roles), template)
        registry = build_source_registry(review.registry_input(prepared))
        first = next(b for b in registry["blocks"] if "transports" in b["quote"])
        first["status"] = "analyzed"
        first["input_batch_ids"] = [first["id"]]
        first["input_context_ids"] = []
        first["provisions"] = [{"id": first["id"] + ".P1", "kind": "non_requirement",
                                "text": "X transports packets.", "actor": "", "refs": [first["id"]],
                                "topics": [], "warnings": []}]
        semantic = review.prepare_review_registry(cfg, prepared, registry)
        assert semantic["restored"]
        draft = {"format": "mint-full-context/1", "context": {"target": "X"},
                 "roles": roles, "source_hashes": prepared["hashes"], "parsed_hashes": prepared["revisions"],
                 "template_hash": prepared["template_hash"], "model": "mock",
                 "selected": ["C1"], "functions": [{"id": "C1", "name": "Transport", "description": "Packets"}],
                 "selected_sections": [r for r in prepared["sections"] if r["title"] == "Functions"],
                 "general": True, "markdown": "## Functions\nX transports packets.\n\n| Field | Required |\n| --- | --- |\n| id | Yes |\n\nX calculates sums."}
        seen = {"forward": set(), "reverse": set()}
        calls = []

        def model(cfg, stage, payload, output):
            direction = stage.rsplit("_", 1)[1]
            calls.append(direction)
            assert [d["markdown"] for d in payload["documents"]] == list(text.values())
            assert len(payload["source_blocks"]) == len(registry["blocks"])
            assert {b["section_id"] for b in payload["source_blocks"]} <= {s["id"] for s in payload["source_sections"]}
            assert {s["document_id"] for s in payload["source_sections"]} == {"D1", "D2"}
            assert payload["draft_lines"][-1]["text"] == "X calculates sums."
            all_ids = {b["id"] for b in payload["source_blocks"]}
            replies = []
            for item in payload["items"]:
                rid = item["id"]
                seen[direction].add(rid)
                if direction == "forward":
                    found = "transports" in item["text"]
                    replies.append({"id": rid, "status": "covered" if found else "missing",
                                    "source_refs": item["source_refs"], "draft_refs": ["L2"] if found else [],
                                    "reason": "Scripted"})
                else:
                    replies.append({"id": rid, "status": "unsupported" if "calculates" in item["text"] else "supported",
                                    "source_refs": [] if "calculates" in item["text"] else [first["id"]],
                                    "draft_refs": [rid], "reason": "Scripted"})
            assert all(ref in all_ids for row in replies for ref in row["source_refs"])
            return json.dumps({"items": replies}), {"seconds": 0.1}
        with patch.object(review, "_call", side_effect=model):
            result = review.review_full_context(cfg, prepared, roles, draft, semantic, imported=True)
        assert result["technical_complete"] and result["requires_expert_review"] and result["imported_draft"]
        assert set(result["forward"]) == seen["forward"] == {b["id"] for b in registry["blocks"]} | {first["id"] + ".P1"}
        assert set(result["reverse"]) == seen["reverse"] == {"L1", "L2", "L4", "L5", "L6", "L8"}
        assert result["reverse"]["L8"]["status"] == "unsupported"
        assert result["forward"][first["id"] + ".P1"]["status"] == "covered"
        assert any("08:00" in b["quote"] for b in result["source_blocks"].values())
        assert result["draft_sha256"] == full._digest(draft["markdown"])
        assert result["diagnostics"]["application_calls"] == len(calls)
        assert result["counts"]["forward_blocks"]["total"] == len(registry["blocks"])
        assert result["counts"]["forward_proposals"]["total"] == 1
        # Failures are not semantic judgements; invalid anchors and duplicate IDs fail closed.
        def broken(cfg, stage, payload, output):
            item = payload["items"][0]
            row = {"id": item["id"], "status": "covered", "source_refs": ["FAKE"],
                   "draft_refs": ["L2"], "reason": "Bad"}
            return json.dumps({"items": [row, row]}), {}
        with patch.object(review, "_call", side_effect=broken):
            failed = review.review_full_context(cfg, prepared, roles, draft, semantic)
        assert not failed["technical_complete"]
        assert set(failed["forward"]) == set(result["forward"])
        assert set(failed["reverse"]) == set(result["reverse"])
        assert all("status" not in row for row in failed["forward"].values())
        assert failed["diagnostics"]["application_calls"] > len(calls)
        cfg.llm_context_tokens = 100
        with patch.object(full, "ask_llm", side_effect=AssertionError("Oversized request sent")):
            limited = review.review_full_context(cfg, prepared, roles, draft, semantic)
        assert not limited["technical_complete"]
        assert limited["diagnostics"]["application_calls"] == 0
        assert all(r["review_status"] == "context_limit" for r in limited["forward"].values())
        cfg.llm_context_tokens = 200000
        rejected(lambda: review.validate_draft(cfg, prepared, roles, {**draft, "template_hash": "wrong"}))
        rejected(lambda: review.validate_draft(cfg, prepared, roles, {**draft, "selected_sections": [{"index": 999, "title": "Fake"}]}))
        rejected(lambda: review.prepare_review_registry(cfg, prepared, {**registry, "scope": "sample"}))
        source_path(cfg, "needs.md").write_text("Changed", encoding="utf-8")
        rejected(lambda: review.review_full_context(cfg, prepared, roles, draft, semantic))


if __name__ == "__main__":
    scenario()
    print("Full-context bidirectional review checks passed")
