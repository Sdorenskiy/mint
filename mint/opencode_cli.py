"""Opt-in synthetic text experiment against the installed corporate CLI v2.2.7."""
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
CLI_VERSION = "2.2.7"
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


class _TextEvents:
    """Strict single-step contract observed in the v2.2.7 synthetic pilot."""
    def __init__(self):
        self.session = None
        self.message = None
        self.parts = set()
        self.text = []
        self.usage = None
        self.started = False
        self.finished = False

    def feed(self, raw):
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            raise CliError("INVALID_JSON") from None
        if not isinstance(event, dict) or not isinstance(event.get("part"), dict):
            raise CliError("UNEXPECTED_EVENT")
        kind = event.get("type")
        part = event["part"]
        if self.finished or kind not in ("step_start", "text", "step_finish"):
            raise CliError("UNEXPECTED_EVENT")
        if part.get("type") != kind.replace("_", "-"):
            raise CliError("UNEXPECTED_EVENT")
        session, message, pid = event.get("sessionID"), part.get("messageID"), part.get("id")
        for value, prefix in ((session, "ses"), (message, "msg"), (pid, "prt")):
            if not isinstance(value, str) or not re.fullmatch(prefix + r"_[A-Za-z0-9_-]{1,128}", value):
                raise CliError("INVALID_EVENT_ID")
        if part.get("sessionID") != session or pid in self.parts:
            raise CliError("EVENT_CORRELATION_FAILED")
        self.parts.add(pid)
        if kind == "step_start":
            if self.started:
                raise CliError("UNEXPECTED_EVENT")
            self.started = True
            self.session, self.message = session, message
            return
        if not self.started or (session, message) != (self.session, self.message):
            raise CliError("EVENT_CORRELATION_FAILED")
        if kind == "text":
            text = part.get("text")
            if not isinstance(text, str):
                raise CliError("INVALID_TEXT")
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

    def run(self, prompt, *, timeout=60, cancel=None):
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
            version = []
            _run_process([executable, "--version"], cwd=cwd, deadline=deadline,
                         cancel=cancel, on_line=version.append)
            accepted_versions = tuple(prefix + CLI_VERSION.encode() for prefix in (b"", b"v", b"opencode v"))
            if len(version) != 1 or version[0].strip() not in accepted_versions:
                raise CliError("CLI_VERSION_UNSUPPORTED")
            events = _TextEvents()
            _run_process([executable, "run", "--format", "json", "--archived", PILOT_PROMPT],
                         cwd=cwd, deadline=deadline, cancel=cancel, on_line=events.feed, live=True)
            try:
                return events.result(round((monotonic() - start) * 1000))
            except CliError as error:
                raise CliError(error.code, remote_state_unknown=True) from None
