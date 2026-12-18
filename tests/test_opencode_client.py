import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.opencode_client import probe, OpenCodeError, Session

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
            session.submit("test")
            import json
            body = json.loads(conn.return_value.request.call_args.kwargs["body"])
            self.assertEqual(body["tools"], {"*": False})
            self.assertEqual(body["model"]["providerID"], "gateway")
            response.read.side_effect = [b'[{"info":{"sessionID":"ses_test"},"parts":[]}]',
                                         b'[{"info":{"sessionID":"ses_other"},"parts":[]}]']
            self.assertEqual(len(session.messages()), 1)
            with self.assertRaises(OpenCodeError):
                session.messages()

if __name__ == "__main__":
    unittest.main()
