"""Local project graph with overview, system selector and inspectable evidence."""
import json
from dataclasses import replace
from hashlib import sha256

import streamlit as st

from ..document_window import load_window
from ..draft_target_analysis import _verify_originals
from ..i18n import tr
from .. import neo4j_graph_store as neo4j
from ..project_graph import (GraphBuildError, build_project_graph, graph_extraction_budget,
                             graph_neighbors, graph_signature, graph_svg)
from ..project_graph_store import load_project_graph, save_project_graph
from ..template_draft import DraftError


def _graph_proofs(evidence):
    for proof in evidence:
        st.caption(proof["source"] + " · " + proof["parsed_sha256"][:12])
        st.text(proof["quote"])


def _graph_error_message(code):
    return {
        "source_changed": tr("Основания изменились или недоступны. Прочитайте их заново."),
        "invalid_input": tr("Некорректные параметры извлечения графа."),
        "context_unknown": tr("Для полного контекста укажите известный размер окна модели."),
        "context_budget": tr("Полный контекст с резервом ответа не помещается в окно модели. Запрос не отправлен."),
        "model_error": tr("Модель не вернула полный ответ. Проверьте шлюз и лимит ответа."),
        "response_truncated": tr("Ответ графа обрезан. Увеличьте лимит ответа или выберите меньше документов."),
        "invalid_json": tr("Модель вернула некорректный JSON. Повторите построение или увеличьте лимит ответа."),
        "invalid_schema": tr("JSON модели не соответствует структуре графа или превышает лимит элементов."),
    }.get(code, tr("Не удалось построить граф. Проверьте основания, ответ модели и лимит контекста."))


def _show_graph_diagnostics(meta, key):
    # Allowlist only counters and stage flags. Never expose prompt, answer, names or URLs.
    fields = ("source_count", "source_chars", "context_known", "context_limit",
              "input_tokens_estimate", "output_tokens_reserved", "response_chars",
              "response_truncated", "application_calls", "request_sent", "seconds")
    safe = {k: meta[k] for k in fields if type(meta.get(k)) in (int, float, bool)}
    if isinstance(meta.get("error_code"), str):
        safe["error_code"] = meta["error_code"]
    st.caption(tr("Диагностика построения графа"))
    st.caption(tr("Токены входа — консервативная оценка, выход — запрошенный лимит, а не фактический расход шлюза."))
    st.json(safe, expanded=False)
    st.download_button(tr("Скачать диагностику графа"), json.dumps(safe, ensure_ascii=False, indent=2),
                       file_name="mint_graph_diagnostics.json", mime="application/json", key=key + "_diagnostics_download")


def render_project_graph(cfg, prepared, roles, prefix, *, result_key="project_graph_result", allow_db=True):
    with st.expander(tr("Карта систем проекта")):
        st.caption(tr("Собственный граф по выбранным основаниям. Связи предварительные: наличие цитаты не доказывает смысл и направление."))
        signature = graph_signature(prepared, roles)
        key = prefix + "_graph_" + signature[:12]
        diag_key = result_key + "_diagnostics"
        context_id = sha256(repr((cfg.llm_base, cfg.llm_model)).encode()).hexdigest()[:16]
        known = cfg.llm_context_known and cfg.llm_context_tokens > 0
        limit = cfg.llm_context_tokens if known else load_window(cfg) or 0
        window = st.number_input(tr("Окно модели для карты (токены)"), min_value=0,
                                 value=limit, step=1, key=key + "_window_" + context_id)
        confirmed = 0 < window <= limit
        if not window:
            st.info(tr("Уточните размер окна у владельца шлюза и введите его выше. Ноль означает, что размер неизвестен."))
        elif not confirmed and not known:
            confirmed = st.checkbox(tr("Подтверждаю окно {n} токенов для этой модели", n=window),
                                    key=key + "_confirm_" + context_id + str(window))
        elif not confirmed:
            st.warning(tr("Размер превышает известное окно модели ({n}).", n=limit))
        cfg = replace(cfg, llm_context_tokens=window, llm_context_known=confirmed)
        tokens = st.number_input(tr("Лимит ответа для графа (токены)"), min_value=256,
                                 max_value=32768, value=min(32768, max(8000, int(cfg.max_tokens))),
                                 step=256, key=key + "_tokens")
        try:
            budget = graph_extraction_budget(cfg, prepared, roles, int(tokens))
            st.caption(tr("Оценка входа: {n} токенов; резерв ответа: {m}; окно: {c}.",
                          n=budget["input_tokens_estimate"], m=tokens, c=budget["context_limit"]))
        except (ValueError, TypeError, KeyError):
            budget = {}
        remaining = window - budget.get("input_tokens_estimate", 0) - tokens
        if confirmed and budget:
            st.caption(tr("Остаток бюджета с учётом ответа: {n} токенов.", n=remaining))
            if remaining < 0:
                st.warning(tr("Уменьшите число документов или резерв ответа. Запрос не отправлен."))
        if st.button(tr("Построить карту систем"), key=key + "_build",
                     disabled=not confirmed or not budget or remaining < 0):
            st.session_state.pop(result_key, None)
            st.session_state.pop(diag_key, None)
            try:
                with st.spinner(tr("Извлечение систем и связей")):
                    st.session_state[result_key] = build_project_graph(cfg, prepared, roles, output_tokens=int(tokens))
                    st.session_state[diag_key] = (signature, st.session_state[result_key]["diagnostics"])
            except GraphBuildError as exc:
                st.session_state[diag_key] = (signature, {**exc.diagnostics, "error_code": exc.code})
            except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                st.session_state[diag_key] = (signature, {**budget, "error_code": "unexpected"})
        saved_diag = st.session_state.get(diag_key)
        if saved_diag and saved_diag[0] == signature:
            if saved_diag[1].get("error_code"):
                st.error(_graph_error_message(saved_diag[1]["error_code"]))
            _show_graph_diagnostics(saved_diag[1], key)
        if st.button(tr("Загрузить сохранённую карту"), key=key + "_load"):
            try:
                st.session_state[result_key] = load_project_graph(cfg, prepared, roles)
                st.session_state.pop(diag_key, None)
            except FileNotFoundError:
                st.info(tr("Для этих редакций оснований нет сохранённой карты."))
            except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                st.error(tr("Не удалось восстановить сохранённую карту."))
        graph = st.session_state.get(result_key)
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
        st.caption(tr("Идентификатор карты для MCP после сохранения"))
        st.code(signature, language=None)
        if allow_db and neo4j.enabled():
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
