"""Optional trusted local graph catalog UI; all DB operations are explicit."""
import hashlib
import json
import os

import streamlit as st

from .. import graph_catalog as catalog
from .. import graph_view as view
from .. import neo4j_graph_store as db
from ..i18n import tr
from ..project_graph import graph_svg
from .graph_search_ui import render_graph_search


def neo4j_catalog_ui_enabled():
    return db.enabled() and os.environ.get("MINT_NEO4J_UI") == "1"


def _catalog_ui_fingerprint(config):
    raw = json.dumps([config.uri, config.user, config.password, config.database, config.scope])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _load_catalog_ui(config):
    current = catalog.read_graph_catalog(config)
    overview = view.read_active_graph(config, expected_generation=current["generation"])
    page = catalog.list_graph_snapshots(config)
    return {"current": current, "overview": overview, "page": page, "offset": 0,
            "ids": list(current["snapshot_ids"]), "aliases": list(current["aliases"]),
            "preview": None, "candidates": None, "focus": None, "claim": None}


def _reset_catalog_preview(state):
    state.update(preview=None, candidates=None)


def _catalog_ui_error():
    st.error(tr("Операция Neo4j не выполнена. Проверьте настройки, выбранные снимки и редакцию каталога; обновите данные."))


def _snapshot_labels(state):
    result = {sid: sid for sid in state["ids"]}
    for row in state["page"]["snapshots"]:
        names = ", ".join(d["name"] for d in row["documents"] if d["name"])
        result[row["id"]] = row["id"][:12] + " · " + names[:180]
    return result


def _render_catalog_selection(config, state, prefix):
    st.subheader(tr("Управление активными снимками"))
    st.caption(tr("Новый набор полностью заменяет активный. Старые снимки и доказательства сохраняются."))
    st.caption(tr("Поколение каталога: {n}", n=state["current"]["generation"]))
    labels = _snapshot_labels(state)
    page = state["page"]
    st.caption(tr("Снимки в БД, начиная с позиции {n}", n=state["offset"] + 1))
    if page["snapshots"]:
        st.dataframe([{tr("Идентификатор"): row["id"],
                       tr("Документы"): "\n".join(d["name"] + " · " + d["hash"][:12]
                                                  for d in row["documents"] if d["name"])}
                      for row in page["snapshots"]], hide_index=True, use_container_width=True)
        available = [row["id"] for row in page["snapshots"] if row["id"] not in state["ids"]]
        if available:
            chosen = st.selectbox(tr("Снимок для добавления"), available,
                                  format_func=labels.get, key=prefix+"_add_pick")
            if st.button(tr("Добавить в новый набор"), key=prefix+"_add",
                         disabled=len(state["ids"]) >= catalog.MAX_CATALOG_SNAPSHOTS):
                state["ids"] = sorted(set(state["ids"]) | {chosen})
                _reset_catalog_preview(state)
                st.rerun()
    cols = st.columns(2)
    for col, label, suffix, offset in (
            (cols[0], tr("Предыдущая страница снимков"), "_prev", max(0, state["offset"]-catalog.MAX_CATALOG_PAGE)),
            (cols[1], tr("Следующая страница снимков"), "_next", page["next_offset"])):
        with col:
            if st.button(label, key=prefix+suffix, disabled=offset is None or offset == state["offset"]):
                try:
                    state["page"] = catalog.list_graph_snapshots(config, offset=offset)
                    state["offset"] = offset
                    st.rerun()
                except db.GraphStoreError:
                    _catalog_ui_error()
    st.caption(tr("Выбрано снимков: {n}", n=len(state["ids"])))
    if state["ids"]:
        st.text("\n".join(labels[sid] for sid in state["ids"]))
        remove = st.selectbox(tr("Снимок для исключения"), state["ids"], format_func=labels.get,
                              key=prefix+"_remove_pick")
        if st.button(tr("Исключить из нового набора"), key=prefix+"_remove"):
            state["ids"] = [sid for sid in state["ids"] if sid != remove]
            _reset_catalog_preview(state)
            st.rerun()
    if state["aliases"]:
        alias_labels = [" → ".join(pair) for pair in state["aliases"]]
        drop = st.selectbox(tr("Псевдоним для исключения"), alias_labels, key=prefix+"_alias_remove_pick")
        if st.button(tr("Исключить сопоставление"), key=prefix+"_alias_remove"):
            state["aliases"] = [pair for pair in state["aliases"] if " → ".join(pair) != drop]
            _reset_catalog_preview(state)
            st.rerun()
    if st.button(tr("Предпросмотр нового набора"), key=prefix+"_preview"):
        _reset_catalog_preview(state)
        try:
            base = catalog.preview_graph_catalog(config, state["ids"])
            state["candidates"] = base["candidates"]
            state["preview"] = (catalog.preview_graph_catalog(config, state["ids"], aliases=state["aliases"])
                                if state["aliases"] else base)
        except db.GraphStoreError:
            _catalog_ui_error()
    candidates = state["candidates"]
    if candidates is not None:
        by_id = {c["id"]: c["name_key"] for c in candidates}
        if len(by_id) > 1:
            st.caption(tr("Совпадение имени — кандидат идентичности. Псевдоним меняет только группировку, не цитаты."))
            source = st.selectbox(tr("Имя-псевдоним"), list(by_id), format_func=by_id.get,
                                  key=prefix+"_alias_src")
            target = st.selectbox(tr("Основное имя"), [k for k in by_id if k != source],
                                  format_func=by_id.get, key=prefix+"_alias_dst")
            if st.button(tr("Добавить сопоставление имён"), key=prefix+"_alias_add",
                         disabled=len(state["aliases"]) >= catalog.MAX_CATALOG_ALIASES):
                state["aliases"] = [p for p in state["aliases"] if p[0] != source] + [[source, target]]
                state["preview"] = None
                st.rerun()
    plan = state["preview"]
    if plan is None:
        return
    st.dataframe([{tr("Документы"): d["name"], tr("Редакция"): d["hash"]}
                  for d in plan["documents"]], hide_index=True, use_container_width=True)
    st.dataframe([{tr("Система"): c["name_key"],
                   tr("Основное имя"): next(x["name_key"] for x in plan["candidates"] if x["id"] == c["resolved_id"]),
                   tr("Идентификатор"): c["id"]} for c in plan["candidates"]],
                 hide_index=True, use_container_width=True)
    st.warning(tr("Активация не подтверждает эксплуатацию или актуальность файлов на диске."))
    action_key = prefix+"_activate_"+plan["id"][:16]+"_"+str(state["current"]["generation"])
    confirm = st.checkbox(tr("Подтверждаю замену активного набора"), key=action_key+"_confirm")
    if st.button(tr("Активировать новый набор"), key=action_key, disabled=not confirm):
        try:
            result = catalog.activate_graph_catalog(config, plan["snapshot_ids"], aliases=plan["aliases"],
                                                    expected_generation=state["current"]["generation"],
                                                    confirm=confirm)
        except db.GraphStoreError:
            state["preview"] = None
            _catalog_ui_error()
            return
        # Clear old view even if the post-write reload fails.
        state.clear()
        try:
            state.update(_load_catalog_ui(config))
            state["notice"] = result["generation"]
            st.rerun()
        except db.GraphStoreError:
            _catalog_ui_error()


