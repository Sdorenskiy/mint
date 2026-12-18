"""Disposable OpenCode V1 smoke kit. No MINT installation or knowledge base needed."""
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mint.opencode_client import OpenCodeError, probe, run_text

VERSION = "1.2.3"
BUDGET = 8192


def configuration(raw, environ):
    """Rebuild a minimal config; never execute the operator's original config."""
    provider, sep, model = raw["model"].partition("/")
    if not sep or not all(re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", x) for x in (provider, model)):
        raise ValueError("Invalid model")
    entry = raw["provider"][provider]
    if entry.get("npm") != "@ai-sdk/openai-compatible":
        raise ValueError("Only the OpenAI-compatible gateway is supported")
    options = entry["options"]
    url = options["baseURL"]
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or parsed.port == 0 or "\\" in url
            or any(c.isspace() for c in url) or "{" in url or "}" in url):
        raise ValueError("Invalid gateway URL")
    key = options.get("apiKey", "")
    if not isinstance(key, str):
        raise ValueError("Invalid test credential")
    match = re.fullmatch(r"\{env:([A-Za-z_][A-Za-z0-9_]*)\}", key)
    if match:
        key = environ.get(match[1], "")
    if not key or "{" in key or "}" in key:
        raise ValueError("Test gateway credential required")
    definition = entry["models"][model]
    if not isinstance(definition, dict):
        raise ValueError("Invalid model definition")
    clean_model = {"name": model}
    limits = definition.get("limit")
    if isinstance(limits, dict):
        clean_model["limit"] = {k: v for k, v in limits.items()
                                if k in ("context", "input", "output") and type(v) is int and v > 0}
    cfg = {"enabled_providers": [provider], "model": provider + "/" + model,
           "small_model": provider + "/" + model, "permission": {"*": "deny"},
           "autoupdate": False, "share": "disabled",
           "provider": {provider: {"npm": "@ai-sdk/openai-compatible",
                                    "options": {"baseURL": url, "apiKey": key},
                                    "models": {model: clean_model}}}}
    return cfg, provider, model, url


def child_environment(work, cfg, password):
    # Do not inherit OpenCode configuration, proxy, plugins or unrelated tokens.
    names = ("SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE", "PATH", "PATHEXT",
             "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
             "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS")
    env = {k: os.environ[k] for k in names if k in os.environ}
    for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
              "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "TEMP", "TMP"):
        folder = work / k.lower()
        folder.mkdir()
        env[k] = str(folder)
    for k in ("AUTOUPDATE", "DEFAULT_PLUGINS", "LSP_DOWNLOAD", "MODELS_FETCH",
              "PROJECT_CONFIG", "CLAUDE_CODE", "AUTOCOMPACT"):
        env["OPENCODE_DISABLE_" + k] = "1"
    env.update(OPENCODE_CONFIG_CONTENT=json.dumps(cfg), OPENCODE_SERVER_PASSWORD=password,
               OPENCODE_SERVER_USERNAME="opencode")
    return env


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    return process.poll() is not None


def main():
    report = {"schema": 1, "expected_version": VERSION, "budget": BUDGET,
              "offline_tests": "NOT_RUN", "health": "NOT_RUN", "live_text": "NOT_RUN",
              "cleanup": "NOT_RUN", "server_stopped": "NOT_RUN",
              "network_isolation": "OPERATOR_REQUIRED", "hard_quota": "GATEWAY_REQUIRED"}
    process = None
    code = 1
    try:
        report["offline_tests"] = "FAIL"
        r = subprocess.run([sys.executable, str(ROOT / "tests/test_opencode_client.py")],
                           cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        if r.returncode:
            raise ValueError()
        report["offline_tests"] = "PASS"
        if "--self-test" in sys.argv:
            code = 0
            return code
        exe = ROOT / "runtime/opencode/opencode.exe"
        if not exe.is_file():
            report["failure"] = "MISSING_RUNTIME"
            return code
        try:
            raw = json.loads((ROOT / "opencode.json").read_text(encoding="utf-8-sig"))
            cfg, provider, model, url = configuration(raw, os.environ)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            report["failure"] = "CONFIG_INVALID_OR_MISSING"
            print("Use a local JSON config with model, custom provider, HTTPS baseURL and test apiKey.")
            return code
        print("Experimental V1 test. Disposable VM only; synthetic input only.")
        print("Confirm external isolation, gateway-only egress and a hard gateway quota.")
        print("Enter the independently verified gateway base URL (not a secret):")
        if input().strip() != url:
            report["failure"] = "GATEWAY_NOT_CONFIRMED"
            return code
        print("Type YES to confirm isolation and run one synthetic model request:")
        if input().strip() != "YES":
            report["failure"] = "OPERATOR_DECLINED"
            return code
        password = secrets.token_urlsafe(32)
        with tempfile.TemporaryDirectory(prefix="mint-oc-") as folder:
            work = Path(folder)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = child_environment(work, cfg, password)
            os.environ.update(MINT_OPENCODE_ENABLED="1",
                              MINT_OPENCODE_EXPERIMENTAL_EXECUTION="1",
                              MINT_OPENCODE_URL="http://127.0.0.1:" + str(port),
                              MINT_OPENCODE_VERSION=VERSION, MINT_OPENCODE_PROVIDER=provider,
                              MINT_OPENCODE_MODEL=model, MINT_OPENCODE_GATEWAY_URL=url,
                              MINT_OPENCODE_TOKEN_BUDGET=str(BUDGET),
                              OPENCODE_SERVER_PASSWORD=password, OPENCODE_SERVER_USERNAME="opencode")
            try:
                report["health"] = "FAIL"
                process = subprocess.Popen([str(exe), "serve", "--hostname", "127.0.0.1",
                                            "--port", str(port)], cwd=work, env=env,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                deadline = time.monotonic() + 30
                while True:
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise OpenCodeError("Server startup failed")
                    try:
                        probe()
                        break
                    except OpenCodeError:
                        time.sleep(0.5)
                report["health"] = "PASS"
                report["live_text"] = "FAIL"
                started = time.monotonic()
                answer, tokens = run_text("Reply with MINT_OK only", timeout=60, return_usage=True)
                report["elapsed_seconds"] = round(time.monotonic() - started, 2)
                report["reported_tokens"] = tokens
                report["cleanup"] = "PASS"
                if answer.strip() != "MINT_OK":
                    report["failure"] = "UNEXPECTED_TEXT"
                    return code
                report["live_text"] = "PASS"
                code = 0
            finally:
                if process is not None:
                    report["server_stopped"] = "PASS" if stop_process(process) else "FAIL"
        return code
    except (Exception, KeyboardInterrupt) as exc:
        # Never emit arbitrary exception text, URLs, model responses or config.
        report["failure"] = type(exc).__name__
        return 1
    finally:
        (ROOT / "diagnostic.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("Report: diagnostic.json")


if __name__ == "__main__":
    raise SystemExit(main())
