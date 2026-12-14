"""User-confirmed edits to the current Markdown draft."""
from contextlib import nullcontext
import inspect
import json

import streamlit as st

from ..draft_full_context import _digest
from ..draft_full_word import markdown_headings
from .theme import document_preview_html, document_card, document_changes_html
from ..draft_full_edit import apply_edit, discuss_draft, propose_edit, unpack_discussion, _patched
from ..services import capture_chat_exchange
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
        history = unpack_discussion(draft, draft["discussion"]) if "discussion" in draft else []
        current = {k: v for k, v in draft.items() if k not in ("discussion", "discussion_outdated")}
        saved = {"signature": signature, "draft": current, "proposal": None,
                 "history": history, "undo_stack": [], "pending_index": None, "chat_trace": None}
        st.session_state["full_edit_session"] = saved
    return saved


def render_editor(cfg, prepared, roles, draft, key, *, chat_cfg, review=False, ranges=None, chat_prompts=None):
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
        _chat(cfg, chat_cfg, prepared, roles, prefix, current, saved, row, key, chat_prompts or {})
    return current


MAX_UNDO_REVISIONS = 20


def _record(saved, current, scope, instruction, message, status, mode):
    saved["history"].append({"instruction": instruction.strip(), "message": message,
                             "status": status, "base_sha256": _digest(current["markdown"]),
                             "row_id": scope, "mode": mode})
    return len(saved["history"]) - 1


def _finish_pending(saved, status):
    index = saved["pending_index"]
    if index is not None:
        saved["history"][index]["status"] = status
    saved.update(proposal=None, pending_index=None)


def _chat(cfg, chat_cfg, prepared, roles, prefix, current, saved, row, key, prompts):
    labels_mode = {"dialog": tr("Обсуждение"), "edit": tr("Предложить правку")}
    mode = st.radio(tr("Режим чата документа"), list(labels_mode), format_func=labels_mode.get,
                    horizontal=True, key=key + "_chat_mode")
    scoped = row is not None and (mode == "dialog" or st.checkbox(
        tr("Ограничить правки выбранным фрагментом"), value=True, key=prefix + "_row_scope_" + row["id"]))
    scope = row["id"] if scoped else None
    capture = st.checkbox(tr("Сохранять диагностику последнего запроса чата (приватно)"),
                          key=key + "_chat_capture")
    if not capture:
        saved["chat_trace"] = None
    elif saved.get("chat_trace"):
        with st.expander(tr("Диагностика последнего запроса чата")):
            st.caption(tr("Трасса содержит исходные тексты и ответ модели. Только для работы внутри контура."))
            st.download_button(tr("Скачать диагностику чата (приватно)"),
                               json.dumps(saved["chat_trace"], ensure_ascii=False, indent=2),
                               file_name="mint_document_chat_private.json", mime="application/json",
                               key=key + "_chat_trace_download")
    system_prompt = prompts.get(mode)
    ready = chat_cfg.llm_context_known and (system_prompt is None or bool(system_prompt.strip()))
    proposal = saved["proposal"]
    history = saved["history"]
    labels = {"applied": tr("Правка применена"), "rejected": tr("Правка отклонена"),
              "undone": tr("Правка отменена"), "superseded": tr("Предложение обновлено"),
              "archived": tr("Предложение в истории, не применяется")}
    options = {"autoscroll": True} if "autoscroll" in inspect.signature(st.container).parameters else {}
    with st.container(height=460, border=False, **options):
        if not history:
            st.caption(tr("Задайте вопрос по документу или переключитесь в режим предложения правки."))
        for index, entry in enumerate(history):
            with st.chat_message("user"):
                st.text(entry["instruction"])
            with st.chat_message("assistant"):
                status = entry["status"]
                if status == "failed":
                    st.error(entry["message"])
                    if (not entry.get("restored") and index == len(history) - 1
                            and entry["base_sha256"] == _digest(current["markdown"])
                            and scope == entry["row_id"] and entry.get("pending_index") == saved["pending_index"]
                            and mode == entry.get("mode", "dialog")
                            and st.button(tr("Повторить"), key=prefix + "_retry", disabled=not ready)):
                        history.pop()
                        _ask(chat_cfg, prepared, roles, current, saved, scope, entry["instruction"],
                             mode, system_prompt, capture)
                else:
                    st.html(document_preview_html(entry["message"]))
                    if status in labels:
                        st.caption(labels[status])
                    if proposal and index == saved["pending_index"]:
                        _compare(cfg, prepared, roles, current, saved, prefix, proposal)
    if saved["undo_stack"] and st.button(tr("Отменить последнее изменение"), key=prefix + "_undo",
                                          disabled=proposal is not None):
        previous, index = saved["undo_stack"].pop()
        saved["draft"] = previous
        saved["history"][index]["status"] = "undone"
        st.rerun()
    if mode == "edit" and proposal and proposal.get("row_id") != scope:
        st.info(tr("Открыто предложение для прежнего выбора. Примените или отклоните его перед новой правкой."))
        return
    placeholder = (tr("Задайте вопрос по документу") if mode == "dialog"
                   else tr("Опишите изменение документа"))
    instruction = st.chat_input(placeholder, key=prefix + "_instruction", disabled=not ready)
    if instruction and instruction.strip():
        _ask(chat_cfg, prepared, roles, current, saved, scope, instruction, mode, system_prompt, capture)


def _ask(chat_cfg, prepared, roles, current, saved, scope, instruction, mode, system_prompt, capture):
    if not instruction.strip():
        st.info(tr("Напишите вопрос или опишите нужную правку."))
        return
    previous = saved["proposal"]
    logical = [] if capture else None
    error = None
    candidate = None
    with capture_chat_exchange() if capture else nullcontext(None) as exchange:
        try:
            with st.spinner(tr("Готовлю ответ…")):
                extra = {"system_prompt": system_prompt, "trace": logical}
                if scope is not None:
                    extra["row_id"] = scope
                if previous:
                    extra["previous"] = previous
                if saved["history"]:
                    extra["history"] = saved["history"]
                handler = discuss_draft if mode == "dialog" else propose_edit
                candidate = handler(chat_cfg, prepared, roles, current, instruction, **extra)
                if mode == "dialog" and candidate["edits"]:
                    raise ValueError("Read-only mode cannot propose changes")
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            error = str(exc) if isinstance(exc, DraftError) else tr("Запрос не выполнен. Черновик не изменён.")
    if capture:
        saved["chat_trace"] = {"format": "mint-document-chat/1", "mode": mode,
                               "logical_requests": logical, "gateway": exchange,
                               "mint": {"error": error, "shown_answer": candidate["message"] if not error else None,
                                        "proposal_count": len(candidate["edits"]) if not error else 0}}
    else:
        saved["chat_trace"] = None
    if error:
        index = _record(saved, current, scope, instruction, error, "failed", mode)
        saved["history"][index]["pending_index"] = saved["pending_index"]
        st.rerun()
        return
    if not candidate["edits"]:
        _record(saved, current, scope, instruction, candidate["message"], "answered", mode)
        st.rerun()
        return
    if previous:
        _finish_pending(saved, "superseded")
    saved["pending_index"] = _record(saved, current, scope, instruction, candidate["message"], "pending", mode)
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
