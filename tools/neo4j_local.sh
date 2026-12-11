#!/usr/bin/env bash
# Local Neo4j lifecycle; uses only prepared archives/wheels.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
ROOT=$(pwd -P)
PY="$ROOT/.venv/bin/python"
fail() { printf '%s\n' "MINT Neo4j: $*" >&2; exit 1; }
[[ $(uname -s) == Linux ]] || fail "Linux only."
KEY=$(printf '%s' "$ROOT" | sha256sum | cut -c1-16)
BASE="$HOME/.local/share/mint-neo4j/$KEY"
NEO="$BASE/neo4j"
ACTION=${1:-}
case "$ACTION" in install|start|stop) ;; *) fail "Usage: $0 install WHEELS BUNDLE | start | stop";; esac
if [[ $ACTION != install && ! -f "$BASE/ready" ]]; then exit 0; fi
[[ $EUID != 0 ]] || fail "Run as a regular user, not root."
[[ -x "$PY" ]] || fail "Install MINT first."
mkdir -p "$BASE"
chmod 700 "$BASE"
# Serialize installations and restarts for this MINT directory.
exec 9>"$BASE/lock"
flock -w 180 9 || fail "Another local Neo4j operation is running."
export MINT_LOCAL_NEO4J_HOME="$BASE"
export NEO4J_HOME="$NEO" NEO4J_CONF="$NEO/conf"
"$PY" tools/neo4j_local_config.py check
if [[ $ACTION == start ]] && ! "$PY" tools/neo4j_local_config.py enabled; then exit 0; fi
if [[ $ACTION == install ]]; then
    [[ $# == 3 && -d "$2" && -d "$3" ]] || fail "Wheels and archives required."
    "$PY" tools/fetch_neo4j_bundle.py "$3" --verify-only
fi
java_ok() {
    local version
    version=$("$1" -version 2>&1) || return 1
    [[ $version =~ \"(17|21)(\.|\") ]]
}
if [[ -x "$BASE/java/bin/java" ]] && java_ok "$BASE/java/bin/java"; then
    export JAVA_HOME="$BASE/java"
elif [[ -n ${JAVA_HOME:-} && -x "$JAVA_HOME/bin/java" ]] && java_ok "$JAVA_HOME/bin/java"; then
    :
elif command -v java >/dev/null && java_ok "$(command -v java)"; then
    export JAVA_HOME
    JAVA_HOME=$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")
elif [[ $ACTION == install ]]; then
    [[ -f "$3/java21.tar.gz" ]] || fail "Java 17/21 missing; supply java21.tar.gz."
    [[ ! -e "$BASE/java" ]] || fail "Existing local Java does not run."
    TMP=$(mktemp -d "$BASE/java.XXXXXX")
    trap 'rm -rf -- "$TMP"' EXIT
    tar -xzf "$3/java21.tar.gz" --strip-components=1 --no-same-owner --no-same-permissions -C "$TMP"
    [[ -x "$TMP/bin/java" ]] && java_ok "$TMP/bin/java" || fail "Java archive incompatible."
    mv "$TMP" "$BASE/java"
    trap - EXIT
    export JAVA_HOME="$BASE/java"
else
    fail "Java 17/21 unavailable."
fi
export PATH="$JAVA_HOME/bin:$PATH"
if [[ $ACTION == install ]]; then
    [[ $# == 3 && -d "$2" && -d "$3" ]] || fail "Wheels and archives required."
    "$PY" -m pip install --disable-pip-version-check --no-index --find-links "$2" -r requirements-neo4j.txt
    if [[ ! -d "$NEO" ]]; then
        archive="$3/neo4j-community-5.26.35-unix.tar.gz"
        TMP=$(mktemp -d "$BASE/neo.XXXXXX")
        trap 'rm -rf -- "$TMP"' EXIT
        tar -xzf "$archive" --strip-components=1 --no-same-owner --no-same-permissions -C "$TMP"
        [[ -x "$TMP/bin/neo4j" && -x "$TMP/bin/neo4j-admin" && -f "$TMP/conf/neo4j.conf" ]] || fail "Invalid Neo4j archive."
        "$PY" tools/neo4j_local_config.py configure "$TMP/conf/neo4j.conf"
        mv "$TMP" "$NEO"
        trap - EXIT
    fi
    "$PY" tools/neo4j_local_config.py password
    if [[ ! -f "$BASE/password-initialized" ]]; then
        # The official tarball already contains empty data directories.
        # Only initialize a pristine installation; never reset an existing store.
        if [[ -d "$NEO/data" ]]; then
            existing=$(find "$NEO/data" -mindepth 1 ! -type d -print -quit)
            [[ -z "$existing" ]] || fail "Existing database requires manual recovery; no password reset."
        fi
        "$NEO/bin/neo4j-admin" dbms set-initial-password "$(cat "$BASE/password")"
        touch "$BASE/password-initialized"
    fi
fi
[[ -f "$BASE/password-initialized" && -x "$NEO/bin/neo4j" ]] || fail "Local installation incomplete."
if [[ $ACTION == stop ]]; then
    "$NEO/bin/neo4j" stop
    exit
fi
if ! "$NEO/bin/neo4j" status >/dev/null 2>&1; then
    "$PY" tools/neo4j_local_config.py ports
    "$NEO/bin/neo4j" start 9>&-
fi
"$PY" tools/neo4j_local_config.py "$ACTION"
if [[ $ACTION == install ]]; then
    touch "$BASE/ready"
    printf '%s\n' "Neo4j installed and checked. Start MINT: bash run_mint.sh"
fi
