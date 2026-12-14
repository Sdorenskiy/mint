"""One working table backed by the current Markdown revision."""
import streamlit as st

from ..draft_working_rows import word_rows
from ..i18n import tr
from .draft_change_analysis_ui import render_change_controls, change_cells, render_change_proofs


def render_working_rows(markdown, decisions, prefix, *, cfg=None, prepared=None, roles=None, draft=None, ranges=None):
    rows = word_rows(markdown, ranges)
    if not rows:
        st.info(tr("В выбранных разделах нет пунктов для согласования."))
        return decisions, None, draft
    st.caption(tr("Нумерованный пункт согласуется вместе со списком и основаниями. Проверьте границы пункта перед согласованием."))
    if ranges is not None:
        prefix += "_word_" + str(tuple(ranges.items()))
    labels = {"pending": tr("Не рассмотрено"), "accepted": tr("Согласовано в черновике"),
              "clarify": tr("Нужно уточнение")}
    kinds = {"requirement": tr("Пункт со связанными данными"), "item": tr("Пункт"), "paragraph": tr("Абзац"), "table": tr("Таблица"),
             "code": tr("Блок кода")}
    sections = list(dict.fromkeys(tuple(r["section"]) for r in rows))
    selected = st.selectbox(tr("Раздел рабочей таблицы"), [None, *range(len(sections))],
                            format_func=lambda i: tr("Все разделы") if i is None
                            else " / ".join(sections[i]) or tr("До первого заголовка"),
                            key=prefix + "_row_section")
    only = st.checkbox(tr("Только несогласованные фрагменты"), key=prefix + "_row_pending")
    visible = [r for r in rows if (selected is None or tuple(r["section"]) == sections[selected])
               and (not only or decisions.get(r["id"]) != "accepted")]
    st.caption(tr("Согласовано фрагментов: {n} из {total}.", n=sum(decisions.get(r["id"]) == "accepted" for r in rows),
                  total=len(rows)))
    if not visible:
        st.caption(tr("Нет фрагментов по выбранному фильтру."))
        return decisions, None, draft
    records = {}
    enabled = False
    if draft is not None:
        draft, records = render_change_controls(cfg, prepared, roles, draft, visible, prefix)
        enabled = st.session_state.get(prefix+"_change_enable", False)
    by_id = {r["id"]: r for r in visible}
    # Keep the decision and the wording visible even with a deep outline.
    st.dataframe([{tr("Статус"): labels[decisions.get(r["id"], "pending")],
                   tr("Текст"): r["text"], tr("Раздел"): r["section"][-1] if r["section"] else "",
                   **(change_cells(records.get(r["id"])) if enabled else {})} for r in visible],
                 column_config={tr("Статус"): st.column_config.TextColumn(width="medium"),
                                tr("Текст"): st.column_config.TextColumn(width="large"),
                                tr("Раздел"): st.column_config.TextColumn(width="medium")},
                 hide_index=True, use_container_width=True)
    choice = st.selectbox(tr("Фрагмент для согласования или вопроса"), [None, *by_id],
                          format_func=lambda k: tr("Не выбран") if k is None
                          else f'{by_id[k]["line"]}: {by_id[k]["text"][:120]}',
                          key=prefix + "_row_choice_" + str(selected) + "_" + str(only))
    if choice not in by_id:
        return decisions, None, draft
    row = by_id[choice]
    st.caption(" · ".join(filter(None, [" / ".join(row["section"]), kinds[row["kind"]],
                                      f'{tr("Строка черновика")} {row["line"]}'])))
    st.text(row["text"])
    if enabled:
        render_change_proofs(records.get(choice), prepared, draft)
    status = st.selectbox(tr("Решение по фрагменту"), list(labels),
                          index=list(labels).index(decisions.get(choice, "pending")),
                          format_func=labels.get, key=prefix + "_row_status_" + choice)
    if st.button(tr("Сохранить решение"), key=prefix + "_row_save_" + choice):
        decisions = dict(decisions)
        if status == "pending":
            decisions.pop(choice, None)
        else:
            decisions[choice] = status
    return decisions, row, draft
