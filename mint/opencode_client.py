"""Optional OpenCode V1 transport and session lifecycle. Experimental prompt transport."""
import json
import os
import re
import base64
import uuid
import threading
import socket
from contextvars import ContextVar
from time import monotonic, sleep
import http.client
from dataclasses import dataclass
from urllib.parse import urlsplit

class OpenCodeError(ValueError):
    """Safe diagnostic without server response or credentials."""

@dataclass(frozen=True)
class Health:
    version: str

def _configuration():
    """Read operator environment only; disabled by default."""
    if os.environ.get("MINT_OPENCODE_ENABLED") != "1":
        raise OpenCodeError("OpenCode disabled")
    try:
        url = urlsplit(os.environ.get("MINT_OPENCODE_URL", "http://127.0.0.1:4096"))
        if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1")
                or url.username is not None or url.password is not None
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError()
        port = url.port or 80
        expected = os.environ.get("MINT_OPENCODE_VERSION", "")
        if not re.fullmatch(r"1\.[0-9]+\.[0-9]+", expected):
            raise ValueError()
        password = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
        if not password:
            raise ValueError()
        username = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode")
        auth = base64.b64encode((username + ":" + password).encode()).decode("ascii")
    except (ValueError, UnicodeError):
        raise OpenCodeError("Invalid OpenCode operator configuration") from None
    return url.hostname, port, expected, auth


_deadline = ContextVar("opencode_deadline", default=None)


def _remaining():
    deadline = _deadline.get()
    if deadline is None:
        return 5
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise OpenCodeError("OpenCode deadline exceeded")
    return remaining


