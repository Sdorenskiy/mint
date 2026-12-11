"""Local project graph with overview, system selector and inspectable evidence."""
import json

import streamlit as st

from ..draft_target_analysis import _verify_originals
from ..i18n import tr
from .. import neo4j_graph_store as neo4j
from ..project_graph import build_project_graph, graph_neighbors, graph_signature, graph_svg
from ..project_graph_store import load_project_graph, save_project_graph
from ..template_draft import DraftError


def _graph_proofs(evidence):
    for proof in evidence:
        st.caption(proof["source"] + " · " + proof["parsed_sha256"][:12])
        st.text(proof["quote"])


def render_project_graph(cfg, prepared, roles, prefix):
    with st.expander(tr("Карта систем проекта")):
        st.caption(tr("Собственный граф по выбранным основаниям. Связи предварительные: наличие цитаты не доказывает смысл и направление."))
        signature = graph_signature(prepared, roles)
        key = prefix + "_graph_" + signature[:12]
        if st.button(tr("Построить карту систем"), key=key + "_build"):
            st.session_state.pop("project_graph_result", None)
            try:
                with st.spinner(tr("Извлечение систем и связей")):
                    st.session_state["project_graph_result"] = build_project_graph(cfg, prepared, roles)
            except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                st.error(tr("Не удалось построить граф. Проверьте основания, ответ модели и лимит контекста."))
        if st.button(tr("Загрузить сохранённую карту"), key=key + "_load"):
            try:
                st.session_state["project_graph_result"] = load_project_graph(cfg, prepared, roles)
            except FileNotFoundError:
                st.info(tr("Для этих редакций оснований нет сохранённой карты."))
            except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                st.error(tr("Не удалось восстановить сохранённую карту."))
        graph = st.session_state.get("project_graph_result")
        if not graph or graph["signature"] != signature:
            return
        try:
            _verify_originals(cfg, prepared)
        except (DraftError, OSError, ValueError, RuntimeError):
            st.warning(tr("Основания графа изменились. Прочитайте документы и постройте карту заново."))
            return
        if st.button(tr("Сохранить карту локально"), key=key + "_save"):
            try:
                save_project_graph(cfg, prepared, roles, graph)
                st.success(tr("Карта сохранена для выбранных редакций оснований."))
            except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                st.error(tr("Не удалось сохранить карту."))
        if neo4j.enabled():
            st.caption(tr("Neo4j: сохранение отправляет имена и цитаты в настроенную оператором БД."))
            if st.button(tr("Проверить подключение Neo4j"), key=key + "_neo4j_check"):
                try:
                    neo4j.check(neo4j.settings())
                    st.success(tr("Подключение Neo4j доступно."))
                except neo4j.GraphStoreError:
                    st.error(tr("Neo4j недоступен. Проверьте настройки и драйвер."))
            consent = st.checkbox(tr("Подтверждаю передачу карты в доверенную БД Neo4j"),
                                  key=key + "_neo4j_consent")
            if st.button(tr("Сохранить снимок в Neo4j"), disabled=not consent or not graph["nodes"],
                         key=key + "_neo4j_save"):
                try:
                    sid = neo4j.save_neo4j_project_graph(cfg, prepared, roles, graph, confirm=consent)
                    st.success(tr("Снимок Neo4j сохранён: {id}", id=sid[:12]))
                except (neo4j.GraphStoreError, DraftError, OSError, ValueError, TypeError, KeyError):
                    st.error(tr("Не удалось сохранить снимок Neo4j. Проверьте схему, настройки и редакции оснований."))
        nodes = {n["id"]: n for n in graph["nodes"]}
        st.caption(tr("Систем: {n}; направленных связей: {m}.", n=len(nodes), m=len(graph["edges"])))
        rejected = sum(graph["rejected"].values())
        if rejected:
            st.warning(tr("Отклонено элементов без корректных опор или структуры: {n}. Граф неполный.", n=rejected))
        if not nodes:
            st.warning(tr("Системы с проверяемыми цитатами не найдены."))
            return
        focus = st.selectbox(tr("Система на карте"), [None, *nodes],
                             format_func=lambda k: tr("Обзор всех систем") if k is None else nodes[k]["name"],
                             key=key + "_focus")
        svg, hidden = graph_svg(graph, focus)
        st.image(svg, use_container_width=True)
        if hidden:
            st.caption(tr("На схеме не показано систем: {n}. Выберите систему для просмотра её связей.", n=hidden))
        phase = {"current": tr("Текущее состояние"), "planned": tr("Проектное состояние"),
                 "unknown": tr("Состояние не определено")}
        edges = graph["edges"]
        if focus is not None:
            node = nodes[focus]
            st.subheader(node["name"])
            st.caption(phase[node["phase"]])
            st.text(node["description"])
            if st.checkbox(tr("Источники карточки"), key=key + "_proof_" + focus):
                _graph_proofs(node["evidence"])
            _, edges = graph_neighbors(graph, focus)
        if edges:
            st.dataframe([{tr("Идентификатор"): e["id"], tr("Откуда"): nodes[e["source"]]["name"],
                           tr("Куда"): nodes[e["target"]]["name"], tr("Связь"): e["kind"],
                           tr("Передаваемые данные"): e["object"], tr("Условие"): e["condition"],
                           tr("Статус"): phase[e["phase"]]} for e in edges],
                         hide_index=True, use_container_width=True)
            by_id = {e["id"]: e for e in edges}
            selected = st.selectbox(tr("Связь для просмотра источников"), list(by_id),
                                    format_func=lambda k: k + " — " + nodes[by_id[k]["source"]]["name"]
                                    + " → " + nodes[by_id[k]["target"]]["name"], key=key + "_edge_" + str(focus))
            _graph_proofs(by_id[selected]["evidence"])
        else:
            st.caption(tr("Нет извлечённых связей для выбранного представления."))
        st.caption(tr("Локальная выгрузка содержит исходные тексты. Не передавайте её за пределы контура."))
        st.download_button(tr("Скачать граф проекта"), json.dumps(graph, ensure_ascii=False, indent=2),
                           file_name="mint_project_graph_private.json", mime="application/json",
                           key=key + "_download")
