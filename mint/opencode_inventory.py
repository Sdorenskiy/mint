"""Session-only OpenCode status. Never expose raw CLI output or command details."""
from dataclasses import dataclass
from datetime import datetime
import re
from time import monotonic

from .opencode_cli import CliError, cli_executable, _run_process

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_ROW = re.compile(r"(?:[│┃|]\s*)?(?:[✓✔✗✘×●○•!⚠]\ufe0f?\s*)?([\w][\w.-]*)\s+(connected|disconnected|disabled|failed|error|needs authentication|needs auth|not connected|connecting|offline|enabled|unknown)", re.I)


@dataclass(frozen=True)
class Inventory:
    rows: tuple
    checked: str
    incomplete: bool = False
    unavailable: bool = False


def probe(cwd, env):
    rows = {}
    partial = empty = False

    def accept(raw):
        nonlocal partial, empty
        line = _ANSI.sub("", raw.decode("utf-8", "replace")).strip()
        if not line:
            return
        if line.lower() in ("no mcp servers configured", "no mcp servers configured."):
            empty = True
            return
        match = _ROW.fullmatch(line)
        if not match:
            partial = True
            return
        name, status = match.groups()
        status = status.lower()
        if name in rows and rows[name] != status:
            partial = True
            status = "unknown"
        rows[name] = status

    try:
        _run_process([cli_executable(env), "mcp", "list"], cwd=cwd, env=env,
                     deadline=monotonic() + 10, cancel=None, on_line=accept, merge_stderr=True)
    except (CliError, OSError, ValueError):
        return Inventory((), datetime.now().isoformat(timespec="seconds"), unavailable=True)
    return Inventory(tuple(rows.items()), datetime.now().isoformat(timespec="seconds"),
                     partial or bool(empty and rows), not rows and not empty)


def reported_servers(observations, names):
    """Only terminal calls with one unambiguous, known namespace."""
    found = set()
    for item in observations:
        if item.evidence not in ("direct", "execute_call") or item.state not in ("completed", "error"):
            continue
        matches = {name for name in names
                   for prefix in (name + ".", name + "_", "mcp__" + name + "__")
                   if item.tool.startswith(prefix) and len(item.tool) > len(prefix)}
        if len(matches) == 1:
            found.update(matches)
    return sorted(found)


def status_marks(result, now=None):
    """Snapshot indicators only, never infer permissions or actual use."""
    try:
        age = ((now or datetime.now()) - datetime.fromisoformat(result.checked)).total_seconds()
        stale = not 0 <= age < 300
    except (TypeError, ValueError):
        stale = True
    neutral = {"enabled", "unknown", "connecting"}
    marks = tuple("○" if stale or result.unavailable or status in neutral else
                  "✅" if status == "connected" else "⚠️" for _, status in result.rows)
    if result.unavailable or result.incomplete or "⚠️" in marks:
        summary = "⚠️"
    else:
        summary = "✅" if marks and set(marks) == {"✅"} else "○"
    return summary, marks, stale
