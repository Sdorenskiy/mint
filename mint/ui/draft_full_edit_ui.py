"""User-confirmed edits to the current Markdown draft."""
import inspect
import json

import streamlit as st

from ..draft_full_context import _digest
from ..draft_full_word import markdown_headings
from .theme import document_preview_html, document_card, document_changes_html
from ..draft_full_edit import apply_edit, propose_edit, _patched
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
        saved = {"signature": signature, "draft": draft, "proposal": None,
                 "history": [], "undo_stack": [], "pending_index": None}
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
    elif st.toggle(tr("Развернуть чат"), key=key + "_wide_chat"):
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


MAX_UNDO_REVISIONS = 20


def _record(saved, current, scope, instruction, message, status):
    saved["history"].append({"instruction": instruction.strip(), "message": message,
                             "status": status, "base_sha256": _digest(current["markdown"]),
                             "row_id": scope})
    return len(saved["history"]) - 1


def _finish_pending(saved, status):
    index = saved["pending_index"]
    if index is not None:
        saved["history"][index]["status"] = status
    saved.update(proposal=None, pending_index=None)


def _chat(cfg, chat_cfg, prepared, roles, prefix, current, saved, row):
    scoped = row is not None and st.checkbox(tr("Ограничить правки выбранным фрагментом"),
                                             value=True, key=prefix + "_row_scope_" + row["id"])
    scope = row["id"] if scoped else None
    proposal = saved["proposal"]
    history = saved["history"]
    labels = {"applied": tr("Правка применена"), "rejected": tr("Правка отклонена"),
              "undone": tr("Правка отменена"), "superseded": tr("Предложение обновлено")}
    # Older supported Streamlit versions do not expose autoscroll.
    options = {"autoscroll": True} if "autoscroll" in inspect.signature(st.container).parameters else {}
    with st.container(height=460, border=False, **options):
        if not history:
            st.caption(tr("Задайте вопрос по документу или попросите изменить конкретный пункт."))
        for index, entry in enumerate(history):
            with st.chat_message("user"):
                st.text(entry["instruction"])
            with st.chat_message("assistant"):
                status = entry["status"]
                if status == "failed":
                    st.error(entry["message"])
                    if (index == len(history) - 1 and entry["base_sha256"] == _digest(current["markdown"])
                            and scope == entry["row_id"] and entry.get("pending_index") == saved["pending_index"]
                            and st.button(tr("Повторить"), key=prefix + "_retry", disabled=not chat_cfg.llm_context_known)):
                        history.pop()
                        _ask(chat_cfg, prepared, roles, current, saved, scope, entry["instruction"])
                else:
                    st.html(document_preview_html(entry["message"]))
                    if status in labels:
                        st.caption(labels[status])
                    if proposal and index == saved["pending_index"]:
                        _compare(cfg, prepared, roles, current, saved, prefix, proposal)
    if saved["undo_stack"] and st.button(tr("Отменить последнее изменение"), key=prefix + "_undo"):
        previous, index = saved["undo_stack"].pop()
        saved["draft"] = previous
        saved["history"][index]["status"] = "undone"
        st.rerun()
    if proposal and proposal.get("row_id") != scope:
        st.info(tr("Открыто предложение для прежнего выбора. Примените или отклоните его перед новой правкой."))
        return
    placeholder = tr("Уточните предложение или задайте вопрос") if proposal else tr("Спросите о документе или предложите правку")
    instruction = st.chat_input(placeholder, key=prefix + "_instruction", disabled=not chat_cfg.llm_context_known)
    if instruction and instruction.strip():
        _ask(chat_cfg, prepared, roles, current, saved, scope, instruction)


def _ask(chat_cfg, prepared, roles, current, saved, scope, instruction):
    if not instruction.strip():
        st.info(tr("Напишите вопрос или опишите нужную правку."))
        return
    previous = saved["proposal"]
    try:
        with st.spinner(tr("Готовлю ответ…")):
            extra = {}
            if scope is not None:
                extra["row_id"] = scope
            if previous:
                extra["previous"] = previous
            if saved["history"]:
                extra["history"] = saved["history"]
            candidate = propose_edit(chat_cfg, prepared, roles, current, instruction, **extra)
    except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        message = str(exc) if isinstance(exc, DraftError) else tr("Запрос не выполнен. Черновик не изменён.")
        index = _record(saved, current, scope, instruction, message, "failed")
        saved["history"][index]["pending_index"] = saved["pending_index"]
        st.rerun()
        return
    if not candidate["edits"]:
        _record(saved, current, scope, instruction, candidate["message"], "answered")
        st.rerun()
    if previous:
        _finish_pending(saved, "superseded")
    saved["pending_index"] = _record(saved, current, scope, instruction, candidate["message"], "pending")
    saved["proposal"] = candidate
    if scope is None and len(candidate["edits"]) == 1:
        saved["focus"] = candidate["edits"][0]["old"]
    st.rerun()


def _compare(cfg, prepared, roles, current, saved, prefix, proposal):
    document_card(tr("Предложенные правки"), tr("До подтверждения текст и файл Word остаются прежними."), icon="chat")
    try:
        if proposal["base_sha256"] != _digest(current["markdown"]):
            raise ValueError("Stale proposal")
        revised = _patched(current["markdown"], proposal["edits"], row_id=proposal.get("row_id"))
    except (ValueError, TypeError, KeyError):
        st.warning(tr("Предложение не соответствует текущей редакции."))
        revised = None
    if revised is not None:
        st.caption(tr("Зачёркнуто — удаление, подчёркнуто — добавление."))
        st.html(document_changes_html(current["markdown"], revised, proposal["edits"]))
    with st.expander(tr("Точные фрагменты до и после"), expanded=revised is None):
        for edit in proposal["edits"]:
            st.caption(tr("Сейчас"))
            st.text(edit["old"])
            st.caption(tr("Предложение"))
            st.text(edit["new"] or tr("Удалить этот фрагмент"))
    left, right = st.columns(2)
    if left.button(tr("Применить"), key=prefix + "_accept", type="primary", use_container_width=True,
                   disabled=revised is None):
        try:
            candidate = apply_edit(cfg, prepared, roles, current, proposal)
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось получить однозначные правки. Черновик не изменён."))
        else:
            saved["undo_stack"].append((current, saved["pending_index"]))
            saved["undo_stack"] = saved["undo_stack"][-MAX_UNDO_REVISIONS:]
            saved["draft"] = candidate
            _finish_pending(saved, "applied")
            st.rerun()
    if right.button(tr("Отклонить"), key=prefix + "_reject", use_container_width=True):
        _finish_pending(saved, "rejected")
        st.rerun()
