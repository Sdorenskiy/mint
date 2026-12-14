"""User-confirmed edits to the current Markdown draft."""
import json

import streamlit as st

from ..draft_full_context import _digest
from ..draft_full_word import markdown_headings
from .theme import document_preview_html, document_card
from ..draft_full_edit import apply_edit, propose_edit
from ..draft_working_rows import pack_review, unpack_review
from .draft_working_rows_ui import render_working_rows
from ..i18n import tr
from ..template_draft import DraftError


def _preview(markdown, prefix, saved, ranges):
    headings = markdown_headings(markdown)
    if headings:
        key = prefix + "_read_section"
        lines = markdown.splitlines()
        targets = set()
        if ranges:
            targets = {line for start, end in ranges.values() for line in range(start, end)}
        outside = any(line.strip() and i not in targets for i, line in enumerate(lines))
        choices = ([-1] if ranges and outside else []) + [None, *headings]
        def label(i):
            if i == -1:
                return tr("Разделы для Word")
            if i is None:
                return tr("Весь черновик")
            return headings[i]["title"]
        # Jump to a proposed edit once. Afterwards let the reader navigate freely.
        anchor = saved.pop("focus", None)
        if anchor and anchor in markdown:
            line = markdown.count("\n", 0, markdown.index(anchor))
            st.session_state[key] = next((i for i in reversed(headings) if i <= line), None)
        elif key not in st.session_state and saved.get("reading"):
            matches = [i for i in headings if headings[i] == saved["reading"]]
            if len(matches) == 1:
                st.session_state[key] = matches[0]
        selected = st.selectbox(tr("Просмотр раздела"), choices, format_func=label,
                                key=key, label_visibility="collapsed")
        saved["reading"] = headings.get(selected)
        if selected == -1 and ranges:
            markdown = "\n\n".join("\n".join(lines[start:end]) for start, end in ranges.values())
            st.caption(tr("Показаны выбранные разделы. Остальной текст доступен в режиме «Весь черновик»."))
        elif selected in headings:
            end = next((i for i in headings if i > selected and headings[i]["level"] <= headings[selected]["level"]), None)
            markdown = "\n".join(lines[selected:end])
            if ranges and selected not in targets:
                st.caption(tr("Этот заголовок не выбран для Word. Проверьте сопоставление разделов."))
        elif ranges and outside:
            st.caption(tr("Часть черновика вне выбранных разделов не попадёт в Word."))
    with st.container(height=440):
        st.html(document_preview_html(markdown))


def edit_session(draft, key):
    signature = key + _digest(json.dumps(draft, sort_keys=True, ensure_ascii=False))
    saved = st.session_state.get("full_edit_session")
    if not saved or saved["signature"] != signature:
        saved = {"signature": signature, "draft": draft, "previous": None, "proposal": None}
        st.session_state["full_edit_session"] = saved
    return saved


def render_editor(cfg, prepared, roles, draft, key, *, chat_cfg, review=False, ranges=None):
    saved = edit_session(draft, key)
    current = saved["draft"]
    revision = _digest(current["markdown"])[:12]
    prefix = key + "_edit_" + revision
    decisions = unpack_review(current["markdown"], current.get("working_review"))
    row = None
    old_decisions = decisions
    if review:
        if ranges:
            if st.checkbox(tr("Включить текст вне разделов Word"), key=prefix + "_include_outside"):
                ranges = None
        else:
            st.caption(tr("Сопоставление Word не завершено. Показан весь черновик."))
            ranges = None
        decisions, row, current = render_working_rows(current["markdown"], decisions, prefix,
                                                       cfg=cfg, prepared=prepared, roles=roles, draft=current, ranges=ranges)
        panel = st.container(border=True)
    else:
        reader, sidebar = st.columns([3, 2])
        with reader:
            _preview(current["markdown"], prefix, saved, ranges)
        panel = sidebar.container(border=True)
    current = {**current, "working_review": pack_review(current["markdown"], decisions)}
    saved["draft"] = current
    if old_decisions != decisions:
        st.rerun()
    with panel:
        _chat(cfg, chat_cfg, prepared, roles, prefix, current, saved, row)
    return current


