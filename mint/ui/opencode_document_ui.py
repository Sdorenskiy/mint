"""Document workspace: explicit agent, immutable files and a session-local chat."""
import difflib

import streamlit as st

from ..agent_artifact import ArtifactError
from ..agent_documents import DocumentInput, DocumentVersions, document_prompt, followup_inputs, followup_prompt, make_workspace
from ..i18n import get_lang, tr
from ..opencode_cli import CliError
from ..opencode_wiki import WikiJob, export_diagnostics, wiki_config_candidates, wiki_ui_enabled
from ..prompts import default_text
from .common import session_upload
from .agent_form_ui import (remember_fields as _remember_fields, restore_field as _restore_field,
                            text_field as _text_field, executor_choice)
from .opencode_artifact_ui import show_artifact
from .opencode_wiki_ui import _show, _show_answer, show_configured_wiki, render_progress, inventory_names
from .prompt_library_ui import render_prompt_library


def _reset_instruction(key):
    st.session_state[key] = default_text("opencode_document_instruction", get_lang())
    _remember_fields(key)


def _restore_mode_instruction(key, default):
    st.session_state[key] = default
    _remember_fields(key)


def _discard_workspace():
    state = st.session_state
    workspace = state.pop("ocd_workspace", None)
    state.pop("ocd_workspace_spec", None)
    if workspace is not None and not workspace.close():
        state.setdefault("ocd_cleanup_warnings", []).append(str(workspace.root))


def _workspace(documents, output):
    state = st.session_state
    spec = (documents, output)
    if state.get("ocd_workspace_spec") != spec:
        _discard_workspace()
    if "ocd_workspace" not in state:
        state["ocd_workspace"] = make_workspace(documents, output=output)
        state["ocd_workspace_spec"] = spec
    return state["ocd_workspace"]


def _show_cleanup():
    for path in st.session_state.pop("ocd_cleanup_warnings", []):
        st.warning(tr("Не удалось удалить временную папку результата. Проверьте её локально:"))
        st.text(path)


def _reset():
    state = st.session_state
    job = state.get("ocd_job")
    if job is not None:
        job.discard_capture()
    _discard_workspace()
    for key in list(state):
        if (key.startswith(("ocd_", "_mint_upload_ocd_"))
                and not key.startswith(("ocd_instruction_", "ocd_saved_ocd_instruction_", "ocd_library_", "ocd_cleanup_warnings"))):
            state.pop(key, None)


def _submit(prompt, label, documents, workspace, *, approved, previous, instruction=None, task=None):
    state = st.session_state
    try:
        job = WikiJob(prompt, inventory_names=inventory_names(), approved=approved, previous=previous, artifact_workspace=workspace)
    except CliError as exc:
        if exc.code == "SESSION_NOT_CONTINUABLE":
            state["ocd_require_restart"] = True
        _discard_workspace()
        st.error(tr("OpenCode: запрос не завершён ({code}).", code=exc.code))
        _show_cleanup()
        return
    state.pop("ocd_workspace", None)
    state.pop("ocd_workspace_spec", None)
    old = state.get("ocd_job")
    if old is not None:
        snapshot = old.snapshot()
        state["ocd_history"].append((state["ocd_label"], snapshot, export_diagnostics(snapshot)))
        old.discard_capture()
    else:
        state["ocd_history"] = []
        state["ocd_inputs"] = documents
        state["ocd_original_task"] = task
        state["ocd_original_instruction"] = instruction
        state["ocd_versions"] = DocumentVersions()
        for key in ("_mint_upload_ocd_template", "_mint_upload_ocd_basis"):
            state.pop(key, None)
    state["ocd_label"] = label
    state["ocd_job"] = job
    state["ocd_base"] = state["ocd_versions"].current
    state["ocd_offer_done"] = False
    state["ocd_result_revision"] = None
    state["ocd_clear_turn"] = True
    state.pop("ocd_require_restart", None)
    st.rerun()


def _form_instruction(key):
    st.button(tr("Восстановить инструкцию OpenCode"), key="ocd_reset_instruction",
              on_click=_reset_instruction, args=(key,))
    return _text_field(tr("Инструкция для OpenCode"), key, height=150)


