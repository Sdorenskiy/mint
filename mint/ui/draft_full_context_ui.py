"""Independent experimental drafting preview; no V2/V3 session writes."""
from dataclasses import replace
from hashlib import sha256
import json

import streamlit as st

from ..config import extra_body
from ..draft_full_context import (prepare_full_context, propose_full_context, generate_full_context,
                                  resolve_system_prompt, MAX_SYSTEM_PROMPT_CHARS)
from ..document_context import normalize_context
from ..draft_direct_experiment import direct_draft, review_direct_draft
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
from ..i18n import tr, get_lang
from ..kb import list_kb_documents
from ..template_draft import DraftError
from .draft_atomic_ui import _signature
from .draft_v3_flow_ui import _role_labels


def _key(*values):
    return sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _document_roles(cfg, sources):
    # Keep the choice across widget cleanup, but never share it across KBs or revisions.
    remembered = st.session_state.setdefault("full_role_choices", {})
    labels = _role_labels()
    roles = {}
    for name in sources:
        identity = _key(_signature(cfg, [name]))
        key = "full_role_" + identity
        if key not in st.session_state:
            st.session_state[key] = remembered.get(identity, "unspecified")
        roles[name] = st.selectbox(name + " · " + tr("Роль основания"), list(labels),
                                   format_func=labels.get, key=key)
        remembered[identity] = roles[name]
    return roles


def _choose_functions(catalogue, view, prepared):
    original = catalogue["functions"]
    st.caption(tr("По документам-основаниям MINT предложил функций: {n}. Отметьте нужные для задания. Список не показывает, что уже реализовано.",
                  n=len(original)))
    extra = st.session_state.setdefault(view + "_extra", {})
    functions = {}
    selected = []
    valid = True
    names = set()
    documents = {f"D{i}": name for i, name in enumerate(prepared["markdown"], 1)}
    for fid, row in {**original, **extra}.items():
        key = view + "_" + fid
        left, right = st.columns([4, 1])
        with right.popover(tr("Изменить")):
            name = st.text_input(tr("Название функции"), row["name"], max_chars=180, key=key + "_name").strip()
            desc = st.text_area(tr("Описание функции"), row["description"], max_chars=700, key=key + "_desc").strip()
            if fid in original:
                st.caption(tr("Для исходного предложения модель указала документы"))
                for ref in row["refs"]:
                    st.text(documents[ref])
        changed = fid not in original or (name, desc) != (row["name"], row["description"])
        if changed:
            # A user edit is scope guidance. Do not attribute it to the original documents.
            functions[fid] = {"name": name, "description": desc, "refs": [], "origin": "user"}
        else:
            functions[fid] = row
        label = name or row["name"]
        if changed:
            label += " · " + tr("Ваша правка")
        if left.checkbox(label, value=True, key=key + "_include"):
            selected.append(fid)
        normalized = " ".join(name.casefold().split())
        if not normalized or not desc or normalized in names:
            valid = False
        names.add(normalized)
    with st.popover(tr("Добавить функцию")):
        with st.form(view + "_add", clear_on_submit=False):
            name = st.text_input(tr("Название функции"), max_chars=180,
                                 key=view + "_new_name_" + str(len(extra))).strip()
            desc = st.text_area(tr("Описание функции"), max_chars=700,
                                key=view + "_new_desc_" + str(len(extra))).strip()
            if st.form_submit_button(tr("Добавить в список")):
                if not desc or not name or " ".join(name.casefold().split()) in names:
                    st.warning(tr("Укажите уникальное название и описание функции."))
                else:
                    extra["U" + str(len(extra) + 1)] = {"name": name, "description": desc}
                    st.rerun()
    if not valid:
        st.warning(tr("Укажите уникальное название и описание функции."))
    return functions, selected, valid


def _step(number):
    st.session_state["full_step"] = number


def _navigate(step):
    labels = (tr("1. Документы и шаблон"), tr("2. Что описать в задании"), tr("3. Черновик и экспорт в Word"))
    for n, (column, label) in enumerate(zip(st.columns(3), labels), 1):
        column.button(label, key=f"full_nav_{n}", type="primary" if n == step else "secondary",
                      disabled=n > step, on_click=_step, args=(n,), use_container_width=True)


