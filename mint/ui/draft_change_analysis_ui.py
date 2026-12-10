"""Change assessment inside the existing working table, not a second registry."""
import streamlit as st

from ..draft_change_analysis import MAX_CHANGE_ROWS, assess_draft_changes, validate_change_analysis
from ..i18n import tr
from ..template_draft import DraftError


def change_labels():
    return {"implemented": tr("Уже реализовано по документации"),
            "configuration": tr("Требуется настройка"),
            "development": tr("Требуется разработка"),
            "clarify": tr("Недостаточно сведений"),
            "not_requirement": tr("Не требование"),
            "outside_scope": tr("Вне ответственности системы")}


def render_change_controls(cfg, prepared, roles, draft, visible, prefix):
    if not st.checkbox(tr("Анализ необходимых изменений AS IS / TO BE"), key=prefix+"_change_enable",
                       value=bool(draft.get("change_analysis"))):
        return draft, {}
    st.caption(tr("Оценка по проектным основаниям и справочной Вики. Это предложения модели, не подтверждение эксплуатации и не автоматическое исключение требований."))
    if not draft.get("reference_context", {}).get("rows"):
        st.warning(tr("Нет справочных фрагментов Вики. Реализация, настройка или разработка не могут быть подтверждены."))
    assessment = draft.get("change_analysis")
    records = {}
    if assessment is not None:
        try:
            records = validate_change_analysis(cfg, prepared, roles, draft, assessment)["rows"]
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.warning(tr("Результат анализа изменений устарел или некорректен."))
            draft = {k: v for k, v in draft.items() if k != "change_analysis"}
    pending = [r["id"] for r in visible if records.get(r["id"], {}).get("technical_status") != "proposed"]
    if st.button(tr("Оценить следующие {n} фрагментов", n=min(len(pending), MAX_CHANGE_ROWS)),
                 key=prefix+"_change_run", disabled=not pending):
        try:
            with st.spinner(tr("Сопоставление текущего и проектного состояния")):
                result, diagnostics = assess_draft_changes(cfg, prepared, roles, draft, pending[:MAX_CHANGE_ROWS])
            draft = {**draft, "change_analysis": result}
            records = result["rows"]
            st.caption(tr("Запросов модели: {n}.", n=diagnostics["application_calls"]))
        except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
            st.error(tr("Не удалось оценить изменения. Черновик не изменён."))
    if records:
        st.caption(tr("Получено предложений по фрагментам: {n}; неполных ответов: {m}.",
                      n=sum(r["technical_status"] == "proposed" for r in records.values()),
                      m=sum(r["technical_status"] != "proposed" for r in records.values())))
    return draft, records


def change_cells(record):
    if record is None:
        return {tr("Текущее состояние AS IS"): "", tr("Целевое состояние TO BE"): "",
                tr("Необходимое изменение"): "", tr("Оценка изменения"): tr("Не рассмотрено")}
    technical = record["technical_status"]
    verdict = change_labels()[record["verdict"]] if technical == "proposed" else tr("Неполный ответ модели")
    return {tr("Текущее состояние AS IS"): record["as_is"], tr("Целевое состояние TO BE"): record["to_be"],
            tr("Необходимое изменение"): record["change"], tr("Оценка изменения"): verdict}


def render_change_proofs(record, prepared, draft):
    if record is None:
        return
    if record["technical_status"] != "proposed":
        st.warning(tr("Неполный ответ модели"))
        return
    st.text(record["reason"])
    project = {"D"+str(i): name for i, name in enumerate(prepared["markdown"], 1)}
    wiki = {r["id"]: r["source"]+" · "+r["section"] for r in draft.get("reference_context", {}).get("rows", [])}
    for refs, names in ((record["project"], project), (record["wiki"], wiki)):
        for proof in refs:
            st.caption(proof["source"]+" · "+names.get(proof["source"], ""))
            st.text(proof["quote"])
