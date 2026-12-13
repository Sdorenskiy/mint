"""Opt-in local document context limit. Never persist connection strings or drafts."""
import json
from hashlib import sha256
from pathlib import Path

from .text import atomic_write_json


def _path(cfg):
    scope = json.dumps([cfg.llm_base, cfg.llm_model], ensure_ascii=False)
    return Path.home() / ".mint" / "document-limits" / (sha256(scope.encode()).hexdigest() + ".json")


def load_window(cfg):
    if not cfg.llm_base or not cfg.llm_model:
        return None
    try:
        value = json.loads(_path(cfg).read_text(encoding="utf-8"))["window"]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return None
    return value if type(value) is int and 0 < value <= 4_000_000 else None


def save_window(cfg, value):
    if not cfg.llm_base or not cfg.llm_model:
        raise ValueError("Missing document model")
    if value is None:
        _path(cfg).unlink(missing_ok=True)
    elif type(value) is int and 0 < value <= 4_000_000:
        atomic_write_json(_path(cfg), {"window": value})
    else:
        raise ValueError("Invalid document limit")
