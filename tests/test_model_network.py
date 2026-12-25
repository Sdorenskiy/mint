"""Native model network policy. Synthetic local HTTP only."""
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

import requests
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mint.model_network import model_request, origin, permitted


class PolicyTests(unittest.TestCase):
    def test_only_origins_and_no_secrets(self):
        with patch.dict(os.environ, {"MINT_MODEL_ORIGINS": "https://server.invalid:443"}):
            self.assertTrue(permitted("https://server.invalid/v1"))
            self.assertEqual(origin("https://server.invalid/v1?key=hidden"), "https://server.invalid")
            self.assertEqual(origin("https://user:password@server.invalid/v1"), "")
            send = Mock()
            for url in ("http://server.invalid/v1", "https://server.invalid:8443", "https://other.invalid"):
                with self.assertRaises(requests.exceptions.InvalidURL):
                    model_request(send, url)
            send.assert_not_called()
        with patch.dict(os.environ, {"MINT_MODEL_ORIGINS": ""}):
            model_request(send, "https://other.invalid")
            send.assert_called_once_with("https://other.invalid")

    def test_redirect_stops(self):
        paths = []

        class LocalHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                paths.append(self.path)
                self.send_response(307 if self.path == "/first" else 200)
                self.send_header("Location", "/next")
                self.end_headers()

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), LocalHandler) as server:
            url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {"MINT_MODEL_ORIGINS": url, "no_proxy": "127.0.0.1"}):
                    response = model_request(requests.post, url + "/first", timeout=5)
                    self.assertEqual(response.status_code, 307)
                    self.assertEqual(paths, ["/first"])
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