def _interrupt(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # The response may already have closed the connection.


def _request(config, method, path, body=None, *, limit=16384, empty=False):
    host, port, _, auth = config
    conn = http.client.HTTPConnection(host, port, timeout=min(5, _remaining()))
    watchdog = None
    try:
        headers = {"Authorization": "Basic " + auth, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        # A socket inactivity timeout alone cannot stop a trickling response.
        conn.connect()
        watchdog = threading.Timer(min(5, _remaining()), _interrupt, (conn.sock,))
        watchdog.daemon = True
        watchdog.start()
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = conn.getresponse()
        if empty:
            if response.status != 204:
                raise OpenCodeError("OpenCode submission not confirmed")
            return None
        if response.status != 200:
            raise OpenCodeError("OpenCode request rejected")
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise OpenCodeError("OpenCode response too large")
        return json.loads(raw)
    except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError, RecursionError):
        raise OpenCodeError("OpenCode request failed") from None
    finally:
        if watchdog is not None:
            watchdog.cancel()
        conn.close()


def _health(config):
    data = _request(config, "GET", "/global/health")
    expected = config[2]
    if not isinstance(data, dict) or data.get("healthy") is not True or data.get("version") != expected:
        raise OpenCodeError("OpenCode unhealthy or version mismatch")
    return Health(expected)


def probe():
    return _health(_configuration())


class Session:
    """Handle for a session created by this client; never accept arbitrary IDs."""

    def __init__(self):
        self._config = _configuration()
        _health(self._config)
        data = _request(self._config, "POST", "/session", {})
        if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not re.fullmatch(r"ses_[A-Za-z0-9_-]{1,128}", data["id"]):
            raise OpenCodeError("Invalid OpenCode session response")
        self._id = data["id"]
        self._submit_lock = threading.Lock()
        self._message_id = None
        self._accepted = False
        self._closed = False

    def status(self):
        """Return only the status of this session, not other users' data."""
        data = _request(self._config, "GET", "/session/status")
        if not isinstance(data, dict):
            raise OpenCodeError("Invalid OpenCode status response")
        item = data.get(self._id, {"type": "idle"})
        if not isinstance(item, dict) or item.get("type") not in ("idle", "busy", "retry"):
            raise OpenCodeError("Invalid OpenCode session status")
        return item["type"]

    def abort(self):
        if _request(self._config, "POST", "/session/" + self._id + "/abort") is not True:
            raise OpenCodeError("OpenCode session abort not confirmed")


    def _execution_policy(self):
        # Operator attestation is NOT a sandbox or a verified permission policy.
        if os.environ.get("MINT_OPENCODE_EXPERIMENTAL_EXECUTION") != "1":
            raise OpenCodeError("Experimental OpenCode execution disabled")
        provider = os.environ.get("MINT_OPENCODE_PROVIDER", "")
        model = os.environ.get("MINT_OPENCODE_MODEL", "")
        if any(not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", v) for v in (provider, model)):
            raise OpenCodeError("Explicit OpenCode provider and model required")
        return {"providerID": provider, "modelID": model}

    def submit(self, prompt):
        """Submit once; never automatically retry an ambiguous POST failure."""
        model = self._execution_policy()
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 24000:
            raise OpenCodeError("Invalid or oversized OpenCode prompt")
        with self._submit_lock:
            if self._closed or self._message_id is not None:
                raise OpenCodeError("OpenCode session already submitted")
            _health(self._config)
            self._message_id = "msg_" + uuid.uuid4().hex
            body = {"messageID": self._message_id, "model": model, "tools": {"*": False},
                    "parts": [{"type": "text", "text": prompt}]}
            _request(self._config, "POST", "/session/" + self._id + "/prompt_async",
                     body, empty=True)
            self._accepted = True
            return self._message_id

    def messages(self):
        """Bounded raw message snapshot; no claims of completion or provenance."""
        self._execution_policy()
        data = _request(self._config, "GET", "/session/" + self._id + "/message?limit=20",
                        limit=1024 * 1024)
        if not isinstance(data, list) or len(data) > 20 or any(
                not isinstance(item, dict) or not isinstance(item.get("info"), dict)
                or item["info"].get("sessionID") != self._id
                or not isinstance(item.get("parts"), list) for item in data):
            raise OpenCodeError("Invalid OpenCode message response")
        return data

    def result(self):
        """Return correlated terminal text, or None while completion is unconfirmed.

        Provisional V1 contract; deliberately reject tool-driven completion.
        """
        if self._closed or not self._accepted:
            raise OpenCodeError("OpenCode submission not confirmed")
        data = self.messages()
        if self.status() != "idle":
            return None
        replies = [item for item in data
                   if item["info"].get("role") == "assistant"
                   and item["info"].get("parentID") == self._message_id]
        if any(item["info"].get("error") for item in replies):
            raise OpenCodeError("OpenCode assistant failed")
        if len(replies) != 1:
            return None
        reply = replies[0]
        info = reply["info"]
        completed = info.get("time", {})
        if not isinstance(completed, dict) or type(completed.get("completed")) not in (int, float) or not completed["completed"] > 0:
            return None
        if info.get("finish") != "stop":
            return None
        parts = reply["parts"]
        if any(not isinstance(part, dict) or part.get("type") == "tool" for part in parts):
            raise OpenCodeError("Unexpected OpenCode tool or malformed part")
        texts = [part.get("text") for part in parts if part.get("type") == "text"]
        if not texts or any(not isinstance(value, str) for value in texts):
            return None
        return "\n".join(texts) if any(value.strip() for value in texts) else None

    def close(self):
        """Delete only this client's session. Allow retry after failed cleanup."""
        with self._submit_lock:
            if self._closed:
                return
            if _request(self._config, "DELETE", "/session/" + self._id) is not True:
                raise OpenCodeError("OpenCode cleanup not confirmed")
            self._closed = True


def run_text(prompt, *, timeout=120, cancel=None):
    """Own a single session. cancel is an optional threading.Event."""
    if type(timeout) is not int or not 1 <= timeout <= 1800:
        raise OpenCodeError("Invalid OpenCode timeout")
    if cancel is not None and not isinstance(cancel, threading.Event):
        raise OpenCodeError("Invalid OpenCode cancellation signal")

    def check():
        if cancel is not None and cancel.is_set():
            raise OpenCodeError("OpenCode cancelled")
        return _remaining()

    session = None
    finished = False
    token = _deadline.set(monotonic() + timeout)
    try:
        check()
        session = Session()
        check()
        session.submit(prompt)
        while True:
            check()
            answer = session.result()
            delay = min(1, check())
            if answer is not None:
                finished = True
                return answer
            if cancel is None:
                sleep(delay)
            else:
                cancel.wait(delay)
    finally:
        _deadline.reset(token)
        # Give cleanup its own time even after expiry. Keep the original
        # failure in the exception chain if either cleanup step fails.
        if session is not None:
            try:
                if not finished and session._message_id is not None:
                    session.abort()
            finally:
                session.close()
