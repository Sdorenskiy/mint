"""Standalone graph builder; no Word template or Neo4j dependency for extraction."""
import hashlib
import json
from importlib.util import find_spec

import streamlit as st

from ..draft_full_context import prepare_graph_sources
from ..i18n import tr
from ..kb import list_kb_documents
from ..template_draft import DraftError
from .draft_atomic_ui import _signature
from .draft_v3_flow_ui import _role_labels
from .graph_catalog_ui import neo4j_catalog_ui_enabled, render_neo4j_catalog
from .project_graph_ui import render_project_graph
from .graph_experiments_ui import render_graph_lab


def render_graph_operator(cfg):
    st.subheader(tr("Граф систем"))
    enabled = neo4j_catalog_ui_enabled()
    if enabled:
        st.caption(tr("Neo4j включён в настройках. Подключение проверяется по запросу."))
    else:
        st.session_state.pop("neo4j_catalog_state", None)
        st.info(tr("Neo4j не включён. Локальную карту можно построить без базы. Для установки используйте install.sh --neo4j."))
    if enabled and find_spec("neo4j") is None:
        st.warning(tr("Драйвер Neo4j не установлен."))
    st.caption(tr("Выберите документы Вики. Шаблон Word для построения графа не нужен."))
    names, _ = list_kb_documents(cfg)
    sources = st.multiselect(tr("Документы Вики для графа"), names, key="graph_operator_sources")
    labels = _role_labels()
    sig = hashlib.sha256(json.dumps(_signature(cfg, sources), ensure_ascii=False).encode()).hexdigest()
    prefix = "graph_operator_" + sig[:16]
    roles = {name: st.selectbox(name + " · " + tr("Роль основания"), list(labels),
                                index=list(labels).index("unspecified"),
                                format_func=labels.get, key=prefix + "_role_" + str(i))
             for i, name in enumerate(sources)}
    if st.button(tr("Прочитать документы для графа"), disabled=not sources, key=prefix+"_prepare"):
        for k in ("graph_operator_prepared", "graph_operator_result", "graph_operator_result_diagnostics"):
            st.session_state.pop(k, None)
        try:
            with st.spinner(tr("Извлечение систем и связей")):
                prepared = prepare_graph_sources(cfg, sources)
            st.session_state["graph_operator_prepared"] = (sig, prepared)
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не все основания прочитаны. Генерация полного контекста остановлена."))
    saved = st.session_state.get("graph_operator_prepared")
    if saved and saved[0] == sig:
        prepared = saved[1]
        render_project_graph(cfg, prepared, roles, prefix,
                             result_key="graph_operator_result", allow_db=enabled)
        st.divider()
        render_graph_lab(cfg, prepared, roles, prefix)
    if enabled:
        st.divider()
        render_neo4j_catalog(cfg)
