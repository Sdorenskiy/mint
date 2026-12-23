"""Opt-in CLI transport for the existing corporate OpenCode installation."""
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
from collections import deque
from contextlib import nullcontext, suppress
from math import isfinite
from time import monotonic

from .agent_backend import AgentResult, AgentUsage

# This limits only the exported diagnostics, never the incoming event stream.
MAX_DIAGNOSTICS = 64

class CliError(RuntimeError):
    """Allowlisted status only; no CLI output, arguments or path in errors."""
    def __init__(self, code, *, remote_state_unknown=False):
        super().__init__(code)
        self.code = code
        self.remote_state_unknown = remote_state_unknown


def _integer(value):
    if type(value) is not int or value < 0:
        raise CliError("INVALID_USAGE")
    return value


def _usage(part):
    tokens = part.get("tokens")
    if not isinstance(tokens, dict) or not isinstance(tokens.get("cache"), dict):
        raise CliError("INVALID_USAGE")
    return AgentUsage(*(_integer(tokens.get(k)) for k in ("input", "output", "reasoning")),
                      *(_integer(tokens["cache"].get(k)) for k in ("read", "write")))


# Only fixed protocol labels enter sanitized diagnostics. In particular, an unknown
# event/part type is untrusted data, not a safe diagnostic string.
_EVENT_TYPES = ("step_start", "text", "reasoning", "step_finish", "tool_use", "error")
_PART_TYPES = ("step-start", "text", "reasoning", "step-finish", "tool", "tool-use", "error")
_ACCEPTED_TYPES = ("step_start", "text", "reasoning", "step_finish", "tool_use")


def _type_label(obj, allowed):
    if "type" not in obj:
        return "MISSING"
    kind = obj["type"]
    if not isinstance(kind, str):
        return "INVALID_TYPE"
    return kind if kind in allowed else "OTHER"


def valid_session_id(value):
    """Accept only an OpenCode session identifier, never options or arbitrary text."""
    return isinstance(value, str) and re.fullmatch(r"ses_[A-Za-z0-9_-]+", value) is not None


class _TextEvents:
    """Correlate a single CLI invocation, allowing any number of agent steps.

    Only text contributes to the result. Diagnostics keep the last N metadata
    records; counters include every event, including ones no longer retained.
    """
    def __init__(self, on_tool=None, on_step=None, session_id=None):
        self.on_tool = on_tool
        self.on_step = on_step
        self.step_text_start = self.step_tools_start = 0
        self.session = session_id
        self.message = None
        self.parts = set()
        self.text = []
        self.usage = None
        self.in_step = False
        self.finished = False
        self.diagnostics = deque(maxlen=MAX_DIAGNOSTICS)
        self.event_count = 0
        self.tool_count = 0
        self.unknown_count = 0

    def feed(self, raw):
        self.event_count += 1
        diagnostic = {
            "event": self.event_count,
            "phase": "IN_STEP" if self.in_step else "AFTER_FINISH" if self.finished else "BEFORE_START",
            "event_type": "NOT_PARSED",
            "part_type": "NOT_PARSED",
        }
        self.diagnostics.append(diagnostic)
        try:
            diagnostic["status"] = self._feed(raw, diagnostic)
        except CliError as error:
            diagnostic["status"] = error.code
            raise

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
        if kind == "error":
            raise CliError("CLI_ERROR_EVENT")
        # Future informational events must not interrupt the agent. The pilot
        # reports them as unverified rather than claiming full compatibility.
        if kind == "OTHER":
            self.unknown_count += 1
            return "UNRECOGNIZED"
        if kind not in _ACCEPTED_TYPES:
            raise CliError("INVALID_EVENT_TYPE")
        if not isinstance(part, dict):
            raise CliError("INVALID_EVENT_PART")
        expected = ("tool", "tool-use") if kind == "tool_use" else (kind.replace("_", "-"),)
        if part.get("type") not in expected:
            raise CliError("EVENT_PART_TYPE_MISMATCH")
        session, message, pid = event.get("sessionID"), part.get("messageID"), part.get("id")
        for value in (session, message, pid):
            if not isinstance(value, str) or not value:
                raise CliError("INVALID_EVENT_ID")
        if part.get("sessionID") != session or (self.session is not None and session != self.session):
            raise CliError("EVENT_CORRELATION_FAILED")
        if kind == "step_start":
            if self.in_step:
                raise CliError("UNEXPECTED_STEP_START")
            self.in_step = True
            self.finished = False
            self.session, self.message = session, message
            self.parts.clear()
            self.step_text_start, self.step_tools_start = len(self.text), self.tool_count
        elif not self.in_step or message != self.message:
            raise CliError("EVENT_CORRELATION_FAILED")
        if pid in self.parts:
            raise CliError("EVENT_CORRELATION_FAILED")
        self.parts.add(pid)
        if kind in ("text", "reasoning"):
            text = part.get("text")
            if not isinstance(text, str):
                raise CliError("INVALID_TEXT")
            if kind == "text":
                self.text.append(text)
        elif kind == "tool_use":
            self.tool_count += 1
            if self.on_tool is not None:
                self.on_tool(part)
        elif kind == "step_finish":
            reason = part.get("reason")
            if not isinstance(reason, str) or not reason:
                raise CliError("INVALID_FINISH_REASON")
            usage = _usage(part)
            if self.usage is None:
                self.usage = usage
            else:
                self.usage = AgentUsage(*(getattr(self.usage, field) + getattr(usage, field)
                                          for field in ("input", "output", "reasoning", "cache_read", "cache_write")))
            self.in_step = False
            self.finished = reason == "stop"
            if self.on_step is not None:
                self.on_step(reason, self.tool_count - self.step_tools_start,
                             "".join(self.text[self.step_text_start:]))
        return "ACCEPTED"

    def result(self, elapsed_ms, *, allow_empty_text=False):
        text = "".join(self.text)
        if not self.finished or self.in_step or (not allow_empty_text and not text.strip()) or self.usage is None:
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


