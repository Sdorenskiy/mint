"""Full-context baseline: exact model input, explicit budget, no RAG or allocation."""
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_full_context as full, draft_full_edit as edit, draft_full_word as word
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
    # The instruction style must not leak; a safe blank in another section may
    # intentionally carry the organization's body style.
    instruction = doc.add_paragraph("[Describe metrics.]")
    instruction.add_run().font.color.rgb = RGBColor(255, 0, 0)
    doc.add_heading("Additional", 2)
    body = doc.styles.add_style("Fixture body", WD_STYLE_TYPE.PARAGRAPH)
    body.base_style = doc.styles["Normal"]
    body.font.size = Pt(11)
    doc.add_paragraph(style=body)
    table_style = doc.styles.add_style("Fixture table", WD_STYLE_TYPE.TABLE)
    default_table = doc.styles.default(WD_STYLE_TYPE.TABLE)
    default_table.element.attrib.pop(qn("w:default"), None)
    table_style.element.set(qn("w:default"), "1")
    doc.add_heading("Fixed section", 2)
    doc.add_paragraph("Do not change.")
    fixed_table = doc.add_table(rows=1, cols=1)
    fixed_table.cell(0, 0).text = "Existing table"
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
            # Even a structured-looking model answer cannot modify read-only dialogue.
            patch_json = json.dumps({"message": "Edit?", "edits": [{"old": "Receive data.", "new": "Other."}]})
            with patch.object(full, "ask_llm", return_value=patch_json):
                dialog = edit.discuss_draft(cfg, prepared, roles, result, "Explain")
                assert dialog["message"] == patch_json and not dialog["edits"]
                rejected(lambda: edit.apply_edit(cfg, prepared, roles, result, dialog))
            history = [
                {"instruction": "Explain", "message": "Reply", "status": "answered",
                 "base_sha256": full._digest(before), "row_id": None, "mode": "dialog"},
                {"instruction": "Edit", "message": "Proposal", "status": "pending",
                 "base_sha256": full._digest(before), "row_id": None, "mode": "edit"},
            ]
            archived = edit.pack_discussion(result, history)
            assert archived["history"][1]["status"] == "archived" and history[1]["status"] == "pending"
            validated = edit.validate_draft(cfg, prepared, roles, result)
            assert len(edit.unpack_discussion(validated, archived)) == 2
            rejected(lambda: edit.unpack_discussion({**validated, "markdown": "Other"}, archived))
            rejected(lambda: edit.unpack_discussion({**validated, "roles": {}}, archived))
            rejected(lambda: edit.unpack_discussion(validated, {**archived, "history": [
                {**archived["history"][0], "status": "pending"}]}))
            revised = edit.apply_edit(cfg, prepared, roles, result, proposal)
            assert revised["markdown"] == before.replace("Receive data.", "Receive data from supplier.")
            assert revised["requires_expert_review"]
            markdown = ("# Draft\n## Functions\n**Receive** data from supplier.\n"
                        "- Deliver safely.\n### Details\nKeep source ID.\n"
                        "## Metrics\n| Metric | Value |\n| --- | --- |\n| Time | 2 s |\n"
                        "## Traceability\nDo not write auxiliary report.")
            current = {**revised, "markdown": markdown}
            mapping = word.suggested_mapping(current["selected_sections"], word.markdown_headings(markdown))
            assert set(mapping) == set(indices)
            with patch.object(full, "ask_llm", side_effect=AssertionError("No model call")):
                output, report = word.export_word(cfg, template, prepared, roles, current, mapping)
            written = Document(io.BytesIO(output))
            texts = [p.text for p in written.paragraphs]
            assert "Receive data from supplier." in texts and "Deliver safely." in texts
            detail = next(p for p in written.paragraphs if p.text == "Details")
            assert detail.paragraph_format.keep_with_next and detail.paragraph_format.keep_together
            assert "Keep source ID." in texts and "Do not change." in texts
            assert not any("Describe" in t or "auxiliary" in t for t in texts)
            assert any(p.text == "Deliver safely." and p.style.name == "List Bullet"
                       for p in written.paragraphs)
            assert [p.text for p in written.paragraphs if p.style.name.startswith("Heading")] == [
                "Requirements", "Functions", "Metrics", "Additional", "Fixed section"]
            assert len(written.tables) == 2
            assert written.tables[0].cell(1, 1).text == "2 s"
            assert written.tables[1].cell(0, 0).text == "Existing table"
            assert written.tables[0].rows[0]._tr.xpath("./w:trPr/w:tblHeader")
            assert written.tables[0].style.name == "Fixture table"
            assert len(report["sections"]) == 2 and not report["omitted_selected"]
            # An explicitly numbered clause is a distinct paragraph; adjacent
            # tables do not collapse into one, even when their widths match.
            extra = next(r for r in prepared["sections"] if r["title"] == "Additional")
            extra_md = ("## Additional\n7.1.1 Receive.\n7.1.2. Validate.\n"
                        "| Field | Type |\n| --- | --- |\n| A | ID |\n"
                        "| Attribute | Value |\n| --- | --- |\n| B | Text |")
            extra_draft = {**current, "selected_sections": [extra], "markdown": extra_md}
            extra_map = {extra["index"]: 0}
            output_extra, extra_report = word.export_word(cfg, template, prepared, roles, extra_draft, extra_map)
            extra_doc = Document(io.BytesIO(output_extra))
            clauses = [p for p in extra_doc.paragraphs if p.text.startswith("7.1.")]
            assert [p.text for p in clauses] == ["7.1.1 Receive.", "7.1.2. Validate."]
            assert all(p.style.name == "Fixture body" for p in clauses)
            assert all(not p._p.xpath("./w:pPr/w:numPr") for p in clauses)
            assert len(extra_doc.tables) == 3 and extra_report["sections"][0]["tables"] == 2
            assert extra_doc.tables[0].cell(1, 0).text == "A"
            assert extra_doc.tables[1].cell(1, 0).text == "B"
            for invalid_md in ("## Additional", "## Additional\n### Empty",
                               "## Additional\n| A | B |\n| --- | --- |\n| X | Y | Z |"):
                invalid_draft = {**extra_draft, "markdown": invalid_md}
                ranges = word.word_ranges(invalid_md, extra_map, prepared["sections"])
                assert word.word_body_blocks(invalid_md, ranges) == ({}, [extra["index"]])
                rejected(lambda: word.export_word(cfg, template, prepared, roles, invalid_draft, extra_map))
            rejected(lambda: word.export_word(cfg, b"changed", prepared, roles, current, mapping))
            rejected(lambda: word.export_word(cfg, template, prepared, roles, current,
                                               dict.fromkeys(indices, next(iter(mapping.values())))))
            bad = {**current, "markdown": markdown.replace("| Time | 2 s |", "| Time | 2 s | Extra |")}
            rejected(lambda: word.export_word(cfg, template, prepared, roles, bad, mapping))
            partial, partial_report = word.export_word(cfg, template, prepared, roles, current,
                                                        {indices[0]: mapping[indices[0]]})
            assert partial_report["omitted_selected"] == ["Metrics"]
            assert "[Describe metrics.]" in [p.text for p in Document(io.BytesIO(partial)).paragraphs]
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
            # A1 overrides are also exact, independently scoped, and do not affect defaults.
            with patch.object(full, "ask_llm", side_effect=[
                    json.dumps({"context": {"target": "X"}, "functions": [
                        {"name": "Receive", "description": "Receive data", "refs": ["D1"]}]}),
                    "## Functions\nReceive data.\n## Metrics\nNo confirmed metric."]) as override:
                trace = []
                custom = full.propose_full_context(cfg, prepared, roles, trace=trace,
                                                   system_prompt="CUSTOM discover JSON")
                full.generate_full_context(cfg, prepared, roles, custom, custom["context"],
                                           ["C1"], indices, trace=trace, system_prompt="CUSTOM draft")
                assert [c.args[0] for c in override.call_args_list] == ["CUSTOM discover JSON", "CUSTOM draft"]
                assert [t["system"] for t in trace] == ["CUSTOM discover JSON", "CUSTOM draft"]
                assert full.resolve_system_prompt("draft_full_context_generate") != "CUSTOM draft"
                rejected(lambda: full.propose_full_context(cfg, prepared, roles, system_prompt=" "))
                assert override.call_count == 2
            source_path(cfg, "needs.md").write_text("Changed", encoding="utf-8")
            rejected(run)
            assert len(calls) == 2
        with patch.object(full, "document_to_markdown", return_value=template_text):
            rejected(lambda: full.prepare_full_context(cfg, ["needs.md", "missing.md"], template))


