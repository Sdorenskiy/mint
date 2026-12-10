"""Local operator policy: browser cannot supply executable paths or secrets."""
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path

from .mcp_client import MAX_ARGUMENTS, MCPClientError, load_config


def mcp_ui_enabled():
    return os.environ.get("MINT_MCP_UI", "").strip() == "1"


def operator_profiles():
    if not mcp_ui_enabled():
        raise MCPClientError("MCP UI disabled")
    path = os.environ.get("MINT_MCP_CONFIG", "").strip()
    if not path or not Path(path).is_absolute():
        raise MCPClientError("Absolute operator profile path required")
    return load_config(path)


def profile_fingerprint(server):
    return sha256(json.dumps(asdict(server), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def restricted_profile(server_id, fingerprint, tool_names):
    server = operator_profiles().get(server_id)
    if server is None or not server.enabled or profile_fingerprint(server) != fingerprint:
        raise MCPClientError("MCP profile changed or disabled")
    if (not isinstance(tool_names, (list, tuple)) or any(not isinstance(t, str) for t in tool_names)
            or len(set(tool_names)) != len(tool_names) or not set(tool_names) <= set(server.allowed_tools)):
        raise MCPClientError("MCP tool permission denied")
    return replace(server, allowed_tools=tuple(tool_names))


def parse_mcp_arguments(raw):
    try:
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_ARGUMENTS:
            raise ValueError("Size limit")
        obj = json.loads(raw)
        if not isinstance(obj, dict) or len(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")) > MAX_ARGUMENTS:
            raise ValueError("Expected bounded object")
        return obj
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise MCPClientError("Invalid or oversized MCP arguments") from None
