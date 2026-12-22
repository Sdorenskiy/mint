"""Local review panel, shared by live and imported full-context drafts."""
import json

import streamlit as st

from .common import session_upload

from ..draft_full_context import _digest
from ..draft_full_review import prepare_review_registry, review_full_context
from ..i18n import tr
from ..template_draft import DraftError
from .draft_progress_ui import render_progress


def _labels():
    return {"covered": tr("Полностью отражено"), "partial": tr("Частично отражено"),
            "missing": tr("Не отражено"), "distorted": tr("Искажено"),
            "not_applicable": tr("Не относится к объёму"), "uncertain": tr("Неопределённо"),
            "supported": tr("Обосновано"), "unsupported": tr("Не обосновано"),
            "out_of_scope": tr("Вне выбранного объёма"), "context": tr("Контекст, не обязанность"),
            "missing_response": tr("Нет ответа"), "invalid_response": tr("Некорректный ответ"),
            "duplicate_response": tr("Повтор ID в ответе"), "context_limit": tr("Лимит контекста"),
            "model_error": tr("Ошибка модели")}


def _status(row):
    return row.get("status") if row["review_status"] == "received" else row["review_status"]


def render_review(cfg, prepared, roles, draft, key, *, imported=False):
    st.subheader(tr("Независимая сверка черновика"))
    st.caption(tr("Проверяются все исходные блоки и смысловые положения, а также все непустые строки черновика. Ссылки и ответы модели не доказывают смысловую точность."))
    signature = _digest(json.dumps({"draft": draft, "model": cfg.llm_model,
                                    "limit": cfg.llm_context_tokens, "known": cfg.llm_context_known,
                                    "output": cfg.max_tokens, "ratio": cfg.chars_per_token},
                                   ensure_ascii=False, sort_keys=True))
    prefix = key + "_review_" + signature[:12]
    fresh = st.checkbox(tr("Собрать смысловой реестр заново"), key=prefix + "_fresh")
    upload = None
    if not fresh:
        upload = session_upload(tr("Локальный реестр mint_semantic_private.json"), type=["json"],
                                  key=prefix + "_registry")
    st.caption(tr("Если сохранился полный реестр V3, используйте его без повторного извлечения."))
    registry_key = "new" if fresh else (_digest(upload.getvalue().decode("utf-8", errors="replace"))
                                        if upload is not None else "")
    result_key = prefix + "_" + registry_key[:16]
    if st.button(tr("Проверить полноту и обоснованность требований"), key=prefix + "_run",
                 disabled=not fresh and upload is None):
        st.session_state.pop("full_review_result", None)
        with st.status(tr("Независимая сверка черновика"), expanded=True) as status:
            try:
                snapshot = None
                if upload is not None:
                    if upload.size > 64 * 1024 * 1024:
                        raise ValueError("Registry too large")
                    snapshot = json.loads(upload.getvalue())
                    if not isinstance(snapshot, dict):
                        raise ValueError("Registry object required")
                progress = render_progress(status)
                semantic = prepare_review_registry(cfg, prepared, snapshot, progress)
                review = review_full_context(cfg, prepared, roles, draft, semantic, progress, imported=imported)
                st.session_state["full_review_result"] = result_key, review, semantic
            except (DraftError, OSError, ValueError, TypeError, KeyError, RuntimeError):
                status.update(label=tr("Не удалось выполнить сверку. Проверьте оригиналы, реестр и настройки модели."),
                              state="error")
            else:
                status.update(label=tr("Сверка завершена") if review["technical_complete"]
                              else tr("Сверка неполная"), state="complete" if review["technical_complete"] else "error")
    saved = st.session_state.get("full_review_result")
    if not saved or saved[0] != result_key:
        return
    _, review, semantic = saved
    labels = _labels()
    if not review["technical_complete"]:
        st.warning(tr("Не по всем единицам получены корректные ответы. Непроверенные строки сохранены."))
    st.caption(tr("Даже полный технический проход не является подтверждением качества документа."))
    for direction, title in (("forward", tr("От оснований к черновику")),
                             ("reverse", tr("От черновика к основаниям"))):
        counts = review["counts"][direction]
        st.write(title + " · " + str(counts["technical"].get("received", 0)) + "/" + str(counts["total"]))
        st.text(" · ".join(labels[k] + ": " + str(v) for k, v in counts["judgements"].items()))
    st.caption(tr("Исходные блоки и выделенные положения пересекаются: их счётчики не являются числом уникальных требований."))
    for group, title in (("forward_blocks", tr("Исходные блоки")), ("forward_proposals", tr("Смысловые положения"))):
        counts = review["counts"][group]
        st.text(title + " · " + str(counts["technical"].get("received", 0)) + "/" + str(counts["total"]))
    direction = st.radio(tr("Направление сверки"), ["forward", "reverse"],
                         format_func=lambda x: tr("От оснований к черновику") if x == "forward"
                         else tr("От черновика к основаниям"), key=result_key + "_direction")
    rows = review[direction]
    subjects = review["source_items"] if direction == "forward" else review["draft_lines"]
    only_issues = st.checkbox(tr("Только замечания и неопределённости"), value=True, key=result_key + "_issues")
    clean = {"covered", "not_applicable"} if direction == "forward" else {"supported", "context"}
    kind = "all"
    if direction == "forward":
        kind_labels = {"all": tr("Все единицы сверки"), "original_block": tr("Исходные блоки"),
                       "semantic_proposal": tr("Смысловые положения")}
        kind = st.selectbox(tr("Единицы сверки"), list(kind_labels), format_func=kind_labels.get,
                            key=result_key + "_kind")
    ids = [rid for rid, row in rows.items() if (not only_issues or _status(row) not in clean)
           and (kind == "all" or subjects[rid]["kind"] == kind)]
    st.caption(tr("Найдено: {n} из {total}", n=len(ids), total=len(rows)))
    if ids:
        st.dataframe([{tr("Идентификатор"): rid, tr("Статус"): labels[_status(rows[rid])],
                       tr("Исходный текст"): subjects[rid]["text"],
                       tr("Обоснование"): rows[rid].get("reason", "")}
                      for rid in ids], hide_index=True, use_container_width=True)
        rid = st.selectbox(tr("Просмотр опор сверки"), ids, key=result_key + "_item_" + direction)
        row = rows[rid]
        st.text(subjects[rid]["text"])
        st.text(row.get("reason", ""))
        source_refs = list(dict.fromkeys(subjects[rid].get("source_refs", []) + row.get("source_refs", [])))
        for ref in source_refs:
            block = review["source_blocks"][ref]
            st.text(ref + " · " + block["source"] + " › " + block["section"])
            if block["header"]:
                st.text(block["header"])
            st.text(block["quote"])
        for ref in row.get("draft_refs", []):
            st.text(ref + " · " + review["draft_lines"][ref]["text"])
    st.caption(tr("Локальная выгрузка содержит исходные тексты. Не передавайте её за пределы контура."))
    st.download_button(tr("Скачать двустороннюю сверку"),
                       json.dumps(review, ensure_ascii=False, indent=2, allow_nan=False),
                       file_name="mint_full_review_private.json", mime="application/json", key=result_key + "_download")
    st.download_button(tr("Скачать локальный смысловой реестр"),
                       json.dumps(semantic, ensure_ascii=False, indent=2, allow_nan=False),
                       file_name="mint_semantic_private.json", mime="application/json", key=result_key + "_semantic")
