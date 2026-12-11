"""Explicit draft reference mode with preview; no Neo4j access until a user action."""
import streamlit as st

from .. import neo4j_graph_store as db
from .. import graph_catalog as catalog
from ..draft_graph_context import (draft_graph_signature, draft_graph_database_id,
                                   retrieve_draft_graph_context)
from ..i18n import tr
from ..template_draft import DraftError


def render_draft_graph_context(cfg,prepared,target,functions,names,key,mode):
    st.caption(tr("Для сравнения B/C выберите один и тот же набор справочных документов активного каталога Neo4j. Полные основания не изменяются."))
    try:
        config=db.settings()
    except db.GraphStoreError:
        st.error(tr("Neo4j недоступен. Проверьте настройки и драйвер."))
        return None,False
    prefix=key+"_draft_neo4j_"+draft_graph_database_id(config)[:16]
    state=st.session_state.get("full_neo4j_context")
    if not state or state["prefix"]!=prefix:
        state={"prefix":prefix,"catalog":None,"pack":None}
        st.session_state["full_neo4j_context"]=state
    if not st.checkbox(tr("Подтверждаю доверие к настроенной БД графа"),key=prefix+"_trust"):
        state.update(catalog=None,pack=None)
        return None,False
    if st.button(tr("Загрузить активный каталог для черновика"),key=prefix+"_load"):
        state.update(catalog=None,pack=None)
        try:
            state["catalog"]=catalog.read_graph_catalog(config)
        except db.GraphStoreError:
            st.error(tr("Не удалось загрузить активный каталог графа."))
    current=state["catalog"]
    if current is None:
        return None,False
    options=[d["name"] for d in current["documents"] if d["name"] in names and d["name"] not in prepared["hashes"]]
    st.caption(tr("Поколение каталога: {n}",n=current["generation"]))
    if not options:
        st.warning(tr("Нет справочных документов активного каталога вне оснований."))
        return None,False
    sources=st.multiselect(tr("Справочные документы активного каталога"),options,max_selections=30,
                           key=prefix+"_sources")
    focus=None
    if mode=="hybrid":
        nodes={c["id"]:c["name_key"] for c in current["candidates"] if c["id"]==c["resolved_id"]}
        focus=st.selectbox(tr("Целевая система для графового поиска"),[None,*nodes],
                           format_func=lambda k:tr("По названию в запросе") if k is None else nodes[k],
                           key=prefix+"_focus")
    signature=draft_graph_signature(prepared,target,functions,sources,mode,focus)
    if state["pack"] and state["pack"]["signature"]!=signature:
        state["pack"]=None
    if st.button(tr("Подготовить справочные опоры для черновика"),key=prefix+"_find",disabled=not sources):
        state["pack"]=None
        try:
            with st.spinner(tr("Поиск графовых и текстовых опор")):
                state["pack"]=retrieve_draft_graph_context(
                    cfg,prepared,target,functions,sources,mode,focus=focus,
                    expected_generation=current["generation"],config=config)
        except (DraftError,OSError,ValueError,TypeError,KeyError,RuntimeError):
            st.error(tr("Не удалось подготовить опоры. Проверьте источники и обновите активный каталог."))
    pack=state["pack"]
    if pack is None:
        return None,False
    st.caption(tr("Графовых опор: {g}; текстовых фрагментов: {w}.",
                  g=len(pack["graph_rows"]),w=len(pack["text_rows"])))
    st.caption(tr("Опоры перепроверяются при генерации. Отсутствие опор не доказывает отсутствие реализации."))
    if pack["graph_rows"]:
        graph={r["id"]:r for r in pack["graph_rows"]}
        labels={k:k+" · "+(r["source"]+" → "+r["target"]+" · "+r["kind"]
                           if r["claim_type"]=="connection" else r["name"]) for k,r in graph.items()}
        item=st.selectbox(tr("Графовая опора для просмотра"),list(graph),format_func=labels.get,
                          key=prefix+"_graph_"+signature[:12])
        row=graph[item]
        phases={"current":tr("Текущее состояние"),"planned":tr("Проектное состояние"),
                "unknown":tr("Состояние не определено")}
        st.caption(phases[row["phase"]]+" · "+(tr("Подтверждено экспертом") if row["review"]=="confirmed" else tr("Не проверено")))
        st.text(row.get("description") or " · ".join(v for v in (row.get("object"),row.get("condition")) if v))
        for p in row["proofs"]:
            st.caption(p["source"]+" · "+p["source_sha256"][:12]+" · "+p["parsed_sha256"][:12])
            st.text(p["quote"])
    if pack["text_rows"]:
        rows={r["id"]:r for r in pack["text_rows"]}
        labels={k:k+" · "+r["source"]+" · "+r["section"] for k,r in rows.items()}
        item=st.selectbox(tr("Текстовая опора для просмотра"),list(rows),format_func=labels.get,
                          key=prefix+"_text_"+signature[:12])
        row=rows[item]
        st.caption((tr("Исходный запрос") if row["channel"]=="baseline" else tr("Расширение по графу"))
                   +" · "+row["source_sha256"][:12])
        st.text(row["indexed_excerpt"])
    with st.expander(tr("Диагностика подготовки опор")):
        st.json(pack["diagnostics"])
        st.text("\n".join(pack["queries"]))
    return pack,True