def _document_settings(cfg, server_window):
    """Isolate the three authoring calls from sidebar limits and other tools."""
    key = "doc_limits_" + _key(cfg.llm_base, cfg.llm_model)[:16]
    profile = st.session_state.setdefault(key, {})
    ceiling = int(server_window or 0)
    default_window = min(200000, ceiling) if ceiling > 0 else 200000

    def number(label, name, default, low=256, high=32768):
        profile[name] = st.number_input(label, min_value=low, max_value=high,
                                        value=profile.get(name, default), step=1, key=key + "_" + name)
        return profile[name]

    with st.expander(tr("Настройки документа · {model}", model=cfg.llm_model)):
        st.caption(tr("Для этой модели в текущем сеансе. Лимиты чата и аудита не меняются. Температура — 0."))
        window = number(tr("Окно документа, токенов"), "window", default_window, 1, 4000000)
        if ceiling:
            st.caption(tr("Окно по данным сервера: {n}", n=ceiling))
        discovery = number(tr("Определение функций, токенов"), "discover", 4000)
        generation = number(tr("Черновик, токенов"), "draft", 16000)
        chat = number(tr("Чат по документу, токенов"), "chat", 8000)
        timeout = number(tr("Тайм-аут подготовки документа на попытку, секунд"), "timeout", 300, 1, 1800)
    known = False
    if ceiling and window > ceiling:
        st.error(tr("Окно документа превышает лимит сервера. Уменьшите его в настройках документа."))
    elif ceiling or (cfg.llm_context_known and window <= cfg.llm_context_tokens):
        known = True
    else:
        known = st.checkbox(tr("Подтверждаю, что модель поддерживает окно {n} токенов для документа", n=window),
                            key=key + "_confirm_" + str(window))
    extras = {k: v for k, v in extra_body(cfg).items()
              if k not in {"temperature", "max_tokens", "max_completion_tokens"}}
    base = replace(cfg, llm_context_tokens=window, llm_context_known=known, llm_timeout=timeout,
                   llm_extra_body=json.dumps(extras, ensure_ascii=False))
    return tuple(replace(base, max_tokens=n) for n in (discovery, generation, chat))


def _remember_prompt(identity, key):
    st.session_state.setdefault("full_prompt_overrides", {})[identity] = st.session_state[key]


def _reset_prompt(identity, key, default):
    st.session_state.setdefault("full_prompt_overrides", {}).pop(identity, None)
    st.session_state[key] = default


def _prompt_editor(stage, label):
    """Explicit session-local prompt replacement, isolated by stage and language."""
    identity = get_lang() + "_" + stage
    key = "full_prompt_editor_" + identity
    default = resolve_system_prompt(stage)
    remembered = st.session_state.setdefault("full_prompt_overrides", {})
    if key not in st.session_state:
        st.session_state[key] = remembered.get(identity, default)
    value = st.text_area(label, key=key, height=250, max_chars=MAX_SYSTEM_PROMPT_CHARS,
                         on_change=_remember_prompt, args=(identity, key))
    st.button(tr("Восстановить исходный промпт"), key=key+"_reset",
              on_click=_reset_prompt, args=(identity, key, default))
    if not value.strip():
        st.warning(tr("Промпт пуст. Введите текст или восстановите исходный."))
    else:
        st.caption("SHA-256: " + sha256(value.encode("utf-8")).hexdigest())
    return value


def _generation_prompts(method):
    with st.expander(tr("Промпты генерации"), expanded=False):
        st.caption(tr("Изменения действуют в этом сеансе для выбранного этапа и языка. Текст полностью заменяет системный промпт; исходные данные передаются отдельно."))
        prompts = {}
        if method == "A1":
            st.caption(tr("Для определения функций A1 необходимо сохранить формат JSON: context и functions с refs."))
            prompts["discover"] = _prompt_editor("draft_full_context_discover", tr("Промпт определения функций A1"))
            prompts["generate"] = _prompt_editor("draft_full_context_generate", tr("Промпт генерации A1"))
        else:
            prompts["generate"] = _prompt_editor("draft_direct_generate", tr("Промпт прямой генерации A2/A3"))
            if method == "A3":
                prompts["review"] = _prompt_editor("draft_direct_review", tr("Промпт повторной сверки A3"))
        return prompts


