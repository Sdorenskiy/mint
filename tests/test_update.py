"""Обновление на месте (update.sh): новая версия из архива или папки заменяет код, а свои настройки (.env,
config.yaml, glossary.json, checklists.yaml, prompts.yaml), окружение .venv, база и логи остаются.

Запуск из корня проекта:  python tests/test_update.py      (в Windows пропускается: там update.bat)
"""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import tarfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402

check = harness.Checker()
if os.name == "nt" or not shutil.which("sh"):
    print("  — нет sh: тест update.sh пропущен")
    print("\nИТОГ: пропущено (Windows)")
    sys.exit(0)

W = Path(tempfile.mkdtemp(prefix="mint_update_"))
OLD, NEW = W / "MINT", W / "build" / "mint-main"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# установленная версия: код, свои настройки, окружение, данные
write(OLD / "mint" / "version.py", '"""Версия MINT."""\n\n\nMINT_VERSION = "1.0"\n')
write(OLD / "mint" / "old_module.py", "# удалён в новой версии\n")
shutil.copy(harness.ROOT / "update.sh", OLD / "update.sh")
write(OLD / "install.sh", "#!/bin/sh\necho old > installed.txt\n")
for name, text in ((".env", "LLM_API_KEY=my-key\n"), ("config.yaml", "audit:\n  audit_passes: 2\n"),
                   ("glossary.json", "{}\n"), ("checklists.yaml", "common: [мой пункт]\n"),
                   ("prompts.yaml", "audit_map_system: мой промпт\n"), ("requirements.lock", "old==1\n"),
                   ("README.md", "старое описание\n"), (".venv/marker", "venv\n"), ("eval/questions.csv", "мои\n"),
                   (".streamlit/secrets.toml", "secret = 1\n"), ("knowledge_base/index.txt", "база\n")):
    write(OLD / name, text)
# новая версия (архив с папкой верхнего уровня, как у GitHub): в ней чужие .env и config.yaml — не должны попасть
write(NEW / "mint" / "version.py", '"""Версия MINT."""\n\n\nMINT_VERSION = "99.0"\n')
write(NEW / "mint" / "new_module.py", "# новый\n")
write(NEW / "install.sh", '#!/bin/sh\necho "args:$*" > installed.txt\n')
# update.sh новой версии другой: старый, который сейчас работает, заменяется им по ходу работы
write(NEW / "update.sh", "#!/bin/sh\n" + "# другая версия\n" * 300 + "echo NEW-SCRIPT-RAN\nexit 7\n")
for name, text in ((".env", "LLM_API_KEY=someone-else\n"), ("config.yaml", "чужой\n"), ("README.md", "новое\n"),
                   ("requirements.txt", "streamlit>=1.36\n"), ("eval/questions.example.csv", "example\n"),
                   (".streamlit/config.toml", "[theme]\n"), ("wheels/pkg-1.0-py3-none-any.whl", "whl\n")):
    write(NEW / name, text)
archive = W / "mint-99.0.zip"
with zipfile.ZipFile(archive, "w") as z:
    for p in NEW.parent.rglob("*"):
        if p.is_file():
            z.write(p, p.relative_to(NEW.parent))


