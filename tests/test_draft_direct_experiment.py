"""A2/A3: complete inputs, single revision, local-only opt-in trace."""
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import draft_direct_experiment as direct, draft_full_context as full
from mint import draft_reference_context as refs
from mint.draft_full_review import validate_draft
from mint.draft_full_word import export_word, markdown_headings, suggested_mapping
from mint.kb import source_path
from mint.template_draft import DraftError


def reject(action):
    try:
        action()
    except (ValueError, DraftError):
        return
    raise AssertionError("Expected rejection")


def test():
    docs = {"need.md": "Requirement: only in working hours.\n\n| Field | Mandatory |\n| --- | --- |\n| id | Yes |",
            "design.md": "Target receives data.\n\n## Appendix\nJSON and HTTPS."}
    roles = {"need.md": "need", "design.md": "architecture"}
    doc = Document()
    doc.add_heading("Specification", 1)
    doc.add_heading("Functions", 2)
    doc.add_paragraph("[Describe functions.]")
    doc.add_heading("Protected", 2)
    doc.add_paragraph("Fixed text.")
    stream = io.BytesIO()
    doc.save(stream)
    template = stream.getvalue()
    with TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(kb_path=Path(tmp)/"kb", llm_context_known=True,
                              llm_context_tokens=200000, max_tokens=16000, llm_model="fixture")
        for name, data in docs.items():
            path = source_path(cfg, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")
        with patch.object(full, "document_to_markdown", return_value="## Functions\n[Describe functions.]"):
            prepared = full.prepare_full_context(cfg, list(roles), template)
        section = next(r["index"] for r in prepared["sections"] if r["title"] == "Functions")
        protected = next(r["index"] for r in prepared["sections"] if r["title"] == "Protected")
        trace, calls = [], []
        generation_prompt = "  CUSTOM {{literal}} generation\n"
        review_prompt = "CUSTOM independent review"
        answers = ["## Functions\nReceive data.", "## Functions\nReceive JSON data only in working hours."]

        def model(system, content, cfg, **kwargs):
            payload = json.loads(content)
            assert {d["name"]: d["markdown"] for d in payload["documents"]} == docs
            assert payload["selected_sections"] == [{"index": section, "title": "Functions"}]
            assert payload["context"]["target"] == "Target"
            assert not ({"functions", "all_functions", "reference_context", "neo4j_context",
                         "project_graph_context", "current"} & set(payload))
            assert kwargs == {"temperature": 0, "max_tokens": 16000}
            if not calls:
                assert "draft" not in payload and system == generation_prompt
            else:
                assert payload["draft"] == answers[0] and system == review_prompt
            calls.append((system, content))
            return answers[len(calls)-1]

        with patch.object(full, "ask_llm", side_effect=model):
            a2 = direct.direct_draft(cfg, prepared, roles, "Target", [section], trace=trace,
                                     system_prompt=generation_prompt)
            a3 = direct.review_direct_draft(cfg, prepared, roles, a2, trace=trace,
                                           system_prompt=review_prompt)
        assert len(calls) == len(trace) == 2
        assert [(t["system"], t["user"]) for t in trace] == calls
        assert a2["markdown"] == answers[0] and a3["markdown"] == answers[1]
        assert a2["diagnostics"]["experiment"] == "A2" and a3["diagnostics"]["experiment"] == "A3"
        assert a3["diagnostics"]["initial_draft_sha256"] == full._digest(a2["markdown"])
        assert a3["diagnostics"]["total_application_calls"] == 2
        assert a2["diagnostics"]["system_sha256"] == full._digest(generation_prompt)
        assert a3["diagnostics"]["system_sha256"] == full._digest(review_prompt)
        assert a2["diagnostics"]["system_chars"] == len(generation_prompt)
        assert a3["diagnostics"]["system_sha256"] == full._digest(trace[1]["system"])
        assert a3["diagnostics"]["user_sha256"] == full._digest(trace[1]["user"])
        assert "requests" not in a3 and "trace" not in a3 and "system" not in a3["diagnostics"]
        assert a3["requires_expert_review"]
        validate_draft(cfg, prepared, roles, a3)
        mapping = suggested_mapping(a3["selected_sections"], markdown_headings(a3["markdown"]))
        output, report = export_word(cfg, template, prepared, roles, a3, mapping)
        texts = [p.text for p in Document(io.BytesIO(output)).paragraphs]
        assert "Receive JSON data only in working hours." in texts and "Fixed text." in texts
        assert len(report["sections"]) == 1

        # Actual reference retrieval/validation on synthetic indexed documents.
        wiki = "Documented existing input format: JSON."
        wiki_path = source_path(cfg, "wiki.md")
        wiki_path.write_text(wiki, encoding="utf-8")
        wiki_hash = full._digest(wiki)
        snapshot = SimpleNamespace(
            parent_store={"wp": {"source": "wiki.md", "text": wiki, "heading_path": "Interface"}},
            documents={"wiki.md": {"source_sha256": wiki_hash}})
        cfg.max_query_chars = cfg.cascade_split_chars = 600
        with patch.object(refs, "load_kb_snapshot", return_value=snapshot), \
                patch.object(refs, "search_parent_child", return_value=([{"ids": ["wp"]}], [])) as search:
            pack = refs.retrieve_reference_context(cfg, prepared, "Target", ["Functions"], ["wiki.md"])
            assert pack["rows"][0]["indexed_excerpt"] == wiki and pack["seconds"] >= 0
            assert search.call_count == 2
            assert [c.args[0] for c in search.call_args_list] == ["Target", "Target — Functions"]
            assert all(c.kwargs["allow_sources"] == {"wiki.md"} for c in search.call_args_list)
            with patch.object(full, "ask_llm", return_value=answers[0]) as ask:
                rag_trace = []
                rag = direct.direct_draft(cfg, prepared, roles, "Target", [section],
                                           system_prompt=generation_prompt,
                                           reference_context=pack, trace=rag_trace)
                assert ask.call_count == len(rag_trace) == 1
                assert ask.call_args.args[0] == generation_prompt
                sent = json.loads(ask.call_args.args[1])
                assert sent.pop("reference_context") == pack
                rules = sent.pop("reference_context_rules")
                assert rules == full.resolve_system_prompt("draft_direct_reference_rules")
                assert sent == json.loads(trace[0]["user"])
                diag = rag["diagnostics"]
                assert diag["reference_mode"] == "wiki" and diag["reference_rows"] == 1
                assert diag["reference_queries"] == 2 and diag["reference_sources"] == ["wiki.md"]
                assert diag["reference_seconds"] == pack["seconds"]
                assert diag["system_sha256"] == a2["diagnostics"]["system_sha256"]
                assert validate_draft(cfg, prepared, roles, rag)["reference_scope"] == "sections"
                assert validate_draft(cfg, prepared, roles, rag)["reference_context"] == pack
                rag_mapping = suggested_mapping(rag["selected_sections"], markdown_headings(rag["markdown"]))
                assert len(export_word(cfg, template, prepared, roles, rag, rag_mapping)[1]["sections"]) == 1
                reject(lambda: direct.review_direct_draft(cfg, prepared, roles, rag))
                reject(lambda: direct.direct_draft(cfg, prepared, roles, "Other", [section],
                                                   reference_context=pack))
                reject(lambda: direct.direct_draft(cfg, prepared, roles, "Target", [section],
                                                   reference_context={**pack, "rows": []}))
                # With an insufficient window, refuse rather than trim the bases or silently fall back.
                baseline = full.full_context_budget(cfg, "draft_direct_generate", sent, cfg.max_tokens,
                                                    system_prompt=generation_prompt)
                previous_window = cfg.llm_context_tokens
                cfg.llm_context_tokens = baseline["input_tokens_estimate"] + cfg.max_tokens
                reject(lambda: direct.direct_draft(cfg, prepared, roles, "Target", [section],
                                                   system_prompt=generation_prompt, reference_context=pack))
                cfg.llm_context_tokens = previous_window
                assert ask.call_count == 1
                wiki_path.write_text("Changed", encoding="utf-8")
                reject(lambda: direct.direct_draft(cfg, prepared, roles, "Target", [section],
                                                   reference_context=pack))
                reject(lambda: validate_draft(cfg, prepared, roles, rag))
                assert ask.call_count == 1
        for invalid in ("# Wrong\nText", "## Functions\n", "## Functions\n### Empty",
                        "## Functions\nText\n## Functions\nDuplicate"):
            with patch.object(full, "ask_llm", return_value=invalid):
                reject(lambda: direct.review_direct_draft(cfg, prepared, roles, a2))
                assert a2["markdown"] == answers[0]
        with patch.object(full, "ask_llm", return_value="partial " + full.TRUNCATED_MARKERS[0]) as ask:
            reject(lambda: direct.review_direct_draft(cfg, prepared, roles, a2))
            assert ask.call_count == 1 and a2["markdown"] == answers[0]
            reject(lambda: direct.direct_draft(cfg, prepared, roles, "Target", [protected]))
            reject(lambda: direct.review_direct_draft(cfg, prepared, roles, a3))
            reject(lambda: direct.direct_draft(cfg, prepared, roles, "Target", [section], system_prompt="   "))
            reject(lambda: direct.review_direct_draft(cfg, prepared, roles, a2,
                                                     system_prompt="x"*(full.MAX_SYSTEM_PROMPT_CHARS+1)))
            assert ask.call_count == 1
            payload = direct._input(cfg, prepared, roles, "Target", [section])
            small = full.full_context_budget(cfg, "draft_direct_generate", payload, cfg.max_tokens,
                                             system_prompt="short")["input_tokens_estimate"]
            cfg.llm_context_tokens = small + cfg.max_tokens + 100
            blocked_trace = []
            reject(lambda: direct.direct_draft(cfg, prepared, roles, "Target", [section],
                                               trace=blocked_trace, system_prompt="x"*10000))
            assert not blocked_trace and ask.call_count == 1
            cfg.llm_context_tokens = 200000
            cfg.llm_context_known = False
            reject(lambda: direct.direct_draft(cfg, prepared, roles, "Target", [section], trace=[]))
            assert ask.call_count == 1
            cfg.llm_context_known = True
            source_path(cfg, "need.md").write_text("Changed", encoding="utf-8")
            reject(lambda: direct.review_direct_draft(cfg, prepared, roles, a2))
            assert ask.call_count == 1
    print("Direct drafting A2/A3 checks passed")


def test_prompt_ui():
    """Real Streamlit controls reach the real draft pipeline (gateway mocked)."""
    from streamlit.testing.v1 import AppTest
    from mint.config import Settings
    from mint.ui import draft_full_context_ui as ui

    script = '''
import streamlit as st
from mint.config import Settings
from mint.i18n import set_lang
from mint.ui.draft_full_context_ui import render_full_context
set_lang("ru")
cfg = Settings(llm_model="fixture", llm_url="https://test.invalid/v1")
render_full_context(cfg, server_window=200000)
'''
    roles = {"demo.md": "need"}
    content = "Original source text."
    template = b"fixture"
    prepared = {"markdown": {"demo.md": content}, "hashes": {"demo.md": "a"*64},
                "revisions": {"demo.md": full._digest(content)}, "template": "# Functions",
                "template_hash": full.sha256(template).hexdigest(),
                "sections": [{"index": 0, "title": "Functions", "status": "empty"}]}
    sig = ui._key("fixture", prepared["template_hash"])
    prefix = "full_" + sig[:16] + "_" + ui._key(roles, prepared["revisions"])[:12]
    genkey = "full_prompt_editor_ru_draft_direct_generate"
    a23key = "full_prompt_editor_ru_draft_direct_generate_a23"
    presetkey = prefix + "_direct_prompt_preset"
    reviewkey = "full_prompt_editor_ru_draft_direct_review"
    with patch.object(ui, "list_kb_documents", return_value=(list(roles) + ["wiki.md"], 2)), \
            patch.object(ui, "_signature", return_value="fixture"), \
            patch.object(direct, "_verify_originals"), \
            patch("mint.draft_full_review._verify_originals"), \
            patch.object(ui, "render_editor", side_effect=lambda cfg, p, r, original, view, **kw: original), \
            patch.object(ui, "render_word_export"), \
            patch.object(full, "ask_llm", side_effect=["## Functions\nDraft.", "## Functions\nRevised."]) as ask:
        at = AppTest.from_string(script, default_timeout=30)
        at.session_state["full_prepared"] = (sig, prepared, list(roles), roles, "template.docx", template)
        at.session_state["full_step"] = 2
        at.run()
        assert not at.exception and ask.call_count == 0
        assert at.radio(key=prefix+"_direct_mode").value == "A2"
        assert at.radio(key=presetkey).value == "A2.2"
        assert full.sha256(at.text_area(key=genkey).value.encode()).hexdigest() == (
            "00f8f92f3ac6a046841d2c6cfd1952af023d74bb8fc080fe6e4f221459fc4aaa")
        at.radio(key=prefix+"_direct_mode").set_value("A1").run()
        assert at.text_area(key="full_prompt_editor_ru_draft_full_context_discover")
        assert at.text_area(key="full_prompt_editor_ru_draft_full_context_generate")
        at.radio(key=prefix+"_direct_mode").set_value("A2").run()
        assert not at.exception
        original = at.text_area(key=genkey).value
        at.text_area(key=genkey).set_value("Test generation").run()
        at.radio(key=prefix+"_direct_mode").set_value("A1").run()
        at.radio(key=prefix+"_direct_mode").set_value("A3").run()
        assert not at.exception and at.text_area(key=genkey).value == "Test generation"
        at.button(key=genkey+"_reset").click().run()
        assert at.text_area(key=genkey).value == original
        at.text_area(key=genkey).set_value("Test generation").run()
        at.text_area(key=reviewkey).set_value("Test review").run()
        at.text_input(key=prefix+"_direct_target").set_value("Target").run()
        at.checkbox(key=prefix+"_direct_0_include").check().run()
        at.checkbox(key=prefix+"_capture_input").set_value(True).run()
        at.text_area(key=reviewkey).set_value(" ").run()
        assert at.button(key=prefix+"_direct_generate").disabled and ask.call_count == 0
        at.text_area(key=reviewkey).set_value("Test review").run()
        at.button(key=prefix+"_direct_generate").click().run()
        assert not at.exception and ask.call_count == 2
        assert [c.args[0] for c in ask.call_args_list] == ["Test generation", "Test review"]
        identity, result = at.session_state["full_draft"]
        assert result["diagnostics"]["experiment"] == "A3"
        assert result["markdown"] == "## Functions\nRevised."
        assert at.session_state["full_direct_initial"][1]["markdown"] == "## Functions\nDraft."
        trace = at.session_state["full_input_trace"]
        assert trace[0] == identity and [t["system"] for t in trace[1]] == ["Test generation", "Test review"]
        assert at.selectbox(key="full_result_"+identity+"_input_stage")
        at.button(key="full_back_scope").click().run()
        assert not at.exception and at.text_area(key=genkey).value == "Test generation"
        assert at.text_area(key=reviewkey).value == "Test review" and ask.call_count == 2
        ask.side_effect = ["## Functions\nDraft.", "## Functions\n\n## Other\nText."]
        at.button(key=prefix+"_direct_generate").click().run()
        result = at.session_state["full_draft"][1]
        assert not at.exception and at.warning and ask.call_count == 4
        assert result["diagnostics"]["experiment"] == "A2" and result["diagnostics"]["invalid_sections"]
        assert result["markdown"] == "## Functions\nDraft."
        assert result["diagnostics"]["generation_prompt_preset"] == "A2.2"
        assert result["diagnostics"]["generation_prompt_custom"] is True

        # A2.3 is a separate opt-in text, not a second call or an appended prompt.
        at.button(key="full_back_scope").click().run()
        at.radio(key=prefix+"_direct_mode").set_value("A2").run()
        at.radio(key=presetkey).set_value("A2.3").run()
        assert not at.exception
        from mint.i18n import use_lang
        with use_lang("ru"):
            candidate = full.resolve_system_prompt("draft_direct_generate_a23")
        assert at.text_area(key=a23key).value == candidate and candidate != original
        at.text_area(key=a23key).set_value("Temporary A2.3").run()
        at.radio(key=presetkey).set_value("A2.2").run()
        assert at.text_area(key=genkey).value == "Test generation"
        at.radio(key=presetkey).set_value("A2.3").run()
        assert at.text_area(key=a23key).value == "Temporary A2.3"
        at.button(key=a23key+"_reset").click().run()
        assert at.text_area(key=a23key).value == candidate
        at.radio(key=prefix+"_direct_mode").set_value("A1").run()
        at.radio(key=prefix+"_direct_mode").set_value("A2").run()
        assert at.radio(key=presetkey).value == "A2.3"
        assert at.text_input(key=prefix+"_direct_target").value == "Target"
        assert at.checkbox(key=prefix+"_direct_0_include").value is True
        assert not at.button(key=prefix+"_direct_generate").disabled
        ask.side_effect = ["## Functions\nCandidate."]
        at.button(key=prefix+"_direct_generate").click().run()
        assert not at.exception and ask.call_count == 5
        assert ask.call_args.args[0] == candidate
        sent = json.loads(ask.call_args.args[1])
        assert sent["documents"][0]["markdown"] == content and "draft" not in sent
        assert sent["selected_sections"] == [{"index": 0, "title": "Functions"}]
        identity, result = at.session_state["full_draft"]
        assert result["diagnostics"]["experiment"] == "A2"
        assert result["diagnostics"]["generation_prompt_preset"] == "A2.3"
        assert result["diagnostics"]["generation_prompt_custom"] is False
        assert result["diagnostics"]["system_sha256"] == full._digest(candidate)
        assert result["markdown"] == "## Functions\nCandidate."
        trace = at.session_state["full_input_trace"]
        assert trace[0] == identity and len(trace[1]) == 1 and trace[1][0]["system"] == candidate
        at.button(key="full_back_scope").click().run()
        assert at.radio(key=presetkey).value == "A2.3"
        assert at.button(key=prefix+"_direct_resume")
        at.radio(key=presetkey).set_value("A2.2").run()
        assert not any(b.key == prefix+"_direct_resume" for b in at.button)
        assert at.text_area(key=genkey).value == "Test generation"
        assert not any(c.key == prefix+"_direct_wiki" for c in at.checkbox)

        # Exercise the real shared reference UI, not just the drafting core.
        wiki_text = "Existing documented interface."
        wiki_hash = full._digest(wiki_text)
        fake_index = SimpleNamespace(
            parent_store={"wp": {"source": "wiki.md", "text": wiki_text, "heading_path": "Interface"}},
            documents={"wiki.md": {"source_sha256": wiki_hash}})
        with patch.object(refs, "load_kb_snapshot", return_value=fake_index), \
                patch.object(refs, "_file_hash", return_value=wiki_hash), \
                patch.object(refs, "search_parent_child", return_value=([{"ids": ["wp"]}], [])) as search:
            at.radio(key=presetkey).set_value("A2.3").run()
            wiki_key = prefix+"_direct_wiki"
            assert not at.checkbox(key=wiki_key).value and search.call_count == 0
            at.checkbox(key=wiki_key).check().run()
            assert at.button(key=prefix+"_direct_generate").disabled
            assert not any(b.key == prefix+"_direct_resume" for b in at.button)
            assert at.multiselect(key=wiki_key+"_sources").options == ["wiki.md"]
            at.multiselect(key=wiki_key+"_sources").set_value(["wiki.md"]).run()
            next(b for b in at.button if b.key and b.key.startswith(wiki_key+"_") and b.key.endswith("_find")).click().run()
            assert not at.exception and search.call_count == 2
            assert not at.button(key=prefix+"_direct_generate").disabled
            ask.side_effect = ["## Functions\nCandidate with wiki."]
            at.button(key=prefix+"_direct_generate").click().run()
            assert not at.exception and ask.call_count == 6
            assert ask.call_args.args[0] == candidate
            with_wiki = json.loads(ask.call_args.args[1])
            assert with_wiki.pop("reference_context")["rows"][0]["source"] == "wiki.md"
            assert with_wiki.pop("reference_context_rules")
            assert with_wiki == sent
            identity, result = at.session_state["full_draft"]
            assert result["diagnostics"]["reference_mode"] == "wiki"
            assert result["reference_scope"] == "sections"
            assert at.session_state["full_input_trace"][1][0]["system"] == candidate
            at.button(key="full_back_scope").click().run()
            assert at.button(key=prefix+"_direct_resume")
            at.text_input(key=prefix+"_direct_target").set_value("Other").run()
            assert at.button(key=prefix+"_direct_generate").disabled
            assert not any(b.key == prefix+"_direct_resume" for b in at.button)
            at.text_input(key=prefix+"_direct_target").set_value("Target").run()
            at.checkbox(key=wiki_key).uncheck().run()
            assert not at.button(key=prefix+"_direct_generate").disabled
            assert not any(b.key == prefix+"_direct_resume" for b in at.button)
            ask.side_effect = ["## Functions\nCandidate without wiki."]
            at.button(key=prefix+"_direct_generate").click().run()
            assert not at.exception and ask.call_count == 7 and search.call_count == 2
            assert ask.call_args.args[0] == candidate and json.loads(ask.call_args.args[1]) == sent
            assert at.session_state["full_draft"][1]["diagnostics"]["reference_mode"] == "base"


if __name__ == "__main__":
    test()
    test_prompt_ui()
