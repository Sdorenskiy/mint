#!/bin/sh
# Update MINT in place from a new version: a .zip archive or an unpacked folder. Your settings stay:
# .env, config.yaml, glossary.json, checklists.yaml, prompts.yaml, the .venv environment, the knowledge base and logs.
# Обновление MINT на месте из новой версии — архива .zip или распакованной папки. Ваши настройки остаются:
# .env, config.yaml, glossary.json, checklists.yaml, prompts.yaml, окружение .venv, база знаний и логи.
#   ./update.sh ~/Downloads/mint-21.2.zip      — from an archive (.zip or .tar.gz) / из архива (.zip или .tar.gz)
#   ./update.sh ~/Downloads/mint-21.2          — from a folder / из папки
#   ./update.sh mint-21.2.zip wheels_folder    — packages offline / пакеты без интернета (как install.sh wheels)
#   ./update.sh mint-new.zip wheels --neo4j  — optional local Neo4j, offline / офлайн Neo4j
#   ./update.sh mint-new.zip --neo4j         — optional local Neo4j, online / онлайн Neo4j
#   SKIP_INSTALL=1 ./update.sh mint-21.2.zip   — files only, no package install / только файлы, без установки пакетов
# Stop MINT first (Ctrl+C in its window). / Сначала остановите MINT (Ctrl+C в его окне).

