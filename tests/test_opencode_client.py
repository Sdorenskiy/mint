import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.opencode_client import probe, OpenCodeError, Session, run_text

class ProbeTest(unittest.TestCase):
    def test_disabled(self):
        with patch.dict(os.environ, {}, clear=True), patch("http.client.HTTPConnection") as conn:
            with self.assertRaises(OpenCodeError):
                probe()
            conn.assert_not_called()

    def test_probe(self):
        env = {"MINT_OPENCODE_ENABLED": "1", "MINT_OPENCODE_VERSION": "1.2.3",
               "OPENCODE_SERVER_PASSWORD": "test-secret"}
        with patch.dict(os.environ, env, clear=True), patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"healthy":true,"version":"1.2.3"}'
            self.assertEqual(probe().version, "1.2.3")
            self.assertEqual(conn.return_value.request.call_args.args[:2], ("GET", "/global/health"))
            response.read.return_value = b'{"healthy":true,"version":"1.2.4"}'
            with self.assertRaises(OpenCodeError):
                probe()
            response.status = 302
            with self.assertRaises(OpenCodeError):
                probe()
            response.status = 200
            response.read.return_value = b"x" * 16385
            with self.assertRaises(OpenCodeError):
                probe()
            conn.return_value.close.assert_called()

    def test_remote_rejected(self):
        with patch.dict(os.environ, {"MINT_OPENCODE_ENABLED": "1",
                        "MINT_OPENCODE_URL": "http://example.com:4096"}, clear=True), patch("http.client.HTTPConnection") as conn:
            with self.assertRaises(OpenCodeError):
                probe()
            conn.assert_not_called()

class SessionTest(unittest.TestCase):
    def test_lifecycle(self):
        env = {"MINT_OPENCODE_ENABLED": "1", "MINT_OPENCODE_VERSION": "1.2.3",
               "OPENCODE_SERVER_PASSWORD": "test-secret"}
        with patch.dict(os.environ, env, clear=True), patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.side_effect = [
                b'{"healthy":true,"version":"1.2.3"}', b'{"id":"ses_test"}',
                b'{"ses_test":{"type":"busy"},"ses_other":{"type":"retry"}}', b'true']
            session = Session()
            self.assertEqual(session.status(), "busy")
            session.abort()
            self.assertEqual([call.args[:2] for call in conn.return_value.request.call_args_list],
                             [("GET", "/global/health"), ("POST", "/session"),
                              ("GET", "/session/status"), ("POST", "/session/ses_test/abort")])

    def test_bad_version_blocks_creation(self):
        env = {"MINT_OPENCODE_ENABLED": "1", "MINT_OPENCODE_VERSION": "1.2.3",
               "OPENCODE_SERVER_PASSWORD": "test-secret"}
        with patch.dict(os.environ, env, clear=True), patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"healthy":true,"version":"1.2.4"}'
            with self.assertRaises(OpenCodeError):
                Session()
            self.assertEqual(conn.return_value.request.call_count, 1)

def operator(model="test"):
    return {"MINT_OPENCODE_ENABLED": "1", "MINT_OPENCODE_VERSION": "1.2.3",
            "OPENCODE_SERVER_PASSWORD": "test-secret", "MINT_OPENCODE_EXPERIMENTAL_EXECUTION": "1",
            "MINT_OPENCODE_PROVIDER": "gateway", "MINT_OPENCODE_MODEL": model,
            "MINT_OPENCODE_TOKEN_BUDGET": "100", "MINT_OPENCODE_GATEWAY_URL": "https://example.invalid/v1"}


def config(model="test"):
    return {"enabled_providers": ["gateway"], "model": "gateway/" + model,
            "small_model": "gateway/" + model, "permission": {"*": "deny"},
            "provider": {"gateway": {"npm": "@ai-sdk/openai-compatible",
                                     "models": {model: {}},
                                     "options": {"baseURL": "https://example.invalid/v1"}}}}


def answer(mid):
    return {"info": {"sessionID": "ses_test", "role": "assistant", "parentID": mid,
                     "providerID": "gateway", "modelID": "test",
                     "finish": "stop", "time": {"completed": 1},
                     "tokens": {"input": 10, "output": 2, "reasoning": 0,
                                "cache": {"read": 3, "write": 0}}},
            "parts": [{"type": "text", "text": "answer"}]}


