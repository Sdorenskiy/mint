"""Opt-in synthetic text experiment against the installed corporate CLI."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from contextlib import suppress
from time import monotonic

from .agent_backend import AgentResult, AgentUsage

# Public synthetic fixture, not a production prompt or a permission boundary.
PILOT_PROMPT = "Не используй инструменты и не читай файлы. Ответь одним словом: OK"
MAX_BYTES = 262144
MAX_LINE = 65536
MAX_EVENTS = 64


class CliError(RuntimeError):
    """Allowlisted status only; no CLI output, arguments or path in errors."""
    def __init__(self, code, *, remote_state_unknown=False):
        super().__init__(code)
        self.code = code
        self.remote_state_unknown = remote_state_unknown


def _integer(value):
    if type(value) is not int or not 0 <= value <= 10**9:
        raise CliError("INVALID_USAGE")
    return value


def _usage(part):
    tokens = part.get("tokens")
    if not isinstance(tokens, dict) or not isinstance(tokens.get("cache"), dict):
        raise CliError("INVALID_USAGE")
    return AgentUsage(*(_integer(tokens.get(k)) for k in ("input", "output", "reasoning")),
                      *(_integer(tokens["cache"].get(k)) for k in ("read", "write")))


# Only fixed protocol labels can leave the parser. In particular, an unknown
# event/part type is untrusted data, not a safe diagnostic string.
_EVENT_TYPES = ("step_start", "text", "reasoning", "step_finish", "tool_use", "error")
_PART_TYPES = ("step-start", "text", "reasoning", "step-finish", "tool", "tool-use", "error")
_ACCEPTED_TYPES = ("step_start", "text", "reasoning", "step_finish")


def _type_label(obj, allowed):
    if "type" not in obj:
        return "MISSING"
    kind = obj["type"]
    if not isinstance(kind, str):
        return "INVALID_TYPE"
    return kind if kind in allowed else "OTHER"


class _TextEvents:
    """One correlated step; only text contributes to the answer.

    Reasoning parts are permitted but discarded. The bounded diagnostic is
    constructed from fixed labels, not a copy or redaction of raw output.
    """
    def __init__(self):
        self.session = None
        self.message = None
        self.parts = set()
        self.text = []
        self.usage = None
        self.started = False
        self.finished = False
        self.diagnostics = []

    def feed(self, raw):
        if len(self.diagnostics) >= MAX_EVENTS:
            raise CliError("OUTPUT_LIMIT")
        diagnostic = {
            "event": len(self.diagnostics) + 1,
            "phase": "AFTER_FINISH" if self.finished else "IN_STEP" if self.started else "BEFORE_START",
            "event_type": "NOT_PARSED",
            "part_type": "NOT_PARSED",
        }
        self.diagnostics.append(diagnostic)
        try:
            self._feed(raw, diagnostic)
        except CliError as error:
            diagnostic["status"] = error.code
            raise
        diagnostic["status"] = "ACCEPTED"

    def _feed(self, raw, diagnostic):
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            raise CliError("INVALID_JSON") from None
        if not isinstance(event, dict):
            raise CliError("INVALID_EVENT_OBJECT")
        kind = diagnostic["event_type"] = _type_label(event, _EVENT_TYPES)
        part = event.get("part")
        diagnostic["part_type"] = (
            _type_label(part, _PART_TYPES) if isinstance(part, dict) else
            "MISSING" if "part" not in event else "INVALID_OBJECT"
        )
        # These events are meaningful failures even if they have no part.
        if kind == "error":
            raise CliError("CLI_ERROR_EVENT")
        if kind == "tool_use" or diagnostic["part_type"] in ("tool", "tool-use"):
            raise CliError("TOOL_EVENT_FORBIDDEN")
        if kind not in _ACCEPTED_TYPES:
            raise CliError("UNKNOWN_EVENT_TYPE")
        if self.finished:
            raise CliError("EVENT_AFTER_FINISH")
        if not isinstance(part, dict):
            raise CliError("INVALID_EVENT_PART")
        if part.get("type") != kind.replace("_", "-"):
            raise CliError("EVENT_PART_TYPE_MISMATCH")
        session, message, pid = event.get("sessionID"), part.get("messageID"), part.get("id")
        for value, prefix in ((session, "ses"), (message, "msg"), (pid, "prt")):
            if not isinstance(value, str) or not re.fullmatch(prefix + r"_[A-Za-z0-9_-]{1,128}", value):
                raise CliError("INVALID_EVENT_ID")
        if part.get("sessionID") != session or pid in self.parts:
            raise CliError("EVENT_CORRELATION_FAILED")
        self.parts.add(pid)
        if kind == "step_start":
            if self.started:
                raise CliError("DUPLICATE_STEP_START")
            self.started = True
            self.session, self.message = session, message
            return
        if not self.started or (session, message) != (self.session, self.message):
            raise CliError("EVENT_CORRELATION_FAILED")
        if kind in ("text", "reasoning"):
            text = part.get("text")
            if not isinstance(text, str):
                raise CliError("INVALID_TEXT")
            if kind == "text":
                self.text.append(text)
        else:
            if part.get("reason") != "stop":
                raise CliError("INCOMPLETE_STEP")
            self.usage = _usage(part)
            self.finished = True

    def result(self, elapsed_ms):
        text = "".join(self.text).strip()
        if not self.finished or not text or self.usage is None:
            raise CliError("INCOMPLETE_STEP")
        return AgentResult(text, self.usage, elapsed_ms, self.session)


def _kill_local(proc):
    """Do not claim that killing the CLI cancels its background service."""
    if os.name == "posix":
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    elif proc.poll() is None:
        proc.kill()
    with suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=2)


def _run_process(argv, *, cwd, deadline, cancel, on_line, live=False):
    """Bound output/time and process lifetimes; never use a shell or retry."""
    if cancel is not None and cancel.is_set():
        raise CliError("CANCELLED")
    if monotonic() >= deadline:
        raise CliError("TIMEOUT")
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                shell=False, start_new_session=os.name == "posix")
    except OSError:
        raise CliError("CLI_START_FAILED") from None
    chunks = queue.Queue(maxsize=8)
    stopped = threading.Event()

    def put(value):
        while not stopped.is_set():
            try:
                chunks.put(value, timeout=0.05)
                return
            except queue.Full:
                pass

    def reader():
        try:
            while not stopped.is_set():
                data = os.read(proc.stdout.fileno(), 8192)
                put(data)
                if not data:
                    return
        except (OSError, ValueError):
            put(None)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    total = count = 0
    pending = b""
    success = False
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise CliError("CANCELLED")
            left = deadline - monotonic()
            if left <= 0:
                raise CliError("TIMEOUT")
            try:
                block = chunks.get(timeout=min(0.05, left))
            except queue.Empty:
                continue
            if block is None:
                raise CliError("CLI_READ_FAILED")
            total += len(block)
            if total > MAX_BYTES:
                raise CliError("OUTPUT_LIMIT")
            pending += block
            lines = pending.split(b"\n")
            pending = lines.pop()
            if not block and pending:
                lines.append(pending)
                pending = b""
            for line in lines:
                # Windows CLI may emit CRLF; normalize only the line delimiter.
                line = line.removesuffix(b"\r")
                count += 1
                if count > MAX_EVENTS or len(line) > MAX_LINE:
                    raise CliError("OUTPUT_LIMIT")
                if line.strip():
                    on_line(line)
            if len(pending) > MAX_LINE:
                raise CliError("OUTPUT_LIMIT")
            if not block:
                break
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                raise CliError("CANCELLED")
            left = deadline - monotonic()
            if left <= 0:
                raise CliError("TIMEOUT")
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=min(0.05, left))
        if proc.returncode != 0:
            raise CliError("CLI_EXIT_FAILED")
        if cancel is not None and cancel.is_set():
            raise CliError("CANCELLED")
        if monotonic() >= deadline:
            raise CliError("TIMEOUT")
        success = True
    except CliError as error:
        raise CliError(error.code, remote_state_unknown=live) from None
    except KeyboardInterrupt:
        raise CliError("CANCELLED", remote_state_unknown=live) from None
    finally:
        stopped.set()
        if not success:
            _kill_local(proc)
        thread.join(timeout=1)
        proc.stdout.close()


class OpenCodeCliBackend:
    """Prototype; deliberately accepts only the agreed public synthetic prompt.

    Operator must approve use of the configured corporate CLI and independently
    verify its permissions and network policy. No private prompt in argv.
    """
    def __init__(self, *, approved=False):
        self.approved = approved is True
        self.event_diagnostics = ()

    def run(self, prompt, *, timeout=60, cancel=None):
        self.event_diagnostics = ()
        if not self.approved:
            raise CliError("EXECUTION_NOT_APPROVED")
        if prompt != PILOT_PROMPT:
            raise CliError("SYNTHETIC_PROMPT_ONLY")
        if type(timeout) is not int or not 1 <= timeout <= 180:
            raise CliError("INVALID_TIMEOUT")
        if cancel is not None and not isinstance(cancel, threading.Event):
            raise CliError("INVALID_CANCEL")
        if cancel is not None and cancel.is_set():
            raise CliError("CANCELLED")
        executable = shutil.which("opencode")
        if not executable:
            raise CliError("CLI_NOT_FOUND")
        executable = os.path.abspath(executable)
        if os.name == "nt" and not executable.lower().endswith(".exe"):
            raise CliError("NATIVE_EXE_REQUIRED")
        start = monotonic()
        deadline = start + timeout
        with tempfile.TemporaryDirectory(prefix="mint-opencode-pilot-") as cwd:
            events = _TextEvents()
            try:
                _run_process([executable, "run", "--format", "json", "--archived", PILOT_PROMPT],
                             cwd=cwd, deadline=deadline, cancel=cancel, on_line=events.feed, live=True)
                try:
                    return events.result(round((monotonic() - start) * 1000))
                except CliError as error:
                    raise CliError(error.code, remote_state_unknown=True) from None
            finally:
                # Also expose accepted events up to a timeout, exit or parse error.
                self.event_diagnostics = tuple(events.diagnostics)
