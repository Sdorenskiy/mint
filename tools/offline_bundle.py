"""Build/verify the explicit CPython 3.11 Linux x86_64 pilot wheel set (stdlib only)."""
import argparse
import hashlib
import json
import platform
import re
import sys
from pathlib import Path

MANIFEST = "MINT-PILOT.json"
LOCK = "MINT-PILOT.lock"
SDK = "2.0.0"
TARGET = "linux-x86_64-cpython311"


def target():
    if (sys.platform, platform.machine(), platform.python_implementation(), sys.version_info[:2]) != (
        "linux", "x86_64", "CPython", (3, 11)
    ):
        raise ValueError("Pilot requires Linux x86_64 CPython 3.11 / нужен Linux x86_64 CPython 3.11")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory(directory):
    wheels = {}
    pins = {}
    for p in sorted(directory.iterdir()):
        if p.name in {MANIFEST, LOCK}:
            continue
        if p.is_symlink() or not p.is_file() or not re.fullmatch(
            r"[A-Za-z0-9_.+]+(?:-[A-Za-z0-9_.+]+){4,5}\.whl", p.name
        ):
            raise ValueError(f"Unexpected wheel set entry: {p.name}")
        name, version, *_ = p.name.split("-")
        name = re.sub(r"[-_.]+", "-", name).lower()
        if name in pins:
            raise ValueError(f"Duplicate package: {name}")
        pins[name] = version
        wheels[p.name] = digest(p)
    if pins.get("mcp") != SDK or "pip" not in pins:
        raise ValueError("Missing tested MCP SDK or pip bootstrap wheel")
    return wheels, "".join(f"{n}=={v}\n" for n, v in sorted(pins.items()) if n != "pip")


def create(directory):
    target()
    wheels, lock = inventory(directory)
    (directory / LOCK).write_text(lock, encoding="utf-8")
    (directory / MANIFEST).write_text(
        json.dumps({"target": TARGET, "wheels": wheels}, indent=2) + "\n", encoding="utf-8"
    )


def verify(directory):
    target()
    for name in (MANIFEST, LOCK):
        if (directory / name).is_symlink():
            raise ValueError(f"Invalid pilot metadata: {name}")
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    wheels, lock = inventory(directory)
    if manifest != {"target": TARGET, "wheels": wheels}:
        raise ValueError("Wheel integrity check failed / нарушена целостность Wheels")
    if (directory / LOCK).read_text(encoding="utf-8") != lock:
        raise ValueError("Pilot lock does not match Wheels / список пакетов не совпадает")
    print(f"Verified pilot: {len(wheels)} wheels, {TARGET}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("create", "verify"))
    p.add_argument("directory", type=Path)
    args = p.parse_args()
    try:
        (create if args.action == "create" else verify)(args.directory)
    except (OSError, ValueError) as exc:
        p.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
