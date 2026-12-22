"""Offline regressions: synthetic events and child processes, never real OpenCode."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from time import monotonic
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint import opencode_cli as cli
from tools.opencode_smoke import PILOT_PROMPT


def event(kind, number, **fields):
    return json.dumps({"type": kind, "sessionID": "ses_fixture", "part": {
        "type": kind.replace("_", "-"), "sessionID": "ses_fixture",
        "messageID": "msg_fixture", "id": "prt_" + str(number), **fields}}).encode()


def sample():
    return [event("step_start", 1), event("text", 2, text="\n\nOK"),
            event("step_finish", 3, reason="stop", tokens={
                "input": 7264, "output": 4, "reasoning": 29, "cache": {"read": 0, "write": 0}})]


class EventTest(unittest.TestCase):
    def test_artifact_mode_accepts_empty_text_only_after_completed_step(self):
        start, _, finish = sample()
        parser = cli._TextEvents()
        parser.feed(start)
        with self.assertRaisesRegex(cli.CliError, "INCOMPLETE_STEP"):
            parser.result(5, allow_empty_text=True)
        parser.feed(finish)
        with self.assertRaisesRegex(cli.CliError, "INCOMPLETE_STEP"):
            parser.result(5)
        self.assertEqual(parser.result(5, allow_empty_text=True).text, "")

    def test_observed_fixture(self):
        parser = cli._TextEvents()
        for line in sample():
            parser.feed(line)
        result = parser.result(10)
        self.assertEqual(result.text, "\n\nOK")
        self.assertEqual(result.usage.input, 7264)
        self.assertEqual(result.usage.output, 4)
        self.assertEqual(result.usage.reasoning, 29)

    def test_reasoning_is_correlated_and_never_answer_or_diagnostic(self):
        start, text, finish = sample()
        parser = cli._TextEvents()
        for line in (start, event("reasoning", 4, text="PRIVATE_REASONING"), text,
                     event("reasoning", 5, text="PRIVATE_MORE"), finish):
            parser.feed(line)
        self.assertEqual(parser.result(5).text, "\n\nOK")
        self.assertEqual([e["event_type"] for e in parser.diagnostics],
                         ["step_start", "reasoning", "text", "reasoning", "step_finish"])
        self.assertTrue(all(e["status"] == "ACCEPTED" for e in parser.diagnostics))
        self.assertNotIn("PRIVATE", json.dumps(list(parser.diagnostics)))
        self.assertNotIn("fixture", json.dumps(list(parser.diagnostics)))
        parser = cli._TextEvents()
        for line in (start, event("reasoning", 4, text="OK"), finish):
            parser.feed(line)
        with self.assertRaisesRegex(cli.CliError, "INCOMPLETE_STEP"):
            parser.result(5)

    def test_detailed_rejection_codes_and_safe_shapes(self):
        start, text, finish = sample()
        cases = [
            ([], b'not JSON PRIVATE_PATH', "INVALID_JSON", "NOT_PARSED", "NOT_PARSED"),
            ([], b'[]', "INVALID_EVENT_OBJECT", "NOT_PARSED", "NOT_PARSED"),
            ([], b'{"type":[]}', "INVALID_EVENT_TYPE", "INVALID_TYPE", "MISSING"),
            ([], b'{}', "INVALID_EVENT_TYPE", "MISSING", "MISSING"),
            ([], b'{"type":"error","error":{"message":"PRIVATE_ERROR"}}',
             "CLI_ERROR_EVENT", "error", "MISSING"),
            ([start], event("text", 4, type="tool"),
             "EVENT_PART_TYPE_MISMATCH", "text", "tool"),
            ([start], b'{"type":"text"}', "INVALID_EVENT_PART", "text", "MISSING"),
            ([start], b'{"type":"text","part":null}', "INVALID_EVENT_PART", "text", "INVALID_OBJECT"),
            ([start], event("text", 4, type="reasoning"),
             "EVENT_PART_TYPE_MISMATCH", "text", "reasoning"),
            ([start], event("step_start", 4), "UNEXPECTED_STEP_START", "step_start", "step-start"),
            ([start, text, finish], event("reasoning", 4, text="PRIVATE_REASONING"),
             "EVENT_CORRELATION_FAILED", "reasoning", "reasoning"),
            ([], event("reasoning", 4, text="OK"), "EVENT_CORRELATION_FAILED", "reasoning", "reasoning"),
            ([start], event("reasoning", 4, messageID="msg_other", text="OK"),
             "EVENT_CORRELATION_FAILED", "reasoning", "reasoning"),
            ([start], event("reasoning", 1, text="OK"), "EVENT_CORRELATION_FAILED", "reasoning", "reasoning"),
            ([start], event("reasoning", 4, text=42), "INVALID_TEXT", "reasoning", "reasoning"),
            ([start], event("reasoning", 4, sessionID="ses_other", text="OK"),
             "EVENT_CORRELATION_FAILED", "reasoning", "reasoning"),
        ]
        for prefix, raw, status, kind, part in cases:
            with self.subTest(status=status, kind=kind, part=part):
                parser = cli._TextEvents()
                for line in prefix:
                    parser.feed(line)
                with self.assertRaises(cli.CliError) as err:
                    parser.feed(raw)
                self.assertEqual(err.exception.code, status)
                self.assertEqual(parser.diagnostics[-1], {
                    "event": len(prefix) + 1,
                    "phase": "AFTER_FINISH" if len(prefix) == 3 else "IN_STEP" if prefix else "BEFORE_START",
                    "event_type": kind, "part_type": part, "status": status,
                })
                report = json.dumps(list(parser.diagnostics))
                self.assertNotIn("PRIVATE", report)
                self.assertNotIn("fixture", report)
                self.assertNotIn("msg_other", report)
                self.assertNotIn("ses_other", report)

    def test_diagnostics_bounded_without_stopping_stream(self):
        parser = cli._TextEvents()
        start, text, finish = sample()
        parser.feed(start)
        for i in range(4, 204):
            parser.feed(event("reasoning", i, text="discarded"))
        parser.feed(text)
        parser.feed(finish)
        self.assertEqual(parser.result(5).text, "\n\nOK")
        self.assertEqual(parser.event_count, 203)
        self.assertEqual(len(parser.diagnostics), cli.MAX_DIAGNOSTICS)
        self.assertEqual(parser.diagnostics[-1]["event"], 203)

    def test_multiple_steps_tools_unknown_events_and_usage(self):
        start, text, finish = sample()
        parser = cli._TextEvents()
        usage = json.loads(finish)["part"]["tokens"]
        for line in (start, event("tool_use", 2, type="tool", input="PRIVATE_TOOL"),
                     event("step_finish", 3, reason="tool-calls", tokens=usage),
                     b'{"type":"PRIVATE_KIND","part":{"type":"PRIVATE_PART"}}',
                     event("step_start", 4, messageID="msg_second"),
                     event("text", 5, messageID="msg_second", text="  first "),
                     event("step_finish", 6, messageID="msg_second", reason="stop", tokens=usage),
                     event("step_start", 7, messageID="msg_third"),
                     event("text", 8, messageID="msg_third", text="second  "),
                     event("step_finish", 9, messageID="msg_third", reason="stop", tokens=usage)):
            parser.feed(line)
        result = parser.result(5)
        self.assertEqual(result.text, "  first second  ")
        self.assertEqual(result.usage.input, 7264 * 3)
        self.assertEqual(parser.tool_count, 1)
        self.assertEqual(parser.unknown_count, 1)
        self.assertNotIn("PRIVATE", json.dumps(list(parser.diagnostics)))

    def test_fail_closed(self):
        start, text, finish = sample()
        for lines in ([text], [start, start], [start, text, text],
                      [start, event("text", 2, messageID="msg_other", text="OK")],
                      [start, text, event("step_finish", 3, reason="length", tokens=json.loads(finish)["part"]["tokens"])],
                      [start, text, event("step_finish", 3, reason="stop", tokens={})],
                      [start, text, finish, event("text", 4, text="late")],
                      [start, b"private non-json stdout"]):
            with self.subTest(lines=len(lines)):
                parser = cli._TextEvents()
                with self.assertRaises(cli.CliError) as err:
                    for line in lines:
                        parser.feed(line)
                    parser.result(0)
                self.assertNotIn("private", str(err.exception))

    def test_missing_final_or_boolean_usage(self):
        parser = cli._TextEvents()
        for line in sample()[:2]:
            parser.feed(line)
        with self.assertRaisesRegex(cli.CliError, "INCOMPLETE_STEP"):
            parser.result(0)
        with self.assertRaisesRegex(cli.CliError, "INVALID_USAGE"):
            parser.feed(event("step_finish", 3, reason="stop", tokens={
                "input": True, "output": 4, "reasoning": 0, "cache": {"read": 0, "write": 0}}))


class AdapterTest(unittest.TestCase):
    def test_explicit_opt_in_and_invalid_prompt(self):
        with patch.object(cli.shutil, "which") as which:
            with self.assertRaisesRegex(cli.CliError, "EXECUTION_NOT_APPROVED"):
                cli.OpenCodeCliBackend().run(PILOT_PROMPT)
            with self.assertRaisesRegex(cli.CliError, "INVALID_PROMPT"):
                cli.OpenCodeCliBackend(approved=True).run("  ")
            which.assert_not_called()

    def test_exact_command_default_model_no_auto_no_server(self):
        def fake(argv, **kwargs):
            for line in sample():
                kwargs["on_line"](line)
            self.assertTrue(Path(kwargs["cwd"]).is_dir())
            self.assertEqual(list(Path(kwargs["cwd"]).iterdir()), [])
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=fake) as run:
            result = cli.OpenCodeCliBackend(approved=True).run("synthetic task", timeout=3600)
            self.assertEqual(result.text, "\n\nOK")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][1:],
                             ["run", "--format", "json", "--archived"])
            self.assertEqual(run.call_args.kwargs["input_data"], b"synthetic task")
            self.assertTrue(run.call_args.kwargs["live"])

    def test_flag_like_and_multiline_prompt_is_data_not_arguments(self):
        prompt = "--auto\nПривет, 世界!\n  trailing spaces  "
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=lambda argv, **kw: [kw["on_line"](x) for x in sample()]) as run:
            cli.OpenCodeCliBackend(approved=True).run(prompt)
            self.assertEqual(run.call_args.args[0][1:], ["run", "--format", "json", "--archived"])
            self.assertEqual(run.call_args.kwargs["input_data"], prompt.encode("utf-8"))

    def test_explicit_session_only_and_correlation_from_first_event(self):
        with tempfile.TemporaryDirectory() as cwd, \
             patch.object(cli.shutil, "which", return_value="opencode.exe"), \
             patch.object(cli, "_run_process",
                          side_effect=lambda argv, **kw: [kw["on_line"](x) for x in sample()]) as run:
            backend = cli.OpenCodeCliBackend(approved=True)
            result = backend.run("follow-up only", cwd=cwd, session_id="ses_fixture")
            self.assertEqual(result.session_id, "ses_fixture")
            self.assertEqual(run.call_args.args[0][1:],
                             ["run", "--format", "json", "--session", "ses_fixture"])
            self.assertEqual(run.call_args.kwargs["input_data"], b"follow-up only")
            self.assertIsNone(run.call_args.kwargs["deadline"])
            with self.assertRaisesRegex(cli.CliError, "EVENT_CORRELATION_FAILED"):
                backend.run("follow-up", cwd=cwd, session_id="ses_other")
            self.assertEqual(run.call_count, 2)
            for invalid in ("--continue", "ses_x\n", "ses_../../x", "", 42):
                with self.assertRaisesRegex(cli.CliError, "INVALID_SESSION_ID"):
                    backend.run("follow-up", cwd=cwd, session_id=invalid)
            with self.assertRaisesRegex(cli.CliError, "INVALID_WORK_DIRECTORY"):
                backend.run("follow-up", session_id="ses_fixture")
            self.assertEqual(run.call_count, 2)

    def test_no_retry_on_incompatible_output_or_timeout(self):
        for failure in ("INVALID_JSON", "TIMEOUT", "CLI_EXIT_FAILED", "CLI_STDIN_WRITE_FAILED"):
            with self.subTest(failure=failure):
                with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                        patch.object(cli, "_run_process",
                                     side_effect=cli.CliError(failure, remote_state_unknown=True)) as run:
                    with self.assertRaises(cli.CliError) as err:
                        cli.OpenCodeCliBackend(approved=True).run(PILOT_PROMPT)
                    self.assertEqual(err.exception.code, failure)
                    self.assertTrue(err.exception.remote_state_unknown)
                    run.assert_called_once()
                    self.assertEqual(run.call_args.args[0][1], "run")


class PilotReportTest(unittest.TestCase):
    def test_report_sanitized_and_explicit_flag(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from tools import opencode_smoke
        parser = cli._TextEvents()
        for line in sample():
            parser.feed(line)
        result = parser.result(3)
        with patch.object(cli.OpenCodeCliBackend, "run", return_value=result) as run, \
                patch.object(sys, "argv", ["smoke", "--cli-pilot"]), redirect_stdout(StringIO()) as out:
            self.assertEqual(opencode_smoke.main(), 0)
            report = json.loads(out.getvalue().splitlines()[-1])
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["model"], "NOT_REPORTED")
            self.assertNotIn("ses_fixture", out.getvalue())
            run.assert_called_once_with(PILOT_PROMPT)
        with patch.object(cli.OpenCodeCliBackend, "run") as run, \
                patch.object(sys, "argv", ["smoke", "--self-test", "--cli-pilot"]):
            self.assertEqual(opencode_smoke.main(), 1)
            run.assert_not_called()

    def test_report_has_actual_event_trace_on_success_and_failure(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from tools import opencode_smoke
        start, text, finish = sample()
        # Exercise the true backend and process parser with a local Python child,
        # not a corporate CLI invocation. Output never reaches the console.
        real_run = cli._run_process
        for lines, expected, returncode in (
            ([start, event("reasoning", 4, text="PRIVATE_REASONING"), text, finish], "PASS", 0),
            ([start, b'{"type":"PRIVATE_KIND","part":{"type":"PRIVATE_PART"}}', text, finish], "UNVERIFIED_EVENTS", 1),
            ([start, event("tool_use", 4, type="tool"), text, finish], "TOOL_EVENTS_OBSERVED", 1),
            ([start, b'{"type":"error","error":{"message":"PRIVATE_ERROR"}}'], "CLI_ERROR_EVENT", 1),
            ([start, text], "INCOMPLETE_STEP", 1),
        ):
            with self.subTest(expected=expected):
                def fake(argv, **kwargs):
                    data = b"\n".join(lines) + b"\n"
                    real_run([sys.executable, "-B", "-c",
                              "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(" + repr(data) + ")"], **kwargs)

                with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                        patch.object(cli, "_run_process", side_effect=fake) as run, \
                        patch.object(sys, "argv", ["smoke", "--cli-pilot"]), redirect_stdout(StringIO()) as out:
                    self.assertEqual(opencode_smoke.main(), returncode)
                    run.assert_called_once()
                report = json.loads(out.getvalue().splitlines()[-1])
                self.assertEqual(report["status"], expected)
                self.assertEqual(len(report["event_diagnostics"]), len(lines))
                if expected in ("CLI_ERROR_EVENT", "INCOMPLETE_STEP"):
                    self.assertTrue(report["remote_state_unknown"])
                self.assertNotIn("PRIVATE", out.getvalue())
                self.assertNotIn("fixture", out.getvalue())
                self.assertNotIn("sessionID", out.getvalue())
                self.assertNotIn(PILOT_PROMPT, out.getvalue())

    def test_trace_does_not_leak_across_runs(self):
        backend = cli.OpenCodeCliBackend(approved=True)
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=lambda argv, **kw: [kw["on_line"](x) for x in sample()]):
            backend.run(PILOT_PROMPT)
        self.assertEqual(len(backend.event_diagnostics), 3)
        with self.assertRaisesRegex(cli.CliError, "INVALID_PROMPT"):
            backend.run("")
        self.assertEqual(backend.event_diagnostics, ())


class ProcessTest(unittest.TestCase):
    def run_child(self, code, *, timeout=None, cancel=None, on_line=lambda line: None, input_data=None):
        with tempfile.TemporaryDirectory() as cwd:
            cli._run_process([sys.executable, "-B", "-c", code], cwd=cwd,
                             deadline=None if timeout is None else monotonic() + timeout, cancel=cancel,
                             on_line=on_line, live=True, input_data=input_data)

    def test_real_pipe_partial_line_and_exit(self):
        lines = []
        self.run_child("import sys; sys.stdout.write('one\\ntwo'); sys.stdout.flush()",
                       on_line=lines.append)
        self.assertEqual(lines, [b"one", b"two"])
        lines.clear()
        self.run_child("import sys; sys.stdout.buffer.write(b'one\\r\\ntwo')", on_line=lines.append)
        self.assertEqual(lines, [b"one", b"two"])
        with self.assertRaisesRegex(cli.CliError, "CLI_EXIT_FAILED"):
            self.run_child("print('private'); raise SystemExit(3)")

    def test_timeout_cancel_and_output_limits(self):
        with self.assertRaises(cli.CliError) as err:
            self.run_child("import time; time.sleep(10)", timeout=0.15)
        self.assertEqual(err.exception.code, "TIMEOUT")
        self.assertTrue(err.exception.remote_state_unknown)
        cancel = threading.Event()
        timer = threading.Timer(0.2, cancel.set)
        timer.start()
        try:
            with self.assertRaisesRegex(cli.CliError, "CANCELLED"):
                self.run_child("import time; time.sleep(10)", cancel=cancel)
        finally:
            timer.cancel()
            timer.join()

    def test_large_utf8_stdin_and_stdout_concurrently(self):
        from hashlib import sha256
        payload = ("--auto\nПривет, 世界\n " * 30000).encode("utf-8")
        lines = []
        code = ("import sys, hashlib; "
                "sys.stdout.buffer.write(b'x'*300000+b'\\n'); sys.stdout.buffer.flush(); "
                "data=sys.stdin.buffer.read(); print(hashlib.sha256(data).hexdigest())")
        self.run_child(code, input_data=payload, on_line=lines.append, timeout=15)
        self.assertEqual(lines, [b"x"*300000, sha256(payload).hexdigest().encode("ascii")])

    def test_cancel_while_stdin_pipe_is_full(self):
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        try:
            with self.assertRaisesRegex(cli.CliError, "CANCELLED"):
                self.run_child("import time; time.sleep(10)", cancel=cancel, input_data=b"x"*1000000)
        finally:
            timer.cancel()
            timer.join()

    def test_closed_input_pipe_fails_without_success(self):
        with self.assertRaisesRegex(cli.CliError, "CLI_STDIN_WRITE_FAILED"):
            self.run_child("import sys; sys.stdin.close(); print('fake answer')",
                           input_data=b"x"*1000000, timeout=10)

    def test_large_stdout_blank_lines_and_many_events(self):
        parser = cli._TextEvents()
        with tempfile.TemporaryDirectory() as cwd:
            start, text, finish = sample()
            large = "x" * 300_000
            events = [start, *[event("reasoning", i, text="reason") for i in range(4, 204)],
                      event("text", 204, text=large), text, finish]
            Path(cwd, "synthetic.jsonl").write_bytes(b"\n" * 100 + b"\n".join(events))
            cli._run_process([sys.executable, "-B", "-c",
                              "import sys; from pathlib import Path; sys.stdout.buffer.write(Path('synthetic.jsonl').read_bytes())"],
                             cwd=cwd, deadline=None, cancel=None, on_line=parser.feed, live=True)
        self.assertEqual(parser.result(0).text, large + "\n\nOK")
        self.assertEqual(parser.event_count, 204)
        self.assertEqual(len(parser.diagnostics), cli.MAX_DIAGNOSTICS)


if __name__ == "__main__":
    unittest.main()