def _render_direct(cfg, prepared, roles, prefix, method, capture, prompts):
    state = st.session_state
    st.caption(tr("Полные основания без поиска и предварительного определения функций. Укажите целевую систему вручную."))
    target = st.text_input(tr("Для какой системы готовим задание?"), key=prefix+"_direct_target", max_chars=180)
    options = {r["index"]: r["title"] for r in prepared["sections"] if r["status"] in {"empty", "instruction"}}
    sections = st.multiselect(tr("Какие разделы шаблона заполнить?"), list(options), format_func=options.get,
                              key=prefix+"_direct_sections")
    st.caption(tr("Окно документа: {window} · Лимит черновика: {output} токенов",
                  window=cfg.llm_context_tokens, output=cfg.max_tokens))
    identity = _key(prefix, cfg.llm_base, cfg.llm_model, cfg.max_tokens, cfg.llm_context_tokens,
                    cfg.llm_extra_body, cfg.llm_no_reasoning, target, sections, method, prompts)
    if st.button(tr("Сформировать черновик"), key=prefix+"_direct_generate", type="primary",
                 disabled=not (target.strip() and sections and cfg.llm_context_known
                               and all(v.strip() for v in prompts.values()))):
        trace = [] if capture else None
        try:
            with st.spinner(tr("Формирование черновика")):
                initial = direct_draft(cfg, prepared, roles, target, sections, trace=trace,
                                       system_prompt=prompts["generate"])
        except (DraftError, OSError, ValueError, RuntimeError):
            st.error(tr("Не удалось обработать выборку."))
            return
        result = initial
        if method == "A3":
            try:
                with st.spinner(tr("Повторная сверка черновика с полными основаниями")):
                    result = review_direct_draft(cfg, prepared, roles, initial, trace=trace,
                                                 system_prompt=prompts["review"])
            except (DraftError, OSError, ValueError, RuntimeError):
                # Never relabel an uncorrected draft as A3.
                result = {**initial, "diagnostics": {**initial["diagnostics"], "repair_failed": True}}
        try:
            validate_draft(cfg, prepared, roles, result)
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Черновик не соответствует выбранным оригиналам, ролям или шаблону."))
            return
        state["full_draft"] = identity, result
        state["full_input_trace"] = (identity, trace) if trace is not None else None
        state["full_direct_initial"] = (identity, initial) if method == "A3" else None
        state.pop("full_edit_session", None)
        state.pop("full_word_result", None)
        state["full_imported"] = None
        _step(3)
        st.rerun()