def gateway_usage():
    from mint.config import Settings
    cfg = Settings(llm_model="mock", llm_url="https://test.invalid/v1", llm_context_tokens=200000,
                   llm_context_known=True, max_tokens=16000, llm_timeout=300)
    payload = {"documents": [{"markdown": "Example"}], "template": "Test"}
    answer = {"choices": [{"message": {"content": "Done"}, "finish_reason": "stop"}],
              "usage": {"prompt_tokens": 1500, "completion_tokens": 42,
                        "completion_tokens_details": {"reasoning_tokens": 10}, "private": "ignore"}}
    def call():
        return full._call(cfg, "draft_full_context_generate", payload, cfg.max_tokens)
    with patch("mint.services.requests.post") as post:
        post.return_value.status_code = 200
        post.return_value.json.return_value = answer
        _, diag = call()
        assert post.call_args.kwargs["timeout"] == 300
        assert json.loads(post.call_args.kwargs["data"])["max_tokens"] == 16000
        assert diag["finish_reason"] == "stop" and diag["prompt_tokens"] == 1500
        assert diag["completion_tokens"] == 42 and diag["reasoning_tokens"] == 10
        assert "private" not in diag
        trace = []
        _, custom = full._call(cfg, "draft_full_context_generate", payload, cfg.max_tokens,
                              system_prompt="  CUSTOM {{literal}}\n", trace=trace)
        sent = json.loads(post.call_args.kwargs["data"])
        assert sent["messages"][0] == {"role": "system", "content": "  CUSTOM {{literal}}\n"}
        assert sent["messages"][1]["content"] == trace[0]["user"]
        assert custom["system_sha256"] == full._digest(sent["messages"][0]["content"])
        from mint.services import capture_chat_exchange
        past = [{"role": "user", "content": json.dumps(payload)}, {"role": "assistant", "content": "Earlier reply"}]
        raw = "<think>gateway reasoning</think>\n| A | B |\n|---|---|\n| 1 | 2 |"
        answer["choices"][0]["message"] = {"content": raw, "reasoning_content": "separate reasoning"}
        with capture_chat_exchange() as exchange:
            logical = []
            reply, dialogue_diag = full._call(cfg, "draft_document_dialog", payload, 8000,
                                             history=past, user_content="Show the table", trace=logical)
        sent = json.loads(post.call_args.kwargs["data"])
        assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "user"]
        assert sent["messages"][1:3] == past and sent["messages"][-1]["content"] == "Show the table"
        assert logical[0]["history"] == past and logical[0]["user"] == "Show the table"
        assert exchange["attempts"][0]["request"]["messages"] == sent["messages"]
        diagnostic = exchange["attempts"][0]["response"]
        assert diagnostic["content_before_processing"] == raw
        assert diagnostic["content_after_reasoning_filter"] == reply
        assert reply.startswith("| A | B |") and exchange["result"]["answer"] == reply
        assert diagnostic["reasoning_content_present"] and diagnostic["reasoning_content_chars"] == 18
        assert "separate reasoning" not in json.dumps(exchange)
        assert "Authorization" not in json.dumps(exchange) and "test.invalid" not in json.dumps(exchange)
        from dataclasses import replace
        count = post.call_count
        tight = replace(cfg, llm_context_tokens=3000)
        oversized = [{"role": "user", "content": "x" * 10000}]
        rejected(lambda: full._call(tight, "draft_document_dialog", payload, 1000,
                                   history=oversized, user_content="Question"))
        assert post.call_count == count
        del answer["usage"]
        assert "completion_tokens" not in call()[1]
        answer["choices"][0]["finish_reason"] = "length"
        rejected(call)


if __name__ == "__main__":
    gateway_usage()
    scenario()
    print("Full-context baseline checks passed")
