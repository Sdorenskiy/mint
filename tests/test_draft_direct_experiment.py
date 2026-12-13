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


if __name__ == "__main__":
    test()
