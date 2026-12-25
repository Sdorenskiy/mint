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
    def test_base_comparison_distinguishes_configuration_and_observation(self):
        from mint.ui.opencode_wiki_ui import configured_base_relation, observed_base_relation
        from mint.agent_diagnostics import ToolObservation
        from dataclasses import replace
        with tempfile.TemporaryDirectory() as tmp:
            a, b = str(Path(tmp) / "a"), str(Path(tmp) / "b")
            candidate = trace.WikiCandidate("mint", a, "/config", True, "a" * 64)
            self.assertEqual(configured_base_relation(a, (candidate,)), "same")
            self.assertEqual(configured_base_relation(b, (candidate,)), "different")
            self.assertEqual(configured_base_relation(a, (candidate, replace(candidate,path=b))), "multiple")
            self.assertEqual(configured_base_relation(a, (replace(candidate,enabled=False),)), "unknown")
            obs = ToolObservation("mint.search","completed","search",(),"a"*64,"ok",(),(a,))
            self.assertEqual(observed_base_relation(a, (obs,), "a"*64), "same")
            self.assertEqual(observed_base_relation(b, (obs,), "b"*64), "different")
            self.assertEqual(observed_base_relation(a, (obs,), "b"*64), "changed")
            self.assertEqual(observed_base_relation(a, (replace(obs, matching_paths=()),), "b"*64), "changed")
            self.assertEqual(observed_base_relation(a, (obs,), ""), "unknown")
            self.assertEqual(observed_base_relation(a, (), "a"*64), "unknown")
            self.assertEqual(observed_base_relation(a, (replace(obs,matching_paths=(a,b)),), "a"*64), "multiple")

    def test_elapsed_live_and_terminal(self):
        from mint.ui.opencode_wiki_ui import elapsed_label
        from mint.opencode_wiki import WikiSnapshot
        from mint.i18n import set_lang
        set_lang("ru")
        snap = WikiSnapshot("RUNNING", "", (0,0,0), None, "", False, job_elapsed_ms=3661000)
        self.assertEqual(elapsed_label(snap), "Время: 01:01:01")
        self.assertIsNone(wiki.export_diagnostics(snap))
        from dataclasses import replace
        self.assertEqual(json.loads(wiki.export_diagnostics(replace(snap, status="CANCELLED")))["job_elapsed_ms"], 3661000)

    def test_status_marks_and_stale_inventory(self):
        from datetime import datetime, timedelta
        from mint.opencode_inventory import Inventory, status_marks
        now = datetime.now()
        rows = (("mint", "connected"),)
        def marks(entries=rows, **kw):
            return status_marks(Inventory(entries, now.isoformat(), **kw), now)
        self.assertEqual(marks(), ("✅", ("✅",), False))
        self.assertEqual(marks(())[0], "○")
        self.assertEqual(marks(incomplete=True)[0], "⚠️")
        self.assertNotIn("✅", marks(unavailable=True)[1])
        self.assertEqual(marks(rows + (("gitlab", "enabled"),))[0], "○")
        self.assertEqual(marks(rows + (("expert", "failed"),))[0], "⚠️")
        self.assertEqual(status_marks(Inventory(rows, now.isoformat()), now + timedelta(minutes=5)),
                         ("○", ("○",), True))

    def test_prompt_parts_private_and_independent(self):
        from mint.prompt_library import encode_part, decode_part, instruction_default, PromptLibrary
        with tempfile.TemporaryDirectory() as tmp, patch("mint.prompt_library.library_path", return_value=Path(tmp)):
            for kind in ("instruction", "task"):
                for ext in ("md", "txt", "json"):
                    text = "  Текст\n" * 12000
                    self.assertEqual(decode_part(kind, encode_part(kind, text, ext), ext), text)
            with self.assertRaises(ValueError):
                decode_part("task", encode_part("instruction", "x", "json"), "json")
            with self.assertRaises(ValueError):
                decode_part("instruction", b"\xff", "txt")
            key = "oc_wiki_prompt_ru"
            self.assertIsNone(instruction_default(key))
            instruction_default(key, "override")
            self.assertEqual(instruction_default(key), "override")
            self.assertIsNone(instruction_default("ocd_instruction_ru"))
            self.assertIsNone(instruction_default("oc_wiki_prompt_en"))
            self.assertEqual(PromptLibrary().list(), ({}, 0))
            instruction_default(key, clear=True)
            self.assertIsNone(instruction_default(key))

    def test_instruction_ui_preserves_task(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Streamlit unavailable")
        script = """
from mint.ui.agent_form_ui import restore_field, remember_fields, text_field
from mint.ui.prompt_library_ui import render_parts, preferred_instruction
key = 'oc_wiki_prompt_ru'
restore_field(key, preferred_instruction(key, 'standard'))
restore_field('oc_task', '')
render_parts('test', key, 'oc_task', remember_fields, wiki='wiki')
text_field('base', key)
text_field('task', 'oc_task')
"""
        with tempfile.TemporaryDirectory() as tmp, patch("mint.prompt_library.library_path", return_value=Path(tmp)):
            at = AppTest.from_string(script).run()
            at.text_area[0].set_value("custom").run()
            at.text_area[1].set_value("PRIVATE TASK").run()
            at.button(key="test_pin").click().run()
            at.button(key="test_wiki").click().run()
            self.assertFalse(at.exception)
            self.assertEqual([field.value for field in at.text_area], ["wiki", "PRIVATE TASK"])
            at.get("file_uploader")[0].upload("base.md", b"imported").run()
            at.button(key="test_instruction_load").click().run()
            self.assertEqual([field.value for field in at.text_area], ["imported", "PRIVATE TASK"])
            at.get("file_uploader")[1].upload("task.txt", b"other task").run()
            at.button(key="test_task_load").click().run()
            self.assertEqual([field.value for field in at.text_area], ["imported", "other task"])
            fresh = AppTest.from_string(script).run()
            self.assertEqual([field.value for field in fresh.text_area], ["custom", ""])
            self.assertNotIn("PRIVATE TASK", next(Path(tmp).rglob("*.json")).read_text())

    def test_partial_and_unbound(self):
        from mint.source_verification import _quote_state, _unbound
        original = "first two words and last two words"
        self.assertEqual(_quote_state("first two […] last two", original), "partial")
        self.assertEqual(_quote_state("last two … first two", original), "not_matched")
        self.assertEqual(_quote_state("first ... last", original), "insufficient")
        self.assertEqual(_unbound("a.md rev. 2", {"a.md": ("", "", "1")}), ("a.md", "revision_mismatch"))
        self.assertEqual(_unbound("unspecified", {}), ("", "unknown_source"))

    def test_graph_search_does_not_count_as_wiki_search(self):
        for name in ("graph_search", "mint.graph_search", "mcp__mint__graph_search", "mint_graph_search"):
            self.assertEqual(trace.observe_tool({"tool": name, "state": {"status": "completed"}}, ()).operation, "")

    def test_inventory_only_safe_status_rows(self):
        from mint import opencode_inventory as inv
        def run(argv, **kwargs):
            self.assertEqual(argv, ["agent", "mcp", "list"])
            self.assertEqual(kwargs["cwd"], "project")
            self.assertEqual(kwargs["env"], {"HOME": "test"})
            for line in ("✓ expert-system  connected", "\033[32m✓ mint\033[0m connected",
                         "  https://secret", "✗ broken failed", "disabled-service disabled",
                         "mint-extra disconnected", "✓ expert-system connected"):
                kwargs["on_line"](line.encode())
        with patch.object(inv, "cli_executable", return_value="agent"), patch.object(inv, "_run_process", run):
            result = inv.probe("project", {"HOME": "test"})
        self.assertTrue(result.incomplete)
        self.assertNotIn("secret", repr(result))
        self.assertEqual(dict(result.rows), {"expert-system": "connected", "mint": "connected",
                         "broken": "failed", "disabled-service": "disabled", "mint-extra": "disconnected"})
        with patch.object(inv, "cli_executable", side_effect=cli.CliError("CLI_NOT_FOUND")):
            self.assertTrue(inv.probe("project", {}).unavailable)

    def test_inventory_evidence(self):
        from mint.opencode_inventory import reported_servers
        names = ("mint", "mint_doc", "expert-system", "idle")
        obs = trace.observe_tools({"tool": "execute", "state": {"status": "completed",
              "metadata": {"metadata": {"toolCalls": [{"tool": "expert-system.ask", "status": "error"}]}}}}, ())
        self.assertEqual(reported_servers(obs, names), ["expert-system"])
        direct = trace.observe_tool({"tool": "mcp__mint__search", "state": {"status": "completed"}}, ())
        self.assertEqual(reported_servers([direct], names), ["mint"])
        for tool in ("mint_doc_read", "mintish.search", "execute"):
            item = trace.observe_tool({"tool": tool, "state": {"status": "completed"}}, ())
            self.assertFalse(reported_servers([item], names))

    def test_inventory_session_refresh(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        from mint.opencode_inventory import Inventory
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), patch(
                "mint.ui.opencode_wiki_ui.probe", return_value=Inventory((("expert-system", "connected"),), "now")) as probe:
            no_cli = patch("mint.opencode_inventory.cli_executable", side_effect=cli.CliError("CLI_NOT_FOUND"))
            no_cli.start()
            self.addCleanup(no_cli.stop)
            at = AppTest.from_string("from mint.ui.opencode_wiki_ui import show_configured_wiki\n"
                                     "show_configured_wiki((),False)\nshow_configured_wiki((),False,prefix='oca')")
            at.run().run()
            self.assertFalse(at.exception)
            self.assertEqual(probe.call_count, 1)
            self.assertTrue(any("expert-system" in t.value for t in at.text))
            at.button(key="oc_mcp_refresh").click().run()
            self.assertEqual(probe.call_count, 2)
            with patch.dict(os.environ, {"OPENCODE_CONFIG": "different"}):
                at.run()
                self.assertEqual(probe.call_count, 3)

    def test_review_ui_separate_session_full_text_followup_and_replacement(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        with tempfile.TemporaryDirectory() as cwd, patch.dict(os.environ, {
                "MINT_OPENCODE_UI": "0", "MINT_OPENCODE_CWD": cwd, "HOME": cwd, "XDG_CONFIG_HOME": cwd}), \
                patch.object(cli.OpenCodeCliBackend, "run") as run:
            run.side_effect = [
                AgentResult("Review", AgentUsage(1, 2, 0, 0, 0), 10, "ses_review123"),
                AgentResult("Clarification", AgentUsage(1, 2, 0, 0, 0), 10, "ses_review123"),
                cli.CliError("CLI_EXIT_FAILED"),
                AgentResult("New", AgentUsage(1, 2, 0, 0, 0), 10, "ses_new123")]
            no_cli = patch("mint.opencode_inventory.cli_executable", side_effect=cli.CliError("CLI_NOT_FOUND"))
            no_cli.start()
            self.addCleanup(no_cli.stop)
            at = AppTest.from_string(
                "from mint.i18n import set_lang\nset_lang('ru')\n"
                "from mint.ui.opencode_audit_ui import render_agent_review\nrender_agent_review()")
            at.run()
            self.assertFalse(at.exception)
            self.assertFalse(at.radio)
            os.environ["MINT_OPENCODE_UI"] = "1"
            at.run()
            self.assertEqual(at.radio(key="audit_executor").value, "mint")
            at.session_state["oc_history"] = [("private", "consult")]
            at.session_state["tab2_final_report_data"] = "native"
            at.radio(key="audit_executor").set_value("opencode").run()

            def submit(body):
                at.get("file_uploader")[0].upload("same.md", body.encode()).run()
                self.assertFalse(at.exception)
                self.assertTrue(at.button(key="oca_start").disabled)
                self.assertEqual(at.session_state["oca_parsed"][2], body)
                at.text_area(key="oca_instruction_ru").set_value("Custom").run()
                at.button(key="oca_reset").click().run()
                self.assertNotEqual(at.text_area(key="oca_instruction_ru").value, "Custom")
                at.text_area(key="oca_instruction_ru").set_value("Custom").run()
                at.text_area(key="oca_focus").set_value("Check").run()
                at.radio(key="audit_executor").set_value("mint").run()
                at.radio(key="audit_executor").set_value("opencode").run()
                self.assertEqual(at.text_area(key="oca_focus").value, "Check")
                self.assertEqual(at.text_area(key="oca_instruction_ru").value, "Custom")
                self.assertTrue(at.button(key="oca_start").disabled)
                at.checkbox[0].check().run()
                at.button(key="oca_start").click().run()
                finish()
                self.assertTrue(run.call_args.args[0].startswith("Custom\n\n"))
                self.assertIn("Check", run.call_args.args[0])
                self.assertTrue(run.call_args.args[0].endswith(body))
                self.assertIsNone(run.call_args.kwargs["session_id"])

            def finish():
                self.assertFalse(at.exception)
                at.session_state["oca_job"]._thread.join(5)
                at.run()
                self.assertFalse(at.exception)

            at.get("file_uploader")[0].upload("same.md", b"Old revision").run()
            self.assertEqual(at.session_state["oca_parsed"][2], "Old revision")
            at.checkbox[0].check().run()
            submit("BEGIN\n" + "abc " * 40000 + "\nEND")
            report = wiki.export_diagnostics(at.session_state["oca_job"].snapshot())
            for private in ("same.md", "Custom", "BEGIN", "ses_review123"):
                self.assertNotIn(private, report)
            at.radio(key="audit_executor").set_value("mint").run()
            at.radio(key="audit_executor").set_value("opencode").run()
            self.assertEqual(run.call_count, 1)
            at.chat_input(key="oca_followup").set_value("Why?").run()
            finish()
            self.assertEqual(run.call_args.args[0], "Why?")
            self.assertEqual(run.call_args.kwargs["session_id"], "ses_review123")
            at.chat_input(key="oca_followup").set_value("Again?").run()
            finish()
            self.assertFalse(at.chat_input)
            self.assertEqual(at.session_state["oca_history"][1][:2], ("Why?", "Clarification"))
            self.assertTrue(any(w.key == "oca_answer_0" for w in at.get("download_button")))
            self.assertTrue(any(w.key == "oca_diagnostics_0" for w in at.get("download_button")))
            self.assertEqual(run.call_count, 3)
            prior_job = at.session_state["oca_job"]
            at.button(key="oca_new").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oca_job"], prior_job)
            at.button(key="oca_new_cancel").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oca_job"], prior_job)
            at.button(key="oca_new").click().run()
            at.button(key="oca_new_confirm").click().run()
            submit("Replacement")
            self.assertEqual(at.session_state["oca_history"], [])
            self.assertEqual(at.session_state["oc_history"], [("private", "consult")])
            self.assertEqual(at.session_state["tab2_final_report_data"], "native")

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
                 patch.object(trace, "local_wiki_snapshot", side_effect=lambda path: (revs[path], 2, 1)), \
                 patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                 patch.object(cli, "_run_process", side_effect=process):
                job = wiki.WikiJob("test", approved=True)
                job._thread.join(5)
                snap = job.snapshot()
            self.assertEqual(snap.status, "DONE", snap.error)
            self.assertEqual(len(snap.candidates), 2)
            self.assertEqual(snap.candidates[0].missing_hash, 1)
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
            (Path(cwd) / KB_MANIFEST).write_text(json.dumps({"documents": {
                "a.md": {"source_sha256": "a" * 64}, "b.md": {}, "bad.exe": {}}}))
            before = sorted(Path(cwd).iterdir())
            revision = trace.local_revision(cwd)
            self.assertEqual(sorted(Path(cwd).iterdir()), before)
            self.assertEqual(revision, WikiAccess(Settings(kb_dir=cwd)).revision)
            self.assertEqual(trace.local_wiki_snapshot(cwd), (revision, 2, 1))

    def test_timing_is_numeric_and_attached_to_recognized_results(self):
        from mint.mcp_diagnostics import result_timing
        timing = {"total_ms": 3.2, "verify_original_ms": 1, "conversion_ms": 0,
                  "cache_hit": True, "private": "do not retain", "retrieval_ms": float("inf"),
                  "snapshot_ms": -1}
        self.assertEqual(result_timing({"timing_ms": timing}),
                         ((("total_ms", 3.2), ("verify_original_ms", 1), ("conversion_ms", 0)), True))
        payload = {"kb_revision": "a" * 64, "source": "x.md", "source_sha256": "b" * 64,
                   "text": "hello", "offset": 0, "total_chars": 5, "next_offset": None, "representation": "original_markdown",
                   "timing_ms": {"total_ms": 3.2, "cache_hit": False}}
        item = trace.observe_tool({"tool": "mint_read_document",
                   "state": {"status": "completed", "output": payload}}, ())
        self.assertEqual(item.timing_ms, (("total_ms", 3.2),))
        self.assertIs(item.cache_hit, False)
        results = trace.observe_tools({"tool": "execute",
                   "state": {"status": "completed", "output": json.dumps(payload)}}, ())
        self.assertTrue(any(o.timing_ms == (("total_ms", 3.2),) for o in results))

    def test_execute_multiple_verified_shapes_and_unknown(self):
        candidates = (trace.WikiCandidate("mint", "/test", "/config", True, "a" * 64),
                      trace.WikiCandidate("mint_real", "/real", "/config", True, "b" * 64))
        search = {"kb_revision": "a" * 64, "items": [{"source": "x.md", "source_sha256": "c" * 64}],
                  "status": "ok", "diagnostics": {}, "requested_top_k": 4, "effective_top_k": 4,
                  "max_top_k": 4}
        listing = {"kb_revision": "b" * 64, "documents": [{"source": "y.md"}],
                   "total": 1, "next_offset": None}
        reading = {"kb_revision": "a" * 64, "source": "z.md", "source_sha256": "d" * 64,
                   "text": "PRIVATE_BODY", "offset": 0, "total_chars": 12,
                   "next_offset": None, "representation": "original_markdown"}
        wrapped = {"results": [{"content": [{"type": "text", "text": json.dumps(search)}]},
                               {"result": listing}, {"output": reading}]}
        def execute(output, status="completed"):
            return trace.observe_tools({"tool": "execute", "state": {"status": status,
                                       "output": output, "input": {"query": "PRIVATE_QUERY"}}}, candidates)
        results = execute(json.dumps(wrapped))
        self.assertEqual([r.operation for r in results], ["search", "list_documents", "read_document"])
        self.assertEqual([r.matching_paths for r in results], [("/test",), ("/real",), ("/test",)])
        self.assertTrue(all(r.evidence == "execute_result" and not r.servers for r in results))
        self.assertNotIn("PRIVATE", repr(results))
        self.assertEqual(len(execute(json.dumps(search) + "\n" + json.dumps(listing))), 2)
        errors = execute({"results": [search, {"status": "error", "error": {
            "code": "source_unavailable", "message": "PRIVATE_CONTENT"}},
            {"isError": True, "content": [reading]}]})
        self.assertEqual([r.evidence for r in errors],
                         ["execute_result", "execute_error", "execute_error"])
        self.assertEqual(errors[1].error_code, "source_unavailable")
        self.assertEqual(errors[2].result_status, "error")
        self.assertFalse(errors[2].revision)
        self.assertNotIn("PRIVATE", repr(errors))
        self.assertEqual(execute({"status": "error", "error": {"code": "PRIVATE"}})[0].error_code, "")

        for output in ("model claims " + json.dumps(search), {"kb_revision": "a" * 64},
                       {"input": search}, "PRIVATE_RAW"):
            result = execute(output)
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0].evidence, "execute_unknown")
            self.assertFalse(result[0].revision)
            self.assertNotIn("PRIVATE", repr(result))

    def test_settlement_and_projected_results(self):
        from mint.agent_diagnostics import summarize

        def replay(data, names, truncated=False):
            rows = [{"tool": name, "status": "completed"} for name in names]
            meta = {"toolCalls": rows, "truncated": truncated}
            obs = trace.observe_tools({"tool": "execute", "state": {"status": "completed",
                "metadata": {"metadata": meta}, "output": json.dumps(data)}}, ())
            self.assertNotIn("PRIVATE", repr(obs))
            return summarize((1, 1, 0), obs)

        doc = {"kb_revision": "a"*64, "source": "sample.md", "source_sha256": "b"*64,
               "offset": 0, "next_offset": None, "total_chars": 7, "text": "PRIVATE",
               "representation": "original_markdown"}
        success = {"status": "fulfilled", "value": doc}
        rejected = {"status": "rejected", "reason": doc}
        failure = {"status": "fulfilled", "value": {"status": "error"}}
        names = ["wiki.read_document"] * 3
        for data in ({"first": success, "other": rejected, "last": failure},
                     [dict(success, i=0), rejected, failure]):
            result = replay(data, names)
            self.assertEqual((result.complete_documents, result.rejected, result.observed_errors),
                             (1, 1, 1))
        for bad in ({"value": doc}, dict(success, input=doc), {"input": success},
                    {"status": "rejected", "value": doc}):
            self.assertEqual(replay(bad, names[:1]).complete_documents, 0)
        projected = replay([{"source": "sample.md", "text": "PRIVATE"}], names[:1])
        self.assertEqual((projected.projected_reads, projected.complete_documents), (1, 0))
        result = replay([{"status": "ok", "results": []}],
                        ["mint.search", "expert-system.review"], True)
        self.assertEqual(result.server_calls, (("expert-system", 1, 0), ("mint", 1, 0)))
        self.assertEqual((result.empty_searches, result.unverified_search_batches,
                          result.truncated_outputs), (0, 1, 1))
        search = {"kb_revision": "a"*64, "status": "no_matches", "items": [],
                  "diagnostics": {}, "requested_top_k": 4, "effective_top_k": 4, "max_top_k": 4}
        result = replay(search, ["mint.search"])
        self.assertEqual((result.empty_searches, result.unverified_search_batches), (1, 0))
        direct = trace.observe_tools({"tool": "mint.search", "state": {
            "status": "completed", "output": json.dumps(search)}}, ())
        self.assertEqual(summarize((1, 1, 0), direct).empty_searches, 1)
        self.assertEqual(replay(dict(search, status="partial"), ["mint.search"]).empty_searches, 0)

    def test_corporate_return_map_observes_calls_and_results_separately(self):
        from mint.agent_diagnostics import summarize
        candidate = trace.WikiCandidate("wiki", "/fixture", "/config", True, "a" * 64)
        search = {"kb_revision": "a" * 64, "status": "ok", "items": [],
                  "diagnostics": {"low_conf": True}, "requested_top_k": 4,
                  "effective_top_k": 4, "max_top_k": 4}
        read = {"kb_revision": "a" * 64, "source": "fixture.md", "source_sha256": "b" * 64,
                "offset": 0, "next_offset": None, "total_chars": 4, "text": "demo",
                "representation": "original_markdown"}
        error = {"status": "error", "error": {"code": "invalid_argument", "message": "PRIVATE"}}
        names = ["wiki.search", "wiki.read_document", "wiki.search", "expert.review",
                 "wiki.read_document", "wiki.read_document"]
        def execute(output, names=names, truncated=False):
            raw = json.dumps(output)
            return trace.observe_tools({"tool": "execute", "state": {"status": "completed",
                "output": raw, "metadata": {
                    "content": [{"type": "text", "text": raw}],
                    "metadata": {"toolCalls": [{"tool": n, "status": "completed",
                                              "input": {"query": "PRIVATE"}} for n in names],
                                 "truncated": truncated}}}}, (candidate,))
        # Returned order does not match calls, duplicate errors and searches
        # are distinct result slots, content is a duplicate of output.
        obs = execute({"other": error, "beta": search, "first": read,
                       "second": error, "more": search, "extra": {"opaque": True}})
        summary = summarize((1, 1, 0), obs)
        self.assertEqual(dict(summary.reported_calls), {
            "wiki.search": 2, "wiki.read_document": 3, "expert.review": 1})
        self.assertEqual(summary.observed_errors, 2)
        self.assertEqual(summary.reported_failures, 0)
        self.assertEqual(dict((op, n) for op, n, _ in summary.result_groups),
                         {"": 2, "read_document": 1, "search": 2})
        self.assertEqual(summary.low_conf_searches, 2)
        self.assertEqual(summary.complete_documents, 1)
        self.assertEqual(summary.unresolved_results, 1)
        self.assertTrue(all(not r.operation and not r.servers for r in obs
                            if r.evidence == "execute_error"))
        self.assertEqual([r.matching_paths for r in obs if r.evidence == "execute_result"],
                         [("/fixture",)] * 3)
        self.assertNotIn("PRIVATE", repr(obs))
        self.assertEqual(summarize((1, 1, 0), execute({"x": search}, ["wiki.search"], True))
                         .incomplete_metadata, 1)
        self.assertEqual(summarize((1, 1, 0), execute({"input": search}, ["wiki.search"]))
                         .result_groups, ())
        partial = dict(read, next_offset=4)
        self.assertEqual(summarize((1, 1, 0), execute({"x": partial}, ["wiki.read_document"]))
                         .complete_documents, 0)
        self.assertEqual(summarize((1, 1, 0), execute({"x": search}, ["wiki.search"]))
                         .unresolved_results, 0)

    def test_console_results_separate_incomplete_json_from_errors_and_sources(self):
        from mint.agent_diagnostics import summarize
        candidate = trace.WikiCandidate("wiki", "/fixture", "/config", True, "a" * 64)
        read = {"kb_revision": "a" * 64, "source": "fixture.md", "source_sha256": "b" * 64,
                "offset": 0, "next_offset": None, "total_chars": 12, "text": "PRIVATE_BODY",
                "representation": "original_markdown"}
        search = {"kb_revision": "a" * 64, "status": "ok", "items": [],
                  "diagnostics": {"low_conf": True}, "requested_top_k": 4,
                  "effective_top_k": 4, "max_top_k": 4}
        listing = {"kb_revision": "a" * 64, "documents": [], "total": 0, "next_offset": None}
        error = {"status": "error", "error": {"code": "invalid_argument", "message": "PRIVATE_ERROR"}}
        # One complete document, two truncated JSON objects, a complete search,
        # and an error. Labels are not operation names; metadata is deliberately
        # in a different order. Never recover partial hashes or correlate by order.
        output = "null\n\nLogs:\n" + "\n".join((
            "DOC: " + json.dumps(read), "LIST STATUS: " + json.dumps(listing)[:-3],
            "PRIVATE_LABEL: " + json.dumps(read)[:-20], "S1: " + json.dumps(search),
            "E: " + json.dumps(error)))
        names = ["wiki.search", "wiki.read_document", "wiki.list_documents",
                 "wiki.read_document", "wiki.search"]
        def observe(raw, names=names, has_meta=True):
            state = {"status": "completed", "output": raw, "input": {"code": "PRIVATE_CODE"}}
            if has_meta:
                state["metadata"] = {"content": [{"type": "text", "text": raw}],
                                     "metadata": {"toolCalls": [{"tool": n, "status": "completed"}
                                                                for n in names], "truncated": False}}
            return trace.observe_tools({"tool": "execute", "state": state}, (candidate,))
        for raw in (output, output.replace("\n", "\r\n")):
            obs = observe(raw)
            summary = summarize((1, 1, 0), obs)
            self.assertEqual(summary.incomplete_results, 2)
            self.assertEqual(summary.complete_documents, 1)
            self.assertEqual(summary.low_conf_searches, 1)
            self.assertEqual(summary.search_confidence_reported, 1)
            self.assertEqual(summary.observed_errors, 1)
            self.assertEqual(summary.reported_failures, 0)
            self.assertEqual(summary.unresolved_results, 0)
            self.assertEqual(dict(summary.reported_calls), {"wiki.search": 2,
                             "wiki.read_document": 2, "wiki.list_documents": 1})
            self.assertEqual(len([o for o in obs if o.evidence == "execute_result"]), 2)
            partials = [o for o in obs if o.evidence == "execute_incomplete_result"]
            self.assertTrue(all(not o.revision and not o.operation and not o.sources
                                and not o.matching_paths and not o.result_status
                                and not o.error_code for o in partials))
            self.assertNotIn("PRIVATE", repr(obs))
        self.assertEqual(summarize((1, 1, 0), observe(output, names + ["wiki.search"]))
                         .unresolved_results, 1)
        for raw, has_meta in ((output, False), ("prose: " + output, True),
                              ("null\n\nLogs:\nnot JSON " + json.dumps(read), True)):
            obs = observe(raw, ["wiki.read_document"], has_meta)
            summary = summarize((1, 1, 0), obs)
            self.assertEqual(summary.unresolved_results, 1)
            self.assertEqual(summary.complete_documents, 0)
            self.assertEqual(summary.incomplete_results, 0)
        # Valid JSON with a wrong shape remains unrecognized, not truncated.
        obs = observe('null\n\nLogs:\nX: {"ordinary": true}', ["wiki.search"])
        self.assertEqual(summarize((1, 1, 0), obs).unresolved_results, 1)
        self.assertEqual(summarize((1, 1, 0), obs).incomplete_results, 0)

    def test_console_workflow_replay_synthetic_shape(self):
        from mint.agent_diagnostics import summarize
        read = {"kb_revision": "a" * 64, "source_sha256": "b" * 64,
                "offset": 0, "next_offset": None, "total_chars": 5, "text": "текст",
                "representation": "original_markdown"}
        search = {"kb_revision": "a" * 64, "items": [{"indexed_context": "x" * 7000}],
                  "status": "ok", "diagnostics": {"low_conf": True},
                  "requested_top_k": 10, "effective_top_k": 4, "max_top_k": 4}
        listing = {"kb_revision": "a" * 64, "documents": [{"source": "x" * 5000}],
                   "total": 1, "next_offset": None}
        batches = [[("list_documents", json.dumps(listing)[:4000])],
                   [("search", json.dumps(search)[:6000])],
                   [("search", json.dumps(search)[:6000])] * 2]
        batches += [[("read_document", json.dumps(dict(read, source=f"doc{i}.md"),
                                                 ensure_ascii=False))] for i in range(6)]
        batches += [[("search", json.dumps(search)[:5000])]] * 2
        all_obs = []
        for batch in batches:
            out = "null\n\nLogs:\n" + "\n".join("R: " + raw for _, raw in batch)
            state = {"status": "completed", "output": out,
                     "metadata": {"content": [{"type": "text", "text": out}],
                                  "metadata": {"toolCalls": [{"tool": "wiki." + op,
                                                               "status": "completed"}
                                                              for op, _ in batch],
                                               "truncated": False}}}
            all_obs.extend(trace.observe_tools({"tool": "execute", "state": state}, ()))
        result = summarize((11, 11, 0), all_obs)
        self.assertEqual(result.reported_calls, (("wiki.list_documents", 1),
                         ("wiki.read_document", 6), ("wiki.search", 5)))
        self.assertEqual(result.result_groups, (("read_document", 6, 0),))
        self.assertEqual(result.complete_documents, 6)
        self.assertEqual(result.incomplete_results, 6)
        self.assertEqual(result.search_confidence_reported, 0)
        self.assertEqual(result.unresolved_results, 0)
        self.assertEqual(result.observed_errors, 0)

    def test_local_verification_checks_only_matched_hash_bound_sources(self):
        from mint.opencode_verify import verify_answer
        import hashlib
        try:
            from mint.wiki_mcp import KB_MANIFEST, KB_SOURCES_DIR
        except ImportError:
            self.skipTest("Wiki dependencies unavailable")
        with tempfile.TemporaryDirectory() as cwd:
            root = Path(cwd)
            (root / KB_SOURCES_DIR).mkdir()
            raw = "The original contains a genuine quotation.".encode()
            (root / KB_SOURCES_DIR / "test.md").write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            (root / KB_MANIFEST).write_text(json.dumps({"documents": {
                "test.md": {"source_sha256": digest},
                "other.md": {"source_sha256": digest}}}))
            revision = trace.local_revision(cwd)
            candidate = trace.WikiCandidate("mint", cwd, "/config", True, revision)
            obs = trace.observe_tools({"tool": "mint_read_document", "state": {
                "status": "completed", "output": {"kb_revision": revision,
                "source": "test.md", "source_sha256": digest}}}, (candidate,))
            answer = ("test.md: «The original contains a genuine quotation.»\n"
                      "test.md: «The original contains a fabricated quotation.»\n"
                      "other.md: «The original contains a genuine quotation.»\n"
                      "missing.md: «This is a missing source.»")
            result = verify_answer(answer, obs)
            nested_payload = {"kb_revision": revision, "source": "test.md",
                              "source_sha256": digest, "offset": 0, "next_offset": None,
                              "text": raw.decode(), "total_chars": len(raw.decode()),
                              "representation": "original_markdown"}
            nested = trace.observe_tools({"tool": "execute", "state": {"status": "completed",
                "output": json.dumps({"arbitrary": nested_payload}), "metadata": {"metadata": {
                    "toolCalls": [{"tool": "mint.read_document", "status": "completed"}],
                    "truncated": False}}}}, (candidate,))
            self.assertEqual(verify_answer(answer, nested), result)
            self.assertEqual(result.status, "checked")
            self.assertEqual(dict(result.sources), {"test.md": "verified",
                             "other.md": "not_observed", "missing.md": "not_indexed"})
            self.assertEqual([row[2] for row in result.quotes],
                             ["match", "not_matched", "insufficient", "insufficient"])
            self.assertEqual(verify_answer(answer, ()).status, "unconfirmed")
            (root / KB_SOURCES_DIR / "test.md").write_text("changed")
            self.assertEqual(dict(verify_answer(answer, obs).sources)["test.md"], "unavailable")

    def test_verification_never_guesses_quote_source(self):
        from mint.opencode_verify import _references, verify_answer
        refs = tuple(_references("x.md y.md «One quote has multiple sources.»\n"
                                 "x.md\n> «One quote has explicit source.»\n"
                                 "No file «One quote has no source.»"))
        self.assertEqual([row[0] for row in refs], ["", "x.md", ""])
        self.assertEqual(verify_answer("x.md", ()).status, "unconfirmed")

    def test_normalized_diagnostics_and_mcp_parser_without_opencode(self):
        from mint.agent_diagnostics import ToolObservation, summarize
        from mint.mcp_diagnostics import result_payloads
        payload = {"kb_revision": "a" * 64, "status": "ok", "items": []}
        self.assertEqual(list(result_payloads({"content": [
            {"type": "text", "text": json.dumps(payload)}]})), [payload])
        observation = ToolObservation("other", "completed", "search", (), "", "error", (), ())
        self.assertEqual(summarize((3, 1, 0), (observation,)).observed_errors, 1)

    def test_raw_capture_opt_in_only_and_discard(self):
        start, _, finish = sample()
        tool = event("tool_use", 5, tool="execute", state={"status": "completed",
                     "output": "synthetic raw output", "input": {"query": "synthetic input"}})
        def process(argv, **kwargs):
            for raw in [start, tool, event("text", 6, text="answer"), finish]:
                kwargs["on_line"](raw)
        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
             patch.object(cli.shutil, "which", return_value="opencode.exe"), \
             patch.object(cli, "_run_process", side_effect=process):
            default = wiki.WikiJob("synthetic question", approved=True)
            default._thread.join(5)
            self.assertEqual(default.snapshot().status, "DONE")
            self.assertFalse(default.capture_available())
            self.assertIsNone(default.captured_events())
            capture = wiki.WikiJob("synthetic question", approved=True, capture_events=True)
            capture._thread.join(5)
            self.assertEqual(capture.snapshot().status, "DONE")
            self.assertTrue(capture.capture_available())
            self.assertEqual([json.loads(line) for line in capture.captured_events().splitlines()],
                             [json.loads(tool)])
            self.assertNotIn("synthetic raw output", repr(capture.snapshot().observations))
            capture.discard_capture()
            self.assertFalse(capture.capture_available())
            self.assertIsNone(capture.captured_events())

    def test_exact_titles_and_revisions_do_not_guess(self):
        from mint.source_verification import _aliases, _identity, _references, _norm
        docs = {
            "new.md": _identity("# Точный заголовок документа\n\nДокумент: ABC-01 · редакция 2.0\n"),
            "old.md": _identity("# Точный заголовок документа\n\nДокумент: ABC-01 · редакция 1.0\n"),
            "other.md": _identity("# Другой уникальный заголовок\n\nДокумент: DEF-02 · редакция 3.0\n"),
        }
        resolve = lambda line: _aliases(docs, line)
        for line, expected in [
            ("ABC-01 ред. 2.0: «One quote with four words.»", "new.md"),
            ("ABC-01: «One quote with four words.»", ""),
            ("ABC-01 ред. 9.0: «One quote with four words.»", ""),
            ("old.md ABC-01 ред. 2.0: «One quote with four words.»", ""),
            ("old.md ред. 2.0: «One quote with four words.»", ""),
            ("new.md ред. 2.0: «One quote with four words.»", "new.md"),
            ("missing.md ред. 2.0: «One quote with four words.»", ""),
            ("Другой уникальный заголовок: «One quote with four words.»", "other.md"),
            ("ABC-01 ред. 2.0\n> «One quote with four words.»", "new.md"),
            ("ABC-01 ред. 2.0. DEF-02 ред. 3.0: «One quote with four words.»", ""),
            ("ABC-01 ред. 2.0: «One quote with four words.»\n> continued quotation with four words", "new.md"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(list(_references(line, resolve))[-1][0], expected)
        self.assertEqual(_norm('**Текст** «цитата»'), _norm('Текст "цитата"'))
        self.assertNotEqual(_norm('пять повторов'), _norm('шесть повторов'))

    def test_title_reference_verified_against_real_wiki_original(self):
        from mint.source_verification import verify_answer
        from hashlib import sha256
        try:
            from mint.wiki_mcp import KB_MANIFEST, KB_SOURCES_DIR
        except ImportError:
            self.skipTest("Wiki dependencies unavailable")
        with tempfile.TemporaryDirectory() as cwd:
            root = Path(cwd)
            (root / KB_SOURCES_DIR).mkdir()
            docs = {}
            for name, version in [("v1.md", "1.0"), ("v2.md", "2.0"), ("unobserved.md", "3.0")]:
                raw = ("# Тестовое описание механизма\n\nДокумент: ABC-01 · редакция " + version
                       + "\n\nПодлинная фраза из исходного документа.").encode("utf-8")
                (root / KB_SOURCES_DIR / name).write_bytes(raw)
                docs[name] = {"source_sha256": sha256(raw).hexdigest()}
            (root / KB_MANIFEST).write_text(json.dumps({"documents": docs}))
            revision = trace.local_revision(cwd)
            candidate = trace.WikiCandidate("mint", cwd, "/config", True, revision)
            obs = tuple(item for name in ("v1.md", "v2.md") for item in trace.observe_tools(
                {"tool":"mint_read_document","state":{"status":"completed","output":{
                    "kb_revision":revision,"source":name,"source_sha256":docs[name]["source_sha256"]}}},
                (candidate,)))
            answer = ("ABC-01 ред. 2.0: «Подлинная фраза из исходного документа.»\n"
                      "ABC-01 ред. 1.0: «Вымышленная фраза из исходного документа.»\n"
                      "ABC-01 ред. 3.0: «Подлинная фраза из исходного документа.»")
            result = verify_answer(answer, obs)
            self.assertEqual([row[2] for row in result.quotes], ["match", "not_matched", "revision_mismatch"])
            self.assertNotIn("unobserved.md", dict(result.sources))
            self.assertEqual(result.locations[0], ("2.0", "Тестовое описание механизма"))
            from mint.agent_diagnostics import verification_report
            self.assertNotIn("механизма", str(verification_report(result)))
            from dataclasses import replace
            for missing in (replace(obs[1], sources=()), replace(obs[1], result_status="error"),
                            replace(obs[1], state="running")):
                self.assertEqual(verify_answer("v2.md «Подлинная фраза из исходного документа.»", (missing,)).quotes[0][2],
                                 "insufficient")

    def test_step_separation_actual_backend_and_lossless_fallback(self):
        start, _, finish = sample()
        tokens = json.loads(finish)["part"]["tokens"]
        def process(argv, **kwargs):
            for raw in [start, event("text", 4, text="looking"),
                        event("tool_use", 5, tool="execute", state={"status": "completed", "output": "unknown"}),
                        event("step_finish", 6, reason="tool-calls", tokens=tokens),
                        event("step_start", 7, messageID="msg_final"),
                        event("text", 8, messageID="msg_final", text="# Final\n"),
                        event("text", 9, messageID="msg_final", text="**answer**"),
                        event("step_finish", 10, messageID="msg_final", reason="stop", tokens=tokens)]:
                kwargs["on_line"](raw)
        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
             patch.object(cli.shutil, "which", return_value="opencode.exe"), \
             patch.object(cli, "_run_process", side_effect=process):
            job = wiki.WikiJob("test", approved=True)
            job._thread.join(5)
            snap = job.snapshot()
        self.assertEqual(snap.status, "DONE", snap.error)
        self.assertEqual(snap.text, "looking# Final\n**answer**")
        self.assertEqual(snap.split_answer(), ("looking", "# Final\n**answer**", True))
        self.assertEqual(snap.result.text, snap.text)
        from dataclasses import replace
        ambiguous = replace(snap, steps=(("stop", 1, snap.text),))
        self.assertEqual(ambiguous.split_answer(), ("", snap.text, False))
        self.assertEqual(replace(snap, text="unaccounted").split_answer(), ("", "unaccounted", False))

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
            with patch.object(wiki, "monotonic", return_value=job._started + 2.5):
                self.assertEqual(job.snapshot().job_elapsed_ms, 2500)
            job.cancel()
            job._thread.join(5)
            self.assertEqual(job.snapshot().status, "CANCELLED")
            elapsed = job.snapshot().job_elapsed_ms
            with patch.object(wiki, "monotonic", return_value=job._started + 999):
                self.assertEqual(job.snapshot().job_elapsed_ms, elapsed)
            self.assertTrue(job.snapshot().remote_state_unknown)
            report = json.loads(wiki.export_diagnostics(job.snapshot()))
            self.assertEqual(report["status"], "CANCELLED")
            self.assertEqual(report["error"], "CANCELLED")
            self.assertTrue(report["remote_state_unknown"])
            self.assertIsNone(report["agent_reported_usage"])
            self.assertGreaterEqual(report["job_elapsed_ms"], 0)
            run.assert_called_once()

    def test_export_report_only_aggregates_and_separates_evidence(self):
        from dataclasses import replace
        from mint.agent_diagnostics import ToolObservation, WikiSource
        from mint.source_verification import Verification
        marker = "PRIVATE_FIXTURE"
        base = ToolObservation(marker, "completed", "read_document", (marker,), marker,
                               "ok", (WikiSource(marker + ".docx", marker),),
                               ("/" + marker,), "execute_result",
                               output_kind=marker, output_schema=(marker,),
                               timing_ms=(("total_ms", 7.5), ("verify_original_ms", 0),
                                          ("conversion_ms", 2), (marker, 9)), cache_hit=True)
        rows = (base, replace(base, cache_hit=False, timing_ms=(("total_ms", 3),)),
                replace(base, cache_hit=None, timing_ms=(("total_ms", float("inf")),
                                                         ("conversion_ms", -1))),
                replace(base, operation="search", cache_hit=None, low_conf=True,
                        timing_ms=(("retrieval_ms", 5),)),
                replace(base, evidence="execute_call", state="error"),
                replace(base, evidence="execute_error", operation=marker, result_status="error",
                        error_code=marker, cache_hit=None, timing_ms=()),
                replace(base, evidence="execute_truncated", timing_ms=()),
                replace(base, evidence="execute_projected_read", timing_ms=()))
        snap = wiki.WikiSnapshot("DONE", marker, (10, 4, 1),
                                 AgentResult(marker, AgentUsage(10, 20, 30, 0, 0), 100, marker),
                                 "", False, observations=rows, job_elapsed_ms=120,
                                 candidates=(trace.WikiCandidate(marker, marker, marker, True),),
                                 verification=Verification("checked", ((marker, "verified"),),
                                                            ((marker, marker, "not_matched"),)))
        raw = wiki.export_diagnostics(snap)
        self.assertNotIn(marker, raw)
        report = json.loads(raw)
        self.assertEqual(report["agent_elapsed_ms"], 100)
        self.assertEqual(report["job_elapsed_ms"], 120)
        self.assertEqual(report["agent_reported_usage"]["cache_read"], 0)
        self.assertEqual(report["verification"]["quotes"], {"not_matched": 1})
        self.assertEqual(report["verification"]["evidence"], "partially_confirmed")
        d = report["diagnostics"]
        self.assertFalse(d["independently_traced"])
        self.assertEqual(d["reported_calls"]["count"], 1)
        self.assertEqual(d["reported_calls"]["errors"], 1)
        self.assertEqual(d["reported_calls"]["by_operation"]["read_document"],
                         {"count": 1, "configured_wiki_prefix": 1, "error": 1})
        r = d["recognized_results"]
        self.assertEqual(r["count"], 5)
        self.assertEqual(r["errors"], 1)
        self.assertEqual(r["error_codes"], {"unknown": 1})
        self.assertEqual(r["truncated"], 1)
        self.assertEqual(r["projected_reads"], 1)
        self.assertEqual(r["low_confidence_searches"], 1)
        group = r["by_operation"]["read_document"]
        self.assertEqual(group["results"], 3)
        self.assertEqual(group["cache"], {"hits": 1, "misses": 1, "not_reported": 1})
        self.assertEqual(group["timing"]["total_ms"], {"reported": 2, "sum_ms": 10.5})
        self.assertEqual(group["timing"]["verify_original_ms"], {"reported": 1, "sum_ms": 0})
        self.assertEqual(group["timing"]["retrieval_ms"], {"reported": 0, "sum_ms": None})
        self.assertIsNone(wiki.export_diagnostics(replace(snap, status="RUNNING")))
        self.assertIsNone(wiki.export_diagnostics(replace(snap, status="VERIFYING")))
        failure = json.loads(wiki.export_diagnostics(replace(snap, status="ERROR", error=marker,
                                                             result=None)))
        self.assertEqual(failure["error"], "unknown")
        self.assertIsNone(failure["agent_reported_usage"])
        self.assertNotIn(marker, json.dumps(failure))

        # Finite individual timings can still overflow their aggregate.
        huge = replace(base, timing_ms=(("total_ms", 1e308),))
        overflow = json.loads(wiki.export_diagnostics(replace(snap, observations=(huge, huge))))
        self.assertEqual(overflow["diagnostics"]["recognized_results"]["by_operation"]
                         ["read_document"]["timing"]["total_ms"],
                         {"reported": 2, "sum_ms": None})


    def test_optional_mcp_interval_lifecycle(self):
        result = AgentResult("Answer", AgentUsage(10, 2, 0, 0, 0), 10, "fixture")
        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
             patch.object(wiki, "Interval") as factory, \
             patch.object(cli.OpenCodeCliBackend, "run", return_value=result) as run, \
             patch.object(wiki, "verify_answer", wraps=wiki.verify_answer) as verify:
            inactive = wiki.WikiJob("test", approved=True)
            inactive._thread.join(5)
            factory.assert_not_called()
            self.assertEqual(json.loads(wiki.export_diagnostics(inactive.snapshot()))
                             ["wiki_mcp_interval"]["status"], "disabled")
            interval = factory.return_value
            interval.start.return_value = True
            interval.finish.return_value = {"status": "collected", "completed": 1}
            def verify_after_close(*args):
                interval.finish.assert_called_once()
                return wiki.Verification()
            verify.side_effect = verify_after_close
            job = wiki.WikiJob("test", approved=True, measure_wiki=True)
            job._thread.join(5)
            self.assertEqual(job.snapshot().status, "DONE")
            self.assertEqual(json.loads(wiki.export_diagnostics(job.snapshot()))
                             ["wiki_mcp_interval"]["completed"], 1)
            interval.finish.reset_mock()
            run.side_effect = cli.CliError("CANCELLED")
            job = wiki.WikiJob("test", approved=True, measure_wiki=True)
            job._thread.join(5)
            interval.finish.assert_called_once()
            self.assertEqual(job.snapshot().status, "CANCELLED")
            interval.start.return_value = False
            run.side_effect = None
            verify.side_effect = None
            job = wiki.WikiJob("test", approved=True, measure_wiki=True)
            job._thread.join(5)
            self.assertEqual(job.snapshot().status, "DONE")
            self.assertEqual(job.snapshot().wiki_mcp_interval, {"status": "unavailable"})

    def test_continuation_uses_only_successful_predecessor_in_same_profile(self):
        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
             patch.object(cli.shutil, "which", return_value="opencode.exe"), \
             patch.object(cli, "_run_process",
                          side_effect=lambda argv, **kw: [kw["on_line"](x) for x in sample()]) as run:
            first = wiki.WikiJob("first question", approved=True)
            first._thread.join(5)
            self.assertTrue(first.can_continue())
            with patch.dict(os.environ, {"OPENCODE_CONFIG": "different"}):
                with self.assertRaisesRegex(cli.CliError, "SESSION_NOT_CONTINUABLE"):
                    wiki.WikiJob("second", approved=True, previous=first)
            self.assertTrue(first.can_continue())
            second = wiki.WikiJob("second question", approved=True, previous=first)
            second._thread.join(5)
            self.assertFalse(first.can_continue())
            self.assertTrue(second.can_continue())
            self.assertEqual(run.call_args.args[0][-2:], ["--session", "ses_fixture"])
            self.assertEqual(run.call_args.kwargs["input_data"], b"second question")
            self.assertNotIn("ses_fixture", wiki.export_diagnostics(second.snapshot()))
            with self.assertRaisesRegex(cli.CliError, "SESSION_NOT_CONTINUABLE"):
                wiki.WikiJob("duplicate", approved=True, previous=first)
            run.side_effect = cli.CliError("CANCELLED", remote_state_unknown=True)
            failed = wiki.WikiJob("third", approved=True, previous=second)
            failed._thread.join(5)
            self.assertFalse(failed.can_continue())
            with self.assertRaisesRegex(cli.CliError, "SESSION_NOT_CONTINUABLE"):
                wiki.WikiJob("fourth", approved=True, previous=failed)
            self.assertEqual(run.call_count, 3)

    def test_result_caveat_no_reported_tools_vs_unknown(self):
        try:
            from mint.ui import opencode_wiki_ui as ui
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        from mint.agent_diagnostics import summarize
        for counts, no_tools in [((3, 0, 0), True), ((3, 0, 1), False),
                                 ((3, 1, 0), False), ((0, 0, 0), False)]:
            snapshot = wiki.WikiSnapshot("DONE", "text", counts, None, "", False)
            from mint.i18n import use_lang
            with patch.object(ui, "st") as st, use_lang("ru"):
                ui._show_result_caveats(snapshot, summarize(counts, ()), None)
                captions = [str(call.args[0]) for call in st.caption.call_args_list]
                infos = [str(call.args[0]) for call in st.info.call_args_list]
                self.assertEqual(any("В событиях OpenCode нет вызовов" in x for x in captions), no_tools)
                self.assertEqual(any("Использованная база не подтверждена" in x for x in infos), not no_tools)

    def test_ui_submit_exact_prompt_and_render_result(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        result = AgentResult("# Synthetic answer\n\n| A | B |\n|---|---|\n| x | y |\n\n![x](https://example.invalid/image.png)", AgentUsage(10, 4, 0, 0, 0), 100, "ses_fixture")
        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "1", "MINT_OPENCODE_CWD": cwd}), \
             patch.object(cli.OpenCodeCliBackend, "run", return_value=result) as run:
            no_cli = patch("mint.opencode_inventory.cli_executable", side_effect=cli.CliError("CLI_NOT_FOUND"))
            no_cli.start()
            self.addCleanup(no_cli.stop)
            at = AppTest.from_string(
                "from mint.i18n import set_lang\nset_lang('ru')\n"
                "from mint.ui.opencode_wiki_ui import render_opencode_wiki\nrender_opencode_wiki()")
            at.run()
            self.assertFalse(at.exception)
            self.assertTrue(at.button(key="oc_start").disabled)
            self.assertFalse(at.checkbox(key="oc_capture").value)
            self.assertFalse(at.checkbox(key="oc_measure_wiki").value)
            at.text_area(key="oc_wiki_prompt_ru").set_value("Full replacement").run()
            at.text_area(key="oc_wiki_question").set_value("Wiki question").run()
            at.checkbox(key="oc_approved").check().run()
            at.button(key="oc_start").click().run()
            job = at.session_state["oc_wiki_job"]
            job._thread.join(5)
            at.run()
            self.assertFalse(at.exception)
            self.assertTrue(any(e.label == "Техническая диагностика OpenCode" for e in at.expander))
            self.assertTrue(any(b.proto.label == "Скачать отчёт диагностики" for b in at.get("download_button")))
            self.assertTrue(any(t.value.startswith("# Synthetic answer") and "| x | y |" in t.value and "&#33;[" in t.value for t in at.markdown))
            self.assertTrue(any(t.value == result.text for t in at.text))
            self.assertTrue(any("Использованная база не подтверждена" in t.value for t in at.info))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], "Full replacement\n\nWiki question")
            self.assertEqual(run.call_args.kwargs["cwd"], cwd)
            self.assertNotIn("timeout", run.call_args.kwargs)
            self.assertIsNone(run.call_args.kwargs["on_raw_tool"])
            self.assertFalse(at.checkbox(key="oc_capture").value)
            self.assertFalse(at.checkbox(key="oc_measure_wiki").value)
            self.assertEqual(at.text_area(key="oc_wiki_question").value, "")
            at.text_area(key="oc_wiki_question").set_value("Follow-up only").run()
            at.checkbox(key="oc_approved").check().run()
            at.button(key="oc_start").click().run()
            at.session_state["oc_wiki_job"]._thread.join(5)
            at.run()
            self.assertFalse(at.exception)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.kwargs["session_id"], "ses_fixture")
            self.assertEqual(run.call_args.args[0], "Full replacement\n\nFollow-up only")
            self.assertEqual(at.session_state["oc_history"][0][0], "Wiki question")
            self.assertIn(0, at.session_state["oc_text_history"])
            self.assertEqual(json.loads(at.session_state["oc_text_history"][0][1])["status"], "DONE")
            self.assertTrue(sum(b.proto.label == "Скачать отчёт диагностики" for b in at.get("download_button")) >= 2)
            self.assertTrue(any(t.value == "Wiki question" for t in at.text))
            prior_job = at.session_state["oc_wiki_job"]
            at.button(key="oc_clear").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oc_wiki_job"], prior_job)
            at.button(key="oc_clear_cancel").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oc_wiki_job"], prior_job)
            at.button(key="oc_clear").click().run()
            at.button(key="oc_clear_confirm").click().run()
            self.assertFalse(at.exception)
            self.assertNotIn("oc_history", at.session_state)
            self.assertNotIn("oc_text_history", at.session_state)
            self.assertNotIn("oc_wiki_job", at.session_state)
            at.text_area(key="oc_wiki_question").set_value("Fresh question").run()
            at.checkbox(key="oc_approved").check().run()
            at.button(key="oc_start").click().run()
            at.session_state["oc_wiki_job"]._thread.join(5)
            at.run()
            self.assertEqual(run.call_count, 3)
            self.assertIsNone(run.call_args.kwargs["session_id"])

    def test_consult_executor_switch_is_explicit_and_histories_are_independent(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Real Streamlit unavailable")
        import streamlit as st
        from mint.ui import tab_consult
        result = AgentResult("Agent reply", AgentUsage(1, 2, 0, 0, 0), 10, "ses_fixture")
        entered, release = Event(), Event()
        def native(cfg, gl):
            st.session_state.setdefault("consult_messages", [{"role": "user", "content": "Native history"}])
            st.text("NATIVE_VIEW")

        def continued(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise AssertionError("Test did not release worker")
            raise cli.CliError("CLI_EXIT_FAILED", remote_state_unknown=True)

        with tempfile.TemporaryDirectory() as cwd, \
             patch.dict(os.environ, {"MINT_OPENCODE_UI": "0", "MINT_OPENCODE_CWD": cwd,
                                     "HOME": cwd, "XDG_CONFIG_HOME": cwd}), \
             patch.object(tab_consult, "_render_mint_consult", side_effect=native) as mint_run, \
             patch.object(cli.OpenCodeCliBackend, "run", return_value=result) as agent:
            native_path = str(Path(cwd) / "native")
            agent_path = str(Path(cwd) / "agent")
            config = Path(cwd) / "opencode.json"
            contents = json.dumps({"mcp": {"mint": {"command": ["python", "-m", "mint.wiki_mcp",
                                                                  "--kb-dir", agent_path]}}})
            config.write_text(contents, encoding="utf-8")
            no_cli = patch("mint.opencode_inventory.cli_executable", side_effect=cli.CliError("CLI_NOT_FOUND"))
            no_cli.start()
            self.addCleanup(no_cli.stop)
            at = AppTest.from_string(
                "from mint.config import Settings\nfrom mint.i18n import set_lang\nset_lang('ru')\n"
                "from mint.ui.tab_consult import render_consult_tab\n"
                f"render_consult_tab(Settings(kb_dir={native_path!r}), None)")
            at.run()
            self.assertFalse(at.exception)
            self.assertFalse(any(w.key == "consult_executor" for w in at.radio))
            self.assertTrue(any(t.value == "NATIVE_VIEW" for t in at.text))
            agent.assert_not_called()
            os.environ["MINT_OPENCODE_UI"] = "1"
            at.run()
            self.assertEqual(at.radio(key="consult_executor").value, "mint")
            at.radio(key="consult_executor").set_value("opencode").run()
            self.assertFalse(at.exception)
            self.assertFalse(any(t.value == "NATIVE_VIEW" for t in at.text))
            self.assertTrue(any(t.value == "mint → " + agent_path for t in at.text))
            self.assertTrue(any(native_path in c.value for c in at.caption))
            agent.assert_not_called()
            at.text_area(key="oc_wiki_prompt_ru").set_value("Exact instruction").run()
            at.text_area(key="oc_wiki_question").set_value("Agent question").run()
            at.radio(key="consult_executor").set_value("mint").run()
            at.radio(key="consult_executor").set_value("opencode").run()
            self.assertEqual(at.text_area(key="oc_wiki_question").value, "Agent question")
            self.assertEqual(at.text_area(key="oc_wiki_prompt_ru").value, "Exact instruction")
            self.assertTrue(at.button(key="oc_start").disabled)
            agent.assert_not_called()
            at.checkbox(key="oc_approved").check().run()
            at.button(key="oc_start").click().run()
            first = at.session_state["oc_wiki_job"]
            first._thread.join(5)
            at.run()
            self.assertFalse(at.exception)
            agent.assert_called_once()
            self.assertEqual(agent.call_args.args[0], "Exact instruction\n\nAgent question")
            self.assertEqual(agent.call_args.kwargs["cwd"], cwd)
            self.assertIsNone(agent.call_args.kwargs["session_id"])
            at.radio(key="consult_executor").set_value("mint").run()
            self.assertTrue(any(t.value == "NATIVE_VIEW" for t in at.text))
            self.assertEqual(at.session_state["consult_messages"][0]["content"], "Native history")
            self.assertIs(at.session_state["oc_wiki_job"], first)
            agent.assert_called_once()
            at.radio(key="consult_executor").set_value("opencode").run()
            self.assertFalse(at.exception)
            self.assertTrue(any(t.value == "Agent question" for t in at.text))
            self.assertEqual(at.text_area(key="oc_wiki_prompt_ru").value, "Exact instruction")
            agent.assert_called_once()
            native_calls = mint_run.call_count
            agent.side_effect = continued
            try:
                at.text_area(key="oc_wiki_question").set_value("Follow-up").run()
                at.checkbox(key="oc_approved").check().run()
                at.button(key="oc_start").click().run()
                self.assertTrue(entered.wait(5))
                self.assertTrue(at.radio(key="consult_executor").disabled)
                self.assertEqual(agent.call_args.kwargs["session_id"], "ses_fixture")
                # Even removing the opt-in cannot hide cancellation for an active worker.
                os.environ["MINT_OPENCODE_UI"] = "0"
                at.run()
                self.assertFalse(at.exception)
                self.assertTrue(at.radio(key="consult_executor").disabled)
                self.assertTrue(any(b.key == "oc_cancel" for b in at.button))
                os.environ["MINT_OPENCODE_UI"] = "1"
            finally:
                release.set()
            at.session_state["oc_wiki_job"]._thread.join(5)
            at.run()
            self.assertFalse(at.exception)
            self.assertFalse(at.radio(key="consult_executor").disabled)
            self.assertEqual(at.radio(key="consult_executor").value, "opencode")
            self.assertEqual(mint_run.call_count, native_calls)
            self.assertEqual(agent.call_count, 2)
            self.assertTrue(any("OpenCode завершился с ошибкой" in e.value for e in at.error))
            self.assertTrue(any(e.value == "CLI_EXIT_FAILED" for e in at.text))
            prior_job = at.session_state["oc_wiki_job"]
            at.button(key="oc_clear").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oc_wiki_job"], prior_job)
            at.button(key="oc_clear_cancel").click().run()
            self.assertFalse(at.exception)
            self.assertIs(at.session_state["oc_wiki_job"], prior_job)
            at.button(key="oc_clear").click().run()
            at.button(key="oc_clear_confirm").click().run()
            self.assertNotIn("oc_wiki_job", at.session_state)
            self.assertEqual(at.session_state["consult_messages"][0]["content"], "Native history")
            self.assertEqual(config.read_text(encoding="utf-8"), contents)


if __name__ == "__main__":
    unittest.main()