def render_full_context(cfg, *, server_window=None):
    names, _ = list_kb_documents(cfg)
    state = st.session_state
    saved = state.get("full_prepared")
    step = state.get("full_step", 1) if saved else 1
    if saved:
        sig, prepared, sources, roles, filename, template = saved
        if not set(sources).issubset(names) or sig != _key(_signature(cfg, sources), sha256(template).hexdigest()):
            state.pop("full_prepared", None)
            _step(1)
            st.warning(tr("Откройте шаг 1 и прочитайте выбранные документы."))
            step, saved = 1, None
    _navigate(step)
    discovery_cfg, generation_cfg, chat_cfg = _document_settings(cfg, server_window)
    # Keep input widgets across pages. Never copy buttons, uploads or consent flags.
    if step != 2:
        for key in list(state):
            if saved and key.startswith("full_" + sig[:16] + "_") and key.endswith(("_target", "_scope", "_objective", "_participants",
                    "_name", "_desc", "_include", "_sections", "_general", "_advanced",
                    "_wiki", "_wiki_sources", "_reference_mode", "_use_graph", "_direct_mode",
                    "_direct_target", "_direct_sections", "_capture_input")):
                state[key] = state[key]
    if step == 1:
        if saved and "full_sources" not in state:
            state["full_sources"] = sources
        st.caption(tr("Выберите утверждённые основания из базы знаний и загрузите файл Word."))
        sources = st.multiselect(tr("Документы-основания из вики"), names, key="full_sources")
        roles = _document_roles(cfg, sources)
        uploaded = st.file_uploader(tr("Шаблон Word (.docx)"), type=["docx"], key="full_template")
        if uploaded is not None:
            filename, template = uploaded.name, uploaded.getvalue()
        elif saved:
            st.text(tr("Шаблон: {name}", name=filename))
        else:
            filename, template = "", b""
        sig = _key(_signature(cfg, sources), sha256(template).hexdigest())
        prefix = "full_" + sig[:16]
        if st.button(tr("Далее — выбрать функции"), type="primary", key=prefix + "_prepare", disabled=not sources or not template):
            try:
                with st.spinner(tr("Чтение оригиналов оснований")):
                    if not saved or saved[0] != sig:
                        prepared = prepare_full_context(cfg, sources, template)
                state["full_prepared"] = sig, prepared, sources, roles, filename, template
                _step(2)
                st.rerun()
            except DraftError as exc:
                st.error(str(exc))
            except (OSError, ValueError, RuntimeError):
                st.error(tr("Не удалось обработать выборку."))
        return
    if step == 3:
        st.button(tr("Назад к выбору функций"), key="full_back_scope", on_click=_step, args=(2,))
        st.caption(tr("Черновик требует экспертной проверки."))
        if state.get("full_imported") is not None:
            imported, key = state["full_imported"]
            _render_working_draft(cfg, chat_cfg, template, prepared, roles, imported, key, imported=True)
        else:
            run_sig, result = state["full_draft"]
            _render_working_draft(cfg, chat_cfg, template, prepared, roles, result, "full_result_" + run_sig)
        return
    with st.expander(tr("Проверить выбранные документы")):
        st.text(tr("Шаблон: {name}", name=filename))
        for name, role in roles.items():
            st.text(name + " · " + _role_labels()[role])
    prefix = "full_" + sig[:16] + "_" + _key(roles, prepared["revisions"])[:12]
    with st.expander(tr("Что прочитал MINT: полные тексты оснований и шаблона")):
        st.caption(tr("Точный преобразованный текст до передачи модели. Не передавайте рабочие данные за пределы контура."))
        parsed = list(prepared["markdown"])
        chosen = st.selectbox(tr("Исходный текст для просмотра"), list(range(len(parsed)+1)),
                              format_func=lambda i: parsed[i] if i < len(parsed) else tr("Шаблон Word (.docx)"),
                              key=prefix+"_parsed_source")
        content = prepared["markdown"][parsed[chosen]] if chosen < len(parsed) else prepared["template"]
        st.caption(tr("Символов: {n}", n=len(content)) + " · SHA-256: " + sha256(content.encode("utf-8")).hexdigest())
        st.code(content, language=None)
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
        state["full_imported"] = imported, prefix + "_imported"
        _step(3)
        st.rerun()
        return

    methods = {"A1": tr("A1 — текущая генерация с выбором функций"),
               "A2": tr("A2 — прямой запрос без перечня функций"),
               "A3": tr("A3 — прямой запрос и повторная сверка")}
    method = st.radio(tr("Способ генерации полного контекста"), list(methods), format_func=methods.get,
                      key=prefix+"_direct_mode")
    capture = st.checkbox(tr("Сохранить точные входные сообщения LLM для приватной выгрузки"),
                          key=prefix+"_capture_input")
    if capture:
        st.caption(tr("Трасса содержит полные тексты оснований, хранится только в сеансе и не входит в обычный отчёт."))
    else:
        state.pop("full_discovery_trace", None)
        state.pop("full_input_trace", None)
    prompts = _generation_prompts(method)
    if method != "A1":
        _render_direct(generation_cfg, prepared, roles, prefix, method, capture, prompts)
        return

    model_sig = _key(sig, prepared["revisions"], roles, cfg.llm_base, cfg.llm_model,
                     discovery_cfg.max_tokens, discovery_cfg.llm_context_tokens, discovery_cfg.llm_extra_body,
                     discovery_cfg.llm_no_reasoning, prompts["discover"])
    fields = {"target": tr("Для какой системы готовим задание?"), "objective": tr("Цель изменения"),
              "scope": tr("Границы работ"), "participants": tr("Участники взаимодействия")}
    saved = state.get("full_catalogue")
    known = saved and saved[0] == model_sig
    if not known:
        st.caption(tr("Укажите систему или оставьте поле пустым, чтобы MINT предложил её по основаниям."))
    placeholder = st.empty()
    if st.button(tr("Определить систему и функции по основаниям") if not known else tr("Заново определить функции"),
                 key=prefix + "_discover", disabled=not (discovery_cfg.llm_context_known and prompts["discover"].strip())):
        try:
            current = {k: state.get(prefix + "_" + k, "") for k in fields}
            previous = saved[1]["context"] if known else {}
            if current["target"].strip() != previous.get("target", ""):
                for k in ("scope", "objective", "participants"):
                    if current[k] == previous.get(k):
                        current[k] = ""
            with st.spinner(tr("Определение контекста")):
                trace = [] if capture else None
                result = propose_full_context(discovery_cfg, prepared, roles, current,
                                              system_prompt=prompts["discover"],
                                              **({"trace": trace} if capture else {}))
            state["full_discovery_trace"] = (model_sig, trace) if capture else None
            for k, value in result["context"].items():
                state[prefix + "_" + k] = value
            state["full_catalogue"] = model_sig, result
        except DraftError as exc:
            st.error(str(exc))
        except (OSError, ValueError, RuntimeError):
            st.error(tr("Не удалось обработать выборку."))
    context = {"target": placeholder.text_input(fields["target"], key=prefix + "_target")}
    saved = state.get("full_catalogue")
    if not saved or saved[0] != model_sig:
        return
    catalogue = saved[1]
    with st.popover(tr("Цель, границы работ и участники")):
        for k in ("objective", "scope", "participants"):
            context[k] = st.text_area(fields[k], key=prefix + "_" + k)
    context = normalize_context(context)
    if not context["target"] or context != catalogue["context"]:
        st.warning(tr("Контекст или основания изменились. Повторите определение функций."))
        return
    view = prefix + "_" + _key(model_sig, context, catalogue["functions"])[:12]
    st.subheader(tr("Какие функции описать для системы {target}?", target=context["target"]))
    functions, selected, valid = _choose_functions(catalogue, view, prepared)
    catalogue = {**catalogue, "functions": functions}
    general = st.checkbox(tr("Включить общесистемные требования"), value=True, key=view + "_general")
    options = {row["index"]: row["title"] for row in prepared["sections"]}
    sections = st.multiselect(tr("Какие разделы шаблона заполнить?"), list(options),
                              format_func=options.get, key=view + "_sections")
    blocked = [row["title"] for row in prepared["sections"]
               if row["index"] in sections and row["status"] not in {"empty", "instruction"}]
    if blocked:
        st.warning(tr("Защищённые разделы не заполняются: {titles}", titles="; ".join(blocked)))
    advanced = st.checkbox(tr("Дополнительно: Вики и карта систем"), key=view + "_advanced")

    mode = "base"
    neo4j_pack, neo4j_ready = None, True
    active_graph, graph_focus, graph_key = None, None, None
    reference_pack, reference_ready = None, True
    if advanced:
        mode = "legacy"
        render_project_graph(cfg, prepared, roles, prefix)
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
                                               index=list(graph_nodes).index(matches[0]) if len(matches) == 1 else None,
                                               format_func=graph_nodes.get, key=view + "_graph_target_" + _key(graph_nodes)[:12])
                    if graph_focus is None:
                        st.warning(tr("Выберите систему на карте."))
                        return
                    st.caption(tr("Граф добавляет предварительные связи выбранной системы; полные основания сохраняются."))
            active_graph = graph if graph_focus is not None else None
            graph_key = _key(active_graph["nodes"], active_graph["edges"], active_graph["signature"], graph_focus) if active_graph else None
            reference_pack, reference_ready = render_reference_context(
                cfg, prepared, context["target"], [functions[f]["name"] for f in selected], names, view)
    run_sig = _key(view, functions, selected, sections, general, graph_key, reference_pack, mode, neo4j_pack,
                   prompts["generate"], generation_cfg.max_tokens, generation_cfg.llm_context_tokens,
                   generation_cfg.llm_extra_body, generation_cfg.llm_no_reasoning)
    ready = valid and sections and (selected or general) and reference_ready and neo4j_ready
    saved = state.get("full_draft")
    matches = saved and saved[0] == run_sig
    if not ready:
        st.info(tr("Проверьте выбор функций, разделов и дополнительных источников на шаге 2."))
        return
    if matches:
        if st.button(tr("Открыть готовый черновик"), key=view + "_resume", type="primary"):
            state["full_imported"] = None
            _step(3)
            st.rerun()
        st.caption(tr("Повторная генерация заменит черновик и принятые правки после успешного ответа."))
    st.caption(tr("Окно документа: {window} · Лимит черновика: {output} токенов",
                  window=generation_cfg.llm_context_tokens, output=generation_cfg.max_tokens))
    if st.button(tr("Сформировать черновик"), key=view + "_generate", type="secondary" if matches else "primary",
                 disabled=not (generation_cfg.llm_context_known and prompts["generate"].strip())):
        try:
            saved_trace = state.get("full_discovery_trace")
            trace = (list(saved_trace[1]) if saved_trace and saved_trace[0] == model_sig else []) if capture else None
            with st.spinner(tr("Формирование черновика")):
                result = generate_full_context(generation_cfg, prepared, roles, catalogue, context, selected, sections,
                                               general=general, project_graph=active_graph, graph_focus=graph_focus,
                                               reference_context=reference_pack, neo4j_context=neo4j_pack,
                                               system_prompt=prompts["generate"],
                                               **({"trace": trace} if capture else {}))
            state["full_input_trace"] = (run_sig, trace) if capture else None
            state.pop("full_direct_initial", None)
            state["full_draft"] = run_sig, result
            state.pop("full_edit_session", None)
            state.pop("full_word_result", None)
            state["full_imported"] = None
            _step(3)
            st.rerun()
        except DraftError as exc:
            st.error(str(exc))
        except (OSError, ValueError, RuntimeError):
            st.error(tr("Не удалось обработать выборку."))