def _chat(cfg, chat_cfg, prepared, roles, prefix, current, saved, row):
    scoped = row is not None and st.checkbox(tr("Ограничить правки выбранным фрагментом"),
                                             value=True, key=prefix + "_row_scope_" + row["id"])
    scope = row["id"] if scoped else None
    discussion = (_digest(chat_cfg.llm_base), chat_cfg.llm_model, scope)
    if saved.get("discussion") != discussion:
        saved.update(discussion=discussion, proposal=None)
    proposal = saved["proposal"]
    if proposal and proposal["edits"]:
        _compare(cfg, chat_cfg, prepared, roles, current, saved, prefix, proposal)
        return
    document_card(tr("Обсудить и изменить"),
                  tr("Укажите номер пункта или задайте вопрос по документу. Вы решаете, какие правки принять."),
                  icon="chat")
    instruction = st.text_area(tr("Вопрос или команда на изменение"), key=prefix + "_instruction",
                               label_visibility="collapsed", height=110,
                               placeholder=tr("Например, уточни пункт 7.1 по основаниям и предложи правку"))
    if st.button(tr("Отправить запрос"), key=prefix + "_ask", disabled=not chat_cfg.llm_context_known,
                 use_container_width=True):
        _ask(chat_cfg, prepared, roles, current, saved, scope, instruction)
    if saved["proposal"]:
        st.text(saved["proposal"]["message"])
        if st.button(tr("Забыть предыдущий ответ"), key=prefix+"_forget_answer"):
            saved["proposal"] = None
            st.rerun()
    if saved["previous"] is not None and st.button(tr("Отменить последнее изменение"), key=prefix + "_undo"):
        saved["draft"] = saved["previous"]
        saved["previous"] = None
        saved["proposal"] = None
        st.rerun()


def _ask(chat_cfg, prepared, roles, current, saved, scope, instruction):
    if not instruction.strip():
        st.info(tr("Напишите вопрос или опишите нужную правку."))
        return
    previous = saved["proposal"]
    try:
        with st.spinner(tr("Подготовка правок")):
            extra = {}
            if scope is not None:
                extra["row_id"] = scope
            if previous:
                extra["previous"] = previous
            candidate = propose_edit(chat_cfg, prepared, roles, current, instruction, **extra)
    except DraftError as exc:
        st.error(str(exc))
        return
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        st.error(tr("Не удалось получить однозначные правки. Черновик не изменён."))
        return
    if previous and previous["edits"] and not candidate["edits"]:
        # A clarification or failed revision must not discard an outstanding proposal.
        st.text(candidate["message"])
        return
    saved["proposal"] = candidate
    if candidate["edits"]:
        if scope is None and len(candidate["edits"]) == 1:
            saved["focus"] = candidate["edits"][0]["old"]
        st.rerun()


def _compare(cfg, chat_cfg, prepared, roles, current, saved, prefix, proposal):
    document_card(tr("Предложенные правки"), tr("До подтверждения текст и файл Word остаются прежними."), icon="chat")
    size = len(proposal["message"]) + sum(len(e["old"]) + len(e["new"]) for e in proposal["edits"])
    with (st.container() if len(proposal["edits"]) == 1 and size <= 640 else st.container(height=360)):
        st.text(proposal["message"])
        for edit in proposal["edits"]:
            st.caption(tr("Сейчас"))
            st.text(edit["old"])
            st.caption(tr("Предложение"))
            st.text(edit["new"] or tr("Удалить этот фрагмент"))
    turn = prefix + _digest(json.dumps([proposal["edits"], proposal.get("instruction")]))[:12]
    if st.toggle(tr("Уточнить предложение"), key=turn + "_refining"):
        st.caption(tr("Модель получит предыдущее предложение и ваше уточнение. Проверьте итоговый вариант перед применением."))
        with st.form(turn + "_refine", border=False):
            request = st.text_area(tr("Что ещё изменить?"), key=turn + "_followup")
            if st.form_submit_button(tr("Обновить предложение"), disabled=not chat_cfg.llm_context_known):
                _ask(chat_cfg, prepared, roles, current, saved, proposal.get("row_id"), request)
        return
    left, right = st.columns(2)
    if left.button(tr("Применить"), key=prefix + "_accept", type="primary", use_container_width=True):
        try:
            candidate = apply_edit(cfg, prepared, roles, current, proposal)
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось получить однозначные правки. Черновик не изменён."))
        else:
            saved.update(previous=current, draft=candidate, proposal=None)
            st.rerun()
    if right.button(tr("Отклонить"), key=prefix + "_reject", use_container_width=True):
        saved["proposal"] = None
        st.rerun()
