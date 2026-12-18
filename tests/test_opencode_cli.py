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
            if argv[-1] == "--version":
                kwargs["on_line"](b"opencode v2.2.7")
            else:
                for line in sample():
                    kwargs["on_line"](line)
            self.assertTrue(Path(kwargs["cwd"]).is_dir())
            self.assertEqual(list(Path(kwargs["cwd"]).iterdir()), [])
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=fake) as run:
            result = cli.OpenCodeCliBackend(approved=True).run(cli.PILOT_PROMPT)
            self.assertEqual(result.text, "OK")
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args.args[0][1:],
                             ["run", "--format", "json", "--archived", cli.PILOT_PROMPT])
            self.assertTrue(run.call_args.kwargs["live"])

    def test_version_formats(self):
        for lines, accepted in (
            ([b"2.2.7"], True), ([b"v2.2.7"], True),
            ([b"opencode v2.2.7"], True), ([b"opencode v2.2.8"], False),
            ([b"opencode v2.2."], False), ([b"opencode v2.2.7-extra"], False),
            ([b"banner", b"opencode v2.2.7"], False),
        ):
            with self.subTest(lines=lines):
                def fake(argv, **kw):
                    for line in lines if argv[-1] == "--version" else sample():
                        kw["on_line"](line)
                with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                        patch.object(cli, "_run_process", side_effect=fake) as run:
                    backend = cli.OpenCodeCliBackend(approved=True)
                    if accepted:
                        self.assertEqual(backend.run(cli.PILOT_PROMPT).text, "OK")
                        self.assertEqual(run.call_count, 2)
                    else:
                        with self.assertRaisesRegex(cli.CliError, "CLI_VERSION_UNSUPPORTED"):
                            backend.run(cli.PILOT_PROMPT)
                        run.assert_called_once()

    def test_version_gate_and_no_retry(self):
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=lambda argv, **kw: kw["on_line"](b"2.2.8")) as run:
            with self.assertRaisesRegex(cli.CliError, "CLI_VERSION_UNSUPPORTED"):
                cli.OpenCodeCliBackend(approved=True).run(cli.PILOT_PROMPT)
            run.assert_called_once()
        def broken(argv, **kw):
            if argv[-1] == "--version":
                kw["on_line"](b"2.2.7")
            else:
                raise cli.CliError("TIMEOUT", remote_state_unknown=True)
        with patch.object(cli.shutil, "which", return_value="opencode.exe"), \
                patch.object(cli, "_run_process", side_effect=broken) as run:
            with self.assertRaises(cli.CliError) as err:
                cli.OpenCodeCliBackend(approved=True).run(cli.PILOT_PROMPT)
            self.assertTrue(err.exception.remote_state_unknown)
            self.assertEqual(run.call_count, 2)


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
