"""One working table backed by the current Markdown revision."""
import streamlit as st

from ..draft_working_rows import working_rows
from ..i18n import tr


def render_working_rows(markdown, decisions, prefix):
    rows = working_rows(markdown)
    if not rows:
        return decisions, None
    st.subheader(tr("Рабочая таблица требований"))
    st.caption(tr("Строки — фрагменты текущего черновика, а не повторно извлечённые требования. Решения сохраняются для неизменённых фрагментов; таблицы показаны целиком. Статус не заменяет экспертную проверку."))
    labels = {"pending": tr("Не рассмотрено"), "accepted": tr("Согласовано в черновике"),
              "clarify": tr("Нужно уточнение")}
    kinds = {"item": tr("Пункт"), "paragraph": tr("Абзац"), "table": tr("Таблица"),
             "code": tr("Блок кода")}
    sections = list(dict.fromkeys(tuple(r["section"]) for r in rows))
    selected = st.selectbox(tr("Раздел рабочей таблицы"), [None, *range(len(sections))],
                            format_func=lambda i: tr("Все разделы") if i is None
                            else " / ".join(sections[i]) or tr("До первого заголовка"),
                            key=prefix + "_row_section")
    only = st.checkbox(tr("Только несогласованные фрагменты"), key=prefix + "_row_pending")
    visible = [r for r in rows if (selected is None or tuple(r["section"]) == sections[selected])
               and (not only or decisions.get(r["id"]) != "accepted")]
    st.caption(tr("Согласовано фрагментов: {n} из {total}.", n=sum(v == "accepted" for v in decisions.values()),
                  total=len(rows)))
    if not visible:
        st.caption(tr("Нет фрагментов по выбранному фильтру."))
        return decisions, None
    by_id = {r["id"]: r for r in visible}
    st.dataframe([{tr("Строка черновика"): r["line"], tr("Раздел"): " / ".join(r["section"]),
                   tr("Тип фрагмента"): kinds[r["kind"]], tr("Текст"): r["text"],
                   tr("Статус"): labels[decisions.get(r["id"], "pending")]} for r in visible],
                 hide_index=True, use_container_width=True)
    choice = st.selectbox(tr("Фрагмент для согласования или вопроса"), [None, *by_id],
                          format_func=lambda k: tr("Не выбран") if k is None
                          else f'{by_id[k]["line"]}: {by_id[k]["text"][:120]}',
                          key=prefix + "_row_choice_" + str(selected) + "_" + str(only))
    if choice is None:
        return decisions, None
    row = by_id[choice]
    st.text(row["text"])
    status = st.selectbox(tr("Решение по фрагменту"), list(labels),
                          index=list(labels).index(decisions.get(choice, "pending")),
                          format_func=labels.get, key=prefix + "_row_status_" + choice)
    if st.button(tr("Сохранить решение"), key=prefix + "_row_save_" + choice):
        decisions = dict(decisions)
        if status == "pending":
            decisions.pop(choice, None)
        else:
            decisions[choice] = status
    return decisions, row