def _render_active_claim(config, state, prefix):
    detail = state["claim"]
    if not detail:
        return
    claim, review = detail["claim"], detail["review"]
    st.subheader(tr("Утверждение и доказательства"))
    st.text(claim["id"])
    for name in ("name", "description", "kind", "object", "condition"):
        if claim.get(name):
            st.text(claim[name])
    for proof in detail["proofs"]:
        st.caption(proof["source"] + " · " + proof["source_sha256"][:12]
                   + " · " + proof["parsed_sha256"][:12])
        st.text(proof["quote"])
    labels = {"pending": tr("Не проверено"), "confirmed": tr("Подтверждено экспертом"),
              "rejected": tr("Отклонено экспертом")}
    key = prefix+"_review_"+claim["id"][:16]+"_"+str(detail["generation"])+"_"+str(review["version"])
    status = st.selectbox(tr("Решение по утверждению"), list(labels),
                          index=list(labels).index(review["status"]), format_func=labels.get, key=key+"_status")
    comment = st.text_area(tr("Комментарий эксперта к графу"), value=review["comment"], max_chars=500,
                           key=key+"_comment")
    st.caption(tr("Решение сохраняется отдельно от исходного утверждения. Цитаты и связи не переписываются."))
    confirm = st.checkbox(tr("Подтверждаю сохранение решения"), key=key+"_confirm")
    if st.button(tr("Сохранить решение по графу"), disabled=not confirm, key=key+"_save"):
        try:
            detail["review"] = view.review_active_claim(config, claim["id"], status=status, comment=comment,
                                                       expected_generation=detail["generation"],
                                                       expected_version=review["version"], confirm=confirm)
            state.pop("search_result", None)
            st.rerun()
        except db.GraphStoreError:
            state.pop("search_result", None)
            state["claim"] = None
            _catalog_ui_error()


