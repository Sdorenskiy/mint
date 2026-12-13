"""User-confirmed edits to the current Markdown draft."""
import json

import streamlit as st

from ..draft_full_context import _digest
from ..draft_full_word import markdown_headings
from .theme import document_preview_html, document_card
from ..draft_full_edit import apply_edit, propose_edit
from ..draft_working_rows import carry_review, pack_review, unpack_review
from .draft_working_rows_ui import render_working_rows
from ..i18n import tr
from ..template_draft import DraftError


def _preview(markdown, prefix, saved):
    headings = markdown_headings(markdown)
    if headings:
        key = prefix + "_read_section"
        # Jump to a proposed edit once. Afterwards let the reader navigate freely.
        anchor = saved.pop("focus", None)
        if anchor and anchor in markdown:
            line = markdown.count("\n", 0, markdown.index(anchor))
            st.session_state[key] = next((i for i in reversed(headings) if i <= line), None)
        elif key not in st.session_state and saved.get("reading"):
            matches = [i for i in headings if headings[i] == saved["reading"]]
            if len(matches) == 1:
                st.session_state[key] = matches[0]
        selected = st.selectbox(tr("Просмотр раздела"), [None, *headings],
                                format_func=lambda i: tr("Весь черновик") if i is None else headings[i]["title"],
                                key=key, label_visibility="collapsed")
        saved["reading"] = headings.get(selected)
        if selected is not None:
            end = next((i for i in headings if i > selected and headings[i]["level"] <= headings[selected]["level"]), None)
            markdown = "\n".join(markdown.splitlines()[selected:end])
    with st.container(height=440):
        st.html(document_preview_html(markdown))


def render_editor(cfg, prepared, roles, draft, key, *, chat_cfg, review=False):
    signature = key + _digest(json.dumps(draft, sort_keys=True, ensure_ascii=False))
    saved = st.session_state.get("full_edit_session")
    if not saved or saved["signature"] != signature:
        saved = {"signature": signature, "draft": draft, "previous": None, "proposal": None}
        st.session_state["full_edit_session"] = saved
    current = saved["draft"]
    revision = _digest(current["markdown"])[:12]
    prefix = key + "_edit_" + revision
    decisions = unpack_review(current["markdown"], current.get("working_review"))
    row = None
    if review:
        decisions, row, current = render_working_rows(current["markdown"], decisions, prefix,
                                                       cfg=cfg, prepared=prepared, roles=roles, draft=current)
        panel = st.container(border=True)
    else:
        reader, sidebar = st.columns([3, 2])
        with reader:
            _preview(current["markdown"], prefix, saved)
        panel = sidebar.container(border=True)
    current = {**current, "working_review": pack_review(current["markdown"], decisions)}
    saved["draft"] = current
    with panel:
        _chat(cfg, chat_cfg, prepared, roles, prefix, current, saved, decisions, row)
    return current


def _chat(cfg, chat_cfg, prepared, roles, prefix, current, saved, decisions, row):
    scoped = row is not None and st.checkbox(tr("Ограничить правки выбранным фрагментом"),
                                             value=True, key=prefix + "_row_scope_" + row["id"])
    scope = row["id"] if scoped else None
    if saved.get("scope") != scope:
        saved.update(scope=scope, proposal=None)
    proposal = saved["proposal"]
    if proposal and proposal["edits"]:
        _compare(cfg, prepared, roles, current, saved, decisions, prefix, proposal)
        return
    document_card(tr("Обсудить и изменить"),
                  tr("Укажите номер пункта или задайте вопрос по документу. Вы решаете, какие правки принять."),
                  icon="chat")
    instruction = st.text_area(tr("Вопрос или команда на изменение"), key=prefix + "_instruction",
                               label_visibility="collapsed", height=110,
                               placeholder=tr("Например, уточни пункт 7.1 по основаниям и предложи правку"))
    if st.button(tr("Отправить запрос"), key=prefix + "_ask", disabled=not chat_cfg.llm_context_known,
                 use_container_width=True):
        if not instruction.strip():
            st.info(tr("Напишите вопрос или опишите нужную правку."))
            return
        saved["proposal"] = None
        try:
            with st.spinner(tr("Подготовка правок")):
                request = instruction
                if scoped:
                    request = (instruction + "\n\n" + tr("Выбранный фрагмент черновика:") + "\n" + row["text"])
                proposal = propose_edit(chat_cfg, prepared, roles, current, request)
                if scoped and proposal["edits"]:
                    # Validate exact global edit anchors and restrict their original offsets.
                    for item in proposal["edits"]:
                        start = current["markdown"].find(item["old"])
                        if start < row["start"] or start + len(item["old"]) > row["end"]:
                            raise ValueError("Edit outside selected fragment")
            saved["proposal"] = proposal
            if proposal["edits"]:
                if len(proposal["edits"]) == 1:
                    saved["focus"] = proposal["edits"][0]["old"]
                st.rerun()
        except DraftError as exc:
            st.error(str(exc))
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось получить однозначные правки. Черновик не изменён."))
    if saved["proposal"]:
        st.text(saved["proposal"]["message"])
    if saved["previous"] is not None and st.button(tr("Отменить последнее изменение"), key=prefix + "_undo"):
        saved["draft"] = saved["previous"]
        saved["previous"] = None
        saved["proposal"] = None
        st.rerun()


def _compare(cfg, prepared, roles, current, saved, decisions, prefix, proposal):
    document_card(tr("Предложенные правки"), tr("До подтверждения текст и файл Word остаются прежними."), icon="chat")
    with st.container(height=290):
        st.text(proposal["message"])
        for edit in proposal["edits"]:
            st.caption(tr("Сейчас"))
            st.text(edit["old"])
            st.caption(tr("Предложение"))
            st.text(edit["new"] or tr("Удалить этот фрагмент"))
    left, right = st.columns(2)
    if left.button(tr("Применить"), key=prefix + "_accept", type="primary", use_container_width=True):
        try:
            candidate = apply_edit(cfg, prepared, roles, current, proposal)
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось получить однозначные правки. Черновик не изменён."))
        else:
            candidate["working_review"] = pack_review(candidate["markdown"],
                carry_review(current["markdown"], candidate["markdown"], decisions))
            saved.update(previous=current, draft=candidate, proposal=None)
            st.rerun()
    if right.button(tr("Отклонить"), key=prefix + "_reject", use_container_width=True):
        saved["proposal"] = None
        st.rerun()
