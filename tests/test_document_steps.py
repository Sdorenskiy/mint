"""Exercise the full-context UI with real Streamlit widgets and a fake gateway."""
import io
import json
from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sys
from pathlib import Path

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from streamlit.testing.v1 import AppTest
    from streamlit.testing.v1.element_tree import FileUploader
except ImportError:
    print("Skip UI test: Streamlit with file upload simulation required")
    sys.exit(0)

APP = r"""
from mint.config import Settings
from unittest.mock import patch
import streamlit as st
from mint.ui import draft_full_context_ui as ui

cfg = Settings(kb_dir=".", llm_model="test", llm_context_tokens=32768,
                      llm_context_known=False, max_tokens=1500, chars_per_token=2)
def prepare(cfg, sources, template):
    return {"markdown": dict.fromkeys(sources, "data"), "revisions": dict.fromkeys(sources, "rev"),
            "template": "# Scope\n",
            "sections": [{"index": 2, "title": "Scope", "status": "instruction"},
                         {"index": 3, "title": "Locked", "status": "fixed_content"}]}

def discover(cfg, prepared, roles, current, *, system_prompt=None, trace=None):
    assert system_prompt == "Test A1 discovery prompt"
    assert cfg.max_tokens == 4000 and cfg.llm_context_tokens == 200000 and cfg.llm_context_known
    st.session_state.discovered = roles
    return {"context": dict(current, target="Example"),
            "functions": {"C1": {"name": "Receive", "description": "Receive data", "refs": ["D1"]}}}

def generate(cfg, prepared, roles, catalogue, context, selected, sections, **kwargs):
    assert cfg.max_tokens == 16000 and cfg.llm_timeout == 300
    assert kwargs["system_prompt"] == "Test A1 generation prompt"
    if st.session_state.get("fail"):
        raise ui.DraftError("timeout")
    return {"roles": roles, "functions": catalogue["functions"], "selected": selected,
            "markdown": "# Scope\nSaved output", "selected_sections": prepared["sections"]}

def edit(cfg, *args, **kwargs):
    assert cfg.max_tokens == 8000 and cfg.llm_context_tokens == 200000
    st.session_state.chat_checked = True
    return {"message": "OK", "edits": []}

with patch("mint.ui.draft_full_edit_ui.discuss_draft", edit), patch.multiple(ui, list_kb_documents=lambda cfg: (["FT", "AR"], None),
                    prepare_full_context=prepare, propose_full_context=discover,
                    generate_full_context=generate,
                    render_project_graph=lambda *args: None, graph_signature=lambda *args: "same",
                    neo4j_catalog_ui_enabled=lambda: False):
    ui.render_full_context(cfg)
    assert cfg.max_tokens == 1500 and cfg.llm_context_tokens == 32768
"""
at = AppTest.from_string(APP, default_timeout=30).run()


def widget(group, suffix):
    assert not at.exception, at.exception
    return next(w for w in group if (w.key or "").endswith(suffix))


def sources(names):
    at.multiselect(key="full_sources").set_value(names).run()


sources(["AR"])
assert at.selectbox[0].value == "unspecified"
at.selectbox[0].set_value("architecture").run()
for name in ("a", "b"):
    at.get("file_uploader")[0].upload(name + ".docx", name.encode()).run()
    assert at.selectbox[0].value == "architecture"