def _render_catalog_graph(config, state, prefix):
    overview = state["overview"]
    nodes = {n["id"]: n for n in overview["nodes"]}
    st.subheader(tr("Активная карта систем"))
    if not nodes:
        st.info(tr("Нет активных систем. Выберите и активируйте снимки."))
        return
    st.caption(tr("Систем в активном графе: {n}", n=len(nodes)))
    st.caption(tr("Утверждения модели предварительные; ручные решения доступны в карточках."))
    chosen = st.selectbox(tr("Система для карточки Neo4j"), list(nodes),
                          format_func=lambda k: nodes[k]["name"], key=prefix+"_focus_pick")
    if st.button(tr("Открыть карточку системы Neo4j"), key=prefix+"_focus"):
        state.update(focus=None, claim=None)
        try:
            state["focus"] = view.read_active_graph(config, focus=chosen,
                                                    expected_generation=overview["generation"])
        except db.GraphStoreError:
            _catalog_ui_error()
    if st.button(tr("Вернуться к обзору графа"), key=prefix+"_overview"):
        state.update(focus=None, claim=None)
    graph = state["focus"] or overview
    focus = graph["focus"]
    svg, hidden = graph_svg(graph, focus)
    st.image(svg, use_container_width=True)
    if hidden:
        st.caption(tr("На схеме не показано систем: {n}. Выберите систему для просмотра её связей.", n=hidden))
    if graph["edges_limited"] or graph["claims_limited"]:
        st.warning(tr("Достигнут лимит отображения утверждений. Карта не является полным перечнем связей."))
    phases = {"current": tr("Текущее состояние"), "planned": tr("Проектное состояние"),
              "unknown": tr("Состояние не определено")}
    claims = {}
    if focus is not None:
        st.text(nodes[focus]["name"])
        if nodes[focus]["aliases"]:
            st.caption(tr("Псевдонимы системы"))
            st.text(", ".join(nodes[focus]["aliases"]))
        st.dataframe([{tr("Система"): c["name"], tr("Описание"): c["description"],
                       tr("Статус"): phases[c["phase"]]} for c in graph["claims"]],
                     hide_index=True, use_container_width=True)
        claims.update({c["id"]: c["name"]+" · "+c["description"][:100] for c in graph["claims"]})
    st.dataframe([{tr("Откуда"): nodes[e["source"]]["name"], tr("Куда"): nodes[e["target"]]["name"],
                   tr("Связь"): e["kind"], tr("Передаваемые данные"): e["object"],
                   tr("Условие"): e["condition"], tr("Статус"): phases[e["phase"]]}
                  for e in graph["edges"]], hide_index=True, use_container_width=True)
    claims.update({e["id"]: nodes[e["source"]]["name"]+" → "+nodes[e["target"]]["name"]+" · "+e["kind"]
                   for e in graph["edges"]})
    if claims:
        claim_id = st.selectbox(tr("Утверждение для просмотра доказательств"), list(claims),
                                format_func=lambda k: claims[k]+" · "+k[:8], key=prefix+"_claim_pick")
        if st.button(tr("Открыть доказательства графа"), key=prefix+"_claim"):
            state["claim"] = None
            try:
                state["claim"] = view.read_active_claim(config, claim_id, expected_generation=graph["generation"])
            except db.GraphStoreError:
                _catalog_ui_error()
    _render_active_claim(config, state, prefix)


def render_neo4j_catalog(cfg=None):
    st.subheader(tr("Граф систем Neo4j"))
    st.warning(tr("Только доверенный однопользовательский запуск. Каталог не разграничивает доступ к данным."))
    try:
        config = db.settings()
    except db.GraphStoreError:
        st.session_state.pop("neo4j_catalog_state", None)
        _catalog_ui_error()
        return
    prefix = "neo4j_catalog_"+_catalog_ui_fingerprint(config)[:20]
    st.caption(tr("Область графа: {name}", name=config.scope))
    wrapper = st.session_state.get("neo4j_catalog_state")
    if not wrapper or wrapper["prefix"] != prefix:
        wrapper = {"prefix": prefix, "data": {}}
        st.session_state["neo4j_catalog_state"] = wrapper
    if not st.checkbox(tr("Подтверждаю доверие к настроенной БД графа"), key=prefix+"_trust"):
        wrapper["data"] = {}
        return
    if st.button(tr("Проверить подключение Neo4j"), key=prefix+"_check"):
        try:
            db.check(config)
            st.success(tr("Подключение Neo4j доступно."))
        except db.GraphStoreError:
            st.error(tr("Neo4j недоступен. Проверьте настройки и драйвер."))
    if st.button(tr("Загрузить или обновить граф Neo4j"), key=prefix+"_load"):
        wrapper["data"] = {}
        try:
            wrapper["data"] = _load_catalog_ui(config)
        except db.GraphStoreError:
            _catalog_ui_error()
    state = wrapper["data"]
    if not state:
        return
    if "notice" in state:
        st.success(tr("Активный набор сохранён. Поколение: {n}", n=state.pop("notice")))
    _render_catalog_graph(config, state, prefix)
    if cfg is not None:
        render_graph_search(cfg, config, state, prefix)
    with st.expander(tr("Настроить активный набор графа")):
        _render_catalog_selection(config, state, prefix)