def _preview(prompt, *, workspace, label, documents, previous=None, instruction=None, task=None):
    with st.expander(tr("Точный текст запроса OpenCode")):
        st.text(prompt)
    approved = st.checkbox(tr("Подтверждаю передачу указанных материалов разрешённому профилю OpenCode."),
                           key="ocd_approved")
    button = tr("Сформировать документ") if previous is None and st.session_state.get("ocd_job") is None else (
        tr("Создать новую редакцию") if workspace.kind else tr("Отправить уточнение"))
    if st.button(button, key="ocd_start", type="primary", disabled=not (approved and label.strip())):
        _submit(prompt, label, documents, workspace, approved=approved, previous=previous,
                instruction=instruction, task=task)


def _initial():
    state = st.session_state
    lang = get_lang()
    key = "ocd_instruction_" + lang
    _restore_field(key, default_text("opencode_document_instruction", lang))
    _restore_field("ocd_task", "")
    render_prompt_library("ocd_library_" + lang, key, "ocd_task", on_apply=_remember_fields)
    with st.expander(tr("Настройки OpenCode"), expanded=True):
        instruction = _form_instruction(key)
    task = _text_field(tr("Задание"), "ocd_task", height=180)
    template = session_upload(tr("Шаблон Word (необязательно)"), type=["docx"], key="ocd_template")
    bases = session_upload(tr("Документы-основания (необязательно)"), type=["docx", "pdf", "md", "txt"],
                           key="ocd_basis", accept_multiple_files=True) or []
    st.caption(tr("Файлы Вики можно указать прямо в задании. Локальные приложения передаются целиком как временные копии, без индексации."))
    try:
        documents = tuple([DocumentInput("template", template.name, template.getvalue())] if template else [])
        documents += tuple(DocumentInput("basis", item.name, item.getvalue()) for item in bases)
        workspace = _workspace(documents, True)
        prompt = document_prompt(instruction, task, documents, workspace, lang=lang)
    except (ValueError, OSError, ArtifactError):
        _discard_workspace()
        st.error(tr("Не удалось подготовить приложения или временную папку."))
        return
    _preview(prompt, workspace=workspace, label=task, documents=documents, instruction=instruction, task=task)


def _receive(snapshot, versions):
    state = st.session_state
    if snapshot.status not in ("RUNNING", "VERIFYING") and not state["ocd_offer_done"]:
        if snapshot.status == "DONE" and snapshot.artifact is not None and snapshot.artifact.status == "ready":
            state["ocd_result_revision"] = versions.offer(snapshot.artifact, base=state["ocd_base"])
        state["ocd_offer_done"] = True


def _versions(versions, *, running=False):
    if versions.current is None:
        st.info(tr("Документ пока не получен."))
        return
    current = versions.current
    st.subheader(tr("Текущая версия {n}", n=current + 1))
    show_artifact(versions.items[current], prefix=f"ocd_current_{current}_")
    base = versions.bases[current]
    if base is not None and st.checkbox(tr("Сравнить извлечённый текст редакций"), key=f"ocd_diff_{current}"):
        diff = difflib.unified_diff(versions.items[base].text.splitlines(),
                                    versions.items[current].text.splitlines(), lineterm="")
        st.code("\n".join(diff) or tr("Извлечённый текст не изменился; оформление может отличаться."), language="diff")
    with st.expander(tr("История редакций")):
        for i, artifact in enumerate(versions.items):
            status = tr("Текущая") if i == current else tr("Сохранённая")
            st.caption(tr("Редакция {n} · {status}", n=i+1, status=status))
            st.download_button(tr("Скачать Word"), artifact.data, file_name=f"mint-revision-{i+1}.docx",
                               mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               key=f"ocd_revision_{i}")
            if not running and i != current:
                if st.button(tr("Восстановить редакцию {n}", n=i+1), key=f"ocd_restore_{i}"):
                    versions.restore(i)
                    _discard_workspace()
                    st.rerun()


