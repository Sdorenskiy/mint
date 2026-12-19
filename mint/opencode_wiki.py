"""Session-local experimental Wiki question through the approved corporate CLI."""
from dataclasses import dataclass
from hashlib import sha256
import os
from threading import Event, Lock, Thread

from .opencode_cli import CliError, OpenCodeCliBackend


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


def _corporate_environment():
    """Do not inject MINT-local .env values into the previously approved CLI."""
    env = dict(os.environ)
    owned = env.pop("_MINT_DOTENV_KEYS", "").split(",")
    for key in filter(None, owned):
        env.pop(key, None)
    return env


class WikiJob:
    """One explicitly submitted question; worker never calls Streamlit."""
    def __init__(self, prompt, *, approved=False):
        if approved is not True:
            raise CliError("EXECUTION_NOT_APPROVED")
        cwd = wiki_work_directory()
        self.prompt_hash = sha256(prompt.encode("utf-8")).hexdigest()
        self._lock = Lock()
        self._cancel = Event()
        self._status = "RUNNING"
        self._parts = []
        self._counts = (0, 0, 0)
        self._result = None
        self._error = ""
        self._remote_state_unknown = False
        self._thread = Thread(target=self._run, args=(prompt, cwd, _corporate_environment()), daemon=True)
        self._thread.start()

    def _event(self, events, tools, unknown, text):
        with self._lock:
            self._counts = (events, tools, unknown)
            if text:
                self._parts.append(text)

    def _run(self, prompt, cwd, env):
        try:
            result = OpenCodeCliBackend(approved=True).run(
                prompt, cwd=cwd, cancel=self._cancel, on_event=self._event, env=env)
        except CliError as error:
            with self._lock:
                self._status = "CANCELLED" if error.code == "CANCELLED" else "ERROR"
                self._error = error.code
                self._remote_state_unknown = error.remote_state_unknown
        except Exception:
            # Never expose raw exceptions, argv, paths or tool payloads.
            with self._lock:
                self._status = "ERROR"
                self._error = "INTERNAL_ERROR"
                self._remote_state_unknown = True
        else:
            with self._lock:
                self._result = result
                self._parts.clear()
                self._status = "DONE"

    def cancel(self):
        self._cancel.set()

    def snapshot(self):
        with self._lock:
            text = self._result.text if self._result is not None else "".join(self._parts)
            return WikiSnapshot(self._status, text, self._counts, self._result,
                                self._error, self._remote_state_unknown)
