"""Session-local experimental Wiki question through the approved corporate CLI."""
from dataclasses import dataclass, replace
from hashlib import sha256
import os
import json
from time import monotonic
from threading import Event, Lock, Thread

from .agent_artifact import ArtifactResult
from .opencode_cli import CliError, OpenCodeCliBackend, valid_session_id
from .opencode_trace import configured_wikis, observe_tools, with_revisions
from .source_verification import SourceVerifier, Verification, verify_answer
from .agent_diagnostics import diagnostic_report, verification_report
from .version import MINT_VERSION
from .wiki_metrics import Interval


def wiki_ui_enabled():
    return os.environ.get("MINT_OPENCODE_UI", "").strip() == "1"


def wiki_work_directory():
    """Only the local operator may select the existing trusted agent project."""
    cwd = os.environ.get("MINT_OPENCODE_CWD", "")
    if not wiki_ui_enabled():
        raise CliError("EXECUTION_NOT_APPROVED")
    if not os.path.isabs(cwd) or not os.path.isdir(cwd):
        raise CliError("INVALID_WORK_DIRECTORY")
    return cwd


@dataclass(frozen=True)
class WikiSnapshot:
    status: str
    text: str
    counts: tuple
    result: object
    error: str
    remote_state_unknown: bool
    candidates: tuple = ()
    config_unavailable: bool = False
    observations: tuple = ()
    steps: tuple = ()
    verification: Verification = Verification()
    job_elapsed_ms: int | None = None
    wiki_mcp_interval: dict | None = None
    artifact: ArtifactResult | None = None
    input_cleanup_ok: bool | None = None
    input_cleanup_path: str = ""
    inventory_names: tuple = ()

    def split_answer(self):
        """Separate a terminal text-only step; never discard ambiguous text."""
        if self.status != "DONE" or not self.steps:
            return "", self.text, False
        i = len(self.steps)
        while i and self.steps[i - 1][0] == "stop" and self.steps[i - 1][1] == 0:
            i -= 1
        answer = "".join(step[2] for step in self.steps[i:])
        if not answer.strip() or "".join(step[2] for step in self.steps) != self.text:
            return "", self.text, False
        return "".join(step[2] for step in self.steps[:i]), answer, True


# All strings in the report are fixed schema categories. No raw data is serialized.
_REPORT_ERRORS = (
    "CANCELLED", "TIMEOUT", "INTERNAL_ERROR", "INVALID_JSON", "INVALID_EVENT_OBJECT",
    "CLI_ERROR_EVENT", "INVALID_EVENT_TYPE", "INVALID_EVENT_PART", "EVENT_PART_TYPE_MISMATCH",
    "INVALID_EVENT_ID", "EVENT_CORRELATION_FAILED", "UNEXPECTED_STEP_START", "INVALID_TEXT",
    "INVALID_FINISH_REASON", "INCOMPLETE_STEP", "CLI_START_FAILED", "CLI_STDIN_WRITE_FAILED",
    "CLI_READ_FAILED", "CLI_EXIT_FAILED", "EXECUTION_NOT_APPROVED", "INVALID_PROMPT",
    "INVALID_TIMEOUT", "INVALID_CANCEL", "INVALID_WORK_DIRECTORY", "CLI_NOT_FOUND",
    "NATIVE_EXE_REQUIRED", "INVALID_USAGE", "INVALID_SESSION_ID", "SESSION_NOT_CONTINUABLE",
)


def _metric(value):
    return value if type(value) is int and value >= 0 else None


def export_diagnostics(snapshot):
    """Build a versioned aggregate report only for terminal jobs."""
    if snapshot.status not in ("DONE", "ERROR", "CANCELLED"):
        return None
    result = snapshot.result
    usage = result.usage if result is not None else None
    report = {
        "schema_version": 2,
        "mint_version": MINT_VERSION,
        "adapter": "opencode",
        "status": snapshot.status,
        "error": (snapshot.error if snapshot.error in _REPORT_ERRORS else "unknown")
                 if snapshot.error or snapshot.status != "DONE" else None,
        "remote_state_unknown": snapshot.remote_state_unknown,
        "job_elapsed_ms": _metric(snapshot.job_elapsed_ms),
        "agent_elapsed_ms": _metric(result.elapsed_ms) if result is not None else None,
        "agent_reported_usage": {key: _metric(getattr(usage, key)) for key in
                                 ("input", "output", "reasoning", "cache_read", "cache_write")}
                                if usage is not None else None,
        "local_config": {
            "candidate_count": len(snapshot.candidates),
            "candidates_with_missing_hashes": sum(bool(c.missing_hash) for c in snapshot.candidates),
            "candidate_hash_counts_unknown": sum(c.missing_hash is None for c in snapshot.candidates),
            "config_unavailable": snapshot.config_unavailable,
        },
        "diagnostics": diagnostic_report(snapshot.counts, snapshot.observations),
        "verification": verification_report(snapshot.verification),
        "wiki_mcp_interval": snapshot.wiki_mcp_interval or {"status": "disabled"},
    }
    if snapshot.input_cleanup_ok is not None:
        report["input_cleanup_ok"] = snapshot.input_cleanup_ok
    if snapshot.artifact is not None:
        artifact = snapshot.artifact
        report["artifact"] = {
            "kind": artifact.kind if artifact.kind in ("md", "docx") else "unknown",
            "status": artifact.status if artifact.status in (
                "ready", "missing", "empty", "invalid_format", "unsafe_path", "unsafe_format",
                "unreadable", "changed", "cancelled", "not_completed"
            ) else "unknown",
            "bytes": len(artifact.data) if artifact.status == "ready" else None,
            "cleanup_ok": artifact.cleanup_ok,
        }
    return json.dumps(report, ensure_ascii=True, allow_nan=False, indent=2, sort_keys=True)


