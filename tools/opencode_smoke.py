"""Read-only diagnostics for the operator's existing corporate OpenCode."""
import getpass
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mint.opencode_client import OpenCodeError, discover_version


def inspect_server(url, password, username):
    try:
        health = discover_version(url, password, username)
    except OpenCodeError:
        return {"health": "FAILED_OR_UNSUPPORTED"}
    return {"health": "PASS", "server_version": health.version,
            "api_family": "V1_CANDIDATE" if health.version.startswith("1.") else "UNSUPPORTED"}


def main():
    report = {"schema": 2, "mode": "READ_ONLY_EXISTING_OPENCODE",
              "python": ".".join(map(str, sys.version_info[:3])),
              "opencode_on_path": shutil.which("opencode") is not None,
              "offline_tests": "NOT_RUN", "health": "NOT_RUN",
              "llm_request": "NOT_RUN", "mcp": "NOT_RUN"}
    try:
        report["offline_tests"] = "FAIL"
        if sys.version_info < (3, 10):
            report["failure"] = "PYTHON_TOO_OLD"
            return 1
        result = subprocess.run([sys.executable, str(ROOT / "tests/test_opencode_client.py")],
                                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=120)
        if result.returncode:
            return 1
        report["offline_tests"] = "PASS"
        if "--self-test" in sys.argv:
            return 0
        print("Read-only check of existing, approved corporate OpenCode.")
        print("No launch, configuration changes, model requests or MCP calls.")
        print("If an approved local API is already running, enter its exact URL.")
        print("Only authenticated HTTP loopback is supported. Blank = skip.")
        url = input("OpenCode local URL: ").strip()
        if not url:
            report["health"] = "SKIPPED_NO_APPROVED_LOCAL_API"
            return 0
        username = input("Server username [opencode]: ").strip() or "opencode"
        if not sys.stdin.isatty():
            report["health"] = "SKIPPED_NO_PRIVATE_INPUT"
            return 1
        # Never use an inherited password for an arbitrary user-selected port.
        password = getpass.getpass("Existing local server password (not LLM key): ")
        if not password:
            report["health"] = "SKIPPED_NO_AUTH"
            return 0
        report.update(inspect_server(url, password, username))
        return 0 if report["health"] == "PASS" and report["api_family"] == "V1_CANDIDATE" else 1
    except (Exception, KeyboardInterrupt):
        report["failure"] = "LOCAL_CHECK_INTERRUPTED_OR_FAILED"
        return 1
    finally:
        (ROOT / "diagnostic.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("Report: diagnostic.json")


if __name__ == "__main__":
    raise SystemExit(main())
