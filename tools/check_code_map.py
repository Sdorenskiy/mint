"""Check tracked source/workflow paths against the code map (stdlib only)."""
import argparse
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "docs/CODE_MAP.md"
START = "<!-- inventory:start -->"
END = "<!-- inventory:end -->"
PATTERN = re.compile(r"mint/.*\.py|\.github/workflows/.*\.ya?ml|[^/]+\.py")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf-8").split("\0")
    paths = sorted({p for p in tracked if PATTERN.fullmatch(p)})
    content = MAP.read_text(encoding="utf-8")
    if content.count(START) != 1 or content.count(END) != 1 or content.index(START) > content.index(END):
        raise SystemExit("Invalid inventory markers")
    before, rest = content.split(START)
    current, after = rest.split(END)
    expected = "\n" + "".join("- " + p + "\n" for p in paths)
    if current == expected:
        print("Code map inventory OK")
        return
    if args.write:
        MAP.write_text(before + START + expected + END + after, encoding="utf-8")
        print("Inventory updated; review semantic descriptions manually.")
        return
    actual = set(current.splitlines())
    wanted = set(expected.splitlines())
    print("Missing:", sorted(wanted - actual))
    print("Unexpected:", sorted(actual - wanted))
    raise SystemExit("Stage source changes, run python tools/check_code_map.py --write, update descriptions.")

if __name__ == "__main__":
    main()