class ExecutionTest(unittest.TestCase):
    def test_experimental_transport(self):
        env = {"MINT_OPENCODE_ENABLED": "1", "MINT_OPENCODE_VERSION": "1.2.3",
               "OPENCODE_SERVER_PASSWORD": "test-secret"}
        with patch.dict(os.environ, env, clear=True), patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.side_effect = [b'{"healthy":true,"version":"1.2.3"}',
                                         b'{"id":"ses_test"}']
            session = Session()
            with self.assertRaises(OpenCodeError):
                session.submit("test")
            self.assertEqual(conn.return_value.request.call_count, 2)
            os.environ.update(operator("test/model"))
            response.read.side_effect = [b'{"healthy":true,"version":"1.2.3"}',
                                         json.dumps(config("test/model")).encode()]
            # A successful async request may return 204 with no JSON.
            def getresponse():
                response.status = 204 if conn.return_value.request.call_args.args[1].endswith("/prompt_async") else 200
                return response
            conn.return_value.getresponse.side_effect = getresponse
            message_id = session.submit("test")
            body = json.loads(conn.return_value.request.call_args.kwargs["body"])
            self.assertEqual(body["messageID"], message_id)
            self.assertEqual(body["tools"], {"*": False})
            self.assertEqual(body["model"]["providerID"], "gateway")
            response.read.side_effect = [b'[{"info":{"sessionID":"ses_test"},"parts":[]}]',
                                         b'[{"info":{"sessionID":"ses_other"},"parts":[]}]']
            self.assertEqual(len(session.messages()), 1)
            with self.assertRaises(OpenCodeError):
                session.messages()

    def test_correlated_completion_and_duplicate(self):
        env = operator()
        with patch.dict(os.environ, env, clear=True), patch("mint.opencode_client._request") as request:
            health = {"healthy": True, "version": "1.2.3"}
            request.side_effect = [health, {"id": "ses_test"}, health, config(), None]
            session = Session()
            mid = session.submit("test")
            request.side_effect = None
            request.return_value = health
            with self.assertRaises(OpenCodeError):
                session.submit("again")
            reply = answer(mid)
            with patch.object(session, "messages", return_value=[]), patch.object(session, "status", return_value="idle"):
                self.assertIsNone(session.result())
            with patch.object(session, "messages", return_value=[reply]), patch.object(session, "status", return_value="idle"):
                self.assertEqual(session.result(), "answer")
                reply["info"]["parentID"] = "msg_other"
                with self.assertRaises(OpenCodeError):
                    session.result()
                reply["info"]["parentID"] = mid
                reply["info"]["error"] = {"name": "failure"}
                with self.assertRaises(OpenCodeError):
                    session.result()

    def test_ambiguous_submit_cannot_retry(self):
        env = operator()
        with patch.dict(os.environ, env, clear=True), patch("mint.opencode_client._request") as request:
            health = {"healthy": True, "version": "1.2.3"}
            request.side_effect = [health, {"id": "ses_test"}, health, config(), OpenCodeError("failed"), health]
            session = Session()
            with self.assertRaises(OpenCodeError):
                session.submit("test")
            with self.assertRaises(OpenCodeError):
                session.submit("test")
            with self.assertRaises(OpenCodeError):
                session.result()
            self.assertEqual(request.call_count, 5)


    def test_policy_rejected_before_post(self):
        health = {"healthy": True, "version": "1.2.3"}
        for change in ({"permission": {"*": "allow"}}, {"mcp": {"other": {}}},
                       {"enabled_providers": ["gateway", "other"]}, {"plugin": ["other"]},
                       {"small_model": "other/test"}, {"provider": {}}):
            with self.subTest(change=change), patch.dict(os.environ, operator(), clear=True), \
                    patch("mint.opencode_client._request") as req:
                req.side_effect = [health, {"id": "ses_test"}, health, {**config(), **change}]
                with self.assertRaises(OpenCodeError):
                    Session().submit("test")
                self.assertEqual(req.call_args.args[2], "/config")

    def test_gateway_pin_and_budget_required(self):
        for key, value in (("MINT_OPENCODE_GATEWAY_URL", "https://other.invalid/v1"),
                           ("MINT_OPENCODE_GATEWAY_URL", "http://example.invalid/v1"),
                           ("MINT_OPENCODE_TOKEN_BUDGET", "0")):
            with patch.dict(os.environ, {**operator(), key: value}, clear=True), \
                    patch("mint.opencode_client._health"), patch("mint.opencode_client._request") as req:
                req.side_effect = [{"id": "ses_test"}, config()]
                with self.assertRaises(OpenCodeError):
                    Session().submit("test")
                self.assertFalse(any(c.args[2].endswith("prompt_async") for c in req.call_args_list))

    def test_usage_and_tool_violations_abort_before_idle(self):
        for case in ("overflow", "missing", "tool", "wrong_model"):
            with self.subTest(case=case), patch.dict(os.environ, operator(), clear=True), \
                    patch("mint.opencode_client._health"), patch("mint.opencode_client._request") as req:
                def respond(cfg, method, path, body=None, **kwargs):
                    if path == "/session":
                        return {"id": "ses_test"}
                    if path == "/config":
                        return config()
                    if path.endswith("/prompt_async"):
                        self.assertRegex(body["messageID"], r"^msg_[0-9a-f]{26}$")
                        self.reply = answer(body["messageID"])
                        return None
                    if "/message?" in path:
                        info = self.reply["info"]
                        info["time"] = {}
                        if case == "overflow":
                            info["tokens"]["total"] = 101
                        elif case == "missing":
                            del info["tokens"]
                        elif case == "tool":
                            self.reply["parts"].append({"type": "tool"})
                        else:
                            info["modelID"] = "other"
                        return [self.reply]
                    return True
                req.side_effect = respond
                with self.assertRaises(OpenCodeError):
                    run_text("test")
                self.assertEqual([c.args[2] for c in req.call_args_list[-2:]],
                                 ["/session/ses_test/abort", "/session/ses_test"])
                self.assertEqual(req.call_args.args[1], "DELETE")

    def test_http_managed_text(self):
        from http.server import BaseHTTPRequestHandler
        from socket import socketpair
        from types import SimpleNamespace
        from threading import Thread
        paths = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_call(self):
                paths.append((self.command, self.path))
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path.endswith("/prompt_async"):
                    self.server.mid = body["messageID"]
                    self.send_response(204)
                    self.end_headers()
                    return
                data = {"/global/health": {"healthy": True, "version": "1.2.3"},
                        "/session": {"id": "ses_test"}, "/config": config(),
                        "/session/status": {}, "/session/ses_test": True}
                if "/message?" in self.path:
                    payload = [answer(self.server.mid)]
                else:
                    payload = data[self.path]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            do_GET = do_POST = do_DELETE = handle_call

        server = SimpleNamespace()
        threads = []

        def serve(sock):
            with sock:
                Handler(sock, ("127.0.0.1", 0), server)

        def connect(connection):
            client, peer = socketpair()
            client.settimeout(5)
            thread = Thread(target=serve, args=(peer,), daemon=True)
            threads.append(thread)
            thread.start()
            connection.sock = client

        with patch("http.client.HTTPConnection.connect", connect), patch.dict(os.environ, operator(), clear=True):
            self.assertEqual(run_text("test"), "answer")
        for thread in threads:
            thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(paths[-1], ("DELETE", "/session/ses_test"))


