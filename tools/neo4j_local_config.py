"""Private local Neo4j settings. Never print or export the generated password."""
import os
import re
import secrets
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mint.config import _load_env_files
from mint.neo4j_graph_store import check, initialize, settings, GraphStoreError

BASE = Path(os.environ.get("MINT_LOCAL_NEO4J_HOME", "."))
ENV = ROOT / ".env"
URI = "bolt://127.0.0.1:7687"
KEYS = {"MINT_NEO4J_ENABLE": "1", "MINT_NEO4J_UI": "1",
        "MINT_NEO4J_URI": URI, "MINT_NEO4J_USER": "neo4j",
        "MINT_NEO4J_DATABASE": "neo4j", "MINT_NEO4J_SCOPE": "mint-local"}


def private_write(path, data):
    tmp = path.with_name(path.name + ".mint-tmp-" + secrets.token_hex(8))
    try:
        with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                       "w", encoding="utf-8") as stream:
            stream.write(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def password():
    path = BASE / "password"
    if not path.exists():
        private_write(path, secrets.token_hex(24))
    value = path.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[a-f0-9]{48}", value):
        raise ValueError("Invalid managed password file")
    return value


def ensure_compatible():
    _load_env_files()
    if ENV.exists():
        ENV.read_text(encoding="utf-8-sig")
    for key in ("MINT_NEO4J_URI", "MINT_NEO4J_USER", "MINT_NEO4J_DATABASE"):
        if os.environ.get(key) not in (None, "", KEYS[key]):
            raise ValueError("Existing external Neo4j configuration; refusing to overwrite")
    existing = os.environ.get("MINT_NEO4J_PASSWORD", "")
    if existing and (not (BASE / "password").is_file() or existing != password()):
        raise ValueError("Existing Neo4j credentials; refusing to overwrite")


def configure(path):
    conf = {
        "server.default_listen_address": "127.0.0.1",
        "server.bolt.listen_address": "127.0.0.1:7687",
        "server.http.listen_address": "127.0.0.1:7474",
        "server.https.enabled": "false",
        "server.bolt.telemetry.enabled": "false",
        "dbms.usage_report.enabled": "false",
        "server.memory.heap.initial_size": "256m",
        "server.memory.heap.max_size": "512m",
        "server.memory.pagecache.size": "256m",
    }
    lines = path.read_text(encoding="utf-8").splitlines()
    lines = [line for line in lines if line.split("=", 1)[0].strip() not in conf]
    path.write_text("\n".join(lines + [""] + [f"{k}={v}" for k, v in conf.items()]) + "\n",
                    encoding="utf-8")


def ready(install):
    ensure_compatible()
    config = dict(KEYS)
    config["MINT_NEO4J_PASSWORD"] = password()
    if os.environ.get("MINT_NEO4J_SCOPE"):
        config["MINT_NEO4J_SCOPE"] = os.environ["MINT_NEO4J_SCOPE"]
    os.environ.update(config)
    for _ in range(45):
        try:
            check(settings())
            break
        except GraphStoreError:
            time.sleep(2)
    else:
        raise ValueError("Neo4j did not become ready; check local Neo4j logs")
    if install:
        initialize(settings())
        # Preserve the user's model URLs, keys and all non-Neo4j settings.
        existing = ENV.read_text(encoding="utf-8-sig") if ENV.exists() else ""
        lines = [line for line in existing.splitlines()
                 if re.split(r"\s*=\s*", line.removeprefix("export ").strip(), maxsplit=1)[0] not in config]
        private_write(ENV, "\n".join(lines + [""] + [f"{k}={v}" for k, v in config.items()]) + "\n")
    print("Neo4j connection OK")


def main():
    action = sys.argv[1]
    if action == "check":
        ensure_compatible()
    elif action == "enabled":
        _load_env_files()
        sys.exit(0 if os.environ.get("MINT_NEO4J_ENABLE") == "1" else 1)
    elif action == "password":
        password()
    elif action == "configure":
        configure(Path(sys.argv[2]))
    elif action == "ports":
        for port in (7687, 7474):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
    elif action in ("install", "start"):
        ready(action == "install")
    else:
        raise ValueError("Unknown local Neo4j action")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, GraphStoreError) as exc:
        # Never display arbitrary file contents or credentials.
        print("MINT Neo4j:", str(exc) if isinstance(exc, ValueError)
              else "Local configuration, port or database operation failed.", file=sys.stderr)
        sys.exit(1)
