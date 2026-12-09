"""Full-context baseline: exact model input, explicit budget, no RAG or allocation."""
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_full_context as full, draft_full_edit as edit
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
    doc.add_heading("Metrics", 2)
    doc.add_paragraph("[Describe metrics.]")
    buf = io.BytesIO()
    doc.save(buf)
    template = buf.getvalue()
    template_text = "# Requirements\n## Functions\n[Describe functions.]\n## Metrics\n[Describe metrics.]"
    needs = "# Needs\n\nA target receives data.\n\n| Field | Mandatory |\n| --- | --- |\n| id | Yes |\n\n## Appendix\nFinal unique requirement."
    architecture = "# Design\nTarget X receives data; system Y calculates totals."
    roles = {"needs.md": "need", "design.md": "architecture"}
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp) / "kb", llm_context_known=True,
                              llm_context_tokens=100000, max_tokens=8000, llm_model="mock")
        for name, data in [("needs.md", needs), ("design.md", architecture),
                           ("unselected.md", "Never in the model input.")]:
            path = source_path(cfg, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")
        with patch.object(full, "document_to_markdown", return_value=template_text):
            prepared = full.prepare_full_context(cfg, list(roles), template)
        assert prepared["markdown"] == {"needs.md": needs, "design.md": architecture}
        assert prepared["spans"]
        calls = []

        def model(system, content, cfg, **kw):
            payload = json.loads(content)
            calls.append(payload)
            assert [d["markdown"] for d in payload["documents"]] == [needs, architecture]
            assert [d["role"] for d in payload["documents"]] == ["need", "architecture"]
            assert payload["template"] == template_text
            if "current" in payload:
                return json.dumps({"context": {"target": "X"},
                                   "functions": [{"name": "Receive", "description": "Receive data", "refs": ["D1", "D2"]}]})
            assert payload["functions"][0]["id"] == "C1"
            assert len(payload["selected_sections"]) == 2
            assert kw["max_tokens"] == 8000
            return "## Functions\nReceive data.\n## Metrics\nNo confirmed metric."

        with patch.object(full, "ask_llm", side_effect=model):
            catalogue = full.propose_full_context(cfg, prepared, roles)
            indices = [r["index"] for r in prepared["sections"] if r["title"] in ("Functions", "Metrics")]
            assert len(indices) == 2
            run = lambda: full.generate_full_context(cfg, prepared, roles, catalogue,
                                                     catalogue["context"], ["C1"], indices)
            result = run()
            assert result["markdown"].startswith("## Functions")
            assert result["diagnostics"]["source_chars"] == len(needs) + len(architecture)
            assert result["diagnostics"]["application_calls"] == 1
            assert result["requires_expert_review"]
            assert len(calls) == 2
            before = result["markdown"]
            def edit_model(system, content, cfg, **kw):
                payload = json.loads(content)
                assert payload["draft"] == before
                assert payload["instruction"] == "Clarify receiving"
                assert [d["markdown"] for d in payload["documents"]] == [needs, architecture]
                return json.dumps({"message": "Clarification", "edits": [
                    {"old": "Receive data.", "new": "Receive data from supplier."}]})
            with patch.object(full, "ask_llm", side_effect=edit_model):
                proposal = edit.propose_edit(cfg, prepared, roles, result, "Clarify receiving")
            assert result["markdown"] == before
            revised = edit.apply_edit(cfg, prepared, roles, result, proposal)
            assert revised["markdown"] == before.replace("Receive data.", "Receive data from supplier.")
            assert revised["requires_expert_review"]
            rejected(lambda: edit.apply_edit(cfg, prepared, roles, revised, proposal))
            for bad in ([{"old": "missing", "new": "x"}],
                        [{"old": "Receive", "new": "x"}, {"old": "Receive data.", "new": "y"}],
                        [{"old": before, "new": "x"}]):
                rejected(lambda: edit._patched(before, bad))
            rejected(lambda: edit._patched("same same", [{"old": "same", "new": "x"}]))
            with patch.object(full, "ask_llm", return_value='{"message":"Answer","edits":[]}'):
                question = edit.propose_edit(cfg, prepared, roles, result, "Question")
                assert question["edits"] == []
                rejected(lambda: edit.apply_edit(cfg, prepared, roles, result, question))
            with patch.object(full, "ask_llm", return_value='{"message":"Incomplete","edits":['):
                rejected(lambda: edit.propose_edit(cfg, prepared, roles, result, "Edit"))
            cfg.chars_per_token = 0.01
            rejected(run)
            assert len(calls) == 2
            cfg.chars_per_token = 2.5
            cfg.llm_context_tokens = 100
            rejected(run)
            assert len(calls) == 2
            cfg.llm_context_tokens = 100000
            cfg.llm_context_known = False
            rejected(run)
            assert len(calls) == 2
            cfg.llm_context_known = True
            with patch.object(full, "ask_llm", return_value="partial " + full.TRUNCATED_MARKERS[0]):
                rejected(run)
            with patch.object(full, "ask_llm", return_value="not JSON"):
                rejected(lambda: full.propose_full_context(cfg, prepared, roles))
            with patch.object(full, "ask_llm", return_value=json.dumps({
                    "context": {"target": "X"}, "functions": [{"name": "Unknown",
                    "description": "Unknown source", "refs": ["D999"]}]})):
                rejected(lambda: full.propose_full_context(cfg, prepared, roles))
            rejected(lambda: full.generate_full_context(cfg, prepared, roles, catalogue,
                         catalogue["context"], ["C999"], indices))
            rejected(lambda: full.generate_full_context(cfg, prepared, roles, catalogue,
                         catalogue["context"], ["C1"], [9999]))
            rejected(lambda: full.generate_full_context(cfg, prepared, roles, catalogue,
                         {"target": "Y"}, ["C1"], indices))
            source_path(cfg, "needs.md").write_text("Changed", encoding="utf-8")
            rejected(run)
            assert len(calls) == 2
        with patch.object(full, "document_to_markdown", return_value=template_text):
            rejected(lambda: full.prepare_full_context(cfg, ["needs.md", "missing.md"], template))


if __name__ == "__main__":
    scenario()
    print("Full-context baseline checks passed")