# Весь скрипт — в фигурных скобках: оболочка читает его целиком до запуска, а сам update.sh заменяется новой
# версией по ходу работы (без скобок она дочитала бы уже новый файл с середины).
{
abs() { case "$1" in /*|"") echo "$1" ;; *) echo "$PWD/$1" ;; esac; }   # пути — от папки, где запущен скрипт
SRC=$(abs "$1")
WHEELS=""
NEO4J=""
[ "$#" -eq 0 ] || shift
for arg in "$@"; do
    case "$arg" in
        --neo4j) NEO4J=--neo4j ;;
        --*) echo "Unknown option: $arg"; exit 1 ;;
        *) [ -z "$WHEELS" ] || { echo "Only one wheels folder is allowed."; exit 1; }
           WHEELS=$(abs "$arg") ;;
    esac
done
cd "$(dirname "$0")" || exit 1
HERE=$(pwd -P)
if [ -z "$SRC" ]; then
    echo "Usage / запуск:  ./update.sh path/to/mint-new.zip   (or a folder / или папка)"
    exit 1
fi
if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=${PYTHON:-python3}; fi
TMP=""
BACKUP=""
BACKUP_READY=""
fail() { echo "$1"; exit 1; }
# A private snapshot of only the paths this updater will modify. Never retry an update automatically.
remember() {
    name=$1
    case "$name" in *'
'*) fail "Unsupported filename in update";; esac
    if grep -Fxq -- "$name" "$BACKUP/paths"; then return 0; fi
    if [ -L "./$name" ]; then fail "Managed path is a symlink / путь обновления является ссылкой: $name"; fi
    if [ -e "./$name" ]; then
        mkdir -p "$BACKUP/old/$(dirname "$name")" &&
            cp -a "./$name" "$BACKUP/old/$name" || fail "Cannot back up / не удалось сохранить: $name"
    fi
    printf '%s\n' "$name" >> "$BACKUP/paths" || fail "Cannot record backup"
}
rollback() {
    restore_ok=1
    while IFS= read -r name; do
        if ! rm -rf -- "./$name"; then restore_ok=0; continue; fi
        if [ -e "$BACKUP/old/$name" ]; then
            mv -- "$BACKUP/old/$name" "./$name" || restore_ok=0
        fi
    done < "$BACKUP/paths"
    [ "$restore_ok" = 1 ]
}
finish() {
    code=$1
    trap - 0
    # A second termination during rollback must leave the remaining backup for manual recovery.
    trap - INT TERM HUP
    if [ -n "$BACKUP" ]; then
        if [ "$code" -ne 0 ] && [ -n "$BACKUP_READY" ]; then
            if rollback; then
                echo "Update failed; previous files and environment restored / сбой обновления, прежние файлы и окружение восстановлены."
            else
                echo "Rollback incomplete. Do not start MINT / восстановление неполное, не запускайте MINT: $BACKUP" >&2
                exit 1
            fi
        fi
        rm -rf -- "$BACKUP" || { echo "Cannot remove backup / не удалось удалить резервную копию: $BACKUP" >&2; code=1; }
    fi
    [ -z "$TMP" ] || rm -rf -- "$TMP"
    exit "$code"
}
trap 'finish $?' 0
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

if [ -f "$SRC" ]; then
    case "$SRC" in
        *.zip|*.ZIP) KIND=zip ;;
        *.tar.gz|*.tgz|*.TAR.GZ|*.TGZ) KIND=tar ;;      # «Source code (tar.gz)» со страницы выпуска
        *) fail "Not an archive (.zip, .tar.gz) or folder: $SRC / это не архив (.zip, .tar.gz) и не папка" ;;
    esac
    TMP=$(mktemp -d 2>/dev/null || mktemp -d -t mint_update) || fail "Cannot create a temporary folder"
    # Validate the complete archive before extraction; never fall back to an unsafe extractor.
    "$PY" - "$SRC" "$TMP" "$KIND" <<'PYUNPACK' || fail "Cannot safely unpack / не удалось безопасно распаковать: $SRC"
import stat
import sys
import tarfile
import zipfile
from pathlib import PurePosixPath

src, dst, kind = sys.argv[1:]

def check(name):
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or chr(92) in name:
        raise ValueError("Unsafe archive path")

if kind == "zip":
    with zipfile.ZipFile(src) as archive:
        for member in archive.infolist():
            check(member.filename)
            mode = stat.S_IFMT(member.external_attr >> 16)
            if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ValueError("Unsupported archive member")
        archive.extractall(dst)
else:
    with tarfile.open(src, "r:gz") as archive:
        members = archive.getmembers()
        for member in members:
            check(member.name)
            if not (member.isfile() or member.isdir()):
                raise ValueError("Unsupported archive member")
        archive.extractall(dst, members=members)
PYUNPACK
    SRC=$TMP
fi
[ -d "$SRC" ] || fail "Not found / не найдено: $SRC"
if [ ! -f "$SRC/mint/version.py" ]; then           # архив с папкой верхнего уровня (mint-main/ …)
    for d in "$SRC"/*/; do
        if [ -f "${d}mint/version.py" ]; then SRC=${d%/}; break; fi
    done
fi
[ -f "$SRC/mint/version.py" ] || fail "No MINT in $1 (mint/version.py not found) / в $1 нет MINT"
SRC=$(cd "$SRC" && pwd -P) || fail "Cannot resolve source"
[ "$SRC" = "$HERE" ] && fail "This is the same folder / это та же папка"
case "$SRC/" in "$HERE/"*) fail "Use a separate source folder / распакуйте обновление в отдельную папку";; esac
case "$HERE/" in "$SRC/"*) fail "Use a separate source folder / распакуйте обновление в отдельную папку";; esac

# Only distribution-owned root/overlay files; never import another user's settings.
ROOT_FILES=".dockerignore .env.example .gitignore AGENTS.md CHANGELOG.md CONTRIBUTING.md Dockerfile LICENSE README.md README.ru.md START-HERE.md app.py check_install.py checklists.example.en.yaml checklists.example.yaml config.example.yaml config.ollama.yaml docker-compose.yml eval_search.py glossary.example.json install.bat install.sh install_graph_lab.sh kb_stats.py prepare_neo4j_offline.sh requirements-graph-lab.txt requirements-mcp.txt requirements-neo4j.txt requirements.lock requirements-windows.lock requirements.txt run_mint.bat run_mint.sh update.bat update.sh MINT-OFFLINE-PILOT PILOT-BUILD.txt"
CODE_DIRS="mint tests tools docs static"
OVERLAY_FILES=".streamlit/config.toml eval/questions.example.csv"

