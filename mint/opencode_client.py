"""Optional OpenCode V1 transport and session lifecycle. Experimental prompt transport."""
import json
import os
import re
import base64
import secrets
import threading
import socket
from contextvars import ContextVar
from time import monotonic, sleep, time_ns
import http.client
from dataclasses import dataclass
from urllib.parse import urlsplit

class OpenCodeError(ValueError):
    """Safe diagnostic without server response or credentials."""


class OpenCodeAuthRequired(OpenCodeError):
    """Health endpoint requires authentication (HTTP 401/403)."""

@dataclass(frozen=True)
class Health:
    version: str

def _connection(url, password, username, expected, *, public_health=False):
    try:
        url = urlsplit(url)
        if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1")
                or url.username is not None or url.password is not None
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError()
        if url.port == 0:
            raise ValueError()
        port = url.port or 80
        if public_health:
            if password is not None or username is not None:
                raise ValueError()
            auth = None
        else:
            if not password or not username or ":" in username:
                raise ValueError()
            auth = base64.b64encode((username + ":" + password).encode()).decode("ascii")
    except (ValueError, UnicodeError):
        raise OpenCodeError("Invalid OpenCode operator configuration") from None
    return url.hostname, port, expected, auth


def _configuration():
    """Read operator environment only; disabled by default."""
    if os.environ.get("MINT_OPENCODE_ENABLED") != "1":
        raise OpenCodeError("OpenCode disabled")
    expected = os.environ.get("MINT_OPENCODE_VERSION", "")
    if not re.fullmatch(r"1\.[0-9]+\.[0-9]+", expected):
        raise OpenCodeError("Invalid OpenCode operator configuration")
    return _connection(os.environ.get("MINT_OPENCODE_URL", "http://127.0.0.1:4096"),
                       os.environ.get("OPENCODE_SERVER_PASSWORD", ""),
                       os.environ.get("OPENCODE_SERVER_USERNAME", "opencode"), expected)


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
    if auth is None and (method != "GET" or path != "/global/health" or body is not None):
        raise OpenCodeError("Unauthenticated request forbidden")
    conn = http.client.HTTPConnection(host, port, timeout=min(5, _remaining()))
    watchdog = None
    try:
        headers = {"Accept": "application/json"}
        if auth is not None:
            headers["Authorization"] = "Basic " + auth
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
        if response.status in (401, 403) and auth is None:
            raise OpenCodeAuthRequired("OpenCode health requires authentication")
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


def discover_version(url, password, username="opencode"):
    """Read-only health discovery on an explicitly selected authenticated loopback server.

    Version discovery never enables execution or changes the pinned version.
    """
    config = _connection(url, password, username, None)
    return _discover_health(config)


def discover_public_health(url):
    """One explicit loopback GET, with no credential or execution permission."""
    return _discover_health(_connection(url, None, None, None, public_health=True))


def _discover_health(config):
    data = _request(config, "GET", "/global/health")
    version = data.get("version") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("healthy") is not True
            or not isinstance(version, str)
            or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", version)):
        raise OpenCodeError("OpenCode health/version response unsupported")
    return Health(version)


