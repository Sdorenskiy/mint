#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; sys.exit(sys.version_info < (3,10))'; then
    echo 'Approved installed Python 3.10+ is required. Nothing will be installed.' >&2
    exit 1
fi
exec python3 -X utf8 tools/opencode_smoke.py "$@"
