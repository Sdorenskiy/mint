"""Independent experimental drafting preview; no V2/V3 session writes."""
from hashlib import sha256
import json

import streamlit as st

from ..draft_full_context import prepare_full_context, propose_full_context, generate_full_context
from ..document_context import normalize_context
from ..draft_full_review import validate_draft
from ..draft_working_rows import pack_review, unpack_review
from ..draft_change_analysis import validate_change_analysis
from .draft_full_review_ui import render_review
from .draft_full_edit_ui import render_editor
from .draft_full_word_ui import render_word_export
from .project_graph_ui import render_project_graph
from ..project_graph import graph_signature
from .draft_reference_context_ui import render_reference_context
from .draft_graph_context_ui import render_draft_graph_context
from .graph_catalog_ui import neo4j_catalog_ui_enabled
from ..i18n import tr
from ..kb import list_kb_documents
from ..template_draft import DraftError
from .draft_atomic_ui import _signature
from .draft_v3_flow_ui import _role_labels


def _key(*values):
    return sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def render_full_context(cfg):
    st.subheader(tr("Полный контекст — эксперимент"))
    st.caption(tr("Все прочитанные основания передаются целиком. Справочные опоры подключаются отдельно."))
    st.caption(tr("Черновик требует экспертной проверки."))
    names, _ = list_kb_documents(cfg)
    sources = st.multiselect(tr("Документы-основания из вики"), names, key="full_sources")
    uploaded = st.file_uploader(tr("Файл Word"), type=["docx"], key="full_template")
    template = uploaded.getvalue() if uploaded is not None else b""
    sig = _key(_signature(cfg, sources), sha256(template).hexdigest())
    prefix = "full_" + sig[:16]
    labels = _role_labels()
    roles = {}
    for i, name in enumerate(sources):
        st.text(name)
        roles[name] = st.selectbox(tr("Роль основания"), list(labels), format_func=labels.get,
                                   key=prefix + f"_role_{i}")
    if st.button(tr("Прочитать полные основания"), key=prefix + "_prepare", disabled=not sources or not template):
        st.session_state.pop("full_prepared", None)
        st.session_state.pop("project_graph_result", None)
        st.session_state.pop("full_reference_context", None)
        st.session_state.pop("full_neo4j_context", None)
        st.session_state.pop("full_catalogue", None)
        st.session_state.pop("full_draft", None)
        st.session_state.pop("full_edit_session", None)
        st.session_state.pop("full_word_result", None)
        try:
            with st.spinner(tr("Чтение оригиналов оснований")):
                prepared = prepare_full_context(cfg, sources, template)
            st.session_state["full_prepared"] = sig, prepared
        except DraftError as exc:
            st.error(str(exc))
        except (OSError, ValueError, RuntimeError):
            st.error(tr("Не удалось обработать выборку."))
    saved = st.session_state.get("full_prepared")
    if not saved or saved[0] != sig:
        return
    prepared = saved[1]
    st.caption(tr("Прочитано документов: {n}; символов: {chars}.",
                  n=len(prepared["markdown"]), chars=sum(map(len, prepared["markdown"].values()))))
    render_project_graph(cfg, prepared, roles, prefix)
    if st.checkbox(tr("Проверить ранее сохранённый черновик"), key=prefix + "_import_mode"):
        upload = st.file_uploader(tr("Локальный черновик mint_full_context_private.json"), type=["json"],
                                  key=prefix + "_draft_import")
        if upload is None:
            return
        try:
            if upload.size > 64 * 1024 * 1024:
                raise ValueError("Draft too large")
            snapshot = json.loads(upload.getvalue())
            imported = validate_draft(cfg, prepared, roles, snapshot)
            imported["working_review"] = pack_review(imported["markdown"],
                unpack_review(imported["markdown"], snapshot.get("working_review")))
            if "change_analysis" in snapshot:
                imported["change_analysis"] = validate_change_analysis(cfg, prepared, roles, imported, snapshot["change_analysis"])
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Черновик не соответствует выбранным оригиналам, ролям или шаблону."))
            return
        st.caption(tr("Восстановлен локальный черновик. Генерация не выполнялась."))
        _render_working_draft(cfg, template, prepared, roles, imported, prefix + "_imported", imported=True)
        return
    fields = {"target": tr("Целевая система"), "objective": tr("Цель изменения"),
              "scope": tr("Границы работ"), "participants": tr("Участники взаимодействия")}
    model_sig = _key(sig, roles, cfg.llm_model, cfg.llm_context_tokens, cfg.llm_context_known,
                     cfg.max_tokens, cfg.chars_per_token)
    if st.button(tr("Предложить контекст и функции"), key=prefix + "_discover"):
        st.session_state.pop("full_catalogue", None)
        st.session_state.pop("full_draft", None)
        st.session_state.pop("full_edit_session", None)
        st.session_state.pop("full_word_result", None)
        try:
            current = {k: st.session_state.get(prefix + "_" + k, "") for k in fields}
            with st.spinner(tr("Определение контекста")):
                result = propose_full_context(cfg, prepared, roles, current)
            for k, value in result["context"].items():
                st.session_state[prefix + "_" + k] = value
            st.session_state["full_catalogue"] = model_sig, result
        except DraftError as exc:
            st.error(str(exc))
        except (OSError, ValueError, RuntimeError):
            st.error(tr("Не удалось обработать выборку."))
    context = {k: st.text_input(label, key=prefix + "_" + k) for k, label in fields.items()}
    saved = st.session_state.get("full_catalogue")
    if not saved or saved[0] != model_sig:
        return
    catalogue = saved[1]
    if not context["target"].strip() or normalize_context(context) != catalogue["context"]:
        st.warning(tr("Контекст или основания изменились. Повторите определение функций."))
        return
    view = prefix + "_" + _key(model_sig, context, catalogue["functions"])[:12]
    functions = catalogue["functions"]
    selected = st.multiselect(tr("Функции для детализации"), list(functions),
                              default=list(functions), format_func=lambda f: functions[f]["name"],
                              key=view + "_functions")
    for f in selected:
        st.text(functions[f]["name"] + " — " + functions[f]["description"])
    general = st.checkbox(tr("Включить общесистемные требования"), value=True, key=view + "_general")
    options = {row["index"]: row["title"] for row in prepared["sections"]}
    sections = st.multiselect(tr("Разделы шаблона для черновика"), list(options),
                              format_func=options.get, key=view + "_sections")
    st.caption(tr("Резерв ответа: {n} токенов. При обрыве увеличьте лимит в настройках модели.", n=cfg.max_tokens))
    mode = "legacy"
    neo4j_pack, neo4j_ready = None, True
    active_graph, graph_focus, graph_key = None, None, None
    reference_pack, reference_ready = None, True
    if neo4j_catalog_ui_enabled():
        modes = {"base": tr("A — только полные основания"),
                 "text": tr("B — основания + текстовый RAG"),
                 "hybrid": tr("C — основания + RAG + GraphRAG"),
                 "legacy": tr("Прежние настройки справочного контекста")}
        mode = st.radio(tr("Режим подготовки контекста документа"), list(modes),
                        format_func=modes.get, key=view+"_reference_mode")
        if mode in ("text", "hybrid"):
            neo4j_pack, neo4j_ready = render_draft_graph_context(
                cfg, prepared, context["target"], [functions[f]["name"] for f in selected],
                names, view, mode)
    if mode == "legacy":
        graph = st.session_state.get("project_graph_result")
        graph_focus = None
        if graph and graph["signature"] == graph_signature(prepared, roles) and graph["nodes"]:
            if st.checkbox(tr("Дополнить черновик контекстом карты"), key=view + "_use_graph"):
                graph_nodes = {n["id"]: n["name"] for n in graph["nodes"]}
                matches = [i for i, name in graph_nodes.items() if name.casefold() == context["target"].strip().casefold()]
                graph_focus = st.selectbox(tr("Целевая система для графового контекста"), list(graph_nodes),
                                           index=list(graph_nodes).index(matches[0]) if len(matches) == 1 else 0,
                                           format_func=graph_nodes.get, key=view + "_graph_target_" + _key(graph_nodes)[:12])
                st.caption(tr("Граф добавляет предварительные связи выбранной системы; полные основания сохраняются."))
        active_graph = graph if graph_focus is not None else None
        graph_key = _key(active_graph["nodes"], active_graph["edges"], active_graph["signature"], graph_focus) if active_graph else None
        reference_pack, reference_ready = render_reference_context(
            cfg, prepared, context["target"], [functions[f]["name"] for f in selected], names, view)
    run_sig = _key(view, selected, sections, general, graph_key, reference_pack, mode, neo4j_pack)
    if st.button(tr("Сформировать черновик по полному контексту"), key=view + "_generate",
                 disabled=not sections or not (selected or general) or not reference_ready or not neo4j_ready):
        st.session_state.pop("full_draft", None)
        st.session_state.pop("full_edit_session", None)
        st.session_state.pop("full_word_result", None)
        try:
            with st.spinner(tr("Формирование черновика")):
                result = generate_full_context(cfg, prepared, roles, catalogue, context, selected, sections,
                                               general=general, project_graph=active_graph, graph_focus=graph_focus,
                                               reference_context=reference_pack, neo4j_context=neo4j_pack)
            st.session_state["full_draft"] = run_sig, result
        except DraftError as exc:
            st.error(str(exc))
        except (OSError, ValueError, RuntimeError):
            st.error(tr("Не удалось обработать выборку."))
    saved = st.session_state.get("full_draft")
    if not saved or saved[0] != run_sig:
        return
    result = saved[1]
    _render_working_draft(cfg, template, prepared, roles, result, view)


