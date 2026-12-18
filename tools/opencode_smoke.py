"""Read-only diagnostics for the operator's existing corporate OpenCode."""
import ctypes
import errno
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mint.opencode_client import (
    OpenCodeAuthRequired, OpenCodeError, discover_public_health, discover_version,
)

COMMANDS = ("run", "serve", "attach", "mcp", "session")
VERSION = re.compile(r"(?:opencode\s+)?([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})")
OUTPUT_LIMIT = 65536
CLI_TIMEOUT = 10


def inspect_server(url, password=None, username="opencode"):
    try:
        health = (discover_public_health(url) if password is None
                  else discover_version(url, password, username))
    except OpenCodeAuthRequired:
        return {"health": "AUTH_REQUIRED"}
    except OpenCodeError:
        return {"health": "FAILED_OR_UNSUPPORTED"}
    return {"health": "PASS", "server_version": health.version,
            "api_family": "V1_CANDIDATE" if health.version.startswith("1.") else "UNSUPPORTED"}


def _socket_filter():
    """Export a Linux seccomp filter to an anonymous memory fd; no installed changes."""
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    ctx = lib.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise OSError("seccomp unavailable")
    fd = None
    try:
        # Block IP and pathname UNIX socket access; no inherited descriptors.
        # io_uring must not bypass the ordinary syscall filters.
        for name in (b"socket", b"connect", b"socketcall", b"io_uring_setup"):
            nr = lib.seccomp_syscall_resolve_name(name)
            if nr < 0:
                if name in (b"socket", b"connect", b"io_uring_setup"):
                    raise OSError("required syscall unavailable")
                continue
            if lib.seccomp_rule_add(ctx, 0x00050000 | errno.EPERM, nr, 0) != 0:
                raise OSError("seccomp rule failed")
        fd = os.memfd_create("mint-cli-filter", os.MFD_CLOEXEC)
        if lib.seccomp_export_bpf(ctx, fd) != 0:
            raise OSError("seccomp export failed")
        os.lseek(fd, 0, os.SEEK_SET)
        result, fd = fd, None
        return result
    finally:
        if fd is not None:
            os.close(fd)
        lib.seccomp_release(ctx)


def _sandbox_command(bwrap, executable, flag, fd):
    # No inherited secrets, network namespace, all host mounts read-only,
    # temporary HOME/cache, no host runtime sockets. Only the two CLI flags.
    if flag not in ("--version", "--help"):
        raise ValueError("unsupported CLI diagnostic flag")
    return [bwrap, "--unshare-all", "--die-with-parent", "--cap-drop", "ALL",
            "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/var/tmp",
            "--tmpfs", "/sys", "--clearenv",
            "--setenv", "HOME", "/tmp", "--setenv", "XDG_CACHE_HOME", "/tmp",
            "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
            "--chdir", "/tmp", "--seccomp", str(fd), "--", executable, flag]


