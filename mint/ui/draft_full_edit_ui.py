"""User-confirmed edits to the current Markdown draft."""
from difflib import unified_diff
import json

import streamlit as st

from ..draft_full_context import _digest
from ..draft_full_edit import apply_edit, propose_edit
from ..i18n import tr
from ..template_draft import DraftError


def render_editor(cfg, prepared, roles, draft, key):
    signature = key + _digest(json.dumps(draft, sort_keys=True, ensure_ascii=False))
    saved = st.session_state.get("full_edit_session")
    if not saved or saved["signature"] != signature:
        saved = {"signature": signature, "draft": draft, "previous": None, "proposal": None}
        st.session_state["full_edit_session"] = saved
    current = saved["draft"]
    revision = _digest(current["markdown"])[:12]
    prefix = key + "_edit_" + revision
    st.subheader(tr("Доработка черновика"))
    st.caption(tr("Задайте вопрос или попросите изменить конкретное требование. Правки применяются только после подтверждения."))
    st.text_area(tr("Черновик полного контекста"), value=current["markdown"], height=480,
                 disabled=True, key=prefix + "_preview")
    instruction = st.text_area(tr("Вопрос или команда на изменение"), key=prefix + "_instruction")
    if st.button(tr("Отправить запрос"), key=prefix + "_ask", disabled=not instruction.strip()):
        saved["proposal"] = None
        try:
            with st.spinner(tr("Подготовка правок")):
                proposal = propose_edit(cfg, prepared, roles, current, instruction)
            saved["proposal"] = proposal
        except DraftError as exc:
            st.error(str(exc))
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось получить однозначные правки. Черновик не изменён."))
    proposal = saved["proposal"]
    if proposal is not None:
        st.text(proposal["message"])
        if proposal["edits"]:
            try:
                candidate = apply_edit(cfg, prepared, roles, current, proposal)
            except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                st.error(tr("Не удалось получить однозначные правки. Черновик не изменён."))
            else:
                diff = unified_diff(current["markdown"].splitlines(), candidate["markdown"].splitlines(),
                                    fromfile="before", tofile="after", lineterm="")
                st.code("\n".join(diff), language="diff")
                left, right = st.columns(2)
                if left.button(tr("Применить правки"), key=prefix + "_accept"):
                    saved["previous"] = current
                    saved["draft"] = candidate
                    saved["proposal"] = None
                    st.rerun()
                if right.button(tr("Отклонить правки"), key=prefix + "_reject"):
                    saved["proposal"] = None
                    st.rerun()
    if saved["previous"] is not None and st.button(tr("Отменить последнее изменение"), key=prefix + "_undo"):
        saved["draft"] = saved["previous"]
        saved["previous"] = None
        saved["proposal"] = None
        st.rerun()
    return current
