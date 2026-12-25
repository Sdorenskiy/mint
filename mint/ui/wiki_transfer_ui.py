"""Local files avoid browser upload limits and additional network transfers."""
import zipfile
import streamlit as st

from ..i18n import tr
from ..wiki_transfer import transfer_root, export_wiki, import_wiki


def render_transfer(cfg):
    with st.expander(tr("Перенос Вики")):
        st.warning(tr("Архив содержит все оригиналы и индексы. Используйте только доверенную базу. Получите SHA-256 от отправителя по отдельному доверенному каналу."))
        try:
            folder = transfer_root()
            st.text(str(folder))
            if st.button(tr("Экспортировать Вики"), key="wiki_export"):
                with st.spinner(tr("Подготовка архива…")):
                    path, digest = export_wiki(cfg)
                st.session_state["wiki_export_receipt"] = (path, digest)
            if "wiki_export_receipt" in st.session_state:
                path, digest = st.session_state["wiki_export_receipt"]
                st.code(f"{path}\nSHA-256: {digest}", language=None)
            st.caption(tr("Для импорта поместите ZIP в указанную папку. После проверки будет создана отдельная база. Текущая Вики и профиль MCP останутся без изменений."))
            files = sorted(p.name for p in folder.glob("*.zip") if p.is_file() and not p.is_symlink())
            if not files:
                return
            name = st.selectbox(tr("Архив Вики"), files, key="wiki_transfer_archive")
            expected = st.text_input(tr("Доверенный SHA-256"), key="wiki_transfer_digest").strip()
            key = (name, expected, cfg.embed_model, cfg.embed_revision, cfg.embed_url)
            if st.button(tr("Проверить архив"), key="wiki_check"):
                st.session_state.pop("wiki_preview", None)
                info, _ = import_wiki(cfg, folder / name, expected)
                st.session_state["wiki_preview"] = (key, info)
            preview = st.session_state.get("wiki_preview")
            if preview and preview[0] == key:
                st.text(tr("MINT {version} · {model} · документов {documents} · векторов {vectors} · размерность {dimension}", **preview[1]))
                if st.button(tr("Импортировать в новую папку"), key="wiki_install"):
                    _, output = import_wiki(cfg, folder / name, expected, install=True)
                    st.session_state.pop("wiki_preview", None)
                    st.session_state["wiki_imported"] = str(output)
            if st.session_state.get("wiki_imported"):
                st.success(tr("База импортирована. Для переключения задайте KB_DIR в .env и перезапустите MINT. Отдельно проверьте путь MCP."))
                st.code(st.session_state["wiki_imported"], language=None)
        except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile, RecursionError, EOFError):
            st.error(tr("Перенос не выполнен. Проверьте SHA-256, целостность оригиналов, профиль эмбеддингов, права и место на диске."))
