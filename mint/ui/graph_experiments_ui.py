"""Private experiment results; no persistence or graph catalog writes."""
import json

import streamlit as st

from ..graph_experiments import METHODS, dependency_version, run_experiment
from ..i18n import tr
from ..project_graph import graph_signature, graph_svg
from ..draft_target_analysis import _verify_originals


def render_graph_lab(cfg, prepared, roles, prefix):
    st.subheader(tr("Эксперимент A/B/C/D: извлечение графа"))
    st.caption(tr("Один документ, одна модель, одинаковый резерв ответа. Результаты предварительные, в рабочий граф не записываются."))
    if len(prepared["markdown"]) != 1:
        st.info(tr("Для контрольного испытания выберите ровно один документ."))
        return
    st.caption(".venv/bin/python -m pip install -r requirements-graph-lab.txt")
    labels = {"A": tr("A — текущий MINT"), "B": tr("B — прямой запрос LLM"),
              "C": "C — Neo4j GraphRAG Python", "D": "D — LangExtract"}
    available = [m for m in METHODS if dependency_version(m)]
    st.caption(" · ".join(labels[m] + ": " + (dependency_version(m) or tr("не установлен")) for m in METHODS))
    tokens = st.number_input(tr("Лимит ответа для графа (токены)"), min_value=256,
                             max_value=32768, value=min(32768, max(8000, int(cfg.max_tokens))),
                             step=256, key=prefix+"_lab_tokens")
    method = st.selectbox(tr("Метод извлечения графа"), list(METHODS), format_func=labels.get,
                          key=prefix+"_lab_method")
    # Model and input identity prevent accidental comparisons across runs.
    signature = (graph_signature(prepared, roles), cfg.llm_model, int(tokens),
                 cfg.llm_context_tokens, cfg.llm_context_known, cfg.chars_per_token,
                 tuple(dependency_version(m) for m in METHODS))
    state_key = prefix+"_lab_results"
    if st.session_state.get(state_key, {}).get("signature") != signature:
        st.session_state[state_key] = {"signature": signature, "results": {}}
    results = st.session_state[state_key]["results"]
    if st.button(tr("Выполнить выбранный эксперимент"), disabled=method not in available,
                 key=prefix+"_lab_run"):
        with st.spinner(tr("Извлечение систем и связей")):
            try:
                results[method] = run_experiment(cfg, prepared, roles, method, int(tokens))
            except (ValueError, OSError, RuntimeError, KeyError):
                results.pop(method, None)
                st.error(tr("Основания изменились или недоступны. Прочитайте их заново."))
    if st.button(tr("Сравнить все четыре метода"), disabled=len(available) != 4, key=prefix+"_lab_all"):
        results.clear()
        for m in METHODS:
            with st.spinner(labels[m]):
                try:
                    results[m] = run_experiment(cfg, prepared, roles, m, int(tokens))
                except (ValueError, OSError, RuntimeError, KeyError):
                    st.error(tr("Основания изменились или недоступны. Прочитайте их заново."))
                    break
    if not results:
        return
    try:
        _verify_originals(cfg, prepared)
    except (ValueError, OSError, RuntimeError, KeyError):
        results.clear()
        st.warning(tr("Основания графа изменились. Прочитайте документы и постройте карту заново."))
        return
    st.caption(tr("Количество найденных элементов не является оценкой точности. Наличие фрагмента не доказывает смысл связи."))
    st.dataframe([{
        tr("Метод извлечения графа"): m, tr("Системы"): len(x["nodes"]),
        tr("Связи"): len(x["edges"]), tr("Без найденной опоры"): sum(not e["evidence"] for e in x["edges"]),
        tr("Отклонено"): x["rejected"], tr("Вызовы LLM"): x["diagnostics"]["application_calls"],
        tr("Время, сек."): x["diagnostics"]["seconds"], tr("Статус"): x.get("error", "OK")}
        for m, x in results.items()], hide_index=True, use_container_width=True)
    result = results.get(method)
    if result:
        if result.get("error"):
            st.error(result["error"] + " · " + result["error_type"])
        elif result["nodes"]:
            svg, hidden = graph_svg(result)
            st.image(svg, use_container_width=True)
            if hidden:
                st.caption(tr("На схеме не показано систем: {n}. Выберите систему для просмотра её связей.", n=hidden))
            names = {n["id"]: n["name"] for n in result["nodes"]}
            st.dataframe([{tr("Откуда"): names[e["source"]], tr("Куда"): names[e["target"]],
                           tr("Связь"): e["kind"], tr("Передаваемые данные"): e["object"],
                           tr("Условие"): e["condition"], tr("Протокол"): e.get("protocol", ""),
                           tr("Статус"): e["phase"], tr("Опоры"): len(e["evidence"])}
                          for e in result["edges"]], hide_index=True, use_container_width=True)
        st.json(result, expanded=False)
    st.caption(tr("Локальная выгрузка содержит исходные тексты. Не передавайте её за пределы контура."))
    st.download_button(tr("Скачать сравнение графов"), json.dumps(list(results.values()), ensure_ascii=False, indent=2),
                       file_name="mint_graph_lab_private.json", mime="application/json", key=prefix+"_lab_download")