def update(*args, env=None, cwd=W):
    return subprocess.run(["sh", str(OLD / "update.sh"), *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", env={**os.environ, **(env or {})})


print("1. Из архива, путь относительно папки запуска")
r = update("mint-99.0.zip", env={"SKIP_INSTALL": "1"})
check(r.returncode == 0 and "MINT 1.0 -> 99.0" in r.stdout, "обновление прошло, версии в выводе", r.stdout + r.stderr)
check('MINT_VERSION = "99.0"' in (OLD / "mint" / "version.py").read_text(encoding="utf-8")
      and (OLD / "mint" / "new_module.py").exists() and not (OLD / "mint" / "old_module.py").exists(),
      "папка mint заменена целиком: старого модуля нет, новый есть")
check((OLD / ".env").read_text(encoding="utf-8") == "LLM_API_KEY=my-key\n"
      and (OLD / "config.yaml").read_text(encoding="utf-8") == "audit:\n  audit_passes: 2\n"
      and (OLD / "checklists.yaml").read_text(encoding="utf-8") == "common: [мой пункт]\n"
      and (OLD / "prompts.yaml").exists() and (OLD / "glossary.json").exists(),
      "свои .env, config.yaml, чек-листы, промпты и словарь не тронуты (чужие из архива не попали)")
check((OLD / ".venv" / "marker").exists() and (OLD / "knowledge_base" / "index.txt").exists()
      and (OLD / "eval" / "questions.csv").exists() and (OLD / "eval" / "questions.example.csv").exists()
      and (OLD / ".streamlit" / "secrets.toml").exists() and (OLD / ".streamlit" / "config.toml").exists(),
      ".venv, база, свои вопросы eval и secrets.toml остались; новые файлы добавлены")
check((OLD / "README.md").read_text(encoding="utf-8") == "новое\n" and not (OLD / "requirements.lock").exists()
      and (OLD / "requirements.txt").exists() and not (OLD / "installed.txt").exists(),
      "файлы верхнего уровня новые, старой фиксации версий нет; SKIP_INSTALL — пакеты не ставятся")
check(os.access(OLD / "install.sh", os.X_OK), "скрипты остаются исполняемыми")
check("NEW-SCRIPT-RAN" not in r.stdout and "файлы обновлены" in r.stdout and (OLD / "update.sh").read_text(
      encoding="utf-8").count("другая версия") == 300, "update.sh заменён новым по ходу работы — старый доработал до конца")
shutil.copy(harness.ROOT / "update.sh", OLD / "update.sh")

print("2. Из папки: установка пакетов из офлайн-комплекта новой версии")
r = update(str(NEW))
installed = (OLD / "installed.txt").read_text(encoding="utf-8") if (OLD / "installed.txt").exists() else ""
check(r.returncode == 0 and installed.strip() == f"args:{NEW / 'wheels'}" and "MINT 99.0" in r.stdout,
      "из папки; пакеты — из её wheels", installed + r.stdout + r.stderr)

shutil.copy(harness.ROOT / "update.sh", OLD / "update.sh")

print("2a. Из архива .tar.gz («Source code (tar.gz)» со страницы выпуска)")
tgz = W / "mint-99.0.tar.gz"
with tarfile.open(tgz, "w:gz") as tf:
    tf.add(NEW, arcname=NEW.name)
write(OLD / "mint" / "version.py", '"""Версия MINT."""\n\n\nMINT_VERSION = "1.0"\n')
r = update(str(tgz), env={"SKIP_INSTALL": "1"})
check(r.returncode == 0 and "MINT 1.0 -> 99.0" in r.stdout
      and 'MINT_VERSION = "99.0"' in (OLD / "mint" / "version.py").read_text(encoding="utf-8"),
      "архив .tar.gz принимается так же, как .zip", r.stdout + r.stderr)
shutil.copy(harness.ROOT / "update.sh", OLD / "update.sh")
write(W / "notes.txt", "x\n")
r = update(str(W / "notes.txt"))
check(r.returncode != 0 and ".tar.gz" in r.stdout and "не архив" in r.stdout, "не архив — понятная ошибка", r.stdout)

print("2b. Повреждённый офлайн-комплект проверяется до замены кода")
write(NEW / "wheels" / "MINT-PILOT.json", "{}")
write(NEW / "tools" / "offline_bundle.py", "raise SystemExit(1)\n")
write(NEW / "mint" / "version.py", 'MINT_VERSION = "100.0"\n')
r = update(str(NEW))
check(r.returncode != 0 and "неверный офлайн-комплект" in r.stdout
      and 'MINT_VERSION = "99.0"' in (OLD / "mint" / "version.py").read_text(encoding="utf-8"),
      "проверка пилотного комплекта до копирования кода", r.stdout + r.stderr)
(NEW / "wheels" / "MINT-PILOT.json").unlink()

print("2c. Независимая метка пилота, даже при потере обеих метаданных или папки Wheels")
write(NEW / "MINT-OFFLINE-PILOT", "pilot\n")
# Both metadata files are absent. Verifier must still be invoked and reject.
r = update(str(NEW))
check(r.returncode != 0 and "неверный офлайн-комплект" in r.stdout
      and 'MINT_VERSION = "99.0"' in (OLD / "mint" / "version.py").read_text(encoding="utf-8"),
      "метка не позволяет перейти к обычным Wheels", r.stdout + r.stderr)
shutil.copy(harness.ROOT / "install.sh", NEW / "install.sh")
r = subprocess.run(["sh", str(NEW / "install.sh"), "wheels"], cwd=NEW, capture_output=True, text=True,
                   env={**os.environ, "PYTHON": sys.executable})
check(r.returncode != 0 and "неверный офлайн-комплект" in r.stdout and not (NEW / ".venv").exists(),
      "прямая установка повреждённого пилота не создаёт окружение", r.stdout + r.stderr)
r = subprocess.run(["sh", str(NEW / "install.sh")], cwd=NEW, capture_output=True, text=True)
check(r.returncode != 0 and "укажите папку Wheels" in r.stdout and not (NEW / ".venv").exists(),
      "прямая установка пилота без Wheels не обращается к PyPI", r.stdout + r.stderr)
shutil.rmtree(NEW / "wheels")
r = update(str(NEW))
check(r.returncode != 0 and "нужна папка Wheels" in r.stdout
      and 'MINT_VERSION = "99.0"' in (OLD / "mint" / "version.py").read_text(encoding="utf-8"),
      "отсутствующая папка не запускает онлайн-установку", r.stdout + r.stderr)

# The existing venv is deliberately used for verification and passed to install, even
# when the system interpreter setting points to an unusable executable.
write(NEW / "wheels" / "MINT-PILOT.json", "{}")
write(NEW / "tools" / "offline_bundle.py", "raise SystemExit(0)\n")
write(OLD / ".venv" / "bin" / "python", "#!/bin/sh\nexit 0\n")
(OLD / ".venv" / "bin" / "python").chmod(0o755)
write(NEW / "install.sh", '#!/bin/sh\nprintf "%s\\n" "$PYTHON" > chosen-python.txt\n')
r = update(str(NEW), env={"PYTHON": "/bin/false"})
check(r.returncode == 0 and (OLD / "chosen-python.txt").read_text().strip() == ".venv/bin/python",
      "проверка и установка используют один Python", r.stdout + r.stderr)
shutil.copy(harness.ROOT / "update.sh", OLD / "update.sh")
(OLD / "MINT-OFFLINE-PILOT").unlink()
(NEW / "MINT-OFFLINE-PILOT").unlink()

print("2d. Ошибка install.sh: восстановление кода, окружения и собственных данных")
(NEW / "wheels" / "MINT-PILOT.json").unlink()
write(OLD / "mint" / "version.py", 'MINT_VERSION = "99.0"\n')
write(OLD / "requirements.lock", "prior==1\n")
write(OLD / ".venv" / "marker", "prior environment\n")
write(NEW / "README.ru.md", "new\n")
write(NEW / ".streamlit" / "config.toml", "[theme]\n# new\n")
write(NEW / "install.sh", '#!/bin/sh\nprintf broken > .venv/marker\nexit 42\n')
before = {name: (OLD / name).read_bytes() for name in
          ("mint/version.py", "update.sh", "install.sh", "requirements.lock", ".venv/marker",
           ".env", "config.yaml", ".streamlit/config.toml", ".streamlit/secrets.toml", "knowledge_base/index.txt")}
r = update(str(NEW))
check(r.returncode == 42 and "восстановлены" in r.stdout, "сбой установки не маскируется", r.stdout + r.stderr)
check(all((OLD / name).read_bytes() == data for name, data in before.items())
      and not (OLD / "README.ru.md").exists() and not (OLD / ".mint-update-backup").exists(),
      "восстановлены старый updater, код, lock и venv; новая запись удалена; база и настройки сохранены")

# A leftover snapshot is not silently overwritten.
write(OLD / ".mint-update-backup" / "ready", "prior")
r = update(str(NEW), env={"SKIP_INSTALL": "1"})
check(r.returncode != 0 and (OLD / ".mint-update-backup" / "ready").read_text() == "prior"
      and all((OLD / name).read_bytes() == data for name, data in before.items()),
      "предыдущий снимок не перезаписывается")
shutil.rmtree(OLD / ".mint-update-backup")

# A failure before mutation must not delete files already included in the backup.
(OLD / "requirements.lock").unlink()
(OLD / "requirements.lock").symlink_to(W / "outside.txt")
write(W / "outside.txt", "outside")
r = update(str(NEW), env={"SKIP_INSTALL": "1"})
check(r.returncode != 0 and (OLD / "requirements.lock").is_symlink()
      and (W / "outside.txt").read_text() == "outside"
      and (OLD / "mint/version.py").read_bytes() == before["mint/version.py"]
      and not (OLD / ".mint-update-backup").exists(),
      "неподдерживаемая ссылка обнаружена до изменения кода")
(OLD / "requirements.lock").unlink()

print("2e. Вместо чужих настроек обновляются только файлы дистрибутива")
for name in ("opencode.json", ".streamlit/secrets.toml", "eval/questions.csv", "local.txt"):
    write(OLD / name, "local")
    write(NEW / name, "foreign")
write(NEW / "opencode.jsonc", "foreign")
write(NEW / "local-new.txt", "foreign")
r = update(str(NEW), env={"SKIP_INSTALL": "1"})
check(r.returncode == 0 and all((OLD / name).read_text() == "local" for name in
      ("opencode.json", ".streamlit/secrets.toml", "eval/questions.csv", "local.txt"))
      and not (OLD / "opencode.jsonc").exists() and not (OLD / "local-new.txt").exists(),
      "чужой профиль, секреты, вопросы и произвольные файлы не импортированы", r.stdout + r.stderr)
shutil.copy(harness.ROOT / "update.sh", OLD / "update.sh")

print("2f. Ссылки и совпадающие физические пути обнаруживаются до изменения кода")
# Existing settings that are not updated may themselves be symlinks.
external = W / "external.txt"
write(external, "original")
(OLD / ".streamlit" / "secrets.toml").unlink()
(OLD / ".streamlit" / "secrets.toml").symlink_to(external)
r = update(str(NEW), env={"SKIP_INSTALL": "1"})
check(r.returncode == 0 and external.read_text() == "original" and
      (OLD / ".streamlit" / "secrets.toml").is_symlink(), "личная ссылка на секреты не затронута")
shutil.copy(harness.ROOT / "update.sh", OLD / "update.sh")
version = (OLD / "mint" / "version.py").read_bytes()
write(NEW / "mint" / "version.py", 'MINT_VERSION = "101.0"\n')
old_config = OLD / ".streamlit" / "config.toml"
old_config.unlink()
old_config.symlink_to(external)
r = update(str(NEW))
check(r.returncode != 0 and old_config.is_symlink() and external.read_text() == "original"
      and (OLD / "mint" / "version.py").read_bytes() == version
      and not (OLD / ".mint-update-backup").exists(),
      "ссылка внутри .streamlit не перезаписана; установка не началась", r.stdout + r.stderr)
old_config.unlink()
os.link(external, old_config)
r = update(str(NEW), env={"SKIP_INSTALL": "1"})
check(r.returncode != 0 and old_config.samefile(external) and external.read_text() == "original"
      and (OLD / "mint" / "version.py").read_bytes() == version,
      "жёсткая ссылка в изменяемом файле не затронута")
old_config.unlink()
write(old_config, "[theme]\n")
(OLD / ".venv" / "install.log").symlink_to(external)
r = update(str(NEW))
check(r.returncode != 0 and external.read_text() == "original" and
      (OLD / ".venv" / "install.log").is_symlink() and (OLD / "mint" / "version.py").read_bytes() == version,
      "внешняя ссылка в .venv не затронута")
(OLD / ".venv" / "install.log").unlink()
(NEW / "mint" / "external.py").symlink_to(external)
r = update(str(NEW), env={"SKIP_INSTALL": "1"})
check(r.returncode != 0 and (OLD / "mint" / "version.py").read_bytes() == version,
      "ссылка в исходном дереве кода отклонена")
(NEW / "mint" / "external.py").unlink()
alias = W / "alias"
alias.symlink_to(OLD, target_is_directory=True)
r = update(str(alias), env={"SKIP_INSTALL": "1"})
check(r.returncode != 0 and "та же папка" in r.stdout and (OLD / "mint" / "version.py").read_bytes() == version,
      "физически та же папка отклонена до резервного копирования")

print("2g. Небезопасные архивы не распаковываются")
# The earlier synthetic interpreter served only pilot verifier tests; use system Python for archives.
(OLD / ".venv" / "bin" / "python").unlink()
bad_tar = W / "unsafe.tar.gz"
with tarfile.open(bad_tar, "w:gz") as tf:
    entry = tarfile.TarInfo("unpack-link")
    entry.type = tarfile.SYMTYPE
    entry.linkname = str(external)
    tf.addfile(entry)
    entry = tarfile.TarInfo("unpack-link")
    entry.size = 3
    tf.addfile(entry, io.BytesIO(b"bad"))
r = update(str(bad_tar), env={"SKIP_INSTALL": "1"})
check(r.returncode != 0 and "безопасно распаковать" in r.stdout and external.read_text() == "original"
      and (OLD / "mint" / "version.py").read_bytes() == version, "tar со ссылкой отклонён")
bad_zip = W / "unsafe.zip"
with zipfile.ZipFile(bad_zip, "w") as z:
    z.writestr("../unpack-escape", "bad")
r = update(str(bad_zip), env={"SKIP_INSTALL": "1"})
check(r.returncode != 0 and "безопасно распаковать" in r.stdout and
      (OLD / "mint" / "version.py").read_bytes() == version, "zip с выходом за каталог отклонён")

print("3. Ошибки")
r = update(str(W / "nothing.zip"))
check(r.returncode != 0 and "не найдено" in r.stdout, "нет архива — понятная ошибка", r.stdout)
write(W / "other" / "readme.txt", "x\n")
r = update(str(W / "other"))
check(r.returncode != 0 and "нет MINT" in r.stdout, "папка без MINT — отказ", r.stdout)
r = update(str(OLD))
check(r.returncode != 0 and "та же папка" in r.stdout, "та же папка — отказ", r.stdout)
r = update()
check(r.returncode != 0 and "Usage" in r.stdout, "без аргумента — подсказка", r.stdout)
check(b"\r\n" in (harness.ROOT / "update.bat").read_bytes(), "update.bat — с переводами строк Windows (CRLF)")

shutil.rmtree(W, ignore_errors=True)
check.finish()
