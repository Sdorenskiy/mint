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
            os.environ.update(MINT_OPENCODE_EXPERIMENTAL_EXECUTION="1",
                              MINT_OPENCODE_PROVIDER="gateway", MINT_OPENCODE_MODEL="test/model")
            response.read.side_effect = [b'{"healthy":true,"version":"1.2.3"}']
            # A successful async request may return 204 with no JSON.
            def getresponse():
                response.status = 204 if conn.return_value.request.call_args.args[1].endswith("/prompt_async") else 200
                return response
            conn.return_value.getresponse.side_effect = getresponse
            message_id = session.submit("test")
            import json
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
        env = {"MINT_OPENCODE_ENABLED": "1", "MINT_OPENCODE_VERSION": "1.2.3",
               "OPENCODE_SERVER_PASSWORD": "test-secret", "MINT_OPENCODE_EXPERIMENTAL_EXECUTION": "1",
               "MINT_OPENCODE_PROVIDER": "gateway", "MINT_OPENCODE_MODEL": "test"}
        with patch.dict(os.environ, env, clear=True), patch("mint.opencode_client._request") as request:
            health = {"healthy": True, "version": "1.2.3"}
            request.side_effect = [health, {"id": "ses_test"}, health, None]
            session = Session()
            mid = session.submit("test")
            request.side_effect = None
            request.return_value = health
            with self.assertRaises(OpenCodeError):
                session.submit("again")
            reply = {"info": {"sessionID": "ses_test", "role": "assistant",
                              "parentID": mid, "finish": "stop", "time": {"completed": 1}},
                     "parts": [{"type": "text", "text": "answer"}]}
            with patch.object(session, "messages", return_value=[]), patch.object(session, "status", return_value="idle"):
                self.assertIsNone(session.result())
            with patch.object(session, "messages", return_value=[reply]), patch.object(session, "status", return_value="idle"):
                self.assertEqual(session.result(), "answer")
                reply["info"]["parentID"] = "msg_other"
                self.assertIsNone(session.result())
                reply["info"]["parentID"] = mid
                reply["info"]["error"] = {"name": "failure"}
                with self.assertRaises(OpenCodeError):
                    session.result()

    def test_ambiguous_submit_cannot_retry(self):
        env = {"MINT_OPENCODE_ENABLED": "1", "MINT_OPENCODE_VERSION": "1.2.3",
               "OPENCODE_SERVER_PASSWORD": "test-secret", "MINT_OPENCODE_EXPERIMENTAL_EXECUTION": "1",
               "MINT_OPENCODE_PROVIDER": "gateway", "MINT_OPENCODE_MODEL": "test"}
        with patch.dict(os.environ, env, clear=True), patch("mint.opencode_client._request") as request:
            health = {"healthy": True, "version": "1.2.3"}
            request.side_effect = [health, {"id": "ses_test"}, health, OpenCodeError("failed"), health]
            session = Session()
            with self.assertRaises(OpenCodeError):
                session.submit("test")
            with self.assertRaises(OpenCodeError):
                session.submit("test")
            with self.assertRaises(OpenCodeError):
                session.result()
            self.assertEqual(request.call_count, 4)


class ManagedTest(unittest.TestCase):
    def test_success_and_cleanup(self):
        with patch("mint.opencode_client.Session") as factory, patch("mint.opencode_client.sleep"):
            session = factory.return_value
            session.result.side_effect = [None, "done"]
            self.assertEqual(run_text("test"), "done")
            session.submit.assert_called_once_with("test")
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

if __name__ == "__main__":
    unittest.main()
