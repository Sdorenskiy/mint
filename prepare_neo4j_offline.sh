#!/usr/bin/env bash
# Build an offline bundle using approved upstream downloads. Linux target.
# Run on the same OS/architecture/Python as the target for the MINT wheels.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
WHEELS=${1:-wheels}
[[ $(uname -s) == Linux ]] || { echo "Use a Linux preparation host matching the target."; exit 1; }
mkdir -p "$WHEELS" neo4j-offline
REQ=requirements.txt
[[ ! -f requirements.lock ]] || REQ=requirements.lock
"$PY" -m pip download --only-binary=:all: -r "$REQ" -r requirements-neo4j.txt pip -d "$WHEELS"
"$PY" tools/fetch_neo4j_bundle.py neo4j-offline
echo "Bundle ready: $WHEELS and neo4j-offline/. Transfer with MINT through approved channels."
