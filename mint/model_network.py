"""Optional origin policy for native model clients. No agent or MCP interception."""
import os
from urllib.parse import urlsplit

import requests


def origin(url, *, policy=False):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or "\\" in url or any(c.isspace() for c in url)
                or (policy and (parsed.path not in ("", "/") or parsed.query or parsed.fragment))):
            return ""
        host = parsed.hostname
        port = parsed.port
        if port == 0:
            return ""
        if ":" in host:
            host = "[" + host + "]"
        suffix = "" if port in (None, 443 if parsed.scheme == "https" else 80) else f":{port}"
        return f"{parsed.scheme}://{host}{suffix}"
    except (ValueError, TypeError, UnicodeError):
        return ""


def permitted(url):
    raw = os.environ.get("MINT_MODEL_ORIGINS", "")
    if not raw:
        return True
    allowed = {origin(item.strip(), policy=True) for item in raw.split(",")}
    if "" in allowed or not origin(url):
        return False
    try:
        prepared = requests.Request("GET", url).prepare()
    except (ValueError, requests.RequestException):
        return False
    return origin(prepared.url) in allowed and origin(prepared.url) == origin(url)


def model_request(send, url, **kwargs):
    if os.environ.get("MINT_MODEL_ORIGINS"):
        if not permitted(url):
            raise requests.exceptions.InvalidURL("MINT_MODEL_ORIGINS")
        kwargs["allow_redirects"] = False
    return send(url, **kwargs)