def _render_working_draft(cfg, chat_cfg, template, prepared, roles, original, view, *, imported=False):
    diag = original.get("diagnostics", {})
    if diag.get("experiment"):
        st.caption(tr("Эксперимент: {method}", method=diag["experiment"]))
    if diag.get("repair_failed"):
        st.warning(tr("Повторная сверка не завершилась. Показан исходный A2, а не A3."))
    result = render_editor(cfg, prepared, roles, original, view, chat_cfg=chat_cfg)
    render_word_export(cfg, template, prepared, roles, result, view)
    with st.expander(tr("Выгрузки и диагностика")):
        if result.get("diagnostics"):
            diag = result["diagnostics"]
            st.caption(tr("По данным шлюза · Вход: {a} · Ответ: {b} · Рассуждение: {c} · Завершение: {d}",
                          a=diag.get("prompt_tokens", "—"), b=diag.get("completion_tokens", "—"),
                          c=diag.get("reasoning_tokens", "—"), d=diag.get("finish_reason", "—")))
            if diag.get("output_tokens_reserved") and diag.get("completion_tokens", 0) >= 0.9 * diag["output_tokens_reserved"]:
                st.warning(tr("Использовано не менее 90% лимита ответа. Проверьте полноту черновика."))
            st.json(diag, expanded=False)
        st.caption(tr("Локальная выгрузка содержит исходные тексты. Не передавайте её за пределы контура."))
        if not imported:
            trace = st.session_state.get("full_input_trace")
            if trace and view == "full_result_" + trace[0]:
                st.caption(tr("Вход на уровне MINT, без HTTP-заголовков и ключей. Не включает внутренние преобразования шлюза или последующий чат."))
                stage_index = st.selectbox(tr("Запрос LLM для просмотра"), list(range(len(trace[1]))),
                                           format_func=lambda i: str(i+1) + " · " + trace[1][i]["stage"],
                                           key=view+"_input_stage")
                request = trace[1][stage_index]
                st.caption(tr("Системное сообщение"))
                st.code(request["system"], language=None)
                st.caption(tr("Пользовательское сообщение"))
                st.code(request["user"], language="json")
                st.download_button(tr("Скачать точные сообщения LLM (приватно)"),
                                   json.dumps({"format": "mint-draft-input/1", "requests": trace[1]},
                                              ensure_ascii=False, indent=2),
                                   file_name="mint_draft_input_private.json", mime="application/json",
                                   key=view+"_input")
            initial = st.session_state.get("full_direct_initial")
            if initial and view == "full_result_" + initial[0]:
                st.download_button(tr("Скачать исходный A2 для сравнения с A3"),
                                   json.dumps(initial[1], ensure_ascii=False, indent=2),
                                   file_name="mint_a2_before_review_private.json", mime="application/json",
                                   key=view+"_a2")
        st.download_button(tr("Скачать черновик полного контекста"), result["markdown"],
                           file_name="mint_full_context_draft.md", mime="text/markdown", key=view + "_md")
        st.download_button(tr("Скачать отчёт полного контекста"),
                           json.dumps(result, ensure_ascii=False, indent=2),
                           file_name="mint_full_context_private.json", mime="application/json", key=view + "_json")
    if st.checkbox(tr("Открыть экспериментальную независимую сверку"), key=view + "_show_review"):
        if result.get("neo4j_context"):
            st.warning(tr("Независимая сверка оценивает только проектные основания, не справочные опоры G/W."))
        elif result.get("reference_context"):
            st.warning(tr("Независимая сверка проверяет проектные основания, но ещё не оценивает справочные сведения Вики."))
        render_review(cfg, prepared, roles, result, view, imported=imported)