def _run_process(argv, *, cwd, deadline, cancel, on_line, live=False, env=None, input_data=None, merge_stderr=False):
    """Send UTF-8 input via a pipe while reading stdout; no limits or retries."""
    if cancel is not None and cancel.is_set():
        raise CliError("CANCELLED")
    if deadline is not None and monotonic() >= deadline:
        raise CliError("TIMEOUT")
    try:
        proc = subprocess.Popen(argv, cwd=cwd,
                                stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge_stderr else subprocess.DEVNULL,
                                shell=False, start_new_session=os.name == "posix", env=env)
    except OSError:
        raise CliError("CLI_START_FAILED") from None
    chunks = queue.Queue(maxsize=8)
    stopped = threading.Event()
    input_done = threading.Event()
    input_failed = threading.Event()

    def writer():
        # Write concurrently: the agent can emit events before consuming all
        # input. A synchronous write could deadlock on two full OS pipes.
        try:
            with proc.stdin:
                remaining = memoryview(input_data)
                while remaining and not stopped.is_set():
                    count = os.write(proc.stdin.fileno(), remaining[:65536])
                    if count <= 0:
                        raise OSError("stdin write did not progress")
                    remaining = remaining[count:]
        except (OSError, ValueError):
            input_failed.set()
        finally:
            input_done.set()

    input_thread = None
    if input_data is not None:
        input_thread = threading.Thread(target=writer, daemon=True)
        input_thread.start()
    else:
        input_done.set()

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
    pending = bytearray()
    success = False
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise CliError("CANCELLED")
            if input_failed.is_set():
                raise CliError("CLI_STDIN_WRITE_FAILED")
            left = 0.05 if deadline is None else deadline - monotonic()
            if left <= 0:
                raise CliError("TIMEOUT")
            try:
                block = chunks.get(timeout=min(0.05, left))
            except queue.Empty:
                continue
            if block is None:
                raise CliError("CLI_READ_FAILED")
            # Split individual chunks; accumulate only the unfinished line.
            # No cap on bytes, line length or number of events.
            if not block:
                if pending.strip():
                    on_line(bytes(pending).removesuffix(b"\r"))
                break
            lines = block.split(b"\n")
            if len(lines) == 1:
                pending.extend(block)
                continue
            pending.extend(lines[0])
            for line in (pending, *lines[1:-1]):
                if cancel is not None and cancel.is_set():
                    raise CliError("CANCELLED")
                if line.strip():
                    on_line(bytes(line).removesuffix(b"\r"))
            pending = bytearray(lines[-1])
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                raise CliError("CANCELLED")
            if input_failed.is_set():
                raise CliError("CLI_STDIN_WRITE_FAILED")
            left = 0.05 if deadline is None else deadline - monotonic()
            if left <= 0:
                raise CliError("TIMEOUT")
            with suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=min(0.05, left))
        if proc.returncode != 0:
            raise CliError("CLI_EXIT_FAILED")
        # A successful exit is not sufficient if the request could not be
        # written completely. Keep cancellation operative even here.
        while not input_done.wait(0.05):
            if cancel is not None and cancel.is_set():
                raise CliError("CANCELLED")
            if deadline is not None and monotonic() >= deadline:
                raise CliError("TIMEOUT")
        if input_failed.is_set():
            raise CliError("CLI_STDIN_WRITE_FAILED")
        if cancel is not None and cancel.is_set():
            raise CliError("CANCELLED")
        if deadline is not None and monotonic() >= deadline:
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
        if input_thread is not None:
            input_thread.join(timeout=1)
        proc.stdout.close()


