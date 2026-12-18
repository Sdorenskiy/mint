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


def event(kind, number, **fields):
    return json.dumps({"type": kind, "sessionID": "ses_fixture", "part": {
        "type": kind.replace("_", "-"), "sessionID": "ses_fixture",
        "messageID": "msg_fixture", "id": "prt_" + str(number), **fields}}).encode()


def sample():
    return [event("step_start", 1), event("text", 2, text="\n\nOK"),
            event("step_finish", 3, reason="stop", tokens={
                "input": 7264, "output": 4, "reasoning": 29, "cache": {"read": 0, "write": 0}})]


class EventTest(unittest.TestCase):
    def test_observed_fixture(self):
        parser = cli._TextEvents()
        for line in sample():
            parser.feed(line)
        result = parser.result(10)
        self.assertEqual(result.text, "OK")
        self.assertEqual(result.usage.input, 7264)
        self.assertEqual(result.usage.output, 4)
        self.assertEqual(result.usage.reasoning, 29)

    def test_reasoning_is_correlated_and_never_answer_or_diagnostic(self):
        start, text, finish = sample()
        parser = cli._TextEvents()
        for line in (start, event("reasoning", 4, text="PRIVATE_REASONING"), text,
                     event("reasoning", 5, text="PRIVATE_MORE"), finish):
            parser.feed(line)
        self.assertEqual(parser.result(5).text, "OK")
        self.assertEqual([e["event_type"] for e in parser.diagnostics],
                         ["step_start", "reasoning", "text", "reasoning", "step_finish"])
        self.assertTrue(all(e["status"] == "ACCEPTED" for e in parser.diagnostics))
        self.assertNotIn("PRIVATE", json.dumps(parser.diagnostics))
        self.assertNotIn("fixture", json.dumps(parser.diagnostics))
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
            ([], b'{"type":"PRIVATE_KIND","part":{"type":"PRIVATE_PART"}}',
             "UNKNOWN_EVENT_TYPE", "OTHER", "OTHER"),
            ([], b'{"type":[]}', "UNKNOWN_EVENT_TYPE", "INVALID_TYPE", "MISSING"),
            ([], b'{}', "UNKNOWN_EVENT_TYPE", "MISSING", "MISSING"),
            ([], b'{"type":"error","error":{"message":"PRIVATE_ERROR"}}',
             "CLI_ERROR_EVENT", "error", "MISSING"),
            ([start], event("tool_use", 4, input="PRIVATE_TOOL"),
             "TOOL_EVENT_FORBIDDEN", "tool_use", "tool-use"),
            ([start], event("text", 4, type="tool"),
             "TOOL_EVENT_FORBIDDEN", "text", "tool"),
            ([start], b'{"type":"text"}', "INVALID_EVENT_PART", "text", "MISSING"),
            ([start], b'{"type":"text","part":null}', "INVALID_EVENT_PART", "text", "INVALID_OBJECT"),
            ([start], event("text", 4, type="reasoning"),
             "EVENT_PART_TYPE_MISMATCH", "text", "reasoning"),
            ([start], event("step_start", 4), "DUPLICATE_STEP_START", "step_start", "step-start"),
            ([start, text, finish], event("reasoning", 4, text="PRIVATE_REASONING"),
             "EVENT_AFTER_FINISH", "reasoning", "reasoning"),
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
                report = json.dumps(parser.diagnostics)
                self.assertNotIn("PRIVATE", report)
                self.assertNotIn("fixture", report)
                self.assertNotIn("msg_other", report)
                self.assertNotIn("ses_other", report)

    def test_diagnostics_bounded(self):
        parser = cli._TextEvents()
        parser.feed(sample()[0])
        for i in range(2, cli.MAX_EVENTS + 1):
            parser.feed(event("reasoning", i, text="discarded"))
        with self.assertRaisesRegex(cli.CliError, "OUTPUT_LIMIT"):
            parser.feed(event("text", cli.MAX_EVENTS + 1, text="OK"))
        self.assertEqual(len(parser.diagnostics), cli.MAX_EVENTS)

    def test_fail_closed(self):
        start, text, finish = sample()
        for lines in ([text], [start, event("tool_use", 2)], [start, start],
                      [start, text, text], [start, event("text", 2, messageID="msg_other", text="OK")],
                      [start, text, event("step_finish", 3, reason="length")],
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
    def test_explicit_opt_in_and_synthetic_only(self):
        with patch.object(cli.shutil, "which") as which:
            with self.assertRaisesRegex(cli.CliError, "EXECUTION_NOT_APPROVED"):
                cli.OpenCodeCliBackend().run(cli.PILOT_PROMPT)
            with self.assertRaisesRegex(cli.CliError, "SYNTHETIC_PROMPT_ONLY"):
                cli.OpenCodeCliBackend(approved=True).run("private")
            which.assert_not_called()

    def test_exact_command_default_model_no_auto_no_server(self):
        def fake(argv, **kwargs):
            for line in sample():
                kwargs["on_line"](line)
            self.assertTrue(Path(kwargs["cwd"]).is_dir())
            self.assertEqual(list(Path(kwargs["cwd"]).iterdir()), [])
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=fake) as run:
            result = cli.OpenCodeCliBackend(approved=True).run(cli.PILOT_PROMPT)
            self.assertEqual(result.text, "OK")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][1:],
                             ["run", "--format", "json", "--archived", cli.PILOT_PROMPT])
            self.assertTrue(run.call_args.kwargs["live"])

    def test_no_retry_on_incompatible_output_or_timeout(self):
        for failure in ("INVALID_JSON", "TIMEOUT", "CLI_EXIT_FAILED"):
            with self.subTest(failure=failure):
                with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                        patch.object(cli, "_run_process",
                                     side_effect=cli.CliError(failure, remote_state_unknown=True)) as run:
                    with self.assertRaises(cli.CliError) as err:
                        cli.OpenCodeCliBackend(approved=True).run(cli.PILOT_PROMPT)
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
            run.assert_called_once_with(cli.PILOT_PROMPT)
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
            ([start, b'{"type":"PRIVATE_KIND","part":{"type":"PRIVATE_PART"}}'], "UNKNOWN_EVENT_TYPE", 1),
            ([start, b'{"type":"error","error":{"message":"PRIVATE_ERROR"}}'], "CLI_ERROR_EVENT", 1),
            ([start, text], "INCOMPLETE_STEP", 1),
        ):
            with self.subTest(expected=expected):
                def fake(argv, **kwargs):
                    data = b"\n".join(lines) + b"\n"
                    real_run([sys.executable, "-B", "-c",
                              "import sys; sys.stdout.buffer.write(" + repr(data) + ")"], **kwargs)

                with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                        patch.object(cli, "_run_process", side_effect=fake) as run, \
                        patch.object(sys, "argv", ["smoke", "--cli-pilot"]), redirect_stdout(StringIO()) as out:
                    self.assertEqual(opencode_smoke.main(), returncode)
                    run.assert_called_once()
                report = json.loads(out.getvalue().splitlines()[-1])
                self.assertEqual(report["status"], expected)
                self.assertEqual(len(report["event_diagnostics"]), len(lines))
                if returncode:
                    self.assertTrue(report["remote_state_unknown"])
                self.assertNotIn("PRIVATE", out.getvalue())
                self.assertNotIn("fixture", out.getvalue())
                self.assertNotIn("sessionID", out.getvalue())
                self.assertNotIn(cli.PILOT_PROMPT, out.getvalue())

    def test_trace_does_not_leak_across_runs(self):
        backend = cli.OpenCodeCliBackend(approved=True)
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=lambda argv, **kw: [kw["on_line"](x) for x in sample()]):
            backend.run(cli.PILOT_PROMPT)
        self.assertEqual(len(backend.event_diagnostics), 3)
        with self.assertRaisesRegex(cli.CliError, "SYNTHETIC_PROMPT_ONLY"):
            backend.run("not allowed")
        self.assertEqual(backend.event_diagnostics, ())


class ProcessTest(unittest.TestCase):
    def run_child(self, code, *, timeout=5, cancel=None, on_line=lambda line: None):
        with tempfile.TemporaryDirectory() as cwd:
            cli._run_process([sys.executable, "-B", "-c", code], cwd=cwd,
                             deadline=monotonic() + timeout, cancel=cancel,
                             on_line=on_line, live=True)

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
        with self.assertRaisesRegex(cli.CliError, "OUTPUT_LIMIT"):
            self.run_child("print('x' * 100000)")
        with self.assertRaisesRegex(cli.CliError, "OUTPUT_LIMIT"):
            self.run_child("print('x\\n' * 100)")
        with self.assertRaisesRegex(cli.CliError, "OUTPUT_LIMIT"):
            self.run_child("print(('x' * 50000 + '\\n') * 8)")


if __name__ == "__main__":
    unittest.main()
