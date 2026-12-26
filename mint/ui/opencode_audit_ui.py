"""Optional document review with a dedicated, session-local OpenCode conversation."""
import hashlib

import streamlit as st

from ..i18n import get_lang, tr
from ..opencode_cli import CliError
from ..opencode_wiki import WikiJob, export_diagnostics, wiki_config_candidates, wiki_ui_enabled
from ..parsing import DocumentUnreadable, SUPPORTED_FORMATS, document_to_markdown
from ..prompts import default_audit_focus, default_text, get_profile
from .common import session_upload
from .agent_form_ui import executor_choice, remember_fields, restore_field, text_field, confirm_workspace_reset
from .prompt_library_ui import render_prompt_library, preferred_instruction, render_parts
from .opencode_wiki_ui import _show, _show_answer, show_configured_wiki, render_progress, inventory_names, show_agent_error


def _instruction():
    return default_text("opencode_audit_instruction", get_lang())


def _new_review():
    job = st.session_state.get("oca_job")
    if job is not None:
        job.discard_capture()
    for key in list(st.session_state):
        if key.startswith(("oca_instruction_", "oca_criteria_", "oca_saved_oca_instruction_", "oca_saved_oca_criteria_")):
            # Reuse explicitly edited criteria/instructions for the next review.
            st.session_state[key] = st.session_state[key]
            continue
        if key.startswith(("oca_", "_mint_upload_oca_")):
            del st.session_state[key]


def _submit(prompt, label, *, approved, previous=None):
    try:
        job = WikiJob(prompt, inventory_names=inventory_names(), approved=approved, previous=previous)
    except CliError as exc:
        show_agent_error(exc.code)
        return
    state = st.session_state
    if previous is not None:
        prior = previous.snapshot()
        state["oca_history"].append((state["oca_label"], prior.split_answer()[1], export_diagnostics(prior)))
    else:
        state["oca_history"] = []
        state["oca_document"] = state.pop("oca_parsed")[:2]
        state.pop("_mint_upload_oca_upload", None)
    state["oca_label"] = label
    state["oca_job"] = job
    st.rerun()


def _prepare():
    state = st.session_state
    upload = session_upload(tr("Документ для аудита OpenCode"), type=list(SUPPORTED_FORMATS), key="oca_upload")
    scope = get_lang() + "_" + get_profile()
    criteria_key = "oca_criteria_" + scope
    restore_field(criteria_key, default_audit_focus())
    key = "oca_instruction_" + get_lang()
    restore_field(key, preferred_instruction(key, _instruction()))
    restore_field("oca_focus", "")
    render_prompt_library("oca_library_" + scope, key, criteria_key, on_apply=remember_fields)
    render_parts("oca_parts_" + scope, key, criteria_key, remember_fields)
    criteria = text_field(tr("Критерии аудита"), criteria_key, height=150)
    focus = text_field(tr("Особое внимание"), "oca_focus")

    def reset():
        state[key] = _instruction()
        remember_fields(key)

    st.button(tr("Восстановить инструкцию OpenCode"), key="oca_reset", on_click=reset)
    instruction = text_field(tr("Инструкция для OpenCode"), key, height=150)
    if upload is None:
        state.pop("oca_parsed", None)
        return
    digest = hashlib.sha256(upload.getbuffer()).hexdigest()
    if state.get("oca_parsed", ())[:2] != (upload.name, digest):
        state.pop("oca_parsed", None)
        with st.spinner(tr("🔍 Разбор документа...")):
            try:
                body = document_to_markdown(upload.name, bytes(upload.getbuffer()))
            except DocumentUnreadable as exc:
                st.error(str(exc))
                return
        if not body.strip():
            st.error(tr("Не удалось извлечь текст для аудита."))
            return
        state["oca_parsed"] = (upload.name, digest, body)
    body = state["oca_parsed"][2]
    st.caption(tr("Извлечено символов: {n}. Проверьте таблицы и полноту текста перед отправкой.", n=len(body)))
    prompt = (instruction + "\n\n" + tr("Критерии аудита") + "\n" + criteria + "\n\n"
              + tr("Особое внимание") + "\n" + focus + "\n\n" + tr("Текст документа")
              + " (" + upload.name + ")\n" + body)
    with st.expander(tr("Точный текст запроса OpenCode")):
        st.text(prompt)
    approved = st.checkbox(tr("Подтверждаю передачу извлечённого текста и критериев текущему профилю OpenCode."),
                           key="oca_approved_" + scope + "_" + digest)
    if st.button(tr("Запустить аудит OpenCode"), key="oca_start", type="primary",
                 disabled=not (approved and instruction.strip() and criteria.strip())):
        _submit(prompt, tr("Аудит документа"), approved=approved)


