"""Synthetic local artifact regressions; no actual agent or corporate data."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.agent_artifact import ArtifactError, ArtifactWorkspace, artifact_text
from mint.agent_backend import AgentResult, AgentUsage
from mint import opencode_wiki as wiki, opencode_cli as cli
from mint.source_verification import Verification


def docx_bytes():
    from docx import Document
    doc = Document()
    doc.add_heading("Synthetic heading", 1)
    doc.add_paragraph("Source fixture.md: «exact synthetic quotation text»")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "First column"
    table.cell(0, 1).text = "Last column"
    doc.sections[0].header.paragraphs[0].text = "Header"
    doc.sections[0].footer.paragraphs[0].text = "Footer"
    result = io.BytesIO()
    doc.save(result)
    return result.getvalue()


def rewrite_docx(data, change, extra=()):
    result = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as original, zipfile.ZipFile(result, "w") as modified:
        for entry in original.infolist():
            modified.writestr(entry, change(entry.filename, original.read(entry)))
        for name, body in extra:
            modified.writestr(name, body)
    return result.getvalue()


class ArtifactTests(unittest.TestCase):
    def workspace(self, kind="md"):
        ws = ArtifactWorkspace(kind)
        self.addCleanup(ws.close)
        return ws

    def test_full_markdown_immutable_unique_and_cleanup(self):
        first, second = self.workspace(), self.workspace()
        self.assertNotEqual(first.path, second.path)
        if os.name == "posix":
            self.assertEqual(first.root.stat().st_mode & 0o777, 0o700)
        first.claim()
        second.claim()
        data = ("# Synthetic\n\n" + "Long result — текст.\n" * 20000 + "FINAL").encode()
        first.path.write_bytes(data)
        second.path.write_text("other", encoding="utf-8")
        result = first.collect()
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.data, data)
        self.assertEqual(result.text, data.decode())
        self.assertEqual(len(result.digest), 64)
        first.path.write_text("new content", encoding="utf-8")
        self.assertTrue(first.close())
        self.assertFalse(first.root.exists())
        self.assertEqual(result.data, data)
        self.assertEqual(second.collect().text, "other")
        with self.assertRaises(ArtifactError):
            first.claim()
        with self.assertRaises(ArtifactError):
            second.claim()

    def test_missing_wrong_name_empty_encoding_cancel_and_existing_file(self):
        ws = self.workspace()
        ws.claim()
        (ws.root / "other.md").write_text("not expected")
        self.assertEqual(ws.collect().status, "missing")
        for data, state in ((b"", "empty"), (b"  \n", "empty"), (b"\xff", "invalid_format"),
                            (b"\x00", "invalid_format"), (b"PK\x03\x04", "invalid_format")):
            ws.path.write_bytes(data)
            self.assertEqual(ws.collect().status, state)
        ws.path.write_text("result")
        cancel = Event()
        cancel.set()
        self.assertEqual(ws.collect(cancel).status, "cancelled")
        fresh = self.workspace()
        fresh.path.write_text("existing")
        with self.assertRaises(ArtifactError):
            fresh.claim()

    def test_reject_links_directories_and_replaced_workspace(self):
        ws = self.workspace()
        ws.claim()
        with tempfile.TemporaryDirectory() as tmp:
            secret = Path(tmp) / "synthetic-private"
            secret.write_text("do not read")
            # Hardlinks are available on the same volume on Linux and Windows.
            try:
                os.link(secret, ws.path)
            except OSError:
                pass
            else:
                self.assertEqual(ws.collect().status, "unsafe_path")
                ws.path.unlink()
            try:
                ws.path.symlink_to(secret)
            except OSError:
                pass
            else:
                self.assertEqual(ws.collect().status, "unsafe_path")
                ws.path.unlink()
            ws.path.mkdir()
            self.assertEqual(ws.collect().status, "unsafe_path")
            ws.path.rmdir()
            if os.name == "posix":
                original = ws.root.with_suffix(".original")
                ws.root.rename(original)
                try:
                    ws.root.symlink_to(tmp, target_is_directory=True)
                    self.assertEqual(ws.collect().status, "unsafe_path")
                    self.assertFalse(ws.close())
                    self.assertEqual(secret.read_text(), "do not read")
                finally:
                    ws.root.unlink()
                    original.rename(ws.root)
            self.assertEqual(secret.read_text(), "do not read")

    def test_fifo_is_not_opened(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("POSIX FIFO only")
        ws = self.workspace()
        ws.claim()
        os.mkfifo(ws.path)
        self.assertEqual(ws.collect().status, "unsafe_path")

    def test_structured_word_preview_escapes_markup_and_keeps_body_order(self):
        from docx import Document
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from mint.docx_preview import docx_preview_html
        doc = Document()
        doc.add_heading("Section 7.1 <script>alert(1)</script>", 1)
        run = doc.add_paragraph().add_run("Important & literal")
        run.bold = True
        run.italic = True
        doc.add_paragraph("First bullet", "List Bullet")
        doc.add_paragraph("Second bullet", "List Bullet")
        doc.add_paragraph("Numbered item", "List Number")
        table = doc.add_table(rows=1, cols=3)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "Merged cell"
        table.cell(0, 2).text = "Right column"
        paragraph = doc.add_paragraph("Text after table ")
        # An ordinary hyperlink may exist in the validated DOCX; its URL must
        # never become an active resource in the preview.
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        rel = doc.part.relate_to("https://example.invalid/secret", RT.HYPERLINK, is_external=True)
        link = OxmlElement("w:hyperlink")
        link.set(qn("r:id"), rel)
        r = OxmlElement("w:r")
        t = OxmlElement("w:t")
        t.text = "Link text"
        r.append(t)
        link.append(r)
        paragraph._p.append(link)
        buffer = io.BytesIO()
        doc.save(buffer)
        data = buffer.getvalue()
        artifact_text("docx", data)
        preview = docx_preview_html(data)
        self.assertIn("<h1>", preview)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", preview)
        self.assertNotIn("<script>", preview)
        self.assertIn("<em><strong>Important &amp; literal</strong></em>", preview)
        self.assertIn("<ul><li>First bullet</li><li>Second bullet</li></ul>", preview)
        self.assertIn("<ol><li>Numbered item</li></ol>", preview)
        self.assertIn('<td colspan="2">', preview)
        self.assertEqual(preview.count("Merged cell"), 1)
        self.assertLess(preview.index("Right column"), preview.index("Text after table"))
        self.assertIn("Link text", preview)
        self.assertNotIn("example.invalid", preview)
        self.assertNotIn("<a href", preview)
        self.assertNotIn("<img", preview)

    def test_docx_actual_bytes_and_text_including_tables_and_headers(self):
        ws = self.workspace("docx")
        ws.claim()
        data = docx_bytes()
        ws.path.write_bytes(data)
        res = ws.collect()
        self.assertEqual(res.status, "ready")
        self.assertEqual(res.data, data)
        for value in ("Synthetic heading", "exact synthetic quotation text", "First column",
                      "Last column", "Header", "Footer"):
            self.assertIn(value, res.text)
        self.assertTrue(ws.close())
        self.assertFalse(ws.path.exists())

    def test_bad_zip_active_content_and_external_resources(self):
        data = docx_bytes()
        def external(name, body):
            if name == "word/_rels/document.xml.rels":
                return body.replace(b"</Relationships>", b'<Relationship Id="rId999" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="https://example.invalid/image.png" TargetMode="External"/></Relationships>')
            return body
        def dtd(name, body):
            if name == "word/document.xml":
                return body.replace(b"<w:document", b'<!DOCTYPE w:document [<!ENTITY x "synthetic">]><w:document', 1)
            return body
        def field(name, body):
            if name == "word/document.xml":
                return body.replace(b"</w:body>", b'<w:p><w:r><w:instrText>DDE</w:instrText></w:r><w:r><w:instrText>AUTO synthetic</w:instrText></w:r></w:p></w:body>')
            return body
        for payload, expected in [
            (b"plain text", "invalid_format"),
            (rewrite_docx(data, lambda n, b: b, [("../outside", b"test")]), "unsafe_format"),
            (rewrite_docx(data, lambda n, b: b, [("word/vbaProject.bin", b"test")]), "unsafe_format"),
            (rewrite_docx(data, external), "unsafe_format"),
            (rewrite_docx(data, dtd), "unsafe_format"),
            (rewrite_docx(data, field), "unsafe_format"),
        ]:
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(ArtifactError, expected):
                    artifact_text("docx", payload)
        # A plain clickable citation link is permitted; not opened by MINT.
        def hyperlink(name, body):
            if name == "word/_rels/document.xml.rels":
                return body.replace(b"</Relationships>", b'<Relationship Id="rId999" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.invalid/citation" TargetMode="External"/></Relationships>')
            return body
        self.assertIn("Synthetic heading", artifact_text("docx", rewrite_docx(data, hyperlink)))

    def test_job_collects_full_artifact_and_verifies_it_not_summary(self):
        data = docx_bytes()
        ws = self.workspace("docx")
        result = AgentResult("Short notification only", AgentUsage(5, 1, 0, 0, 0), 12, "ses_fixture")
        def run(prompt, **kwargs):
            self.assertIn(str(ws.path), prompt)
            self.assertEqual(kwargs["cwd"], cwd)
            self.assertTrue(kwargs["allow_empty_text"])
            ws.path.write_bytes(data)
            return result
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
                patch.object(cli.OpenCodeCliBackend, "run", side_effect=run) as agent, \
                patch.object(wiki, "verify_answer", return_value=Verification("checked")) as verify:
            job = wiki.WikiJob("Create " + str(ws.path), approved=True, artifact_workspace=ws)
            job._thread.join(10)
            snap = job.snapshot()
            self.assertEqual(snap.status, "DONE")
            self.assertEqual(snap.artifact.data, data)
            self.assertTrue(snap.artifact.cleanup_ok)
            self.assertFalse(ws.root.exists())
            self.assertEqual(verify.call_args.args[0], snap.artifact.text)
            self.assertIn("Last column", verify.call_args.args[0])
            self.assertNotIn(result.text, verify.call_args.args[0])
            report = wiki.export_diagnostics(snap)
            self.assertEqual(json.loads(report)["artifact"]["status"], "ready")
            self.assertNotIn("synthetic", report)
            self.assertNotIn(str(ws.root), report)
            self.assertNotIn(snap.artifact.digest, report)
            self.assertTrue(job.can_continue())
            agent.assert_called_once()

    def test_real_stdin_to_artifact_with_no_chat_text(self):
        from test_opencode_cli import sample
        ws = self.workspace()
        data = ("# Synthetic file\n" + "complete " * 20000 + "FINAL").encode()
        start, _, finish = sample()
        events = start + b"\n" + finish + b"\n"
        prompt = json.dumps({"output": str(ws.path), "instruction": "SYNTHETIC_INPUT"})
        child = (
            "import json,sys; from pathlib import Path; "
            "request=json.loads(sys.stdin.buffer.read()); "
            "assert request['instruction']=='SYNTHETIC_INPUT'; "
            "Path(request['output']).write_bytes(b'# Synthetic file\\n'+b'complete '*20000+b'FINAL'); "
            "sys.stdout.buffer.write(" + repr(events) + ")")
        real_process = cli._run_process
        def process(argv, **kwargs):
            self.assertNotIn(str(ws.path), " ".join(argv))
            self.assertNotIn("SYNTHETIC_INPUT", " ".join(argv))
            self.assertNotIn("--auto", argv)
            self.assertEqual(kwargs["input_data"], prompt.encode())
            return real_process([sys.executable, "-B", "-c", child], **kwargs)
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
                patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=process) as run:
            job = wiki.WikiJob(prompt, approved=True, artifact_workspace=ws)
            job._thread.join(10)
            snap = job.snapshot()
            self.assertEqual(snap.status, "DONE")
            self.assertEqual(snap.text, "")
            self.assertEqual(snap.artifact.data, data)
            self.assertFalse(ws.root.exists())
            self.assertEqual(snap.result.session_id, "ses_fixture")
            run.assert_called_once()

    def test_reject_file_replaced_during_read(self):
        ws = self.workspace()
        ws.claim()
        ws.path.write_text("before")
        original = Path.lstat
        checks = 0
        def change(path, *args, **kwargs):
            nonlocal checks
            if path == ws.path:
                checks += 1
                if checks == 2:
                    path.write_text("new content after read")
            return original(path, *args, **kwargs)
        with patch.object(Path, "lstat", change):
            result = ws.collect()
        self.assertEqual(result.status, "changed")
        self.assertFalse(result.data)

    def test_missing_or_failed_job_never_accepts_file_and_never_retries(self):
        for mode in ("missing", "error", "cancel"):
            ws = self.workspace()
            def run(*args, **kwargs):
                if mode != "missing":
                    ws.path.write_text("partial")
                    raise cli.CliError("CANCELLED" if mode == "cancel" else "CLI_EXIT_FAILED",
                                       remote_state_unknown=True)
                return AgentResult("Claimed success", AgentUsage(1, 1, 0, 0, 0), 1, "ses_fixture")
            with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                    "MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
                    patch.object(cli.OpenCodeCliBackend, "run", side_effect=run) as agent, \
                    patch.object(wiki, "verify_answer") as verify:
                job = wiki.WikiJob("fixture", approved=True, artifact_workspace=ws)
                job._thread.join(5)
                snapshot = job.snapshot()
                self.assertEqual(snapshot.artifact.status, "missing" if mode == "missing" else "not_completed")
                self.assertEqual(snapshot.artifact.data, b"")
                self.assertFalse(ws.root.exists())
                agent.assert_called_once()
                verify.assert_not_called()

    def test_ui_exact_path_download_followup_and_new_chat(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        data = ("# Synthetic document\n\n" + "Long text. " * 20000 + "END").encode()
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
                patch.object(cli.OpenCodeCliBackend, "run") as agent:
            at = AppTest.from_string(
                "from mint.i18n import set_lang\nset_lang('ru')\n"
                "from mint.ui.opencode_wiki_ui import render_opencode_wiki\nrender_opencode_wiki()")
            at.run()
            self.assertEqual(at.radio(key="oc_artifact_kind").options, ["Ответ в чате", "Markdown (.md)"])
            at.radio(key="oc_artifact_kind").set_value("md").run()
            workspace = at.session_state["oc_pending_artifact"]
            self.addCleanup(workspace.close)
            at.text_area(key="oc_wiki_prompt_ru").set_value("Full replacement").run()
            at.text_area(key="oc_wiki_question").set_value("Create document").run()
            at.checkbox(key="oc_approved").check().run()
            expected = next(t.value for t in at.text if str(workspace.path) in t.value)
            self.assertIn("Full replacement\n\nCreate document", expected)
            def produce(prompt, **kwargs):
                workspace.path.write_bytes(data)
                return AgentResult("Done", AgentUsage(1, 1, 0, 0, 0), 1, "ses_fixture")
            agent.side_effect = produce
            at.button(key="oc_start").click().run()
            at.session_state["oc_wiki_job"]._thread.join(5)
            at.run()
            self.assertFalse(at.exception)
            self.assertEqual(agent.call_args.args[0], expected)
            self.assertEqual(at.session_state["oc_wiki_job"].snapshot().artifact.data, data)
            self.assertTrue(any(b.key == "oc_artifact_download" for b in at.get("download_button")))
            self.assertTrue(any("END" in t.value for t in at.markdown))
            self.assertFalse(workspace.root.exists())
            self.assertEqual(at.radio(key="oc_artifact_kind").value, "text")
            agent.side_effect = None
            agent.return_value = AgentResult("Clarification", AgentUsage(1, 1, 0, 0, 0), 1, "ses_fixture")
            at.text_area(key="oc_wiki_question").set_value("Clarify").run()
            at.checkbox(key="oc_approved").check().run()
            at.button(key="oc_start").click().run()
            at.session_state["oc_wiki_job"]._thread.join(5)
            at.run()
            self.assertFalse(at.exception)
            self.assertTrue(any(b.key == "oc_history_0_artifact_download" for b in at.get("download_button")))
            self.assertEqual(agent.call_args.kwargs["session_id"], "ses_fixture")
            self.assertNotIn("allow_empty_text", agent.call_args.kwargs)
            prior_job = at.session_state["oc_wiki_job"]
            at.button(key="oc_clear").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oc_wiki_job"], prior_job)
            at.button(key="oc_clear_cancel").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oc_wiki_job"], prior_job)
            at.button(key="oc_clear").click().run()
            at.button(key="oc_clear_confirm").click().run()
            self.assertNotIn("oc_artifact_history", at.session_state)
            self.assertNotIn("oc_wiki_job", at.session_state)


if __name__ == "__main__":
    unittest.main()
