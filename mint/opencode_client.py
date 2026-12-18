"""Optional OpenCode V1 health probe. No sessions or model calls."""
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

def probe():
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
    conn = http.client.HTTPConnection(url.hostname, port, timeout=5)
    try:
        conn.request("GET", "/global/health", headers={"Authorization": "Basic " + auth,
                                                       "Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise OpenCodeError("OpenCode health request rejected")
        raw = response.read(16385)
        if len(raw) > 16384:
            raise OpenCodeError("OpenCode health response too large")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("healthy") is not True or data.get("version") != expected:
            raise OpenCodeError("OpenCode unhealthy or version mismatch")
        return Health(expected)
    except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError, RecursionError):
        raise OpenCodeError("OpenCode health request failed") from None
    finally:
        conn.close()