def _corporate_environment():
    """Do not inject MINT-local .env values into the previously approved CLI."""
    env = dict(os.environ)
    owned = env.pop("_MINT_DOTENV_KEYS", "").split(",")
    for key in filter(None, owned):
        env.pop(key, None)
    return env


def inventory_context():
    cwd = wiki_work_directory()
    env = _corporate_environment()
    # Keep only a fingerprint in session state. Never cache environment values.
    identity = sha256(json.dumps([os.path.realpath(cwd), env], sort_keys=True).encode()).digest()
    return identity, cwd, env


def wiki_config_candidates():
    """Read local candidate manifests only; no runtime or gateway calls."""
    candidates, unavailable = configured_wikis(wiki_work_directory(), _corporate_environment())
    return with_revisions(candidates), unavailable


class WikiJob:
    """One explicitly submitted question; worker never calls Streamlit."""
    def __init__(self, prompt, *, approved=False, capture_events=False, measure_wiki=False, previous=None, artifact_workspace=None, inventory_names=(),
                 verifier: SourceVerifier | None = None):
        if approved is not True:
            raise CliError("EXECUTION_NOT_APPROVED")
        cwd = wiki_work_directory()
        env = _corporate_environment()
        self._verify = verify_answer if verifier is None else verifier
        self._inventory_names = tuple(inventory_names)
        self._cwd = os.path.realpath(cwd)
        # Detect changes to the agent's environment selectors without retaining
        # their values. This cannot certify unchanged on-disk configuration.
        selectors = {k: v for k, v in env.items() if k.startswith("OPENCODE_") or k in (
            "PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
            "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR")}
        self._profile = sha256(json.dumps(selectors, sort_keys=True).encode("utf-8")).digest()
        self.prompt_hash = sha256(prompt.encode("utf-8")).hexdigest()
        self._lock = Lock()
        self._started = monotonic()
        self._finished = None
        self._cancel = Event()
        self._status = "RUNNING"
        self._parts = []
        self._counts = (0, 0, 0)
        self._result = None
        self._error = ""
        self._remote_state_unknown = False
        self._candidates = ()
        self._config_unavailable = False
        self._observations = []
        self._steps = []
        self._verification = Verification()
        self._capture_events = capture_events is True
        self._raw_events = []
        self._measure_wiki = measure_wiki is True
        self._wiki_mcp_interval = None
        self._artifact_workspace = artifact_workspace
        self._input_cleanup_ok = None
        self._input_cleanup_path = ""
        self._expects_file = artifact_workspace is not None and artifact_workspace.kind is not None
        self._artifact = (ArtifactResult(artifact_workspace.kind, "pending")
                          if self._expects_file else None)
        self._continued = False
        self._session_id = None
        if previous is not None:
            with previous._lock:
                if not previous._can_continue() or (previous._cwd, previous._profile) != (self._cwd, self._profile):
                    raise CliError("SESSION_NOT_CONTINUABLE")
                self._session_id = previous._result.session_id
                previous._continued = True
        self._thread = Thread(target=self._run, args=(prompt, cwd, env), daemon=True)
        claimed = False
        try:
            if artifact_workspace is not None:
                try:
                    artifact_workspace.claim()
                    claimed = True
                except Exception:
                    raise CliError("ARTIFACT_WORKSPACE_UNAVAILABLE") from None
            self._thread.start()
        except Exception:
            if claimed:
                artifact_workspace.close()
            if previous is not None:
                with previous._lock:
                    previous._continued = False
            raise

    def _can_continue(self):
        return (self._status == "DONE" and not self._continued and self._result is not None
                and valid_session_id(self._result.session_id))

    def can_continue(self):
        with self._lock:
            return self._can_continue()

    def _event(self, events, tools, unknown, text):
        with self._lock:
            self._counts = (events, tools, unknown)
            if text:
                self._parts.append(text)

    def _step(self, reason, tools, text):
        with self._lock:
            self._steps.append((reason, tools, text))

    def _observe(self, part):
        # Observation must never terminate or retry the agent request.
        try:
            items = observe_tools(part, self._candidates)
        except Exception:
            return
        with self._lock:
            self._observations.extend(items)

    def _capture(self, raw):
        # Only correlated tool events; no prompt, environment or stderr collection.
        with self._lock:
            if self._capture_events:
                self._raw_events.append(raw if isinstance(raw, bytes) else raw.encode("utf-8"))

    def capture_available(self):
        with self._lock:
            return bool(self._capture_events and self._raw_events)

    def captured_events(self):
        """Explicit local export; may contain confidential tool data."""
        with self._lock:
            if self._status in ("RUNNING", "VERIFYING") or not self._capture_events:
                return None
            return b"".join(line if line.endswith(b"\n") else line + b"\n"
                            for line in self._raw_events)

    def discard_capture(self):
        with self._lock:
            self._capture_events = False
            self._raw_events.clear()

    def _finish_artifact(self, completed):
        workspace = self._artifact_workspace
        if workspace is None:
            return None
        if not self._expects_file:
            try:
                cleaned = workspace.close()
            except Exception:
                cleaned = False
            self._input_cleanup_ok = cleaned
            self._input_cleanup_path = "" if cleaned else str(workspace.root)
            return None
        try:
            outcome = (workspace.collect(self._cancel) if completed else
                       ArtifactResult(workspace.kind, "not_completed"))
        except Exception:
            outcome = ArtifactResult(workspace.kind, "unreadable")
        try:
            cleaned = workspace.close()
        except Exception:
            cleaned = False
        return replace(outcome, cleanup_ok=cleaned, cleanup_path="" if cleaned else str(workspace.root))

    def _run(self, prompt, cwd, env):
        try:
            try:
                candidates, unavailable = configured_wikis(cwd, env)
                candidates = with_revisions(candidates)
                with self._lock:
                    self._candidates = candidates
                    self._config_unavailable = unavailable
            except Exception:
                with self._lock:
                    self._config_unavailable = True
            interval = None
            if self._measure_wiki:
                try:
                    candidate = Interval()
                    if candidate.start():
                        interval = candidate
                except Exception:
                    pass
                if interval is None:
                    self._wiki_mcp_interval = {"status": "unavailable"}
            try:
                result = OpenCodeCliBackend(approved=True).run(
                    prompt, cwd=cwd, cancel=self._cancel, on_event=self._event, env=env, on_tool=self._observe, on_step=self._step,
                    on_raw_tool=self._capture if self._capture_events else None, session_id=self._session_id,
                    **({"allow_empty_text": True} if self._expects_file else {}))
            finally:
                # Close before the local citation verifier performs its own reads.
                if interval is not None:
                    try:
                        self._wiki_mcp_interval = interval.finish()
                    except Exception:
                        self._wiki_mcp_interval = {"status": "unavailable"}
        except CliError as error:
            artifact = self._finish_artifact(False)
            with self._lock:
                self._artifact = artifact
                self._status = "CANCELLED" if error.code == "CANCELLED" else "ERROR"
                self._error = error.code
                self._remote_state_unknown = error.remote_state_unknown
                self._finished = monotonic()
        except Exception:
            # Never expose raw exceptions, argv, paths or tool payloads.
            artifact = self._finish_artifact(False)
            with self._lock:
                self._artifact = artifact
                self._status = "ERROR"
                self._error = "INTERNAL_ERROR"
                self._remote_state_unknown = True
                self._finished = monotonic()
        else:
            # Retain the agent answer even if the optional local check fails.
            with self._lock:
                self._status = "VERIFYING"
                interim = WikiSnapshot("DONE", result.text, self._counts, result, "", False,
                                       observations=tuple(self._observations), steps=tuple(self._steps))
            artifact = self._finish_artifact(True)
            if artifact is None:
                verification = self._verify(interim.split_answer()[1], interim.observations, self._cancel)
            elif artifact.status == "ready":
                # The file, not the agent's short notification, is the deliverable.
                verification = self._verify(artifact.text, interim.observations, self._cancel)
            else:
                verification = Verification("unavailable")
            with self._lock:
                self._artifact = artifact
                self._verification = verification
                self._result = result
                self._parts.clear()
                self._status = "DONE"
                self._finished = monotonic()

    def cancel(self):
        self._cancel.set()

    def snapshot(self):
        with self._lock:
            text = self._result.text if self._result is not None else "".join(self._parts)
            return WikiSnapshot(self._status, text, self._counts, self._result,
                                self._error, self._remote_state_unknown, self._candidates,
                                self._config_unavailable, tuple(self._observations),
                                tuple(self._steps), self._verification,
                                round((self._finished - self._started) * 1000)
                                if self._finished is not None else round((monotonic() - self._started) * 1000),
                                self._wiki_mcp_interval, self._artifact,
                                self._input_cleanup_ok, self._input_cleanup_path, self._inventory_names)
