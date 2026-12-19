"""Experimental single-question Wiki UI; the corporate agent owns tool selection."""
import streamlit as st

from ..i18n import get_lang, tr
from ..opencode_cli import CliError
from ..opencode_wiki import WikiJob, wiki_work_directory
from ..prompts import default_text


def _show(job, snapshot):
    events, tools, unknown = snapshot.counts
    st.caption(tr("События: {events}; вызовы инструментов: {tools}; неизвестные события: {unknown}",
                  events=events, tools=tools, unknown=unknown))
    st.caption(tr("MCP Вики, права инструментов, модель и ссылки независимо не проверены."))
    st.caption("SHA-256: " + job.prompt_hash)
    if snapshot.status == "RUNNING":
        st.info(tr("OpenCode выполняет запрос."))
        if st.button(tr("Отменить OpenCode"), key="oc_cancel"):
            job.cancel()
        # Plain text does not interpret model-provided HTML or external images.
        if snapshot.text:
            st.text(snapshot.text)
    elif snapshot.status == "DONE":
        st.success(tr("OpenCode завершил запрос."))
        st.text(snapshot.text)
        usage = snapshot.result.usage
        st.caption(tr("Вход: {input}; выход: {output}; рассуждения: {reasoning}; кэш чтение/запись: {read}/{write}; мс: {ms}",
                      input=usage.input, output=usage.output, reasoning=usage.reasoning,
                      read=usage.cache_read, write=usage.cache_write, ms=snapshot.result.elapsed_ms))
    else:
        st.error(tr("OpenCode: запрос не завершён ({code}).", code=snapshot.error))
        if snapshot.remote_state_unknown:
            st.warning(tr("Остановка фоновой задачи OpenCode не подтверждена. Проверьте её перед новым запросом."))
        if snapshot.text:
            st.caption(tr("Неполный ответ"))
            st.text(snapshot.text)


def render_opencode_wiki():
    st.subheader(tr("OpenCode — вопросы по Вики (эксперимент)"))
    st.warning(tr("Только доверенный локальный однопользовательский режим. Вопрос виден в аргументах CLI; используйте только разрешённые несекретные тексты. OpenCode может хранить сессию."))
    st.caption(tr("Используется существующий профиль OpenCode и его MCP MINT. MINT не меняет модель, настройки или права и не подтверждает вызовы инструментов автоматически."))
    job = st.session_state.get("oc_wiki_job")
    current = job.snapshot() if job is not None else None
    running = current is not None and current.status == "RUNNING"
    if running:
        @st.fragment(run_every=1)
        def progress():
            snapshot = job.snapshot()
            if snapshot.status != "RUNNING":
                st.rerun()
            _show(job, snapshot)
        progress()
        return

    if current is not None:
        _show(job, current)
        if st.button(tr("Очистить результат OpenCode"), key="oc_clear"):
            del st.session_state["oc_wiki_job"]
            st.rerun()

    try:
        wiki_work_directory()
    except CliError as error:
        st.warning(tr("OpenCode недоступен ({code}). Проверьте MINT_OPENCODE_CWD в окружении запуска.", code=error.code))
        return

    lang = get_lang()
    key = "oc_wiki_prompt_" + lang
    default = default_text("opencode_wiki_instruction", lang)
    # Keep edits across language switching and reruns; no disk writes.
    saved = key + "_saved"
    if key not in st.session_state:
        st.session_state[key] = st.session_state.get(saved, default)

    def save():
        st.session_state[saved] = st.session_state[key]

    def reset():
        st.session_state[key] = default
        save()

    st.button(tr("Восстановить инструкцию OpenCode"), key="oc_reset", on_click=reset)
    instruction = st.text_area(tr("Инструкция для OpenCode"), key=key, on_change=save)
    question = st.text_area(tr("Вопрос по Вики"), key="oc_wiki_question",
                            value=st.session_state.get("oc_wiki_question_saved", ""))
    prompt = instruction + "\n\n" + question if instruction else question
    with st.expander(tr("Точный текст запроса OpenCode")):
        st.text(prompt)
    approved = st.checkbox(tr("Подтверждаю разрешённый профиль OpenCode, доступ к нужной Вики и несекретный вопрос."),
                           key="oc_approved")
    if st.button(tr("Спросить OpenCode"), key="oc_start", disabled=not (approved and question.strip())):
        try:
            st.session_state["oc_wiki_job"] = WikiJob(prompt, approved=approved)
            st.session_state["oc_wiki_question_saved"] = question
        except CliError as error:
            st.error(tr("OpenCode: запрос не завершён ({code}).", code=error.code))
        else:
            st.rerun()