def _conversation(job, snapshot):
    state = st.session_state
    versions = state["ocd_versions"]
    _receive(snapshot, versions)
    left, right = st.columns([3, 2], gap="medium")
    with left:
        _versions(versions, running=snapshot.status in ("RUNNING", "VERIFYING"))
    with right:
        st.subheader(tr("Чат по документу"))
        for i, (label, old, report) in enumerate(state["ocd_history"]):
            with st.chat_message("user"):
                st.text(label)
            with st.chat_message("assistant"):
                _show_answer(old.split_answer()[1])
                if old.status != "DONE":
                    st.caption(old.error)
                if old.input_cleanup_ok is False:
                    st.warning(tr("Не удалось удалить временную папку результата. Проверьте её локально:"))
                    st.text(old.input_cleanup_path)
                if old.artifact is not None and old.artifact.cleanup_ok is False:
                    st.warning(tr("Не удалось удалить временную папку результата. Проверьте её локально:"))
                    st.text(old.artifact.cleanup_path)
                if report:
                    st.download_button(tr("Скачать отчёт диагностики"), report,
                                       file_name=f"mint-document-{i+1}-diagnostics.json",
                                       mime="application/json", key=f"ocd_report_{i}")
        with st.chat_message("user"):
            st.text(state["ocd_label"])
        if snapshot.status in ("RUNNING", "VERIFYING"):
            render_progress(job, prefix="ocd_")
            return
        with st.chat_message("assistant"):
            _show(job, snapshot, prefix="ocd_", display_artifact=False)
        st.caption(tr("Редакции и чат хранятся в памяти MINT до нового документа или перезагрузки. OpenCode может хранить свою сессию."))
        st.button(tr("Новый документ"), key="ocd_new", on_click=_reset)
        if not wiki_ui_enabled():
            return
        continued = job.can_continue() and not state.get("ocd_require_restart")
        if not continued:
            st.warning(tr("Продолжение этой сессии недоступно. Перед новым чатом проверьте завершение предыдущей задачи."))
            if not st.checkbox(tr("Начать новую сессию для этого документа"), key="ocd_restart"):
                return
        labels = {"chat": tr("Уточнение без изменения Word"),
                  "edit": tr("Доработать Word") if versions.current is not None else tr("Сформировать документ")}
        output = st.radio(tr("Действие"), list(labels), format_func=labels.get,
                          key="ocd_action", horizontal=True) == "edit"
        editing = output and versions.current is not None
        mode_key = "opencode_document_edit" if editing else (
            "opencode_document_instruction" if output else "opencode_document_chat")
        instruction_key = "ocd_follow_" + mode_key + "_" + get_lang()
        default = state["ocd_original_instruction"] if output and not editing else default_text(mode_key, get_lang())
        _restore_field(instruction_key, default)
        with st.expander(tr("Настройки OpenCode")):
            st.button(tr("Восстановить инструкцию OpenCode"), key="ocd_reset_follow",
                      on_click=_restore_mode_instruction, args=(instruction_key, default))
            instruction = _text_field(tr("Инструкция для текущего действия"), instruction_key, height=150)
        _restore_field("ocd_followup", "")
        question = _text_field(tr("Уточнение"), "ocd_followup", height=100)
        documents = followup_inputs(state["ocd_inputs"], state["ocd_original_task"], versions)
        try:
            workspace = _workspace(documents, output)
            if output and not editing:
                prompt = document_prompt(instruction, question, documents, workspace, lang=get_lang())
            else:
                prompt = followup_prompt(state["ocd_original_instruction"], question, documents, workspace,
                                         lang=get_lang(), continuing=continued, editing=editing,
                                         mode_instruction=instruction)
        except (ValueError, OSError, ArtifactError):
            _discard_workspace()
            st.error(tr("Не удалось подготовить приложения или временную папку."))
            return
        _preview(prompt, workspace=workspace, label=question, documents=documents, previous=job if continued else None)


def render_agent_documents():
    """Return True if the separate OpenCode mode owns the Documents screen."""
    state = st.session_state
    job = state.get("ocd_job")
    snapshot = job.snapshot() if job is not None else None
    running = snapshot is not None and snapshot.status in ("RUNNING", "VERIFYING")
    if job is None and not wiki_ui_enabled():
        return False
    if state.pop("ocd_clear_turn", False):
        for key in ("ocd_followup", "ocd_saved_ocd_followup", "ocd_approved", "ocd_restart"):
            state.pop(key, None)
    labels = {"mint": "MINT", "opencode": tr("OpenCode (эксперимент)")}
    choice = executor_choice("draft_executor", labels, active=running)
    if choice == "mint":
        _discard_workspace()
        _show_cleanup()
        return False
    st.caption(tr("OpenCode использует Вики из своего профиля MCP, а не базу в разделе «База знаний» MINT."))
    st.caption(tr("Только доверенный локальный профиль. Шаблон и основания необязательны. Word создаёт агент; MINT проверяет формат, но не гарантирует смысл и оформление."))
    _show_cleanup()
    if not running and wiki_ui_enabled():
        try:
            show_configured_wiki(*wiki_config_candidates(), prefix="ocd")
        except CliError as exc:
            st.warning(tr("OpenCode недоступен ({code}). Проверьте MINT_OPENCODE_CWD в окружении запуска.", code=exc.code))
    if job is None:
        _initial()
    else:
        _conversation(job, snapshot)
    return True
