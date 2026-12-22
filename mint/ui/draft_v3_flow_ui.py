"""V3 function/section review. Every stage remains separate from the V2 session."""
from hashlib import sha256
import json

import streamlit as st

from .common import session_upload

from ..draft_section_pilot import pilot_sections
from ..draft_v3_functions import assemble_functions, function_members, infer_v3_context
from ..draft_v3_section import derive_section, render_section
from ..i18n import tr
from ..template_draft import DraftError
from .draft_progress_ui import render_progress
from .draft_target_ui import _page, _wrapped


def _key(*values):
    return sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _download(label, data, filename, key):
    st.download_button(label, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
                       file_name=filename, mime="application/json", key=key)


def _role_labels():
    return {"need": tr("Функциональные требования (основание)"),
            "architecture": tr("Архитектура (основание)"),
            "normative": tr("Нормативный источник"),
            "mixed": tr("Смешанный источник"),
            "unspecified": tr("Роль не определена")}


def _decision_labels():
    return {"target": tr("Целевая система"), "shared": tr("Совместная ответственность"),
            "interaction": tr("Информационные взаимодействия"),
            "other": tr("Другая система"), "context": tr("Контекст, не обязанность"),
            "uncertain": tr("Требуют проверки")}


def _card(rid, analysis, *, nested=False):
    row = analysis["rows"][rid]
    decision = analysis["decisions"][rid]
    with st.container(border=True):
        st.caption(rid + " · " + _decision_labels()[decision["category"]])
        _wrapped(row["text"])
        _wrapped(decision["reason"])
        with (st.container() if nested else st.expander(tr("Просмотр исходного фрагмента") + " · " + rid)):
            refs = list(dict.fromkeys([rid] + decision["refs"]))
            for ref in refs:
                for source in analysis["rows"][ref]["evidence"]:
                    st.caption(source["id"] + " · " + source["source"] + " › " + source["section"])
                    if source["header"]:
                        _wrapped(source["header"])
                    _wrapped(source["quote"])


