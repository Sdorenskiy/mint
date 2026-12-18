"""Optional OpenCode V1 transport and session lifecycle. No model calls."""
import json
import os
import re
import base64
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


def _request(config, method, path, body=None):
    host, port, _, auth = config
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        headers = {"Authorization": "Basic " + auth, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise OpenCodeError("OpenCode request rejected")
        raw = response.read(16385)
        if len(raw) > 16384:
            raise OpenCodeError("OpenCode health response too large")
        return json.loads(raw)
    except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError, RecursionError):
        raise OpenCodeError("OpenCode request failed") from None
    finally:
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