def _download(text, turn):
    st.download_button(tr("Скачать заключение (.md)") if turn == 0 else tr("Скачать ответ (.md)"),
                       data=text.encode("utf-8"), file_name=f"mint-audit-{turn + 1}.md",
                       mime="text/markdown", key=f"oca_answer_{turn}")


def _conversation(job, current, *, mint_kb_path=None):
    state = st.session_state
    name, digest = state["oca_document"]
    st.text(name)
    with st.expander(tr("Сведения об исходном документе")):
        st.text(f"SHA-256: {digest}")
    history = state["oca_history"]
    for turn, (label, text, diagnostics) in enumerate(history):
        with st.chat_message("user"):
            st.text(label)
        with st.chat_message("assistant"):
            _show_answer(text)
            _download(text, turn)
            if diagnostics is not None:
                with st.expander(tr("Техническая диагностика OpenCode")):
                    st.download_button(tr("Скачать отчёт диагностики"), data=diagnostics,
                                       file_name=f"mint-audit-{turn + 1}-diagnostics.json",
                                       mime="application/json", key=f"oca_diagnostics_{turn}")
    with st.chat_message("user"):
        st.text(state["oca_label"])
    if current.status in ("RUNNING", "VERIFYING"):
        render_progress(job, prefix="oca_")
        return
    with st.chat_message("assistant"):
        _show(job, current, prefix="oca_", mint_kb_path=mint_kb_path)
        if current.status == "DONE":
            _download(current.split_answer()[1], len(history))
    if confirm_workspace_reset(tr("Новый аудит"), "oca_new", _new_review):
        return
    if not job.can_continue() or not wiki_ui_enabled():
        st.warning(tr("Продолжение этой сессии недоступно. Перед новым чатом проверьте завершение предыдущей задачи."))
        return
    st.caption(tr("Следующий вопрос продолжит эту сессию OpenCode. Диагностика относится только к последнему запросу."))
    question = st.chat_input(tr("Уточните замечание или попросите пересмотреть вывод"), key="oca_followup")
    if question and question.strip():
        _submit(question, question, approved=job.can_continue(), previous=job)


def render_agent_review(*, mint_kb_path=None):
    """Return True when the experimental workspace owns the current screen."""
    state = st.session_state
    job = state.get("oca_job")
    if job is None and not wiki_ui_enabled():
        return False
    current = job.snapshot() if job is not None else None
    active = current is not None and current.status in ("RUNNING", "VERIFYING")
    labels = {"mint": "MINT", "opencode": tr("OpenCode (эксперимент)")}
    choice = executor_choice("audit_executor", labels, active=active)
    if choice == "mint":
        return False
    st.subheader(tr("Аудит документа · OpenCode"))
    st.caption(tr("Экспериментальный черновик. OpenCode использует свой профиль MCP и может сохранять сессию. "
                  "Вложение передаётся как извлечённый текст через stdin. Штатный аудит MINT не изменяется."))
    if not active and wiki_ui_enabled():
        try:
            show_configured_wiki(*wiki_config_candidates(), prefix="oca", mint_kb_path=mint_kb_path)
        except CliError as exc:
            show_agent_error(exc.code)
    if job is None:
        _prepare()
    else:
        _conversation(job, current, mint_kb_path=mint_kb_path)
    return True