def _bounded_cli(bwrap, executable, flag):
    fd = _socket_filter()
    proc = None
    try:
        proc = subprocess.Popen(_sandbox_command(bwrap, executable, flag, fd),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env={}, pass_fds=(fd,),
                                start_new_session=True)
        deadline = monotonic() + CLI_TIMEOUT
        raw = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError()
                chunk = os.read(proc.stdout.fileno(), min(8192, OUTPUT_LIMIT + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw) > OUTPUT_LIMIT:
                    raise ValueError("CLI output limit")
        if proc.wait(timeout=max(0.01, deadline - monotonic())) != 0:
            raise OSError("isolated CLI failed")
        return raw.decode("utf-8", errors="replace")
    finally:
        os.close(fd)
        if proc is not None:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            proc.stdout.close()


def _parse_version(output):
    versions = {match.group(1) for line in output.splitlines()
                if (match := VERSION.fullmatch(line.strip()))}
    return next(iter(versions)) if len(versions) == 1 else None


def _parse_help(output):
    commands = set()
    in_commands = False
    for line in output.splitlines():
        if line.strip() == "Commands:":
            in_commands = True
        elif line.strip() in ("Options:", "Arguments:"):
            in_commands = False
        elif in_commands:
            match = re.match(r"^\s+(?:opencode\s+)?([a-z]+)(?:\s|$)", line)
            if match and match.group(1) in COMMANDS:
                commands.add(match.group(1))
    return {name: name in commands for name in COMMANDS}


def inspect_cli(executable):
    report = {"cli_version_status": "NOT_RUN", "cli_help_status": "NOT_RUN"}
    if not executable:
        report.update(cli_version_status="SKIPPED_NOT_FOUND", cli_help_status="SKIPPED_NOT_FOUND")
        return report
    bwrap = next((p for p in ("/usr/bin/bwrap", "/bin/bwrap") if os.access(p, os.X_OK)), None)
    if sys.platform != "linux" or not bwrap or not hasattr(os, "memfd_create"):
        report.update(cli_version_status="SKIPPED_NO_ISOLATION", cli_help_status="SKIPPED_NO_ISOLATION")
        return report
    executable = os.path.abspath(executable)
    try:
        version = _parse_version(_bounded_cli(bwrap, executable, "--version"))
        report["cli_version_status"] = "PASS" if version else "UNRECOGNIZED"
        if version:
            report["cli_version"] = version
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        report.update(cli_version_status="ISOLATED_CHECK_FAILED", cli_help_status="SKIPPED_ISOLATED_CHECK_FAILED")
        return report
    try:
        commands = _parse_help(_bounded_cli(bwrap, executable, "--help"))
        report["cli_help_status"] = "PASS" if any(commands.values()) else "UNRECOGNIZED"
        report["cli_commands"] = commands
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        report["cli_help_status"] = "ISOLATED_CHECK_FAILED"
    return report


PILOT_PROMPT = "Не используй инструменты и не читай файлы. Ответь одним словом: OK"


def cli_pilot():
    from dataclasses import asdict
    from mint.opencode_cli import CliError, OpenCodeCliBackend
    # This flag is explicit consent to one public synthetic model request.
    # No raw CLI output, session identifiers, credentials or prompts are reported.
    print("One synthetic corporate OpenCode request; no permission auto-approval.")
    backend = OpenCodeCliBackend(approved=True)
    def diagnostic():
        return {"event_diagnostics": backend.event_diagnostics,
                "event_count": backend.event_count,
                "diagnostics_omitted": backend.event_count - len(backend.event_diagnostics),
                "tool_events": backend.tool_count, "unknown_events": backend.unknown_count}

    try:
        result = backend.run(PILOT_PROMPT)
    except CliError as error:
        print(json.dumps({"status": error.code, "remote_state_unknown": error.remote_state_unknown,
                          **diagnostic()}))
        return 1
    except (OSError, KeyboardInterrupt):
        print(json.dumps({"status": "LOCAL_PILOT_FAILED", "remote_state_unknown": True,
                          **diagnostic()}))
        return 1
    answer_ok = result.text.strip() == "OK"
    status = ("TOOL_EVENTS_OBSERVED" if backend.tool_count else
              "UNVERIFIED_EVENTS" if backend.unknown_count else
              "PASS" if answer_ok else "UNEXPECTED_ANSWER")
    print(json.dumps({"status": status,
                      "answer_ok": answer_ok, "usage": asdict(result.usage),
                      "elapsed_ms": result.elapsed_ms, "model": "NOT_REPORTED",
                      "tool_permissions": "NOT_VERIFIED",
                      **diagnostic()}))
    return 0 if status == "PASS" else 1


def main():
    if "--cli-pilot" in sys.argv:
        if sys.argv[1:] != ["--cli-pilot"]:
            return 1
        return cli_pilot()
    executable = shutil.which("opencode")
    report = {"schema": 3, "mode": "READ_ONLY_EXISTING_OPENCODE",
              "python": ".".join(map(str, sys.version_info[:3])),
              "opencode_on_path": executable is not None,
              "offline_tests": "NOT_RUN", "health": "NOT_RUN",
              "cli_version_status": "NOT_RUN", "cli_help_status": "NOT_RUN",
              "llm_request": "NOT_RUN", "mcp": "NOT_RUN"}
    try:
        report["offline_tests"] = "FAIL"
        if sys.version_info < (3, 10):
            report["failure"] = "PYTHON_TOO_OLD"
            return 1
        output = None if "--self-test" in sys.argv else subprocess.DEVNULL
        for suite in ("test_opencode_client.py", "test_opencode_cli.py"):
            result = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / suite)],
                                    cwd=ROOT, stdout=output, stderr=output,
                                    timeout=120)
            if result.returncode:
                return 1
        report["offline_tests"] = "PASS"
        if "--self-test" in sys.argv:
            return 0
        print("Read-only check of existing, approved corporate OpenCode.")
        print("No server launch, configuration changes, model requests or MCP calls.")
        report.update(inspect_cli(executable))
        print("CLI version:", report["cli_version_status"])
        print("CLI help:", report["cli_help_status"])
        print("If an approved local API is already running, enter its exact HTTP loopback URL.")
        print("No username or password required for this check. Blank = skip.")
        url = input("OpenCode local URL: ").strip()
        if not url:
            report["health"] = "SKIPPED_NO_APPROVED_LOCAL_API"
            return 0
        report.update(inspect_server(url))
        print("Health:", report["health"])
        if report["health"] == "AUTH_REQUIRED":
            return 0  # Expected for a protected endpoint; not a successful probe.
        return 0 if report["health"] == "PASS" and report["api_family"] == "V1_CANDIDATE" else 1
    except (Exception, KeyboardInterrupt):
        report["failure"] = "LOCAL_CHECK_INTERRUPTED_OR_FAILED"
        return 1
    finally:
        (ROOT / "diagnostic.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("Report: diagnostic.json")


if __name__ == "__main__":
    raise SystemExit(main())
