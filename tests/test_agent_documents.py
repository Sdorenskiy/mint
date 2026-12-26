"""Synthetic document workspace, local prompt profiles and full revision lifecycle."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.agent_artifact import ArtifactError, ArtifactResult, ArtifactWorkspace
from mint.agent_backend import AgentResult, AgentUsage
from mint.agent_documents import DocumentInput, DocumentVersions, document_prompt, followup_inputs, followup_prompt, make_workspace
from mint.prompt_library import PromptLibrary, PromptProfile
from mint import opencode_wiki as wiki, opencode_cli as cli
from test_agent_artifact import docx_bytes


class DocumentsTests(unittest.TestCase):
    def test_prompt_and_bytes_originals_not_indexed(self):
        data = docx_bytes()
        inputs = (DocumentInput("template", "A.docx", data),
                  DocumentInput("basis", "../B.pdf", b"PDF synthetic"),
                  DocumentInput("basis", "B.pdf", b"other"))
        ws = make_workspace(inputs, output=True)
        self.addCleanup(ws.close)
        prompt = document_prompt("  Instruction {{literal}}\n", "[Task]\n  ", inputs, ws, lang="en")
        self.assertTrue(prompt.startswith("  Instruction {{literal}}\n\n\n[Task]\n  "))
        self.assertFalse(list(ws.root.iterdir()))
        self.assertIn(str(ws.path), prompt)
        ws.claim()
        self.assertEqual((ws.root / "input-1.docx").read_bytes(), data)
        self.assertEqual((ws.root / "input-2.pdf").read_bytes(), b"PDF synthetic")
        self.assertEqual((ws.root / "input-3.pdf").read_bytes(), b"other")
        (ws.root / "input-1.docx").write_bytes(b"agent changes its own copy")
        self.assertEqual(inputs[0].data, data)
        self.assertFalse(ws.path.exists())
        self.assertTrue(ws.close())
        self.assertFalse(ws.root.exists())
        with self.assertRaises(ArtifactError):
            ArtifactWorkspace("docx", inputs=[("../outside.docx", data)])

    def test_no_attachments_and_explicit_chat_contract(self):
        ws = make_workspace((), output=True)
        self.addCleanup(ws.close)
        prompt = document_prompt("", "Create", (), ws, lang="en")
        self.assertTrue(prompt.startswith("Create\n\nOutput mode:"))
        self.assertNotIn("Local user attachments", prompt)
        inp = (DocumentInput("current", "current.docx", docx_bytes()),)
        chat = make_workspace(inp, output=False)
        self.addCleanup(chat.close)
        prompt = document_prompt("I", "Q", inp, chat, lang="en")
        self.assertIn("Answer the follow-up in chat", prompt)
        self.assertNotIn("Word (.docx)", prompt)
        self.assertIsNone(chat.path)

    def test_versions_auto_current_rollback_and_exact_edit_input(self):
        versions = DocumentVersions()
        def result(data, status="ready"):
            return ArtifactResult("docx", status, data, "text")
        versions.offer(result(b"first"), base=None)
        versions.offer(result(b"second"), base=0)
        self.assertEqual(versions.current_input()[0].data, b"second")
        with self.assertRaises(ValueError):
            versions.offer(result(b"stale"), base=0)
        with self.assertRaises(ValueError):
            versions.offer(result(b"broken", "invalid_format"), base=1)
        self.assertEqual(versions.current, 1)
        versions.restore(0)
        versions.offer(result(b"third"), base=0)
        self.assertEqual(versions.bases, [None, 0, 0])
        self.assertEqual(versions.current_input()[0].data, b"third")
        versions.restore(1)
        self.assertEqual(versions.current_input()[0].data, b"second")
        with self.assertRaises(ValueError):
            versions.restore(3)
        self.assertEqual([v.data for v in versions.items], [b"first", b"second", b"third"])

    def test_continuation_and_restart_exact_context(self):
        versions = DocumentVersions()
        versions.offer(ArtifactResult("docx", "ready", docx_bytes(), "text"), base=None)
        original = "ORIGINAL TASK\n" * 300
        files = followup_inputs((), original, versions)
        self.assertEqual(files[0].role, "assignment")
        self.assertEqual(files[0].data.decode(), original)
        for editing in (False, True):
            ws = make_workspace(files, output=editing)
            self.addCleanup(ws.close)
            for continuing in (True, False):
                prompt = followup_prompt("ORIGINAL INSTRUCTION", "New question", files, ws,
                                         lang="en", continuing=continuing, editing=editing,
                                         mode_instruction="CUSTOM ACTION")
                self.assertEqual("ORIGINAL INSTRUCTION" in prompt, not continuing)
                self.assertNotIn(original, prompt)
                self.assertIn("CUSTOM ACTION", prompt)
                self.assertIn('"role": "assignment"', prompt)
                self.assertIn('"role": "current"', prompt)
                self.assertIn("current action takes priority", prompt)
                self.assertEqual("Do not modify the document" in prompt, not editing)
                self.assertEqual("Word (.docx)" in prompt, editing)
            ws.claim()
            self.assertEqual((ws.root / "input-1.txt").read_bytes(), original.encode())
            self.assertEqual((ws.root / "input-2.docx").read_bytes(), versions.items[0].data)
            self.assertTrue(ws.close())

    def test_worker_input_only_uses_same_session_and_no_empty_answer(self):
        data = docx_bytes()
        inputs = (DocumentInput("basis", "example.txt", b"original"),)
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}):
            first = make_workspace(inputs, output=True)
            chat = make_workspace(inputs + (DocumentInput("current", "doc.docx", data),), output=False)
            self.addCleanup(first.close)
            self.addCleanup(chat.close)
            def run(prompt, **kwargs):
                if kwargs["session_id"] is None:
                    self.assertEqual((first.root / "input-1.txt").read_bytes(), b"original")
                    self.assertTrue(kwargs["allow_empty_text"])
                    first.path.write_bytes(data)
                    return AgentResult("", AgentUsage(1, 1, 0, 0, 0), 1, "ses_document")
                self.assertEqual(kwargs["session_id"], "ses_document")
                self.assertNotIn("allow_empty_text", kwargs)
                self.assertEqual((chat.root / "input-2.docx").read_bytes(), data)
                return AgentResult("Clarification", AgentUsage(1, 1, 0, 0, 0), 1, "ses_document")
            with patch.object(cli.OpenCodeCliBackend, "run", side_effect=run) as agent:
                a = wiki.WikiJob("first", approved=True, artifact_workspace=first)
                a._thread.join(5)
                self.assertEqual(a.snapshot().artifact.data, data)
                b = wiki.WikiJob("chat", approved=True, previous=a, artifact_workspace=chat)
                b._thread.join(5)
                s = b.snapshot()
                self.assertEqual(s.status, "DONE")
                self.assertIsNone(s.artifact)
                self.assertTrue(s.input_cleanup_ok)
                self.assertFalse(chat.root.exists())
                self.assertNotIn(str(chat.root), wiki.export_diagnostics(s))
                self.assertEqual(agent.call_count, 2)

    def test_prompt_library_exact_explicit_save_update_export_and_corruption(self):
        profile = PromptProfile("Synthetic", "  I\n{{keep}} ", "\n[Q]\r\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "private"
            library = PromptLibrary(root)
            self.assertEqual(library.list(), ({}, 0))
            self.assertFalse(root.exists())
            ident = library.save(profile)
            self.assertEqual(PromptLibrary(root).list(), ({ident: profile}, 0))
            self.assertEqual(PromptProfile.decode(profile.encode()), profile)
            changed = PromptProfile("Changed", "I2", "Q2")
            library.save(changed, identifier=ident, expected=profile)
            with self.assertRaises(ValueError):
                library.save(profile, identifier=ident, expected=profile)
            self.assertEqual(library.list()[0][ident], changed)
            if os.name == "posix":
                self.assertEqual((root / (ident + ".json")).stat().st_mode & 0o777, 0o600)
            (root / "broken.json").write_text("not JSON")
            self.assertEqual(library.list()[1], 1)
            library.delete(ident, expected=changed)
            self.assertEqual(library.list(), ({}, 1))
            for invalid in (b"[]", b'{"version":true,"name":"x","instruction":"x","task":"q"}'):
                with self.assertRaises(ValueError):
                    PromptProfile.decode(invalid)

    def test_workspace_error_feedback_without_private_details(self):
        import errno
        try:
            from mint.ui import opencode_artifact_ui as ui
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        from mint.i18n import use_lang
        for exc, reason in [(OSError(errno.ENOSPC, "private path"), "Недостаточно места"),
                            (PermissionError(errno.EACCES, "private path"), "Нет прав записи"),
                            (ValueError("invalid_input"), "Приложение пустое"),
                            (ArtifactError("unsafe_path"), "безопасно подготовить"),
                            (RuntimeError("private path"), "Не удалось подготовить приложения")]:
            with patch.object(ui, "st") as st, use_lang("ru"):
                ui.show_workspace_error(exc)
                message = st.error.call_args.args[0]
                self.assertIn(reason, message)
                self.assertNotIn("private path", message)

    def test_streamlit_no_template_chat_and_edit_with_rollback(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        data = docx_bytes()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": tmp}), \
                patch("mint.prompt_library.library_path", return_value=Path(tmp)/"profiles"), \
                patch.object(cli.OpenCodeCliBackend, "run") as agent:
            no_cli = patch("mint.opencode_inventory.cli_executable", side_effect=cli.CliError("CLI_NOT_FOUND"))
            no_cli.start()
            self.addCleanup(no_cli.stop)
            at = AppTest.from_string(
                "from mint.i18n import set_lang\nset_lang('ru')\n"
                "from mint.ui.opencode_document_ui import render_agent_documents\nrender_agent_documents()")
            at.run()
            self.assertFalse(at.exception)
            at.radio(key="draft_executor").set_value("opencode").run()
            self.assertFalse(at.exception)
            self.assertIn("документы-основания", at.text_area(key="ocd_instruction_ru").value)
            at.text_area(key="ocd_instruction_ru").set_value("Exact I").run()
            at.text_area(key="ocd_task").set_value("Exact Q").run()
            at.radio(key="draft_executor").set_value("mint").run()
            at.radio(key="draft_executor").set_value("opencode").run()
            self.assertFalse(at.exception)
            self.assertEqual(at.text_area(key="ocd_task").value, "Exact Q")
            self.assertEqual(at.text_area(key="ocd_instruction_ru").value, "Exact I")
            at.text_input(key="ocd_library_ru_profile_name").set_value("Synthetic prompt").run()
            at.button(key="ocd_library_ru_profile_new").click().run()
            self.assertFalse(at.exception)
            self.assertEqual(len(PromptLibrary(Path(tmp)/"profiles").list()[0]), 1)

            def submit(expect_file):
                ws = at.session_state["ocd_workspace"]
                def run(prompt, **kwargs):
                    if expect_file:
                        ws.path.write_bytes(data)
                    return AgentResult("Done", AgentUsage(1, 1, 0, 0, 0), 1, "ses_document")
                agent.side_effect = run
                expected = next(t.value for t in at.text if (str(ws.path) in t.value if expect_file else "Ответь на уточнение в чате" in t.value))
                at.checkbox(key="ocd_approved").check().run()
                at.button(key="ocd_start").click().run()
                at.session_state["ocd_job"]._thread.join(5)
                at.run()
                self.assertFalse(at.exception)
                self.assertEqual(bool(agent.call_args.kwargs.get("allow_empty_text")), expect_file)
                self.assertEqual(agent.call_args.args[0], expected)

            submit(True)
            self.assertTrue(agent.call_args.args[0].startswith("Exact I\n\nExact Q"))
            self.assertEqual(at.session_state["ocd_versions"].current, 0)
            self.assertTrue(any(b.key == "ocd_current_download" for b in at.get("download_button")))
            self.assertTrue(any(b.key == "ocd_latest_download" for b in at.get("download_button")))
            self.assertFalse(any(b.key == "ocd_chat_download" for b in at.get("download_button")))
            at.button(key="ocd_current_open").click().run()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["ocd_preview_version"], 0)
            self.assertTrue(any(b.key == "ocd_preview_download" for b in at.get("download_button")))
            self.assertEqual(agent.call_count, 1)
            at.button(key="ocd_close_preview").click().run()
            self.assertFalse(at.exception)
            self.assertNotIn("ocd_preview_version", at.session_state)
            at.text_area(key="ocd_followup").set_value("Explain").run()
            submit(False)
            self.assertEqual(agent.call_args.kwargs["session_id"], "ses_document")
            self.assertNotIn("Exact I", agent.call_args.args[0])
            self.assertNotIn("Exact Q", agent.call_args.args[0])
            self.assertEqual(len(at.session_state["ocd_versions"].items), 1)
            at.radio(key="ocd_action").set_value("edit").run()
            at.text_area(key="ocd_followup").set_value("Revise").run()
            submit(True)
            self.assertNotIn("Exact I", agent.call_args.args[0])
            self.assertNotIn("Exact Q", agent.call_args.args[0])
            self.assertEqual(at.session_state["ocd_versions"].current, 1)
            self.assertTrue(any(b.key == "ocd_turn_0_download" for b in at.get("download_button")))
            self.assertTrue(any(b.key == "ocd_latest_download" for b in at.get("download_button")))
            at.button(key="ocd_turn_0_open").click().run()
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["ocd_preview_version"], 0)
            self.assertEqual(at.session_state["ocd_versions"].current, 1)
            at.button(key="ocd_close_preview").click().run()
            at.button(key="ocd_restore_0").click().run()
            self.assertEqual(at.session_state["ocd_versions"].current, 0)
            prior_job = at.session_state["ocd_job"]
            at.button(key="ocd_new").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["ocd_job"], prior_job)
            at.button(key="ocd_new_cancel").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["ocd_job"], prior_job)
            self.assertEqual(at.session_state["ocd_versions"].current, 0)
            self.assertEqual(len(at.session_state["ocd_versions"].items), 2)
            self.assertTrue(any(b.key == "ocd_current_download" for b in at.get("download_button")))
            at.button(key="ocd_new").click().run()
            at.button(key="ocd_new_confirm").click().run()
            self.assertFalse(at.exception)
            self.assertNotIn("ocd_job", at.session_state)
            self.assertEqual(agent.call_count, 3)


if __name__ == "__main__":
    unittest.main()