class ManagedTest(unittest.TestCase):
    def test_success_and_cleanup(self):
        with patch("mint.opencode_client.Session") as factory, patch("mint.opencode_client.sleep"):
            session = factory.return_value
            session.result.side_effect = [None, "done"]
            self.assertEqual(run_text("test"), "done")
            session.submit.assert_called_once_with("test", cancel=None)
            session.abort.assert_not_called()
            session.close.assert_called_once()

    def test_timeout_rejects_late_result(self):
        with patch("mint.opencode_client.Session") as factory, patch("mint.opencode_client.monotonic") as clock:
            clock.return_value = 0
            session = factory.return_value
            def late():
                clock.return_value = 2
                return "too late"
            session.result.side_effect = late
            with self.assertRaisesRegex(OpenCodeError, "deadline"):
                run_text("test", timeout=1)
            session.abort.assert_called_once()
            session.close.assert_called_once()

    def test_cancel_and_abort_failure(self):
        from threading import Event
        cancel = Event()
        with patch("mint.opencode_client.Session") as factory:
            session = factory.return_value
            session.result.side_effect = cancel.set
            session.abort.side_effect = OpenCodeError("abort failed")
            with self.assertRaisesRegex(OpenCodeError, "abort failed") as err:
                run_text("test", cancel=cancel)
            self.assertIn("cancelled", str(err.exception.__context__))
            session.close.assert_called_once()
            factory.reset_mock()
            with self.assertRaisesRegex(OpenCodeError, "cancelled"):
                run_text("test", cancel=cancel)
            factory.assert_not_called()

    def test_delete_is_scoped_and_idempotent(self):
        with patch("mint.opencode_client._configuration"), patch("mint.opencode_client._health"), \
                patch("mint.opencode_client._request", side_effect=[{"id": "ses_owned"}, False, True]) as req:
            session = Session()
            with self.assertRaises(OpenCodeError):
                session.close()
            session.close()
            session.close()
            self.assertEqual(req.call_count, 3)
            self.assertEqual(req.call_args.args[1:], ("DELETE", "/session/ses_owned"))

