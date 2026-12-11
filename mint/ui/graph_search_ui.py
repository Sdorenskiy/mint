"""Explicit retrieval experiment on the active graph catalog; no model answer."""
import streamlit as st

from .. import graph_retrieval as retrieval
from .. import neo4j_graph_store as db
from ..i18n import tr


def _graph_search_output(result, prefix):
    st.caption(tr("Результат поиска по поколению каталога: {n}", n=result["generation"]))
    st.caption(tr("Это найденные опоры, не ответ модели и не доказательство эксплуатации."))
    graph = result["graph"]
    if graph is not None:
        st.subheader(tr("Графовые опоры"))
        st.caption(tr("Найденные системы: {n}; возвращено утверждений: {m}.",
                      n=len(graph["seeds"]), m=len(graph["rows"])))
        if graph["seeds"]:
            st.text(", ".join(graph["seeds"]))
        else:
            st.info(tr("Названия систем не распознаны. Укажите систему явно."))
        d = graph["diagnostics"]
        st.caption(tr("Совпало: {n}; отклонено экспертом: {r}; устарело: {s}; без корректных опор: {i}; ограничено: {o}.",
                      n=d["matched_claims"], r=d["rejected_claims"], s=d["stale_claims"],
                      i=d["invalid_claims"], o=d["candidate_omitted"]+d["budget_omitted"]))
        if d["seeds_limited"]:
            st.warning(tr("Часть совпавших систем не включена из-за лимита поиска."))
        if graph["unverified_sources"]:
            st.warning(tr("Не совпадают или недоступны оригиналы графа: {n}.",
                          n=len(graph["unverified_sources"])))
            st.text("\n".join(graph["unverified_sources"]))
        phases = {"current": tr("Текущее состояние"), "planned": tr("Проектное состояние"),
                  "unknown": tr("Состояние не определено")}
        reviews = {"pending": tr("Не проверено"), "confirmed": tr("Подтверждено экспертом")}
        if graph["rows"]:
            labels = {}
            descriptions = {}
            for row in graph["rows"]:
                if row["claim_type"] == "connection":
                    title = row["source"]+" → "+row["target"]+" · "+row["kind"]
                    description = " · ".join(v for v in (row["object"],row["condition"]) if v)
                else:
                    title = row["name"]
                    description = row["description"]
                labels[row["id"]] = row["id"]+" · "+title+" · "+phases[row["phase"]]
                descriptions[row["id"]] = description
            selected = st.selectbox(tr("Графовая опора для просмотра"),list(labels),
                                    format_func=labels.get,key=prefix+"_graph_result")
            row = next(r for r in graph["rows"] if r["id"]==selected)
            st.caption(phases[row["phase"]]+" · "+reviews[row["review"]])
            st.text(descriptions[selected])
            st.text(row["claim_id"])
            for proof in row["proofs"]:
                st.caption(proof["source"]+" · "+proof["source_sha256"][:12]+" · "+proof["parsed_sha256"][:12])
                st.text(proof["quote"])
    text = result["text"]
    if text is not None:
        st.subheader(tr("Текстовые опоры RAG"))
        st.caption(tr("Фрагментов: {n}; поисков: {q}; ошибок: {f}; низкая уверенность: {l}; пропущено: {o}.",
                      n=len(text["rows"]), q=len(text["queries"]), f=text["failed_queries"],
                      l=text["low_confidence_queries"], o=text["omitted_fragments"]))
        if text["unverified_sources"]:
            st.warning(tr("Нет подходящей редакции в текстовом индексе или оригинала: {n}.",
                          n=len(text["unverified_sources"])))
            st.text("\n".join(text["unverified_sources"]))
        if text["queries"]:
            st.caption(tr("Поисковые запросы"))
            st.text("\n".join(text["queries"]))
        if text["rows"]:
            labels = {row["id"]:row["id"]+" · "+row["source"]+" · "+row["section"] for row in text["rows"]}
            selected = st.selectbox(tr("Текстовая опора для просмотра"),list(labels),
                                    format_func=labels.get,key=prefix+"_text_result")
            row = next(r for r in text["rows"] if r["id"]==selected)
            st.caption((tr("Исходный запрос") if row["channel"]=="baseline"
                        else tr("Расширение по графу"))+" · "+row["source_sha256"][:12])
            st.text(row["parent_id"])
            st.text(row["indexed_excerpt"])


def render_graph_search(cfg, config, state, prefix):
    with st.expander(tr("Поиск по графу и текстовому RAG")):
        st.caption(tr("Сравнение трёх режимов на одном наборе активных документов. Обычный чат и генерация не изменяются."))
        st.caption(tr("Текстовый поиск использует настроенные эмбеддинги и реранкер. Графовый поиск не вызывает модель."))
        if not state["current"]["snapshot_ids"]:
            st.info(tr("Сначала активируйте снимки графа."))
            return
        labels = {"text":tr("Только текстовый RAG"),"graph":tr("Только граф"),"hybrid":tr("Граф + текстовый RAG")}
        mode = st.radio(tr("Режим поиска опор"),list(labels),index=2,format_func=labels.get,
                        key=prefix+"_search_mode")
        question = st.text_input(tr("Запрос к графу и RAG"),max_chars=retrieval.MAX_GRAPH_QUERY_CHARS,
                                 key=prefix+"_search_question")
        focus, phase = None, "all"
        if mode!="text":
            nodes = {n["id"]:n["name"] for n in state["overview"]["nodes"]}
            auto = tr("По названию в запросе")
            focus = st.selectbox(tr("Фокус поиска по графу"),[None,*nodes],
                                 format_func=lambda k:auto if k is None else nodes[k],
                                 key=prefix+"_search_focus")
            phases = {"all":tr("Все состояния графа"),"current":tr("Текущее состояние"),
                      "planned":tr("Проектное состояние"),"unknown":tr("Состояние не определено")}
            phase = st.selectbox(tr("Состояние для графового поиска"),list(phases),format_func=phases.get,
                                 key=prefix+"_search_phase")
            st.caption(tr("Фильтр состояния применяется только к графовым утверждениям."))
        request = (state["current"]["generation"],question,mode,focus,phase)
        if state.get("search_request")!=request:
            state.pop("search_result",None)
        if st.button(tr("Найти опоры"),key=prefix+"_search_run",disabled=not question.strip()):
            state.pop("search_result",None)
            state["search_request"]=request
            try:
                with st.spinner(tr("Поиск графовых и текстовых опор")):
                    state["search_result"]=retrieval.retrieve_graph_search(
                        cfg,config,question,mode=mode,expected_generation=request[0],focus=focus,phase=phase)
            except (db.GraphStoreError,ValueError,OSError,RuntimeError,TypeError,KeyError):
                st.error(tr("Поиск опор не выполнен. Проверьте запрос, источники, индекс и поколение каталога."))
        if state.get("search_result") is not None:
            _graph_search_output(state["search_result"], prefix)