def _render_working_draft(cfg, template, prepared, roles, original, view, *, imported=False):
    result = render_editor(cfg, prepared, roles, original, view)
    if result.get("diagnostics"):
        with st.expander(tr("Диагностика генерации")):
            st.json(result["diagnostics"])
    st.caption(tr("Локальная выгрузка содержит исходные тексты. Не передавайте её за пределы контура."))
    st.download_button(tr("Скачать черновик полного контекста"), result["markdown"],
                       file_name="mint_full_context_draft.md", mime="text/markdown", key=view + "_md")
    st.download_button(tr("Скачать отчёт полного контекста"),
                       json.dumps(result, ensure_ascii=False, indent=2),
                       file_name="mint_full_context_private.json", mime="application/json", key=view + "_json")
    render_word_export(cfg, template, prepared, roles, result, view)
    if st.checkbox(tr("Открыть экспериментальную независимую сверку"), key=view + "_show_review"):
        if result.get("neo4j_context"):
            st.warning(tr("Независимая сверка оценивает только проектные основания, не справочные опоры G/W."))
        elif result.get("reference_context"):
            st.warning(tr("Независимая сверка проверяет проектные основания, но ещё не оценивает справочные сведения Вики."))
        render_review(cfg, prepared, roles, result, view, imported=imported)