class DiscoveryTest(unittest.TestCase):
    def test_read_only_without_pinning(self):
        from mint.opencode_client import discover_version
        with patch.dict(os.environ, {}, clear=True), patch(
                "mint.opencode_client._request", return_value={"healthy": True, "version": "2.4.5"}) as req:
            self.assertEqual(discover_version("http://127.0.0.1:4096", "secret").version, "2.4.5")
            req.assert_called_once()
            self.assertEqual(req.call_args.args[1:], ("GET", "/global/health"))
            self.assertEqual(dict(os.environ), {})
            with self.assertRaises(OpenCodeError):
                probe()

    def test_reject_unsafe_discovery(self):
        from mint.opencode_client import discover_version
        with patch("mint.opencode_client._request") as req:
            for url in ("https://example.invalid", "http://example.invalid",
                        "http://127.0.0.1:0", "http://127.0.0.1/x",
                        "http://user@127.0.0.1"):
                with self.assertRaises(OpenCodeError):
                    discover_version(url, "secret")
            with self.assertRaises(OpenCodeError):
                discover_version("http://127.0.0.1", "")
            req.assert_not_called()

    def test_report_does_not_contain_response_or_credentials(self):
        from mint.opencode_client import discover_version, Health
        from tools.opencode_smoke import inspect_server
        with patch("mint.opencode_client._request", return_value={
                "healthy": True, "version": "private-data"}) as req:
            with self.assertRaises(OpenCodeError):
                discover_version("http://127.0.0.1", "secret")
        with patch("tools.opencode_smoke.discover_version", return_value=Health("1.9.3")):
            report = inspect_server("http://127.0.0.1:4096", "secret", "private-user")
            self.assertEqual(report, {"health": "PASS", "server_version": "1.9.3",
                                      "api_family": "V1_CANDIDATE"})
        with patch("tools.opencode_smoke.discover_version", return_value=Health("2.0.0")):
            self.assertEqual(inspect_server("http://127.0.0.1", "secret", "user")["api_family"],
                             "UNSUPPORTED")
        with patch("tools.opencode_smoke.discover_version", side_effect=OpenCodeError("private")):
            self.assertEqual(inspect_server("http://127.0.0.1", "secret", "user"),
                             {"health": "FAILED_OR_UNSUPPORTED"})