sources(["FT", "AR"])
at.selectbox[0].set_value("need").run()
sources(["FT"])
sources(["AR", "FT"])
roles = {"FT": "need", "AR": "architecture"}
assert [w.value for w in at.selectbox] == ["architecture", "need"]
widget(at.button, "_prepare").click().run()
assert not any(w.key == "full_template" for w in at.get("file_uploader")) and at.session_state.full_step == 2
at.button(key="full_nav_1").click().run()
assert [w.value for w in at.selectbox] == ["architecture", "need"]
widget(at.button, "_prepare").click().run()
assert widget(at.radio, "_direct_mode").value == "A2"
widget(at.radio, "_direct_mode").set_value("A1").run()
assert widget(at.button, "_discover").disabled
widget(at.checkbox, "_confirm_200000").check().run()
widget(at.text_area, "_draft_full_context_discover").set_value("Test A1 discovery prompt").run()
widget(at.text_area, "_draft_full_context_generate").set_value("Test A1 generation prompt").run()
widget(at.button, "_discover").click().run()
assert at.session_state.discovered == roles
widget(at.multiselect, "_sections").set_value([3]).run()
assert any("Locked" in w.value for w in at.warning)
widget(at.multiselect, "_sections").set_value([2]).run()
widget(at.text_input, "_C1_name").set_value("Receive packages").run()
widget(at.text_input, "_new_name_0").set_value("Report")
widget(at.text_area, "_new_desc_0").set_value("Report status")
next(w for w in at.button if "FormSubmitter" in str(w.key)).click().run()
widget(at.text_input, "_U1_name").set_value("receive packages").run()
assert at.warning and not any((w.key or "").endswith("_generate") for w in at.button)
widget(at.text_input, "_U1_name").set_value("Report").run()
widget(at.button, "_generate").click().run()
assert not at.exception, at.exception
result = at.session_state.full_draft[1]
assert result["roles"] == roles and result["selected"] == ["C1", "U1"]
assert result["functions"]["C1"]["refs"] == []
assert result["functions"]["U1"]["origin"] == "user"
assert at.session_state.full_step == 3 and not any(w.key.endswith("_sections") and "_word_" not in w.key for w in at.multiselect)
at.chat_input[0].set_value("Check").run()
assert at.session_state.chat_checked
at.button(key="full_back_scope").click().run()
assert widget(at.text_input, "_C1_name").value == "Receive packages"
assert widget(at.multiselect, "_sections").value == [2]
at.session_state.fail = True
widget(at.button, "_generate").click().run()
assert at.error and at.session_state.full_edit_session["draft"]["roles"] == roles
widget(at.button, "_resume").click().run()
assert "Saved output" in at.session_state.full_edit_session["draft"]["markdown"] and at.get("html")
at.button(key="full_back_scope").click().run()
at.session_state.project_graph_result = {"signature": "same", "nodes": [{"id": "x", "name": "Other"}]}
widget(at.checkbox, "_advanced").check().run()
widget(at.checkbox, "_use_graph").check().run()
assert at.selectbox[-1].value is None
assert not any((w.key or "").endswith("_generate") for w in at.button)
at.button(key="full_nav_1").click().run()
at.selectbox[0].set_value("mixed").run()
assert not at.exception and not any("Saved output" in w.value for w in at.text_area)
small = AppTest.from_string(APP.replace("ui.render_full_context(cfg)", "ui.render_full_context(cfg, server_window=32768)"),
                            default_timeout=30).run()
assert widget(small.number_input, "_window").value == 32768
widget(small.number_input, "_window").set_value(200000).run()
assert small.error
# The ordinary path uses real Markdown, validation and Word mapping. No live model.
from mint.config import Settings
from mint.document_window import load_window, save_window
from mint.ui.theme import document_preview_html, document_changes_html

preview = document_preview_html("# Title\n\n| A | B |\n| --- | --- |\n| **X** | <img src='tracker'> |")
assert "<table>" in preview and "<strong>X</strong>" in preview and "<img" not in preview
assert "&lt;script&gt;" in document_preview_html("| invalid\n<script>alert('x')</script>")
# Local exact patch, cell-level context, and safe fallbacks use the same Word grammar.
def shown(before, old, new):
    after = before.replace(old, new, 1)
    return document_changes_html(before, after, [{"old": old, "new": new}])

