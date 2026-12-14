"""Map the current draft revision to safe Word template bodies."""
import json

from ..draft_full_context import _digest
from ..draft_full_word import export_word, markdown_headings, suggested_mapping, word_ranges, word_body_blocks
from ..i18n import tr
from ..template_draft import DraftError

import streamlit as st


def render_word_export(cfg, template, prepared, roles, draft, key, *, options_slot):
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
    revision = _digest(draft["markdown"])
    # Keep a manual choice when an edit shifts line numbers but leaves the outline intact.
    outline = _digest(json.dumps([sections, list(headings.values())]))[:16]
    fields = key + "_word_outline_" + outline
    prefix = key + "_word_" + revision[:16]
    defaults = suggested_mapping(sections, headings)
    titles = {s["index"]: s["title"] for s in sections}
    with options_slot.popover(tr("Разделы Word"), use_container_width=True):
        st.caption(tr("Заполняются только выбранные пустые разделы или разделы с инструкциями. Титул, фиксированный текст и существующие таблицы не изменяются. Служебные разделы Markdown вне выбранных заголовков остаются в выгрузке Markdown."))
        chosen = st.multiselect(tr("Разделы для записи Word"), list(titles), default=list(titles),
                                format_func=titles.get, key=fields + "_sections")
        mapping = {}
        lines = list(headings)
        options = [None, *range(len(lines))]
        for idx in chosen:
            st.text(titles[idx])
            value = st.selectbox(tr("Заголовок в черновике"), options,
                                 index=1+lines.index(defaults[idx]) if idx in defaults else 0,
                                 format_func=lambda i: tr("Не выбран") if i is None
                                 else f'{i + 1}: {headings[lines[i]]["title"]}',
                                 key=fields + f"_map_{idx}")
            if value is not None:
                mapping[idx] = lines[value]
    signature = (prefix, tuple(sorted(mapping.items())), tuple(chosen))
    mapped = bool(chosen) and len(mapping) == len(chosen) and len(set(mapping.values())) == len(mapping)
    ranges = word_ranges(draft["markdown"], mapping, prepared["sections"]) if mapped else {}
    _, invalid = word_body_blocks(draft["markdown"], ranges)
    ready = mapped and not invalid
    if not mapped:
        st.warning(tr("Откройте «Разделы Word» и назначьте каждому разделу отдельный заголовок."))
    elif invalid:
        st.warning(tr("Пустой раздел или неподдерживаемая структура Markdown: {titles}",
                      titles="; ".join(titles[idx] for idx in invalid)))
    omitted = [s["title"] for s in draft["selected_sections"] if s["index"] not in chosen]
    if omitted:
        st.warning(tr("Не записаны выбранные при генерации разделы: {titles}",
                      titles="; ".join(omitted)))
    saved = st.session_state.get("full_word_result")
    if saved and saved[0] != signature:
        st.caption(tr("Черновик или сопоставление изменились. Соберите Word для текущей редакции."))
    if (not saved or saved[0] != signature) and st.button(
            tr("Собрать Word"), key=prefix + "_build", disabled=not ready,
            type="primary", use_container_width=True):
        st.session_state.pop("full_word_result", None)
        try:
            content, report = export_word(cfg, template, prepared, roles, draft, mapping)
            st.session_state["full_word_result"] = signature, content, report
            st.rerun()
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось сформировать Word без потери структуры. Проверьте сопоставление заголовков и таблицы черновика."))
    saved = st.session_state.get("full_word_result")
    if not ready or not saved or saved[0] != signature:
        return ranges
    _, content, report = saved
    st.download_button(tr("Скачать Word"), content, file_name="mint_full_context_draft.docx",
                       help=tr("Заполнено разделов: {n}. Документ требует вычитки.", n=len(report["sections"])),
                       mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                       key=prefix + "_download", type="primary", use_container_width=True)
    return ranges