def cli_executable(env):
    executable = (shutil.which("opencode") if env is None else
                  shutil.which("opencode", path=env.get("PATH", os.defpath)))
    if not executable:
        raise CliError("CLI_NOT_FOUND")
    executable = os.path.abspath(executable)
    if os.name == "nt" and not executable.lower().endswith(".exe"):
        raise CliError("NATIVE_EXE_REQUIRED")
    return executable


class OpenCodeCliBackend:
    """Experimental transport, not a production permission boundary.

    The caller must explicitly approve the corporate CLI and permissions.
    Prompts are sent over stdin, never included in argv. OpenCode retains its
    own session and permission policies. An explicit operator-owned project
    directory may be selected to reuse its existing MCP settings.
    """
    def __init__(self, *, approved=False):
        self.approved = approved is True
        self._reset_diagnostics()

    def _reset_diagnostics(self):
        self.event_diagnostics = ()
        self.event_count = self.tool_count = self.unknown_count = 0

    def run(self, prompt, *, timeout=None, cancel=None, cwd=None, on_event=None, env=None, on_tool=None, on_step=None, on_raw_tool=None, session_id=None, allow_empty_text=False):
        self._reset_diagnostics()
        if not self.approved:
            raise CliError("EXECUTION_NOT_APPROVED")
        if not isinstance(prompt, str) or not prompt.strip():
            raise CliError("INVALID_PROMPT")
        try:
            input_data = prompt.encode("utf-8")
        except UnicodeEncodeError:
            raise CliError("INVALID_PROMPT") from None
        if timeout is not None and (type(timeout) not in (int, float) or timeout <= 0 or not isfinite(timeout)):
            raise CliError("INVALID_TIMEOUT")
        if cancel is not None and not isinstance(cancel, threading.Event):
            raise CliError("INVALID_CANCEL")
        if cancel is not None and cancel.is_set():
            raise CliError("CANCELLED")
        if cwd is not None and (not os.path.isabs(cwd) or not os.path.isdir(cwd)):
            raise CliError("INVALID_WORK_DIRECTORY")
        if session_id is not None:
            if not valid_session_id(session_id):
                raise CliError("INVALID_SESSION_ID")
            if cwd is None:
                raise CliError("INVALID_WORK_DIRECTORY")
        executable = cli_executable(env)
        start = monotonic()
        deadline = None if timeout is None else start + timeout
        directory = (tempfile.TemporaryDirectory(prefix="mint-opencode-pilot-")
                     if cwd is None else nullcontext(cwd))
        with directory as cwd:
            events = _TextEvents(on_tool=on_tool, on_step=on_step, session_id=session_id)

            def feed(raw):
                previous = len(events.text)
                tool_count = events.tool_count
                events.feed(raw)
                if on_raw_tool is not None and events.tool_count != tool_count:
                    # Diagnostic capture must not interrupt or retry the request.
                    with suppress(Exception):
                        on_raw_tool(raw)
                if on_event is not None:
                    on_event(events.event_count, events.tool_count, events.unknown_count,
                             events.text[-1] if len(events.text) > previous else "")
            try:
                argv = [executable, "run", "--format", "json"]
                argv += ["--archived"] if session_id is None else ["--session", session_id]
                _run_process(argv,
                             cwd=cwd, deadline=deadline, cancel=cancel, on_line=feed, live=True,
                             env=env, input_data=input_data)
                try:
                    return events.result(round((monotonic() - start) * 1000), allow_empty_text=allow_empty_text is True)
                except CliError as error:
                    raise CliError(error.code, remote_state_unknown=True) from None
            finally:
                self.event_diagnostics = tuple(events.diagnostics)
                self.event_count = events.event_count
                self.tool_count = events.tool_count
                self.unknown_count = events.unknown_count