# Source code is trusted executable code, but managed paths must not resolve through links.
for d in $CODE_DIRS; do
    if [ -e "$SRC/$d" ] || [ -L "$SRC/$d" ]; then
        [ -d "$SRC/$d" ] && [ ! -L "$SRC/$d" ] || fail "Invalid source directory: $d"
        bad=$(find "$SRC/$d" ! -type f ! -type d -print -quit) || fail "Cannot inspect source: $d"
        [ -z "$bad" ] || fail "Source directory contains a link or special file / ссылка или специальный файл: $d"
    fi
done
for f in $ROOT_FILES $OVERLAY_FILES; do
    if [ -e "$SRC/$f" ] || [ -L "$SRC/$f" ]; then
        [ -f "$SRC/$f" ] && [ ! -L "$SRC/$f" ] && [ ! -L "$SRC/$(dirname "$f")" ] ||
            fail "Invalid source file / недопустимый файл: $f"
    fi
done
[ -z "$NEO4J" ] || [ -z "$SKIP_INSTALL" ] || fail "--neo4j cannot be combined with SKIP_INSTALL."

if [ -z "$WHEELS" ] && [ -d "$SRC/wheels" ]; then
    WHEELS="$SRC/wheels"
fi
PILOT=""
if [ -e "$SRC/MINT-OFFLINE-PILOT" ] || [ -L "$SRC/MINT-OFFLINE-PILOT" ] ||
    { [ -n "$WHEELS" ] && { [ -e "$WHEELS/MINT-PILOT.json" ] || [ -L "$WHEELS/MINT-PILOT.json" ] ||
      [ -e "$WHEELS/MINT-PILOT.lock" ] || [ -L "$WHEELS/MINT-PILOT.lock" ]; }; }; then
    PILOT=1
elif [ -z "$SKIP_INSTALL" ] && { [ -e MINT-OFFLINE-PILOT ] || [ -L MINT-OFFLINE-PILOT ]; }; then
    # A previously installed pilot must not become an online update by accident.
    PILOT=1
fi
if [ -n "$PILOT" ]; then
    [ -n "$WHEELS" ] || fail "Pilot requires Wheels / для пилота нужна папка Wheels"
    "$PY" "$SRC/tools/offline_bundle.py" verify "$WHEELS" || fail "Invalid pilot bundle / неверный офлайн-комплект"
    if [ -z "$SKIP_INSTALL" ] && [ -d .venv ]; then
        [ -x .venv/bin/python ] && .venv/bin/python -m pip --version >/dev/null 2>&1 ||
            fail "Incomplete pilot .venv; repair before update / восстановите окружение перед обновлением"
    fi
fi

ver() { sed -n 's/^MINT_VERSION = "\(.*\)"/\1/p' "$1" 2>/dev/null; }
OLD=$(ver mint/version.py)
NEW=$(ver "$SRC/mint/version.py")
echo "MINT ${OLD:-?} -> $NEW"

# Stage the backup before any mutation. A fixed private name also excludes concurrent updates.
if ! (umask 077; mkdir .mint-update-backup); then
    fail "Previous or concurrent update; inspect .mint-update-backup / проверьте предыдущую копию обновления"
fi
BACKUP="$HERE/.mint-update-backup"
mkdir "$BACKUP/old" && : > "$BACKUP/paths" || fail "Cannot prepare backup"
remember_file() {
    if [ -e "./$1" ] || [ -L "./$1" ]; then
        [ -f "./$1" ] && [ ! -L "./$1" ] || fail "Managed file is not a regular file / недопустимый файл обновления: $1"
        find "./$1" -type f -links +1 -exec false {} + || fail "Hardlinked managed file / жёсткая ссылка: $1"
    fi
    remember "$1"
}
for d in $CODE_DIRS; do
    if [ -d "$SRC/$d" ]; then
        if [ -e "./$d" ] || [ -L "./$d" ]; then
            [ -d "./$d" ] && [ ! -L "./$d" ] || fail "Invalid installed directory: $d"
        fi
        remember "$d"
    fi
done
for f in requirements.lock requirements-windows.lock; do remember_file "$f"; done
for f in $ROOT_FILES; do
    [ ! -f "$SRC/$f" ] || remember_file "$f"
