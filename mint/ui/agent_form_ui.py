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