class PublicHealthTest(unittest.TestCase):
    def test_no_password_no_auth_header_and_only_health(self):
        from mint.opencode_client import discover_public_health
        with patch.dict(os.environ, {"OPENCODE_SERVER_PASSWORD": "private",
                                    "MINT_OPENCODE_ENABLED": "1"}, clear=True), \
                patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"healthy":true,"version":"1.2.3","private":"ignore"}'
            self.assertEqual(discover_public_health("http://[::1]:4096").version, "1.2.3")
            conn.assert_called_once_with("::1", 4096, timeout=5)
            conn.return_value.request.assert_called_once_with(
                "GET", "/global/health", body=None, headers={"Accept": "application/json"})

    def test_auth_rejected_redirect_and_invalid_urls(self):
        from mint.opencode_client import discover_public_health, _request
        from tools.opencode_smoke import inspect_server
        with patch("http.client.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            for url in ("http://example.invalid:4096", "http://localhost",
                        "http://127.0.0.1:0", "http://127.0.0.1/other",
                        "http://user:password@127.0.0.1", "http://127.0.0.1?secret",
                        "https://127.0.0.1"):
                with self.assertRaises(OpenCodeError):
                    discover_public_health(url)
            with self.assertRaises(OpenCodeError):
                _request(("127.0.0.1", 4096, None, None), "POST", "/session", {})
            with self.assertRaises(OpenCodeError):
                _request(("127.0.0.1", 4096, None, None), "GET", "/config")
            conn.assert_not_called()
            for status, expected in ((401, "AUTH_REQUIRED"), (403, "AUTH_REQUIRED"),
                                     (302, "FAILED_OR_UNSUPPORTED"), (500, "FAILED_OR_UNSUPPORTED")):
                response.status = status
                self.assertEqual(inspect_server("http://127.0.0.1:4096"), {"health": expected})
            self.assertEqual(conn.call_count, 4)
            response.read.assert_not_called()

    def test_execution_still_requires_password(self):
        with patch.dict(os.environ, {"MINT_OPENCODE_ENABLED": "1",
                                    "MINT_OPENCODE_VERSION": "1.2.3"}, clear=True), \
                patch("http.client.HTTPConnection") as conn:
            with self.assertRaises(OpenCodeError):
                Session()
            conn.assert_not_called()


class CliDiagnosticTest(unittest.TestCase):
    def test_allowlisted_report(self):
        from tools import opencode_smoke as smoke
        with patch.object(smoke.sys, "platform", "linux"), \
                patch.object(smoke.os, "access", return_value=True), \
                patch.object(smoke.os, "memfd_create", create=True), \
                patch.object(smoke, "_bounded_cli", side_effect=[
                    "private log\n1.2.3\n", "Commands:\n  opencode run [message]\n"
                    "  opencode serve\n  opencode private-secret\nOptions:\n  mcp\n"]) as run:
            report = smoke.inspect_cli("/approved/opencode")
            self.assertEqual(report["cli_version"], "1.2.3")
            self.assertEqual(report["cli_help_status"], "PASS")
            self.assertEqual(report["cli_commands"], {"run": True, "serve": True,
                                                     "attach": False, "mcp": False, "session": False})
            self.assertNotIn("private", json.dumps(report))
            self.assertEqual([call.args[-1] for call in run.call_args_list], ["--version", "--help"])

    def test_no_unsafe_fallback(self):
        from tools import opencode_smoke as smoke
        with patch.object(smoke.sys, "platform", "win32"), \
                patch.object(smoke, "_bounded_cli") as run:
            self.assertEqual(smoke.inspect_cli("opencode")["cli_version_status"], "SKIPPED_NO_ISOLATION")
            run.assert_not_called()
        with patch.object(smoke.sys, "platform", "linux"), \
                patch.object(smoke.os, "access", return_value=True), \
                patch.object(smoke.os, "memfd_create", create=True), \
                patch.object(smoke, "_bounded_cli", side_effect=OSError("private path")) as run:
            report = smoke.inspect_cli("/approved/opencode")
            self.assertEqual(report["cli_help_status"], "SKIPPED_ISOLATED_CHECK_FAILED")
            self.assertNotIn("private", json.dumps(report))
            run.assert_called_once()

    def test_sandbox_contract(self):
        from tools import opencode_smoke as smoke
        cmd = smoke._sandbox_command("/usr/bin/bwrap", "/approved/opencode", "--help", 4)
        for token in ("--unshare-all", "--clearenv", "--seccomp", "--ro-bind", "--die-with-parent"):
            self.assertIn(token, cmd)
        self.assertEqual(cmd[-3:], ["--", "/approved/opencode", "--help"])
        with self.assertRaises(ValueError):
            smoke._sandbox_command("/usr/bin/bwrap", "/approved/opencode", "serve", 4)

    def test_sanitized_parser(self):
        from tools import opencode_smoke as smoke
        self.assertIsNone(smoke._parse_version("version token: 1.2.3"))
        self.assertIsNone(smoke._parse_version("1.2.3\n1.2.4"))
        self.assertFalse(any(smoke._parse_help("Options:\n  run\n  mcp").values()))

if __name__ == "__main__":
    unittest.main()