assert "<del>must</del><ins>may</ins>" in shown("A must work.", "must", "may")
assert "<ins> new</ins>" in shown("old", "old", "old new")
assert "<del>old</del>" in shown("old", "old", "")
table = "# Fields\n\n| Field | Required |\n| --- | --- |\n| ID | Yes |\n| Name | Yes |\n"
cell_diff = shown(table, "| ID | Yes |", "| ID | Conditional |")
assert "<table>" in cell_diff and "<td>ID</td><td><del>Yes</del><ins>Conditional</ins></td>" in cell_diff
assert "<td>Name</td><td>Yes</td>" in cell_diff
added = shown(table, "| Name | Yes |", "| Name | Yes |\n| Status | No |")
assert "<td><ins>Status</ins></td><td><ins>No</ins></td>" in added
removed = shown(table, "| Name | Yes |\n", "")
assert "<td><del>Name</del></td>" in removed
ambiguous = table.replace("| Name |", "| ID |")
assert shown(ambiguous, "| ID | Yes |", "| ID | No |").count("<table>") == 2
assert shown(table, "Required", "Condition").count("<table>") == 2
unsafe = shown(table, "| ID | Yes |", "| ID | <img src='x'> |")
assert "<img" not in unsafe and "&lt;" in unsafe
assert "<del>" in shown("| invalid\n<script>x</script>", "x", "y")
assert "<table>" not in shown(table, "| ID | Yes |", "| ID | Yes | Extra |")
# Exact patches remain visible for formatting-only edits.
assert "<ins> " in shown(table, "| ID | Yes |", "| ID  | Yes |") or "<del>" in shown(table, "| ID | Yes |", "| ID  | Yes |")

with TemporaryDirectory() as home, patch("mint.document_window.Path.home", return_value=Path(home)):
    cfg = Settings(llm_url="https://demo.invalid/v1", llm_model="demo", llm_api_key="unused")
    assert load_window(cfg) is None
    window_app = APP.replace('llm_model="test"', 'llm_model="demo", llm_url="https://demo.invalid/v1"')
    profile = AppTest.from_string(window_app, default_timeout=30).run()
    assert widget(profile.button, "_save").disabled
    widget(profile.checkbox, "_confirm_200000").check().run()
    assert load_window(cfg) is None
    widget(profile.button, "_save").click().run()
    assert load_window(cfg) == 200000
    assert load_window(replace(cfg, llm_url="https://other.invalid/v1")) is None
    assert load_window(replace(cfg, llm_model="other")) is None
    path, = Path(home).glob(".mint/document-limits/*.json")
    assert json.loads(path.read_text()) == {"window": 200000} and "demo" not in path.name
    later = AppTest.from_string(window_app, default_timeout=30).run()
    assert not any("_confirm_" in str(w.key) for w in later.checkbox)
    capped = AppTest.from_string(window_app.replace("ui.render_full_context(cfg)",
                                 "ui.render_full_context(cfg, server_window=32000)"), default_timeout=30).run()
    assert widget(capped.number_input, "_window").value == 32000
    widget(capped.number_input, "_window").set_value(200000).run()
    assert capped.error
    widget(later.button, "_forget").click().run()
    assert load_window(cfg) is None and not path.exists()
    save_window(cfg, 32768)
    path.write_text('{"window":true}')
    assert load_window(cfg) is None

