"""Exercise the full-context UI with real Streamlit widgets and a fake gateway."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from streamlit.testing.v1 import AppTest
    from streamlit.testing.v1.element_tree import FileUploader
except ImportError:
    print("Skip UI test: Streamlit with file upload simulation required")
    sys.exit(0)

APP = r"""
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
import streamlit as st
from mint.ui import draft_full_context_ui as ui

cfg = SimpleNamespace(kb_path=Path("."), llm_model="test", llm_context_tokens=200000,
                      llm_context_known=True, max_tokens=8000, chars_per_token=2)
def prepare(cfg, sources, template):
    return {"markdown": dict.fromkeys(sources, "data"), "revisions": dict.fromkeys(sources, "rev"),
            "sections": [{"index": 2, "title": "Scope", "status": "instruction"},
                         {"index": 3, "title": "Locked", "status": "fixed_content"}]}

def discover(cfg, prepared, roles, current):
    st.session_state.discovered = roles
    return {"context": dict(current, target="Example"),
            "functions": {"C1": {"name": "Receive", "description": "Receive data", "refs": ["D1"]}}}

def generate(cfg, prepared, roles, catalogue, context, selected, sections, **kwargs):
    if st.session_state.get("fail"):
        raise ui.DraftError("timeout")
    return {"roles": roles, "functions": catalogue["functions"], "selected": selected,
            "markdown": "# Scope\nSaved output", "selected_sections": prepared["sections"]}

with patch.multiple(ui, list_kb_documents=lambda cfg: (["FT", "AR"], None),
                    prepare_full_context=prepare, propose_full_context=discover,
                    generate_full_context=generate,
                    render_project_graph=lambda *args: None, graph_signature=lambda *args: "same",
                    neo4j_catalog_ui_enabled=lambda: False):
    ui.render_full_context(cfg)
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
assert len(at.get("file_uploader")) == 0 and at.session_state.full_step == 2
at.button(key="full_nav_1").click().run()
assert [w.value for w in at.selectbox] == ["architecture", "need"]
widget(at.button, "_prepare").click().run()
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
at.button(key="full_back_scope").click().run()
assert widget(at.text_input, "_C1_name").value == "Receive packages"
assert widget(at.multiselect, "_sections").value == [2]
at.session_state.fail = True
widget(at.button, "_generate").click().run()
assert at.error and at.session_state.full_edit_session["draft"]["roles"] == roles
widget(at.button, "_resume").click().run()
assert any("Saved output" in w.value for w in at.text_area)
at.button(key="full_nav_2").click().run()
at.session_state.project_graph_result = {"signature": "same", "nodes": [{"id": "x", "name": "Other"}]}
widget(at.checkbox, "_advanced").check().run()
widget(at.checkbox, "_use_graph").check().run()
assert at.selectbox[-1].value is None
assert not any((w.key or "").endswith("_generate") for w in at.button)
at.button(key="full_nav_1").click().run()
at.selectbox[0].set_value("mixed").run()
assert not at.exception and not any("Saved output" in w.value for w in at.text_area)
print("Document steps passed")
