"""Common explicit profile controls. Applying profiles never submits a request."""
from collections import Counter

import streamlit as st

from ..i18n import tr
from ..prompt_library import PromptLibrary, PromptProfile


def render_prompt_library(prefix, instruction_key, task_key, *, on_apply=None):
    state = st.session_state
    library = PromptLibrary()
    imported_profile = state.pop(prefix + "_profile_imported", None)
    if imported_profile is not None:
        state[instruction_key], state[task_key] = imported_profile.instruction, imported_profile.task
        state[prefix + "_profile_name"] = imported_profile.name
        if on_apply is not None:
            on_apply(instruction_key, task_key)
    with st.expander(tr("Библиотека промптов")):
        st.caption(tr("Сохраняются обе части только по вашей команде, локально в домашней папке. Не включайте секреты; экспортируйте только разрешённые данные."))
        try:
            profiles, damaged = library.list()
        except OSError:
            st.warning(tr("Не удалось открыть библиотеку промптов."))
            return
        if damaged:
            st.warning(tr("Часть сохранённых промптов повреждена или недоступна."))
        selected_key = prefix + "_profile_select"
        if prefix + "_profile_next" in state:
            state[selected_key] = state.pop(prefix + "_profile_next")
        if state.get(selected_key) not in profiles:
            state[selected_key] = None
        counts = Counter(p.name for p in profiles.values())
        labels = {identifier: (profile.name if counts[profile.name] == 1
                               else f"{profile.name} · {identifier[:8]}")
                  for identifier, profile in profiles.items()}
        selected = st.selectbox(tr("Сохранённый промпт"), [None, *profiles],
                                format_func=lambda value: labels.get(value, "—"),
                                key=selected_key)
        if selected and st.button(tr("Загрузить две части"), key=prefix + "_profile_load"):
            profile = profiles[selected]
            state[instruction_key], state[task_key] = profile.instruction, profile.task
            state[prefix + "_profile_name"] = profile.name
            state[prefix + "_profile_loaded"] = (selected, profile)
            if on_apply is not None:
                on_apply(instruction_key, task_key)
            st.rerun()
        name = st.text_input(tr("Название промпта"), key=prefix + "_profile_name")
        loaded = state.get(prefix + "_profile_loaded")
        columns = st.columns(2)
        new = columns[0].button(tr("Сохранить как новый"), key=prefix + "_profile_new", disabled=not name.strip())
        replace = columns[1].button(tr("Сохранить изменения"), key=prefix + "_profile_replace",
                                    disabled=not (name.strip() and loaded and loaded[0] == selected))
        if new or replace:
            try:
                profile = PromptProfile(name, state.get(instruction_key, ""), state.get(task_key, ""))
                ident = library.save(profile, identifier=loaded[0] if replace else None,
                                     expected=loaded[1] if replace else None)
                state[prefix + "_profile_loaded"] = (ident, profile)
                # Update selection before next widget instantiation.
                state[prefix + "_profile_next"] = ident
                st.rerun()
            except (OSError, ValueError):
                st.error(tr("Промпт не сохранён. Проверьте доступ или заново загрузите изменённую запись."))
        if selected:
            profile = profiles[selected]
            st.download_button(tr("Экспорт промпта"), profile.encode(), file_name="mint-prompt.json",
                               mime="application/json", key=prefix + "_profile_export")
            if st.checkbox(tr("Подтвердить удаление сохранённого промпта"), key=prefix + "_profile_delete_" + selected):
                if st.button(tr("Удалить промпт"), key=prefix + "_profile_delete_button"):
                    try:
                        library.delete(selected, expected=profile)
                        state.pop(prefix + "_profile_loaded", None)
                        st.rerun()
                    except (OSError, ValueError):
                        st.error(tr("Промпт не удалён. Заново загрузите запись."))
        imported = st.file_uploader(tr("Импорт промпта (.json)"), type=["json"], key=prefix + "_profile_import")
        if imported and st.button(tr("Загрузить импорт в поля"), key=prefix + "_profile_import_button"):
            try:
                profile = PromptProfile.decode(imported.getvalue())
                state[prefix + "_profile_imported"] = profile
                state.pop(prefix + "_profile_loaded", None)
                st.rerun()
            except (ValueError, OSError):
                st.error(tr("Некорректный файл промпта."))
