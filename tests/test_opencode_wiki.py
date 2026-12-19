"""Offline Wiki UI integration: no real corporate runtime, configuration or KB."""
import os
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import opencode_cli as cli, opencode_wiki as wiki, opencode_trace as trace
from mint.agent_backend import AgentResult, AgentUsage
from test_opencode_cli import event, sample


class WikiTests(unittest.TestCase):
    def test_gate_and_directory(self):
        with patch.dict(os.environ, {"MINT_OPENCODE_UI": "0", "MINT_OPENCODE_CWD": "relative"}):
            self.assertFalse(wiki.wiki_ui_enabled())
            with self.assertRaisesRegex(cli.CliError, "EXECUTION_NOT_APPROVED"):
                wiki.WikiJob("test", approved=True)
        with patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": "relative"}):
            with self.assertRaisesRegex(cli.CliError, "INVALID_WORK_DIRECTORY"):
                wiki.WikiJob("test", approved=True)
            with self.assertRaisesRegex(cli.CliError, "EXECUTION_NOT_APPROVED"):
                wiki.WikiJob("test")

    def test_actual_adapter_uses_existing_project_and_streams_unlimited_answer(self):
        with tempfile.TemporaryDirectory() as cwd:
            config = Path(cwd) / "opencode.json"
            config.write_text("synthetic unchanged")
            text = "тест\n" * 50000
            start, _, finish = sample()
            def process(argv, **kwargs):
                self.assertEqual(kwargs["cwd"], cwd)
                self.assertIsNone(kwargs["deadline"])
                self.assertNotIn("MINT_CONFIG", kwargs["env"])
                self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
                self.assertNotIn("_MINT_DOTENV_KEYS", kwargs["env"])
                self.assertEqual(kwargs["env"]["OPENCODE_CONFIG"], "corporate-fixture")
                self.assertEqual(argv[1:], ["run", "--format", "json", "--archived"])
                self.assertEqual(kwargs["input_data"], b"Wiki question")
                for raw in [start, event("tool_use", 5, tool="mint_search"),
                            event("text", 6, text=text), finish]:
                    kwargs["on_line"](raw)
            with patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd,
                                         "_MINT_DOTENV_KEYS": "OPENAI_API_KEY,MINT_CONFIG",
                                         "OPENAI_API_KEY": "mint-only-fixture", "MINT_CONFIG": "mint-only-fixture",
                                         "OPENCODE_CONFIG": "corporate-fixture"}), \
                 patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                 patch.object(cli, "_run_process", side_effect=process) as run:
                job = wiki.WikiJob("Wiki question", approved=True)
                job._thread.join(5)
                snap = job.snapshot()
                self.assertEqual(snap.status, "DONE", snap.error)
                self.assertEqual(snap.text, text)
                self.assertEqual(snap.counts, (4, 1, 0))
                run.assert_called_once()
            self.assertEqual(config.read_text(), "synthetic unchanged")

    def test_config_and_actual_database_are_separate(self):
        with tempfile.TemporaryDirectory() as cwd:
            test, real = (str(Path(cwd) / name) for name in ("test", "real"))
            entries = {
                "mint_test": {"command": ["python", "-m", "mint.wiki_mcp", "--kb-dir", test],
                              "environment": {"SECRET": "PRIVATE_SECRET"}},
                "mint_real": {"command": ["python", "-m", "mint.wiki_mcp", "--kb-dir=" + real]},
                "other": {"command": ["python", "other", "--kb-dir", real]},
            }
            config = Path(cwd) / "opencode.json"
            config.write_text(json.dumps({"mcp": entries}))
            candidates, unavailable = trace.configured_wikis(cwd, {})
            self.assertFalse(unavailable)
            self.assertEqual([(c.server, c.path) for c in candidates],
                             [("mint_test", test), ("mint_real", real)])
            self.assertNotIn("PRIVATE_SECRET", repr(candidates))
            revs = {test: "a" * 64, real: "b" * 64}
            start, _, finish = sample()
            def process(argv, **kwargs):
                result = {"kb_revision": revs[test], "status": "ok",
                          "items": [{"source": "test.md", "source_sha256": "c" * 64,
                                     "indexed_context": "PRIVATE_CONTENT"}]}
                for raw in [start,
                            event("tool_use", 5, tool="mint_test_search",
                                  state={"status": "completed", "input": {"query": "PRIVATE_QUERY"},
                                         "output": json.dumps(result)}),
                            event("text", 6, text="answer"), finish]:
                    kwargs["on_line"](raw)
            with patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd,
                                         "HOME": cwd, "XDG_CONFIG_HOME": cwd},
                            clear=True), \
                 patch.object(trace, "local_revision", side_effect=revs.get), \
                 patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                 patch.object(cli, "_run_process", side_effect=process):
                job = wiki.WikiJob("test", approved=True)
                job._thread.join(5)
                snap = job.snapshot()
            self.assertEqual(snap.status, "DONE", snap.error)
            self.assertEqual(len(snap.candidates), 2)
            self.assertEqual(len(snap.observations), 1)
            item = snap.observations[0]
            self.assertEqual(item.servers, ("mint_test",))
            self.assertEqual(item.matching_paths, (test,))
            self.assertEqual(item.sources, (trace.WikiSource("test.md", "c" * 64),))
            self.assertNotIn("PRIVATE_", repr(snap.observations))
            # Alternative MCP wrapper and a different snapshot in the same session.
            output = {"content": [{"type": "text", "text": json.dumps({
                "kb_revision": revs[real], "source": "real.md", "text": "PRIVATE_CONTENT"})}]}
            second = trace.observe_tool({"tool": "mint_real_read_document",
                                         "state": {"status": "completed", "output": output}}, snap.candidates)
            self.assertEqual(second.matching_paths, (real,))
            self.assertEqual(second.sources, (trace.WikiSource("real.md"),))
            self.assertNotIn("PRIVATE_", repr(second))
            self.assertNotEqual(item.revision, second.revision)

    def test_unknown_error_and_ambiguous_results(self):
        candidates = (trace.WikiCandidate("mint", "/kb", "/config", True, "a" * 64),)
        def observe(tool, output, status="completed"):
            return trace.observe_tool({"tool": tool, "state": {"status": status, "output": output}}, candidates)
        payload = {"kb_revision": "a" * 64, "items": [{"source": "x.md"}]}
        for item in (observe("bash", payload), observe("mint_search", payload, "running"),
                     observe("mint_search", {"isError": True, "content": [payload]}),
                     observe("mint_search", {"content": [payload, {"kb_revision": "b" * 64}]}),
                     observe("mint_search", "malformed")):
            self.assertFalse(item.revision)
            self.assertFalse(item.matching_paths)
        self.assertEqual(observe("mint_search", {"kb_revision": "b" * 64}).matching_paths, ())
        self.assertEqual(observe("mint_search", payload).matching_paths, ("/kb",))

    def test_local_revision_matches_existing_wiki_access(self):
        try:
            from mint.wiki_mcp import WikiAccess, KB_MANIFEST
            from mint.config import Settings
        except ImportError:
            self.skipTest("Wiki dependencies unavailable")
        with tempfile.TemporaryDirectory() as cwd:
            (Path(cwd) / KB_MANIFEST).write_text('{"documents": {}}')
            before = sorted(Path(cwd).iterdir())
            revision = trace.local_revision(cwd)
            self.assertEqual(sorted(Path(cwd).iterdir()), before)
            self.assertEqual(revision, WikiAccess(Settings(kb_dir=cwd)).revision)

    def test_progress_cancel_and_error_no_retry(self):
        entered = Event()
        def process(argv, **kwargs):
            start, _, _ = sample()
            kwargs["on_line"](start)
            kwargs["on_line"](event("text", 2, text="partial"))
            entered.set()
            self.assertTrue(kwargs["cancel"].wait(5))
            raise cli.CliError("CANCELLED", remote_state_unknown=True)
        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
             patch.object(cli.shutil, "which", return_value="opencode.exe"), \
             patch.object(cli, "_run_process", side_effect=process) as run:
            job = wiki.WikiJob("test", approved=True)
            self.assertTrue(entered.wait(5))
            self.assertEqual(job.snapshot().text, "partial")
            self.assertEqual(job.snapshot().status, "RUNNING")
            job.cancel()
            job._thread.join(5)
            self.assertEqual(job.snapshot().status, "CANCELLED")
            self.assertTrue(job.snapshot().remote_state_unknown)
            run.assert_called_once()

    def test_ui_submit_exact_prompt_and_render_result(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        result = AgentResult("Synthetic answer", AgentUsage(10, 4, 0, 0, 0), 100, "fixture")
        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
             patch.object(cli.OpenCodeCliBackend, "run", return_value=result) as run:
            at = AppTest.from_string(
                "from mint.i18n import set_lang\nset_lang('ru')\n"
                "from mint.ui.opencode_wiki_ui import render_opencode_wiki\nrender_opencode_wiki()")
            at.run()
            self.assertFalse(at.exception)
            self.assertTrue(at.button(key="oc_start").disabled)
            at.text_area(key="oc_wiki_prompt_ru").set_value("Full replacement").run()
            at.text_area(key="oc_wiki_question").set_value("Wiki question").run()
            at.checkbox(key="oc_approved").check().run()
            at.button(key="oc_start").click().run()
            job = at.session_state["oc_wiki_job"]
            job._thread.join(5)
            at.run()
            self.assertFalse(at.exception)
            self.assertTrue(any(t.value == "Synthetic answer" for t in at.text))
            self.assertTrue(any("Использованная база не подтверждена" in t.value for t in at.info))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], "Full replacement\n\nWiki question")
            self.assertEqual(run.call_args.kwargs["cwd"], cwd)
            self.assertNotIn("timeout", run.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
