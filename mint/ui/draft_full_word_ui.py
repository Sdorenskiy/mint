"""Map the current draft revision to safe Word template bodies."""
from ..draft_full_context import _digest
from ..draft_full_word import export_word, markdown_headings, suggested_mapping
from ..i18n import tr
from ..template_draft import DraftError

import streamlit as st


def render_word_export(cfg, template, prepared, roles, draft, key):
    st.subheader(tr("Документ Word по шаблону"))
    st.caption(tr("Заполняются только выбранные пустые разделы или разделы с инструкциями. Титул, фиксированный текст и существующие таблицы не изменяются. Служебные разделы Markdown вне выбранных заголовков остаются в выгрузке Markdown."))
    headings = markdown_headings(draft["markdown"])
    if not headings:
        st.warning(tr("В черновике нет заголовков Markdown для сопоставления."))
        return
    eligible = {row["index"] for row in prepared["sections"]
                if row["status"] in {"empty", "instruction"}}
    sections = [s for s in draft["selected_sections"] if s["index"] in eligible]
    blocked = [s["title"] for s in draft["selected_sections"] if s["index"] not in eligible]
    if blocked:
        st.warning(tr("Защищённые разделы не заполняются: {titles}", titles="; ".join(blocked)))
    if not sections:
        return
    prefix = key + "_word_" + _digest(draft["markdown"])[:12]
    defaults = suggested_mapping(sections, headings)
    titles = {s["index"]: s["title"] for s in sections}
    chosen = st.multiselect(tr("Разделы для записи Word"), list(titles), default=list(titles),
                            format_func=titles.get, key=prefix + "_sections")
    mapping = {}
    options = [None, *headings]
    for idx in chosen:
        st.text(titles[idx])
        value = st.selectbox(tr("Заголовок в черновике"), options,
                             index=options.index(defaults.get(idx)),
                             format_func=lambda i: tr("Не выбран") if i is None
                             else f'{i + 1}: {headings[i]["title"]}',
                             key=prefix + f"_map_{idx}")
        if value is not None:
            mapping[idx] = value
    signature = (prefix, tuple(sorted(mapping.items())), tuple(chosen))
    ready = bool(chosen) and len(mapping) == len(chosen) and len(set(mapping.values())) == len(mapping)
    if st.button(tr("Сформировать Word"), key=prefix + "_build", disabled=not ready):
        st.session_state.pop("full_word_result", None)
        try:
            content, report = export_word(cfg, template, prepared, roles, draft, mapping)
            st.session_state["full_word_result"] = signature, content, report
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось сформировать Word без потери структуры. Проверьте сопоставление заголовков и таблицы черновика."))
    saved = st.session_state.get("full_word_result")
    if not ready or not saved or saved[0] != signature:
        return
    _, content, report = saved
    st.caption(tr("Заполнено разделов: {n}. Документ требует вычитки.", n=len(report["sections"])))
    if report["omitted_selected"]:
        st.warning(tr("Не записаны выбранные при генерации разделы: {titles}",
                      titles="; ".join(report["omitted_selected"])))
    st.download_button(tr("Скачать Word"), content, file_name="mint_full_context_draft.docx",
                       mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                       key=prefix + "_download")