WORKSPACE = r"""
from mint.config import Settings
from mint.ui.draft_full_context_ui import render_full_context
render_full_context(Settings(llm_model="test", kb_dir="."), server_window=200000)
"""
doc = Document()
doc.add_heading("Functions", 1)
doc.add_paragraph("[Describe functions.]")
doc.add_heading("Protected", 1)
doc.add_paragraph("Fixed text.")
stream = io.BytesIO()
doc.save(stream)
with TemporaryDirectory() as root:
    from mint.kb import source_path
    source = source_path(Settings(kb_dir=root), "source.md")
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("Accept a request only within working hours.", encoding="utf-8")
    script = WORKSPACE.replace('kb_dir="."', 'kb_dir=' + repr(root))
    edit = json.dumps({"message": "Clarify.", "edits": [{"old": "Accept a request.",
                       "new": "Accept a request only within working hours."}]})
    combined = edit.replace("only within working hours", "only within working hours on weekdays")
    answer = "Answer without edits."
    second = json.dumps({"message": "Second edit.", "edits": [
        {"old": "Accept a request only within working hours on weekdays.",
         "new": "Accept a request only within working hours on weekdays, as specified."}]})
    with patch("mint.ui.draft_full_context_ui.list_kb_documents", return_value=(["source.md"], 1)), \
            patch("mint.draft_full_context.document_to_markdown", return_value="# Functions"), \
            patch("mint.draft_full_context.ask_llm", side_effect=["# Functions\nAccept a request.", edit, edit, "❌ [ТАЙМАУТ MINT]: private", "| A | B |\n|---|---|\n| 1 | 2 |", combined, answer, second]) as ask:
        at = AppTest.from_string(script, default_timeout=30).run()
        assert widget(at.button, "_prepare").disabled
        sources(["source.md"])
        at.selectbox[0].set_value("need").run()
        at.get("file_uploader")[0].upload("test.docx", stream.getvalue()).run()
        widget(at.button, "_prepare").click().run()
        assert widget(at.button, "_direct_generate").disabled
        assert not any((w.key or "").endswith("_discover") for w in at.button)
        assert len([w for w in at.checkbox if w.key.endswith("_include")]) == 1
        widget(at.text_input, "_direct_target").set_value("Target").run()
        widget(at.checkbox, "_include").check().run()
        widget(at.button, "_direct_generate").click().run()
        assert at.session_state.full_step == 3 and ask.call_count == 1
        assert not at.get("file_uploader") and not at.text_input and not at.dataframe
        assert len(at.chat_input) == 1 and at.get("html")
        assert widget(at.radio, "_chat_mode").value == "dialog"
        widget(at.radio, "_chat_mode").set_value("edit").run()
        word_sections = widget(at.multiselect, "_sections")
        chosen = word_sections.value
        word_sections.set_value([]).run()
        assert widget(at.button, "_build").disabled
        assert at.warning
        word_sections = widget(at.multiselect, "_sections")
        word_sections.set_value(chosen).run()
        assert not widget(at.button, "_build").disabled
        widget(at.button, "_build").click().run()
        old = at.session_state.full_word_result
        assert "Accept a request." in [p.text for p in Document(io.BytesIO(old[1])).paragraphs]
        at.chat_input[0].set_value("Clarify").run()
        assert widget(at.selectbox, "_read_section").value == 0
        assert any("mint-edit-diff" in str(h.proto) and "<ins>" in str(h.proto) for h in at.get("html"))
        assert at.session_state.full_edit_session["draft"]["markdown"].endswith("Accept a request.")
        widget(at.button, "_reject").click().run()
        assert at.session_state.full_edit_session["draft"]["markdown"].endswith("Accept a request.")
        at.chat_input[0].set_value("Clarify").run()
        sent = json.loads(ask.call_args.kwargs["history"][0]["content"])
        assert ask.call_args.args[1] == "Clarify" and "previous_turn" not in sent
        assert sent["history_statuses"][0]["status"] == "rejected"
        assert ask.call_args.kwargs["history"][1] == {"role": "assistant", "content": "Clarify."}

        assert widget(at.button, "_accept") and widget(at.button, "_reject")
        widget(at.radio, "_chat_mode").set_value("dialog").run()
        widget(at.checkbox, "_chat_capture").check().run()
        widget(at.text_area, "_draft_document_dialog").set_value("Test analytical dialogue").run()
        at.chat_input[0].set_value("Include weekdays").run()
        assert at.error and at.session_state.full_edit_session["proposal"]["edits"] == json.loads(edit)["edits"]
        assert "private" not in at.error[0].value
        widget(at.button, "_retry").click().run()
        assert not at.error and not at.chat_input[0].value
        assert ask.call_args.args[1] == "Include weekdays"
        assert ask.call_args.args[0] == "Test analytical dialogue"
        trace = at.session_state.full_edit_session["chat_trace"]
        assert trace["mode"] == "dialog" and trace["mint"]["proposal_count"] == 0
        assert trace["logical_requests"][0]["history"] == ask.call_args.kwargs["history"]
        assert trace["mint"]["shown_answer"].startswith("| A | B |")
        assert any("<table>" in str(h.proto) for h in at.get("html"))
        widget(at.checkbox, "_chat_capture").uncheck().run()
        assert at.session_state.full_edit_session["chat_trace"] is None
        widget(at.button, "_draft_document_dialog_reset").click().run()
        widget(at.toggle, "_wide_chat").set_value(True).run()
        assert len(at.chat_message) == 6
        widget(at.toggle, "_wide_chat").set_value(False).run()
        assert at.session_state.full_edit_session["history"][-1]["status"] == "answered"
        assert at.session_state.full_edit_session["proposal"]["edits"] == json.loads(edit)["edits"]
        assert widget(at.button, "_accept")
        widget(at.radio, "_chat_mode").set_value("edit").run()
        at.chat_input[0].set_value("Include weekdays").run()
        sent = json.loads(ask.call_args.kwargs["history"][0]["content"])
        assert sent["previous_turn"] == dict(json.loads(edit), instruction="Clarify")
        assert ask.call_args.args[1] == "Include weekdays"
        assert sent["draft"].endswith("Accept a request.")
        assert [h["status"] for h in sent["history_statuses"]] == ["rejected", "pending", "answered"]
        assert [m["role"] for m in ask.call_args.kwargs["history"]] == ["user", "assistant"] * 3
        widget(at.button, "_accept").click().run()
        assert [h["status"] for h in at.session_state.full_edit_session["history"]] == [
            "rejected", "superseded", "answered", "applied"]
        assert not any((w.key or "").endswith("_download") for w in at.get("download_button"))
        assert not widget(at.button, "_build").disabled
        at.button(key="full_back_scope").click().run()
        assert widget(at.text_input, "_direct_target").value == "Target" and widget(at.checkbox, "_include").value
        at.button(key="full_nav_1").click().run()
        assert at.selectbox[0].value == "need" and at.multiselect(key="full_sources").value == ["source.md"]
        widget(at.button, "_prepare").click().run()
        widget(at.button, "_direct_resume").click().run()
        widget(at.button, "_build").click().run()
        exported = Document(io.BytesIO(at.session_state.full_word_result[1]))
        assert [p.text for p in exported.paragraphs] == [
            "Functions", "Accept a request only within working hours on weekdays.", "Protected", "Fixed text."]
        widget(at.radio, "_chat_mode").set_value("dialog").run()
        at.chat_input[0].set_value("What did we change?").run()
        sent = json.loads(ask.call_args.kwargs["history"][0]["content"])
        assert sent["history_statuses"][-1]["status"] == "applied" and "previous_turn" not in sent
        assert sent["draft"].endswith("on weekdays.")
        widget(at.radio, "_chat_mode").set_value("edit").run()
        at.chat_input[0].set_value("Add a reference phrase").run()
        sent = json.loads(ask.call_args.kwargs["history"][0]["content"])
        assert ask.call_args.kwargs["history"][-2] == {"role": "user", "content": "What did we change?"}
        assert sent["history_statuses"][-1]["status"] == "answered"
        widget(at.button, "_accept").click().run()
        assert at.session_state.full_edit_session["draft"]["markdown"].endswith("as specified.")
        widget(at.button, "_undo").click().run()
        assert at.session_state.full_edit_session["draft"]["markdown"].endswith("on weekdays.")
        widget(at.button, "_undo").click().run()
        assert at.session_state.full_edit_session["draft"]["markdown"].endswith("Accept a request.")
        assert sum(h["status"] == "undone" for h in at.session_state.full_edit_session["history"]) == 2
        widget(at.toggle, "_review_rows").set_value(True).run()
        assert at.dataframe and not at.exception and ask.call_count == 8
        assert not any("Accept a request." in str(h.proto) and "mint-paper" in str(h.proto) for h in at.get("html"))
        from mint.draft_working_rows import working_rows
        row = working_rows(at.session_state.full_edit_session["draft"]["markdown"])[0]
        widget(at.selectbox, "_row_choice_None_False").set_value(row["id"]).run()
        widget(at.selectbox, "_row_status_" + row["id"]).set_value("accepted").run()
        widget(at.button, "_row_save_" + row["id"]).click().run()
        assert not at.exception and ask.call_count == 8
        assert at.session_state.full_edit_session["draft"]["working_review"]["decisions"] == {row["id"]: "accepted"}
        widget(at.checkbox, "_row_pending").check().run()
        assert not at.dataframe and not at.exception
        # Local conversation restore is opt-in, carries history only, and makes no model call.
        from mint.draft_full_edit import pack_discussion
        saved = at.session_state.full_edit_session
        assert "discussion" not in saved["draft"] and "chat_trace" not in saved["draft"]
        archive = pack_discussion(saved["draft"], saved["history"])
        report = {**saved["draft"], "discussion": archive}
        widget(at.checkbox, "_save_discussion").check().run()
        assert not at.exception and ask.call_count == 8
        at.button(key="full_back_scope").click().run()
        assert widget(at.checkbox, "_restore_discussion").value is False
        widget(at.checkbox, "_restore_discussion").check().run()
        widget(at.get("file_uploader"), "_draft_import").upload("saved.json", json.dumps(report).encode()).run()
        assert at.session_state.full_step == 3 and not at.exception
        restored = at.session_state.full_edit_session
        assert len(restored["history"]) == len(archive["history"]) and restored["history"][-1]["status"] == "undone"
        assert restored["proposal"] is None and not restored["undo_stack"] and restored["chat_trace"] is None
        assert "discussion" not in restored["draft"] and ask.call_count == 8
