"""Optional file output for the existing OpenCode conversation."""
from .safe_markdown import safe_markdown
import errno
import streamlit as st

from ..agent_artifact import ArtifactWorkspace, ArtifactError
from ..i18n import get_lang, tr
from ..docx_preview import docx_preview_html
from ..prompts import default_text, fill


def discard_pending():
    workspace = st.session_state.pop("oc_pending_artifact", None)
    if workspace is not None and not workspace.close():
        st.session_state.setdefault("oc_cleanup_warnings", []).append(str(workspace.root))


def show_pending_cleanup_warnings():
    for path in st.session_state.pop("oc_cleanup_warnings", []):
        st.warning(tr("Не удалось удалить временную папку результата. Проверьте её локально:"))
        st.text(path)


def show_workspace_error(exc):
    """Safe actionable feedback without exposing exception text or paths."""
    if isinstance(exc, OSError):
        if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            message = tr("Недостаточно места для временных файлов. Освободите место и повторите попытку.")
        elif exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            message = tr("Нет прав записи во временную папку. Проверьте права пользователя и настройки временной папки.")
        else:
            message = tr("Не удалось создать временную папку или прочитать приложение. Проверьте доступность файлов и временного каталога.")
    elif isinstance(exc, ValueError) and str(exc) == "invalid_input":
        message = tr("Приложение пустое или имеет неподдерживаемый формат. Выберите корректный файл.")
    elif isinstance(exc, ArtifactError) and str(exc) == "unsafe_path":
        message = tr("Не удалось безопасно подготовить временные файлы. Повторите попытку с новыми приложениями.")
    else:
        message = tr("Не удалось подготовить приложения. Проверьте файлы и повторите попытку.")
    st.error(message)


def prepare_delivery():
    """Reserve the actual output target before the exact-prompt preview."""
    labels = {"text": tr("Ответ в чате"), "md": "Markdown (.md)"}
    if st.session_state.get("oc_artifact_kind") not in labels:
        st.session_state["oc_artifact_kind"] = "text"
    kind = st.radio(tr("Формат результата"), list(labels), format_func=labels.get,
                    key="oc_artifact_kind", horizontal=True)
    workspace = st.session_state.get("oc_pending_artifact")
    if workspace is not None and workspace.kind != kind:
        discard_pending()
        workspace = None
    if kind == "text":
        return "", None, True
    st.caption(tr("OpenCode запишет файл во временную папку задачи. Это не песочница: права профиля OpenCode не меняются. "
                  "Открывайте только доверенные документы."))
    if workspace is None:
        try:
            workspace = ArtifactWorkspace(kind)
        except OSError as exc:
            show_workspace_error(exc)
            return "", None, False
        st.session_state["oc_pending_artifact"] = workspace
    delivery = fill(default_text("opencode_artifact_delivery", get_lang()),
                    {"format": labels[kind], "path": str(workspace.path)}, name="opencode_artifact_delivery")
    return delivery, workspace, True


def show_word_preview(artifact):
    """Preview from memory, using the same immutable bytes offered for download."""
    st.caption(tr("Предпросмотр Word: заголовки, абзацы, списки и таблицы. Нумерация, оформление, объединения ячеек и страницы могут отличаться; рисунки и дополнительные части Word не отображаются. Скачайте оригинал для вычитки."))
    try:
        html = docx_preview_html(artifact.data)
    except Exception:
        st.warning(tr("Структурированный предпросмотр недоступен. Оригинал Word можно скачать."))
        st.text(artifact.text)
        return
    st.html(html)
    with st.expander(tr("Полный извлечённый текст")):
        st.text(artifact.text)


def show_artifact(artifact, *, prefix):
    """Render from the immutable captured bytes; never reopen the output path."""
    if artifact.cleanup_ok is False:
        st.warning(tr("Не удалось удалить временную папку результата. Проверьте её локально:"))
        st.text(artifact.cleanup_path)
    if artifact.status != "ready":
        messages = {
            "missing": tr("OpenCode не создал ожидаемый файл."),
            "empty": tr("Файл пуст или не содержит читаемого текста."),
            "invalid_format": tr("Файл не соответствует выбранному формату или повреждён."),
            "unsafe_path": tr("Путь результата небезопасен: файл не принят."),
            "unsafe_format": tr("В файле обнаружены неподдерживаемые или потенциально опасные элементы."),
            "changed": tr("Файл изменился при чтении. Результат не принят."),
            "unreadable": tr("Не удалось прочитать файл результата."),
            "cancelled": tr("Получение файла отменено."),
            "not_completed": tr("Запрос не завершён: файл не принят."),
        }
        st.warning(messages.get(artifact.status, tr("Файл результата не получен.")))
        return
    st.subheader(tr("Документ OpenCode"))
    st.caption(tr("Получено {size} байт, SHA-256: {digest}", size=len(artifact.data), digest=artifact.digest))
    if artifact.kind == "md":
        st.markdown(safe_markdown(artifact.text), unsafe_allow_html=False)
        mime = "text/markdown"
    else:
        show_word_preview(artifact)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    st.caption(tr("Проверено чтение формата и извлечённого текста, а не смысловая полнота документа или отсутствие вредоносного кода."))
    st.download_button(tr("Скачать документ OpenCode"), data=artifact.data,
                       file_name="mint-result." + artifact.kind, mime=mime,
                       key=prefix + "artifact_download")