def _message_id():
    # V1 compares user and assistant IDs lexically. Reserve counter zero
    # before the server's first generated ID in the same millisecond.
    stamp = ((time_ns() // 1_000_000) << 12) & ((1 << 48) - 1)
    return f"msg_{stamp:012x}" + secrets.token_hex(7)


def _check_gateway(config, model):
    expected = os.environ.get("MINT_OPENCODE_GATEWAY_URL", "")
    try:
        url = urlsplit(expected)
        if (not url.hostname or url.scheme != "https" or url.username is not None
                or url.query or url.fragment or url.port == 0 or "\\" in expected
                or any(ch.isspace() for ch in expected)):
            raise ValueError()
    except ValueError:
        raise OpenCodeError("Invalid OpenCode gateway URL") from None
    # Config may contain credentials. Do not log it or propagate server data.
    cfg = _request(config, "GET", "/config", limit=1024 * 1024)
    provider = model["providerID"]
    selected = provider + "/" + model["modelID"]
    if (not isinstance(cfg, dict) or cfg.get("enabled_providers") != [provider]
            or cfg.get("model") != selected or cfg.get("small_model") != selected
            or cfg.get("mcp") or cfg.get("plugin")
            or cfg.get("permission") != {"*": "deny"}):
        raise OpenCodeError("OpenCode isolation policy mismatch")
    providers = cfg.get("provider")
    entry = providers.get(provider) if isinstance(providers, dict) else None
    if (not isinstance(entry, dict) or entry.get("npm") != "@ai-sdk/openai-compatible"
            or not isinstance(entry.get("options"), dict)
            or entry["options"].get("baseURL") != expected
            or not isinstance(entry.get("models"), dict)):
        raise OpenCodeError("OpenCode gateway mismatch")
    definition = entry["models"].get(model["modelID"])
    if (not isinstance(definition, dict) or "provider" in definition
            or definition.get("id", model["modelID"]) != model["modelID"]
            or not isinstance(definition.get("options", {}), dict)
            or "baseURL" in definition.get("options", {})):
        raise OpenCodeError("OpenCode model mismatch")


def _usage(info):
    tokens = info.get("tokens")
    if not isinstance(tokens, dict) or not isinstance(tokens.get("cache"), dict):
        raise OpenCodeError("Missing OpenCode usage")
    values = [tokens.get(k) for k in ("input", "output", "reasoning")]
    values.extend(tokens["cache"].get(k) for k in ("read", "write"))
    total = tokens.get("total", 0)
    if any(type(n) is not int or n < 0 for n in [*values, total]):
        raise OpenCodeError("Invalid OpenCode usage")
    return max(total, sum(values))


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
        self.tokens_used = 0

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
        if (_configuration() != self._config or
                os.environ.get("MINT_OPENCODE_EXPERIMENTAL_EXECUTION") != "1"):
            raise OpenCodeError("Experimental OpenCode execution disabled")
        provider = os.environ.get("MINT_OPENCODE_PROVIDER", "")
        model = os.environ.get("MINT_OPENCODE_MODEL", "")
        if any(not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", v) for v in (provider, model)):
            raise OpenCodeError("Explicit OpenCode provider and model required")
        return {"providerID": provider, "modelID": model}

    def submit(self, prompt, *, cancel=None):
        """Submit once; never automatically retry an ambiguous POST failure."""
        model = self._execution_policy()
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 24000:
            raise OpenCodeError("Invalid or oversized OpenCode prompt")
        with self._submit_lock:
            if self._closed or self._message_id is not None:
                raise OpenCodeError("OpenCode session already submitted")
            _health(self._config)
            raw = os.environ.get("MINT_OPENCODE_TOKEN_BUDGET", "")
            if not re.fullmatch(r"[1-9][0-9]{0,6}", raw):
                raise OpenCodeError("Explicit OpenCode token budget required")
            self._budget = int(raw)
            _check_gateway(self._config, model)
            if cancel is not None and cancel.is_set():
                raise OpenCodeError("OpenCode cancelled")
            self._model = model
            self._message_id = _message_id()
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
        replies = [item for item in data
                   if item["info"].get("role") == "assistant"
                   and item["info"].get("parentID") == self._message_id]
        if len(data) >= 20 or len(replies) > 1:
            raise OpenCodeError("Unexpected OpenCode message count")
        if any(item["info"].get("role") == "assistant" and
               item["info"].get("parentID") != self._message_id for item in data):
            raise OpenCodeError("Unexpected OpenCode assistant message")
        if not replies:
            return None
        reply = replies[0]
        info = reply["info"]
        if info.get("error") is not None:
            raise OpenCodeError("OpenCode assistant failed")
        if any(info.get(key) != value for key, value in self._model.items()):
            raise OpenCodeError("Unexpected OpenCode model")
        parts = reply["parts"]
        allowed = ("text", "reasoning", "step-start", "step-finish")
        if any(not isinstance(part, dict) or part.get("type") not in allowed for part in parts):
            raise OpenCodeError("Unexpected OpenCode tool or malformed part")
        self.tokens_used = max(self.tokens_used, _usage(info))
        if self.tokens_used > self._budget:
            raise OpenCodeError("OpenCode token budget exceeded")
        timing = info.get("time")
        if not isinstance(timing, dict) or timing.get("completed") is None:
            return None
        if (type(timing["completed"]) is not int or timing["completed"] <= 0
                or info.get("finish") != "stop" or not self.tokens_used):
            raise OpenCodeError("Invalid OpenCode completion")
        if self.status() != "idle":
            return None
        texts = [part.get("text") for part in parts if part.get("type") == "text"]
        if not texts or any(not isinstance(value, str) for value in texts) or not any(v.strip() for v in texts):
            raise OpenCodeError("Empty OpenCode reply")
        return "\n".join(texts)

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
        session.submit(prompt, cancel=cancel)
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
