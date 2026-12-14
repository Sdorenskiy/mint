"""Review retrieved baseline excerpts before optional use in the draft."""
import streamlit as st

from ..draft_reference_context import retrieve_reference_context, reference_signature, validate_reference_context
from ..i18n import tr
from ..template_draft import DraftError


def render_reference_context(cfg, prepared, target, functions, names, key, *,
                             cache_key="full_reference_context"):
    st.subheader(tr("Справочные сведения о действующей системе"))
    if not st.checkbox(tr("Использовать поиск по Вики"), key=key+"_wiki"):
        return None, True
    st.caption(tr("Выберите документы о текущей реализации отдельно от оснований проекта. Поиск не доказывает фактическую эксплуатацию."))
    sources = st.multiselect(tr("Справочные документы для поиска"),
                             [n for n in names if n not in prepared["hashes"]],
                             key=key+"_wiki_sources", max_selections=30)
    signature = reference_signature(prepared, target, functions, sources)
    prefix = key+"_wiki_"+signature[:12]
    if st.button(tr("Найти сведения о реализации"), key=prefix+"_find", disabled=not sources):
        st.session_state.pop(cache_key, None)
        try:
            with st.spinner(tr("Поиск сведений в базе знаний")):
                st.session_state[cache_key] = retrieve_reference_context(
                    cfg, prepared, target, functions, sources)
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось собрать справочный контекст."))
    pack = st.session_state.get(cache_key)
    if not pack or pack["signature"] != signature:
        return None, False
    try:
        pack = validate_reference_context(cfg, prepared, pack)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        st.warning(tr("Справочные документы или индекс изменились. Повторите поиск."))
        return None, False
    st.caption(tr("Найдено фрагментов: {n}; запросов: {q}; низкая уверенность: {low}; ошибок поиска: {err}; пропущено запросов: {oq}; пропущено фрагментов: {of}.",
                  n=len(pack["rows"]), q=pack["queries"], low=pack["low_confidence_queries"],
                  err=pack["failed_queries"], oq=pack["omitted_queries"], of=pack["omitted_fragments"]))
    if "seconds" in pack:
        st.caption(tr("Время поиска: {n} с", n=pack["seconds"]))
    if pack["unverified_sources"]:
        st.warning(tr("Исключены документы без подтверждённой редакции оригинала: {names}",
                      names="; ".join(pack["unverified_sources"])))
    if not pack["rows"]:
        st.warning(tr("Подтверждённых по редакции фрагментов нет. Отключите поиск для генерации только по основаниям."))
        return None, False
    with st.expander(tr("Найденные справочные фрагменты")):
        for row in pack["rows"]:
            st.caption(row["id"]+" · "+row["source"]+" · "+row["section"]+" · "+row["source_sha256"][:12])
            st.text(row["indexed_excerpt"])
    return pack, True