# Structural preflight disables export before attempting to write a package.
preflight_app = r"""
import streamlit as st
from mint.i18n import set_lang
from mint.ui.draft_full_word_ui import render_word_export
set_lang("ru")
sections = [{"index": 1, "title": "Functions", "status": "empty"},
            {"index": 2, "title": "Metrics", "status": "empty"}]
markdown = "# Functions\n### Empty\n# Metrics\nMetric text."
render_word_export(None, b"", {"sections": sections}, {},
                   {"markdown": markdown, "selected_sections": sections},
                   "preflight", options_slot=st.container())
"""
preflight = AppTest.from_string(preflight_app, default_timeout=30).run()
assert not preflight.exception and widget(preflight.button, "_build").disabled
assert any("Functions" in w.value and "Markdown" in w.value for w in preflight.warning)
widget(preflight.multiselect, "_sections").set_value([2]).run()
assert not preflight.exception and not widget(preflight.button, "_build").disabled
assert any("Functions" in w.value for w in preflight.warning)

# Bounded model context retains complete recent turns without changing the UI history.
from mint.draft_full_edit import discussion_context, MAX_DISCUSSION_TURNS, MAX_DISCUSSION_CHARS
sample = [{"instruction": str(i), "message": "Reply", "status": "answered",
           "base_sha256": "a" * 64, "row_id": None} for i in range(30)]
assert discussion_context(sample) == sample[-MAX_DISCUSSION_TURNS:]
large = [dict(sample[0], message="x" * MAX_DISCUSSION_CHARS), sample[-1]]
assert discussion_context(large) == [sample[-1]] and len(large) == 2
print("Document steps passed")