def render_v3_flow(cfg, semantic, kb_names):
    if semantic.get("format") != "mint-semantic/2" or semantic.get("scope") != "all":
        return
    st.subheader(tr("V3 — функции и раздел Word"))
    st.caption(tr("Эксперимент: функции и формулировки предложены моделью, а не подтверждены автоматически."))
    st.caption(tr("Локальная выгрузка содержит исходные тексты. Не передавайте её за пределы контура."))
    if semantic.get("source_read_issues"):
        st.warning(tr("Есть ограничения или ошибки разбора. Полный проход не означает полноту извлечённых сведений."))
    prefix = "v3_" + _key({k: v for k, v in semantic.items() if k != "private_diagnostics"})[:16]
    names = list(dict.fromkeys(b["source"] for b in semantic["blocks"]))
    role_labels = _role_labels()
    roles = {}
    for n, name in enumerate(names):
        st.text(name)
        roles[name] = st.selectbox(tr("Роль основания"), ["unspecified", "need", "architecture", "normative", "mixed"],
                                   format_func=role_labels.get, key=f"{prefix}_role_{n}")
    uploaded = session_upload(tr("Шаблон Word для V3"), type=["docx"], key=prefix + "_template")
    template = uploaded.getvalue() if uploaded is not None else None
    fields = {"target": tr("Целевая система"), "objective": tr("Цель изменения"),
              "scope": tr("Границы работ"), "participants": tr("Участники взаимодействия")}
    if st.button(tr("Предложить контекст по основаниям и шаблону"), key=prefix + "_infer"):
        try:
            current = {k: st.session_state.get(prefix + "_" + k, "") for k in fields}
            with st.spinner(tr("Определение контекста")):
                proposal = infer_v3_context(cfg, semantic, roles, template, current)
            for k in fields:
                st.session_state[prefix + "_" + k] = proposal[k]
        except (DraftError, OSError, ValueError, RuntimeError):
            st.warning(tr("Не удалось определить контекст."))
    context = {k: st.text_input(label, key=prefix + "_" + k) for k, label in fields.items()}
    signature = _key(prefix, roles, context)
    if st.button(tr("Сопоставить основания и определить функции"), key=prefix + "_assemble",
                 disabled=not context["target"].strip()):
        st.session_state.pop("v3_flow_analysis", None)
        st.session_state.pop("v3_flow_derived", None)
        st.session_state.pop("v3_flow_word", None)
        with st.status(tr("Распределение ответственности"), expanded=False) as status:
            try:
                result = assemble_functions(cfg, semantic, roles, context, render_progress(status))
                st.session_state["v3_flow_analysis"] = signature, result
            except (DraftError, OSError, ValueError, RuntimeError):
                status.update(label=tr("Не удалось обработать выборку."), state="error")
            else:
                status.update(label=tr("Эксперимент завершён"), state="complete")
    saved = st.session_state.get("v3_flow_analysis")
    if not saved or saved[0] != signature:
        return
    analysis = saved[1]
    _download(tr("Скачать анализ функций V3"), analysis, "mint_v3_functions_private.json", prefix + "_analysis")
    if analysis["merge_status"] not in {"merged", "provisional"}:
        st.warning(tr("Единый перечень функций не сформирован. Локальные гипотезы сохранены в выгрузке."))
        return
    if any(s != "received" for s in analysis["discovery_statuses"]):
        st.warning(tr("Обнаружены неполные ответы при выделении функций."))
    labels = _decision_labels()
    for cat, count in analysis["counts"].items():
        st.caption(labels[cat] + ": " + str(count))
    functions = analysis["functions"]
    view_key = prefix + "_" + signature[:12]
    provisional = analysis["merge_status"] == "provisional"
    accepted_provisional = False
    if provisional:
        st.warning(tr("Перечень функций предварительный: часть ответов неполна или объединение не завершено. Проверьте функции перед детализацией."))
        accepted_provisional = st.checkbox(tr("Использовать выбранные функции предварительного перечня"), key=view_key + "_provisional")
    selected = st.multiselect(tr("Функции для детализации"), list(functions),
                              format_func=lambda fid: functions[fid]["name"], key=view_key + "_functions")
    general = st.checkbox(tr("Включить общесистемные требования"), key=view_key + "_general")
    chosen = function_members(analysis, selected, general=general)
    if selected:
        fid = st.selectbox(tr("Просмотр выбранной функции"), selected,
                           format_func=lambda key: functions[key]["name"], key=view_key + "_view_" + _key(selected)[:8])
        _wrapped(functions[fid]["description"])
        ids = [rid for rid in chosen if fid in analysis["decisions"][rid]["function_ids"]]
        for rid in _page(ids, view_key + "_page_" + fid):
            _card(rid, analysis)
    if general:
        with st.expander(tr("Общесистемные требования")):
            ids = [rid for rid in chosen if not analysis["decisions"][rid]["function_ids"]]
            for rid in _page(ids, view_key + "_general_page"):
                _card(rid, analysis, nested=True)
    with st.expander(tr("Внешние обязанности и неопределённости")):
        ids = [rid for rid, d in analysis["decisions"].items() if d["category"] not in {"target", "shared"}]
        cat = st.selectbox(tr("Категория сведений"), ["other", "interaction", "uncertain", "context"],
                           format_func=labels.get, key=view_key + "_pending_category")
        ids = [rid for rid in ids if analysis["decisions"][rid]["category"] == cat]
        for rid in _page(ids, view_key + "_pending_page"):
            _card(rid, analysis, nested=True)
    excluded = st.multiselect(tr("Исключить отдельные положения из детализации"), list(chosen),
                              format_func=lambda rid: rid + " · " + chosen[rid]["text"][:140],
                              key=view_key + "_excluded_" + _key(selected, general)[:8])
    if not template:
        st.info(tr("Загрузите шаблон для выбора раздела Word."))
        return
    try:
        sections = {r["index"]: r["title"] for r in pilot_sections(template)}
    except (DraftError, ValueError, OSError):
        sections = {}
    if not sections:
        st.warning(tr("В шаблоне не удалось определить места заполнения."))
        return
    template_key = sha256(template).hexdigest()[:16]
    section = st.selectbox(tr("Раздел Word"), list(sections), format_func=sections.get,
                           key=view_key + "_section_" + template_key)
    reference_names = [n for n in kb_names if n not in names]
    references = st.multiselect(tr("Справочные документы B (не основания)"), reference_names,
                                key=view_key + "_references")
    norms = st.multiselect(tr("Из них нормативные документы"), references,
                           key=view_key + "_norms_" + _key(references)[:8])
    reference_roles = {n: "normative" if n in norms else "reference" for n in references}
    derive_key = _key(signature, template_key, section, selected, general, excluded, reference_roles, accepted_provisional)
    if st.button(tr("Уточнить требования и подготовить раздел V3"), key=view_key + "_derive",
                 disabled=not (set(chosen) - set(excluded)) or (provisional and not accepted_provisional)):
        st.session_state.pop("v3_flow_derived", None)
        st.session_state.pop("v3_flow_word", None)
        with st.status(tr("Детализация требований"), expanded=False) as status:
            try:
                result = derive_section(cfg, analysis, template, section, selected, general=general,
                                        reference_sources=reference_roles, excluded=excluded,
                                        accept_provisional=accepted_provisional, progress=render_progress(status))
                st.session_state["v3_flow_derived"] = derive_key, result
            except (DraftError, OSError, ValueError, RuntimeError):
                status.update(label=tr("Не удалось обработать выборку."), state="error")
            else:
                status.update(label=tr("Эксперимент завершён"), state="complete")
    saved = st.session_state.get("v3_flow_derived")
    if not saved or saved[0] != derive_key:
        return
    derived = saved[1]
    _download(tr("Скачать детализацию V3"), derived, "mint_v3_section_private.json", view_key + "_derived")
    gaps = [rid for rid, code in derived["dispositions"].items() if code != "candidate"]
    if gaps:
        with st.expander(tr("Положения вне раздела или без готовой формулировки")):
            for rid in _page(gaps, view_key + "_gap_page"):
                st.caption(derived["dispositions"][rid])
                _card(rid, analysis, nested=True)
    if any(b["search"] in {"search_error", "no_hits_or_budget"} for b in derived["batches"]):
        st.warning(tr("Для части требований не получены справочные фрагменты B."))
    proposals = {c["id"]: c for c in derived["claims"]}
    allowed = [pid for pid, c in proposals.items() if not c["warnings"]]
    for pid in _page(list(proposals), view_key + "_claim_page"):
        claim = proposals[pid]
        with st.container(border=True):
            st.caption(pid + " · " + functions.get(claim["function_id"], {}).get("name", tr("Общесистемные требования")))
            _wrapped(claim["text"])
            if claim["warnings"]:
                st.warning(tr("Число не найдено в указанной опоре в том же виде"))
            with st.expander(tr("Просмотр исходного фрагмента") + " · " + pid):
                for rid in claim["basis_refs"]:
                    _card(rid, analysis, nested=True)
                for rid in claim["reference_refs"]:
                    ref = derived["references"][rid]
                    st.caption(ref["source"] + " › " + ref["section"])
                    _wrapped(ref["quote"])
    approved = st.multiselect(tr("Абзацы для записи в Word"), allowed, default=allowed,
                              format_func=lambda pid: pid + " · " + proposals[pid]["text"][:120],
                              key=view_key + "_approved_" + derive_key[:12])
    word_key = _key(derive_key, approved)
    if st.button(tr("Сформировать черновик раздела Word"), key=view_key + "_write", disabled=not approved):
        st.session_state.pop("v3_flow_word", None)
        try:
            word, report = render_section(cfg, template, analysis, derived, approved)
            st.session_state["v3_flow_word"] = word_key, word, report
        except (DraftError, OSError, ValueError, RuntimeError):
            st.error(tr("Не удалось обработать выборку."))
    saved = st.session_state.get("v3_flow_word")
    if saved and saved[0] == word_key:
        st.download_button(tr("Скачать черновик Word"), saved[1], file_name="mint_v3_draft.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           key=view_key + "_word")
        _download(tr("Скачать отчёт прослеживаемости V3"), saved[2], "mint_v3_word_review_private.json",
                  view_key + "_word_report")
