"""Shared, memory-only form state for the independent agent workspaces."""

import streamlit as st

from ..i18n import tr


def saved_field_key(key):
    return key.split("_", 1)[0] + "_saved_" + key


def remember_fields(*keys):
    for key in keys:
        st.session_state[saved_field_key(key)] = st.session_state[key]


def restore_field(key, default):
    state = st.session_state
    state[key] = state.get(saved_field_key(key), state.get(key, default))


def text_field(label, key, *, height=None):
    options = {"height": height} if height is not None else {}
    value = st.text_area(label, key=key, on_change=remember_fields, args=(key,), **options)
    remember_fields(key)
    return value


def clear_field(key):
    st.session_state.pop(key, None)
    st.session_state.pop(saved_field_key(key), None)


def executor_choice(key, labels, *, active=False, label=None):
    """Keep selection across page reconstruction, never switch an active job."""
    state = st.session_state
    saved = key + "_saved"
    if active:
        state[key] = "opencode"
    elif state.get(key) not in labels:
        choice = state.get(saved)
        state[key] = choice if choice in labels else next(iter(labels))
    result = st.radio(label or tr("Исполнитель запроса"), list(labels),
                      format_func=labels.get, key=key, horizontal=True, disabled=active)
    state[saved] = result
    return result


def confirm_workspace_reset(label, key, reset):
    """Keep the existing results visible until an explicit second action.

    Return True while confirmation is pending so the caller does not submit
    another job. Cancellation changes no conversation or document state.
    """
    pending = key + "_pending"
    state = st.session_state
    if not state.get(pending):
        if not st.button(label, key=key):
            return False
        state[pending] = True
        st.rerun()
    st.warning(tr("Начало новой работы очистит результаты и историю этого раздела в MINT. "
                  "Скачайте или скопируйте нужные результаты. Сессия OpenCode может сохраниться."))
    cancel, confirm = st.columns(2)
    if cancel.button(tr("Отмена"), key=key + "_cancel"):
        state.pop(pending, None)
        st.rerun()
    if confirm.button(tr("Подтвердить сброс"), key=key + "_confirm"):
        state.pop(pending, None)
        reset()
        st.rerun()
    return True
