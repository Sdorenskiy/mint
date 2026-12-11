#!/usr/bin/env bash
# Explicit online-only install of graph lab packages; preserve installed core versions.
set -euo pipefail
cd "$(dirname "$0")"
PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
    echo "Run ./install.sh first / Сначала выполните ./install.sh" >&2
    exit 1
fi
constraints="$(mktemp)"
trap 'rm -f "$constraints"' EXIT
"$PY" -m pip freeze > "$constraints"
"$PY" -m pip install -c "$constraints" -r requirements-graph-lab.txt
"$PY" -m pip check
echo "Graph lab dependencies installed / Зависимости лаборатории графов установлены."
