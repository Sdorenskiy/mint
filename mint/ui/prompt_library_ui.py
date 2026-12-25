"""Common explicit profile controls. Applying profiles never submits a request."""
from collections import Counter

import streamlit as st

from ..i18n import tr
from ..prompt_library import PromptLibrary, PromptProfile, decode_part, encode_part, instruction_default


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


def preferred_instruction(key, standard):
    try:
        return instruction_default(key) or standard
    except (OSError, ValueError, RecursionError):
        st.warning(tr("Не удалось прочитать личную инструкцию. Проверьте текст перед отправкой."))
        return standard


def render_parts(prefix, instruction_key, task_key, on_apply, *, wiki=None):
    state = st.session_state
    with st.expander(tr("Инструкция и задание по отдельности")):
        st.caption(tr("Личная инструкция хранится в ~/.mint/prompt-library/defaults для этого раздела и языка. Задание в неё не входит."))
        current = state.get(instruction_key, "")
        save, clear = st.columns(2)
        try:
            if save.button(tr("Сделать инструкцией по умолчанию"), key=prefix+"_pin", disabled=not current.strip()):
                instruction_default(instruction_key, current)
                st.success(tr("Личная инструкция сохранена."))
            if clear.button(tr("Удалить личное умолчание"), key=prefix+"_unpin"):
                instruction_default(instruction_key, clear=True)
                st.info(tr("Умолчание удалено. Текущий текст оставлен без изменений."))
        except (OSError, ValueError):
            st.error(tr("Не удалось изменить личную инструкцию."))
        if wiki and st.button(tr("Подставить прежнюю инструкцию Вики"), key=prefix+"_wiki"):
            state[instruction_key] = wiki
            on_apply(instruction_key)
            st.rerun()
        for kind, key, label in (("instruction", instruction_key, tr("Инструкция для OpenCode")),
                                 ("task", task_key, tr("Задание"))):
            token = prefix + "_" + kind
            value = state.get(key, "")
            st.caption(label)
            if value.strip() and "\0" not in value:
                for column, ext in zip(st.columns(3), ("json", "txt", "md")):
                    column.download_button(ext.upper(), encode_part(kind, value, ext),
                                           file_name="mint-" + kind + "." + ext,
                                           key=token + "_download_" + ext)
            upload = st.file_uploader(label + " · JSON / TXT / MD", type=["json", "txt", "md"], key=token+"_file")
            if upload and st.button(tr("Загрузить только это поле"), key=token+"_load"):
                try:
                    state[key] = decode_part(kind, upload.getvalue(), upload.name.rsplit(".", 1)[-1].lower())
                except (ValueError, OSError, RecursionError):
                    st.error(tr("Некорректный файл промпта."))
                else:
                    on_apply(key)
                    st.rerun()