done
for f in $OVERLAY_FILES; do
    [ -f "$SRC/$f" ] || continue
    parent=$(dirname "$f")
    if [ -e "./$parent" ] || [ -L "./$parent" ]; then
        [ -d "./$parent" ] && [ ! -L "./$parent" ] || fail "Invalid installed directory: $parent"
        remember_file "$f"
    else
        remember "$parent"
    fi
done
if [ -z "$SKIP_INSTALL" ]; then
    if [ -e .venv ] || [ -L .venv ]; then
        [ -d .venv ] && [ ! -L .venv ] || fail "Invalid .venv"
        # Normal Python interpreter symlinks and internal venv symlinks are
        # expected; externally linked package/log files cannot be rolled back.
        find "$HERE/.venv" -type l -exec sh -c '
            root=$1; shift
            for path do
                target=$(readlink -f -- "$path") || exit 1
                case "$target" in "$root"/*) continue;; esac
                case "$path" in "$root"/bin/python|"$root"/bin/python[0-9]|"$root"/bin/python[0-9].[0-9]*)
                    [ -f "$target" ] && [ -x "$target" ] && continue;;
                esac
                exit 1
            done
        ' sh "$HERE/.venv" {} + || fail "External link in .venv / внешняя ссылка в окружении"
        find "$HERE/.venv" -type f -links +1 -exec false {} + || fail "Hardlinked .venv file / жёсткая ссылка в окружении"
    fi
    remember .venv
    if [ ! -f .env ]; then
        [ ! -e .env ] && [ ! -L .env ] || fail "Invalid .env"
        remember .env
    fi
fi
: > "$BACKUP/ready" || fail "Cannot mark backup ready"
BACKUP_READY=1

# Папки с кодом заменяются целиком (удалённые в новой версии файлы не остаются), остальное копируется поверх
for d in $CODE_DIRS; do
    if [ -d "$SRC/$d" ]; then
        rm -rf "./$d" && cp -R "$SRC/$d" "./$d" || fail "Cannot copy / не удалось скопировать: $d"
    fi
done
for f in requirements.lock requirements-windows.lock; do
    [ -f "$SRC/$f" ] || rm -f "./$f" || fail "Cannot remove old lock: $f"
done
for f in $ROOT_FILES $OVERLAY_FILES; do
    [ -f "$SRC/$f" ] || continue
    # Unlink rather than overwrite an inode. Previous contents are backed up.
    mkdir -p "./$(dirname "$f")" && rm -f "./$f" && cp "$SRC/$f" "./$f" ||
        fail "Cannot copy / не удалось скопировать: $f"
    case "$f" in *.sh) chmod +x "./$f" || fail "Cannot make executable: $f";; esac
done
echo "Files updated, your settings kept / файлы обновлены, ваши настройки сохранены."

if [ -n "$SKIP_INSTALL" ]; then
    echo "Packages not installed (SKIP_INSTALL). / Пакеты не устанавливались (SKIP_INSTALL)."
    exit 0
fi
if [ -n "$NEO4J" ] && [ -n "$WHEELS" ]; then
    if [ -d "$SRC/neo4j-offline" ]; then
        MINT_NEO4J_BUNDLE_DIR="$SRC/neo4j-offline"
    elif [ -d "$(dirname "$WHEELS")/neo4j-offline" ]; then
        MINT_NEO4J_BUNDLE_DIR="$(dirname "$WHEELS")/neo4j-offline"
    else
        MINT_NEO4J_BUNDLE_DIR="$HERE/neo4j-offline"
    fi
    export MINT_NEO4J_BUNDLE_DIR
fi
if [ -n "$PILOT" ]; then
    PYTHON="$PY" ./install.sh "$WHEELS" $NEO4J
elif [ -n "$WHEELS" ]; then
    ./install.sh "$WHEELS" $NEO4J
else
    ./install.sh $NEO4J
fi
code=$?
[ $code -eq 0 ] && echo "MINT $NEW. Start / запуск: ./run_mint.sh"
exit $code
}
