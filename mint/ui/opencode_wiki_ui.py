"""Experimental conversational Wiki UI; the corporate agent owns tool selection."""
from pathlib import Path

from ..mcp_diagnostics import local_revision

from .safe_markdown import safe_markdown
import streamlit as st

from ..i18n import get_lang, tr
from ..agent_diagnostics import summarize
from ..opencode_cli import CliError
from ..opencode_inventory import probe, reported_servers, status_marks
from ..opencode_wiki import inventory_context
from ..opencode_wiki import WikiJob, wiki_config_candidates, export_diagnostics
from ..prompts import default_text
from .prompt_library_ui import render_prompt_library, preferred_instruction, render_parts
from .agent_form_ui import clear_field, remember_fields, restore_field, text_field, confirm_workspace_reset
from .opencode_artifact_ui import discard_pending, prepare_delivery, show_artifact, show_pending_cleanup_warnings


def _show_candidates(candidates, unavailable):
    st.caption(tr("Найденные настройки MCP Вики (не подтверждение подключения)"))
    if not candidates:
        st.info(tr("В доступных файлах настроек не найдены явные пути MCP MINT."))
    for candidate in candidates:
        st.text(candidate.server + " → " + candidate.path)
        st.text(candidate.config)
        if candidate.missing_hash:
            st.warning(tr("В локальном манифесте {missing} из {total} документов без корректного хеша оригинала. Они недоступны для поиска и чтения через MCP MINT. Обновите индекс. Это проверка манифеста всей базы, а не активного подключения.",
                          missing=candidate.missing_hash, total=candidate.manifest_documents))
        if not candidate.enabled:
            st.caption(tr("В этом файле сервер отключён."))
    if unavailable:
        st.caption(tr("Часть настроек не удалось прочитать; проверка может быть неполной."))


def inventory_names():
    cached = st.session_state.get("oc_mcp_inventory")
    if cached and cached[0] == inventory_context()[0]:
        return tuple(name for name, _ in cached[1].rows)
    return ()


def _inventory(prefix):
    identity, cwd, env = inventory_context()
    cached = st.session_state.get("oc_mcp_inventory")
    action, indicator = st.columns([4, 1])
    refresh = action.button(tr("Обновить статус подключений"), key=prefix + "_mcp_refresh")
    if refresh or not cached or cached[0] != identity:
        with st.spinner(tr("Проверяю подключения OpenCode…")):
            cached = (identity, probe(cwd, env))
        st.session_state["oc_mcp_inventory"] = cached
    result = cached[1]
    summary, marks, stale = status_marks(result)
    indicator.text(summary)
    if stale and not result.unavailable:
        st.caption(tr("Снимок устарел. Обновите статус подключений."))
    st.caption(tr("По данным OpenCode на {time}", time=result.checked))
    if result.unavailable:
        st.info(tr("Статус MCP неизвестен. Проверьте opencode mcp list в рабочей папке OpenCode."))
    elif not result.rows:
        st.caption(tr("OpenCode не нашёл настроенных серверов MCP."))
    labels = {
        "connected": tr("Подключён"), "disconnected": tr("Нет подключения"),
        "not connected": tr("Нет подключения"), "disabled": tr("Отключён в настройках"),
        "failed": tr("Сбой подключения"), "error": tr("Сбой подключения"),
        "needs authentication": tr("Требуется авторизация"), "needs auth": tr("Требуется авторизация"),
        "connecting": tr("Идёт подключение"), "unknown": tr("Статус неизвестен"),
        "offline": tr("Нет подключения"), "enabled": tr("Включён в настройках"),
    }
    for mark, (name, status) in zip(marks, result.rows):
        st.text(f"{mark} {name} · {labels.get(status, status)}")
    if result.incomplete:
        st.caption(tr("Часть вывода OpenCode не распознана. Список может быть неполным."))


def _canonical(path):
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return Path(path)


def _base_name(path):
    return Path(path).name or str(path)


def configured_base_relation(mint_kb_path, candidates):
    """Compare paths only. Configuration does not establish effective use."""
    paths = {_canonical(c.path) for c in candidates if c.enabled}
    if mint_kb_path is None or not paths:
        return "unknown"
    if paths == {_canonical(mint_kb_path)}:
        return "same"
    if _canonical(mint_kb_path) not in paths:
        return "different"
    return "multiple"


def observed_base_relation(mint_kb_path, observations, revision):
    """Compare agent-reported fingerprints with the current local snapshot."""
    revisions = {o.revision for o in observations if o.revision}
    paths = {_canonical(p) for o in observations for p in o.matching_paths}
    if mint_kb_path is None or not revisions or not revision:
        return "unknown"
    if len(revisions) != 1 or len(paths) > 1:
        return "multiple"
    if revisions == {revision}:
        # Identical copies may share a fingerprint. Never claim a path or permissions.
        return "same"
    if paths and _canonical(mint_kb_path) not in paths and not any(
            o.revision and not o.matching_paths for o in observations):
        return "different"
    return "changed"


def show_configured_wiki(candidates, unavailable, *, mint_kb_path=None, prefix="oc"):
    """Current configuration and connectivity, separately from answer evidence."""
    paths = sorted({c.path for c in candidates if c.enabled})
    if mint_kb_path is not None:
        st.text(tr("База MINT: {path}", path=_base_name(mint_kb_path)))
    if paths:
        st.text(tr("Настроенные базы OpenCode (не подтверждение использования):")
                + " " + ", ".join(_base_name(path) for path in paths))
    else:
        st.info(tr("В доступных файлах настроек не найдены явные пути MCP MINT."))
    relation = configured_base_relation(mint_kb_path, candidates)
    if relation == "different":
        st.warning(tr("MINT и OpenCode настроены на разные базы Вики. Запрос будет выполнен в существующем профиле OpenCode."))
    elif relation == "multiple":
        st.warning(tr("В настройках OpenCode несколько баз Вики. Уточните нужный источник."))
    if any(c.missing_hash for c in candidates):
        st.warning(tr("В локальных настройках Вики есть база с документами без хеша. Подробности в диагностике."))
    with st.expander(tr("MCP-серверы OpenCode")):
        _inventory(prefix)
        if mint_kb_path is not None:
            st.caption(tr("База MINT: {path}", path=str(mint_kb_path)))
        _show_candidates(candidates, unavailable)
        st.caption(tr("Используется существующий профиль OpenCode и его MCP MINT. MINT не меняет модель, настройки или права и не подтверждает вызовы инструментов автоматически."))


def elapsed_label(snapshot):
    if snapshot.job_elapsed_ms is None:
        return ""
    seconds = snapshot.job_elapsed_ms // 1000
    return tr("Время: {time}", time=f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}")


def show_running_status(job, snapshot, *, cancel_key, sidebar=False):
    verifying = snapshot.status == "VERIFYING"
    label = tr("Локальная проверка источников и цитат") if verifying else tr("OpenCode выполняет запрос.")
    if elapsed_label(snapshot):
        label += " · " + elapsed_label(snapshot)
    if sidebar:
        st.caption(label)
    else:
        st.status(label, state="running", expanded=False)
    if st.button(tr("Отменить проверку") if verifying else tr("Отменить OpenCode"), key=cancel_key):
        job.cancel()


def show_agent_error(code):
    messages = {
        "CLI_NOT_FOUND": tr("OpenCode не найден. Проверьте установку и PATH."),
        "INVALID_WORK_DIRECTORY": tr("Папка проекта OpenCode недоступна. Проверьте MINT_OPENCODE_CWD."),
        "EXECUTION_NOT_APPROVED": tr("Проверьте, включён ли режим OpenCode и подтверждён ли профиль."),
        "CLI_START_FAILED": tr("Не удалось запустить OpenCode. Проверьте запуск из терминала."),
        "CLI_EXIT_FAILED": tr("OpenCode завершился с ошибкой. Проверьте профиль и доступность сервисов."),
        "SESSION_NOT_CONTINUABLE": tr("Продолжение этой сессии недоступно. Перед новым чатом проверьте завершение предыдущей задачи."),
        "ARTIFACT_WORKSPACE_UNAVAILABLE": tr("Не удалось подготовить временные файлы. Проверьте свободное место и права на временную папку. Повторите отправку."),
        "INCOMPLETE_STEP": tr("OpenCode не сообщил о полном завершении ответа. Проверьте диагностику."),
    }
    st.error(messages.get(code, tr("OpenCode: запрос не завершён ({code}).", code=code)))
    with st.expander(tr("Код ошибки")):
        st.text(code)


def _show_observations(snapshot):
    st.caption(tr("Какая Вики использована: события MCP"))
    _show_candidates(snapshot.candidates, snapshot.config_unavailable)
    if not snapshot.observations:
        st.info(tr("Вызовы MCP Вики пока не подтверждены событиями OpenCode."))
    matched = sorted({path for item in snapshot.observations for path in item.matching_paths})
    if matched:
        st.caption(tr("Базы, совпавшие с отпечатками результатов MCP:"))
        for path in matched:
            st.text(path)
    else:
        st.info(tr("Использованная база не подтверждена."))
    revisions = {item.revision for item in snapshot.observations if item.revision}
    if len(matched) > 1:
        st.warning(tr("Обнаружено несколько подходящих путей; проверьте события ниже."))
    if len(revisions) > 1:
        st.warning(tr("В ответах инструментов обнаружены разные снимки Вики."))
    for item in snapshot.observations:
        if item.evidence in ("execute_call", "execute_metadata_incomplete", "execute_truncated",
                             "execute_projected_read", "execute_unverified_search", "execute_rejected"):
            continue  # Summarized separately from the returned evidence above.
        st.text((item.tool or tr("Имя инструмента не сообщено")) + " · " +
                (item.state or tr("Статус не сообщён")))
        if item.operation:
            st.text(tr("Операция MCP:") + " " + item.operation)
        if item.evidence == "execute_result":
            st.caption(tr("Результат распознан внутри execute; прямой вызов MCP не подтверждён."))
        elif item.evidence == "execute_error":
            st.warning(tr("Внутри execute обнаружен признак ошибки инструмента; сервер не установлен."))
        elif item.evidence == "execute_incomplete_result":
            st.warning(tr("В журнале execute неполный или некорректный JSON; возможна обрезка результата. Операция и статус результата не установлены."))
        elif item.evidence == "execute_unknown":
            st.caption(tr("Формат результата execute не распознан: {kind}.", kind=item.output_kind))
            if item.output_schema:
                st.text(" · ".join(item.output_schema))
        if item.servers:
            st.text(tr("Имя сервера по настройкам:") + " " + ", ".join(item.servers))
        if item.result_status:
            st.text(tr("Статус результата:") + " " + item.result_status)
        if item.error_code:
            st.text(item.error_code)
        if item.timing_ms:
            st.caption(tr("Время по сообщённому результату MCP (мс, без времени OpenCode):"))
            st.text(" · ".join(f"{key}: {value}" for key, value in item.timing_ms))
        if item.cache_hit is not None:
            st.caption(tr("Преобразованный текст: из кэша") if item.cache_hit else tr("Преобразованный текст: без попадания в кэш"))
        if item.low_conf is True:
            st.warning(tr("Поиск сообщил низкую уверенность."))
        if item.full_document:
            st.caption(tr("Получена полная страница документа (от начала до конца)."))
        if item.revision:
            st.text("kb_revision: " + item.revision)
            if item.matching_paths:
                for path in item.matching_paths:
                    st.text(tr("Снимок совпал с локальной базой:") + " " + path)
            else:
                st.warning(tr("Снимок сообщён, но локальная база с таким отпечатком не найдена."))
        elif item.operation:
            st.caption(tr("База не подтверждена: отпечаток в результате не распознан."))
        if item.sources:
            st.caption(tr("Имена документов из результата инструмента (не проверка цитат)"))
            for source in item.sources:
                st.text(source.name + (" · SHA-256: " + source.sha256 if source.sha256 else ""))




def _answer_markdown(text):
    # Never initiate external image requests or interpret model-provided HTML.
    # Retain the untouched answer separately; Markdown links remain user-clickable.
    return safe_markdown(text)


def _show_answer(text):
    st.markdown(_answer_markdown(text), unsafe_allow_html=False)
    with st.expander(tr("Исходный текст ответа")):
        st.text(text)


def _show_progress(text):
    if text:
        with st.expander(tr("Ход работы OpenCode")):
            st.text(text)


def _show_verification(verification):
    with st.expander(tr("Локальная проверка источников и цитат")):
        st.caption(tr("Сверка только по одному совпавшему снимку и оригиналам с хешами из событий. Не проверяет смысл, разделы и полноту ответа; нераспознанные ссылки не проверены."))
        if verification.status != "checked":
            st.info(tr("Проверка недоступна или не завершена: {status}.", status=verification.status))
            return
        labels = {
            "not_indexed": tr("Нет имени в манифесте снимка"),
            "not_observed": tr("Нет однозначного хеша в событиях"),
            "unavailable": tr("Оригинал не подтверждён"),
            "verified": tr("Оригинал и хеш совпали"),
            "match": tr("Текст найден в оригинале"),
            "not_matched": tr("Точное совпадение не найдено"),
            "partial": tr("Фрагменты найдены по порядку. Проверьте пропуск вручную"),
            "unknown_source": tr("Источник не указан или неоднозначен"),
            "insufficient": tr("Недостаточно данных для сверки цитаты"),
            "revision_mismatch": tr("Указанная редакция не совпала с проверенными оригиналами"),
            "unchecked": tr("Не проверено"),
        }
        if not verification.sources and not verification.quotes:
            st.info(tr("Распознаваемых имён файлов и цитат нет."))
        for name, state in verification.sources:
            st.text(name + " — " + labels[state])
        for index, (name, quote, state) in enumerate(verification.quotes):
            details = [name] if name else []
            if index < len(verification.locations):
                revision, section = verification.locations[index]
                if revision:
                    details.append(tr("Редакция оригинала {rev}", rev=revision))
                if section:
                    details.append("§ " + section)
            st.text(" — ".join([*details, labels[state]]) + ": " + quote)


def _show_diagnostics(job, snapshot, summary):
    events, tools, unknown = summary.events, summary.tools, summary.unknown_events
    st.caption(tr("События: {events}; вызовы инструментов: {tools}; неизвестные события: {unknown}",
                  events=events, tools=tools, unknown=unknown))
    st.caption(tr("Прямые вызовы MCP, права инструментов и модель независимо не проверены."))
    names = reported_servers(snapshot.observations, snapshot.inventory_names)
    st.caption(tr("MCP по именам инструментов в этом запросе (включая ошибки)"))
    if names:
        st.text(", ".join(names))
    else:
        st.caption(tr("По событиям и списку серверов определить обращения не удалось."))
    unresolved = summary.unresolved_results
    errors = summary.observed_errors
    st.caption(tr("Событий execute с неясным составом результатов: {unknown}; обнаруженных ошибок результатов: {errors}.",
                  unknown=unresolved, errors=errors))
    if summary.incomplete_results:
        st.warning(tr("Неполных или некорректных JSON-результатов в журнале: {count}.",
                      count=summary.incomplete_results))
    if unresolved or summary.incomplete_results or summary.incomplete_metadata:
        st.caption(tr("Отсутствие обнаруженных ошибок не подтверждает успешность всех вызовов. Неполные результаты не используются для сверки источников."))
    for server, count, failures in summary.server_calls:
        st.text(tr("По префиксу {server}: вызовов {count}, статусов error {errors}.",
                   server=server, count=count, errors=failures))
    if summary.truncated_outputs:
        st.warning(tr("OpenCode сообщил об усечении вывода execute: {count}.",
                      count=summary.truncated_outputs))
    if summary.rejected:
        st.warning(tr("Отклонённых операций (rejected): {count}. Причина не проверена.",
                      count=summary.rejected))
    if summary.projected_reads:
        st.caption(tr("Текстов без данных для проверки полноты: {count}. Они не входят в число полных документов.",
                      count=summary.projected_reads))
    if summary.empty_searches:
        st.caption(tr("Результатов поиска со статусом no_matches и пустым items: {count}.",
                      count=summary.empty_searches))
    if summary.unverified_search_batches:
        st.warning(tr("Групп поиска без распознанного ответа MCP: {count}. Вывод мог быть преобразован. Пустая выдача не подтверждена.",
                      count=summary.unverified_search_batches))
    if summary.reported_calls:
        st.caption(tr("Вложенные обращения по метаданным OpenCode: {count}; статусы error: {errors}.",
                      count=sum(n for _, n in summary.reported_calls), errors=summary.reported_failures))
        for name, count in summary.reported_calls:
            st.text(f"{name}: {count}")
        st.caption(tr("Это отчёт OpenCode, а не независимая трассировка MCP. Не складывайте число вложенных обращений с внешними событиями."))
    if summary.incomplete_metadata:
        st.warning(tr("Метаданные вложенных вызовов неполны или не распознаны."))
    if summary.result_groups:
        st.caption(tr("Распознанные результаты (не сопоставлены с отдельными вызовами):"))
        for op, count, errors in summary.result_groups:
            st.text(tr("{operation}: результатов {count}, ошибок {errors}",
                       operation=op or tr("Операция не установлена"), count=count, errors=errors))
        st.caption(tr("Поисков с низкой уверенностью: {low} из {known} с сообщённой уверенностью; различных полностью полученных документов: {docs}.",
                      low=summary.low_conf_searches, known=summary.search_confidence_reported,
                      docs=summary.complete_documents))
    _show_observations(snapshot)
    st.caption("SHA-256: " + job.prompt_hash)

    if snapshot.result is not None:
        usage = snapshot.result.usage
        st.caption(tr("Вход: {input}; выход: {output}; рассуждения: {reasoning}; кэш чтение/запись: {read}/{write}; мс: {ms}",
                      input=usage.input, output=usage.output, reasoning=usage.reasoning,
                      read=usage.cache_read, write=usage.cache_write, ms=snapshot.result.elapsed_ms))


def _show_result_caveats(snapshot, summary, mint_kb_path):
    if elapsed_label(snapshot):
        st.caption(elapsed_label(snapshot))

    # Keep actionable caveats visible even when technical details are closed.
    matches = {p for o in snapshot.observations for p in o.matching_paths}
    revisions = {o.revision for o in snapshot.observations if o.revision}
    if not matches:
        if summary.events and not summary.tools and not summary.unknown_events and not snapshot.observations:
            st.caption(tr("В событиях OpenCode нет вызовов инструментов. Использование Вики не подтверждено."))
        else:
            st.info(tr("Использованная база не подтверждена."))
    elif len(matches) != 1 or len(revisions) != 1 or any(
            o.revision and not o.matching_paths for o in snapshot.observations):
        st.warning(tr("Снимки Вики неоднозначны; проверьте диагностику."))
    else:
        st.caption(tr("Снимок совпал с локальной базой:") + " " + _base_name(next(iter(matches))))
    if mint_kb_path is not None and revisions:
        relation = observed_base_relation(mint_kb_path, snapshot.observations, local_revision(mint_kb_path))
        if relation == "different":
            st.warning(tr("Отпечаток ответа OpenCode совпал с другой базой, чем текущая база MINT."))
        elif relation == "changed":
            st.warning(tr("Отпечаток ответа OpenCode отличается от текущего снимка MINT. Проверьте базу и её редакцию."))
        elif relation == "same":
            st.caption(tr("Отпечаток ответа OpenCode совпадает с текущим снимком MINT."))
    if (summary.observed_errors or summary.reported_failures or summary.rejected
            or summary.incomplete_results or summary.unresolved_results or summary.incomplete_metadata
            or summary.truncated_outputs or summary.unverified_search_batches
            or summary.projected_reads or summary.low_conf_searches or summary.unknown_events):
        st.warning(tr("Есть ошибки, неполные или неопределённые результаты инструментов. Подробности в диагностике."))
    if any(c.missing_hash for c in snapshot.candidates):
        st.warning(tr("В локальных настройках Вики есть база с документами без хеша. Подробности в диагностике."))
    if snapshot.status == "DONE" and (snapshot.verification.status != "checked"
            or any(state != "verified" for _, state in snapshot.verification.sources)
            or any(state != "match" for _, _, state in snapshot.verification.quotes)
            or not (snapshot.verification.sources or snapshot.verification.quotes)):
        st.info(tr("Локальная сверка источников или цитат неполна. Это не оценка правильности ответа."))


def _show(job, snapshot, *, prefix="oc_", display_artifact=True, mint_kb_path=None):
    summary = summarize(snapshot.counts, snapshot.observations)
    if snapshot.input_cleanup_ok is False:
        st.warning(tr("Не удалось удалить временную папку результата. Проверьте её локально:"))
        st.text(snapshot.input_cleanup_path)
    if snapshot.status in ("RUNNING", "VERIFYING"):
        show_running_status(job, snapshot, cancel_key=prefix + ("cancel_verify" if snapshot.status == "VERIFYING" else "cancel"))
        if snapshot.status == "RUNNING":
            # Text remains tentative until completion.
            _show_progress(snapshot.text)
    elif snapshot.status == "DONE":
        if snapshot.artifact is None or snapshot.artifact.status == "ready":
            st.success(tr("OpenCode завершил запрос."))
        else:
            st.warning(tr("OpenCode завершил запрос, но файл результата не принят."))
        _show_result_caveats(snapshot, summary, mint_kb_path)
        progress, answer, separated = snapshot.split_answer()
        if progress:
            with st.expander(tr("Ход работы OpenCode")):
                st.text(progress)
        if snapshot.steps and snapshot.text and not separated:
            st.caption(tr("Финальный шаг не отделён однозначно: показан весь текст."))
        if snapshot.artifact is None:
            _show_answer(answer)
        else:
            if display_artifact or snapshot.artifact.status != "ready":
                show_artifact(snapshot.artifact, prefix=prefix)
            elif snapshot.artifact.cleanup_ok is False:
                st.warning(tr("Не удалось удалить временную папку результата. Проверьте её локально:"))
                st.text(snapshot.artifact.cleanup_path)
            if answer:
                with st.expander(tr("Сообщение OpenCode")):
                    st.text(answer)
            st.caption(tr("Локальная сверка выполняется по извлечённому тексту файла результата, не по сообщению агента."))
        _show_verification(snapshot.verification)
    else:
        if snapshot.status == "CANCELLED":
            st.info(tr("Запрос отменён."))
        else:
            show_agent_error(snapshot.error)
        if snapshot.remote_state_unknown:
            st.warning(tr("Остановка фоновой задачи OpenCode не подтверждена. Проверьте её перед новым запросом."))
        _show_result_caveats(snapshot, summary, mint_kb_path)
        if snapshot.artifact is not None:
            show_artifact(snapshot.artifact, prefix=prefix)
        if snapshot.text:
            st.caption(tr("Неполный ответ"))
            st.text(snapshot.text)

    if snapshot.status in ("RUNNING", "VERIFYING"):
        return

    with st.expander(tr("Техническая диагностика OpenCode")):
        _show_diagnostics(job, snapshot, summary)
        st.caption(tr("Отчёт содержит только технические показатели без текстов, имён файлов и путей. Перед передачей проверьте правила контура."))
        interval = snapshot.wiki_mcp_interval
        if interval and interval["status"] == "collected":
            st.caption(tr("Wiki MCP: измеренных операций {count}, полностью выданных документов {docs}. Статистика интервала, принадлежность запросу не подтверждена.",
                          count=interval["completed"], docs=interval["distinct_documents_fully_returned"]))
    if interval and interval["status"] != "collected":
        st.warning(tr("Независимая диагностика Wiki MCP недоступна или не получила измерений."))
    data = export_diagnostics(snapshot)
    if data is not None:
        st.download_button(tr("Скачать отчёт диагностики"), data=data,
                           file_name="mint-diagnostics.json", mime="application/json",
                           key=prefix + "export_report")


def render_progress(job, *, prefix="oc_"):
    """Refresh only the current reply, without resubmitting either workspace."""
    @st.fragment(run_every=1)
    def progress():
        snapshot = job.snapshot()
        if snapshot.status not in ("RUNNING", "VERIFYING"):
            st.rerun()
            return
        with st.chat_message("assistant"):
            _show(job, snapshot, prefix=prefix)
    progress()


def render_opencode_wiki(*, mint_kb_path=None, snapshot=None):
    if st.session_state.pop("oc_capture_reset", False):
        st.session_state.pop("oc_capture", None)
        st.session_state.pop("oc_measure_wiki", None)
        st.session_state.pop("oc_export_confirm", None)
        clear_field("oc_wiki_question")
        st.session_state.pop("oc_artifact_kind", None)
    if mint_kb_path is None:
        st.subheader(tr("OpenCode — Консультант"))
    if st.session_state.get("oc_wiki_job") is None:
        st.caption(tr("OpenCode использует свой профиль MCP и может сохранять сессию. Работайте с разрешёнными источниками."))
    job = st.session_state.get("oc_wiki_job")
    current = snapshot if snapshot is not None else job.snapshot() if job is not None else None
    running = current is not None and current.status in ("RUNNING", "VERIFYING")
    show_pending_cleanup_warnings()
    archive = st.session_state.get("oc_artifact_history", {})
    for turn, (question, answer) in enumerate(st.session_state.get("oc_history", [])):
        with st.chat_message("user"):
            st.text(question)
        with st.chat_message("assistant"):
            if turn in archive:
                artifact, verification, report = archive[turn]
                show_artifact(artifact, prefix=f"oc_history_{turn}_")
                if answer:
                    with st.expander(tr("Сообщение OpenCode")):
                        st.text(answer)
                _show_verification(verification)
                if report is not None:
                    with st.expander(tr("Техническая диагностика OpenCode")):
                        st.download_button(tr("Скачать отчёт диагностики"), data=report,
                                           file_name=f"mint-diagnostics-{turn + 1}.json",
                                           mime="application/json", key=f"oc_history_{turn}_diagnostics")
            else:
                st.markdown(_answer_markdown(answer), unsafe_allow_html=False)
                record = st.session_state.get("oc_text_history", {}).get(turn)
                if record is not None:
                    verification, report = record
                    _show_verification(verification)
                    if report is not None:
                        with st.expander(tr("Техническая диагностика OpenCode")):
                            st.download_button(tr("Скачать отчёт диагностики"), data=report,
                                               file_name=f"mint-diagnostics-{turn + 1}.json",
                                               mime="application/json", key=f"oc_history_{turn}_diagnostics")
    if current is not None:
        with st.chat_message("user"):
            st.text(st.session_state.get("oc_current_question", ""))
    if running:
        render_progress(job)
        return

    if current is not None:
        with st.chat_message("assistant"):
            _show(job, current, mint_kb_path=mint_kb_path)
        if job.capture_available():
            with st.expander(tr("Исходные события инструментов"), expanded=False):
                st.warning(tr("События могут содержать документы, запросы и секреты. Экспортируйте только разрешённые синтетические данные; не отправляйте рабочие логи в GitHub."))
                if st.checkbox(tr("Подготовить локальную выгрузку исходных событий"), key="oc_export_confirm"):
                    data = job.captured_events()
                    if data is not None:
                        st.download_button(tr("Скачать события JSONL"), data=data,
                                           file_name="mint-tool-events.jsonl",
                                           mime="application/x-ndjson", key="oc_export_raw")
                if st.button(tr("Удалить собранные события"), key="oc_discard_raw"):
                    job.discard_capture()
                    st.rerun()
        st.caption(tr("Новый чат очищает диалог MINT, но не удаляет сессию из OpenCode. После изменения профиля или Вики начните новый чат."))
        def reset_chat():
            job.discard_capture()
            discard_pending()
            for state_key in ("oc_wiki_job", "oc_history", "oc_current_question", "oc_artifact_history", "oc_text_history"):
                st.session_state.pop(state_key, None)
            st.session_state["oc_capture_reset"] = True
        if confirm_workspace_reset(tr("Новый чат"), "oc_clear", reset_chat):
            return
        if not job.can_continue():
            st.warning(tr("Продолжение этой сессии недоступно. Перед новым чатом проверьте завершение предыдущей задачи."))
            return
        st.caption(tr("Следующий вопрос продолжит эту сессию OpenCode. Диагностика относится только к последнему запросу."))

    try:
        candidates, unavailable = wiki_config_candidates()
    except CliError as error:
        show_agent_error(error.code)
        return

    show_configured_wiki(candidates, unavailable, mint_kb_path=mint_kb_path)

    lang = get_lang()
    key = "oc_wiki_prompt_" + lang
    default = default_text("opencode_consultant_instruction", lang)
    restore_field(key, preferred_instruction(key, default))
    restore_field("oc_wiki_question", "")

    def reset():
        st.session_state[key] = default
        remember_fields(key)

    question_slot = st.container()
    if current is None:
        render_prompt_library("oc_library_" + lang, key, "oc_wiki_question", on_apply=remember_fields)
    render_parts("oc_parts_" + lang, key, "oc_wiki_question", remember_fields,
                 wiki=default_text("opencode_wiki_instruction", lang))
    st.button(tr("Восстановить инструкцию OpenCode"), key="oc_reset", on_click=reset)
    instruction = text_field(tr("Инструкция для OpenCode"), key, height=150)
    with st.expander(tr("Настройки OpenCode")):
        st.caption(tr("Только доверенный локальный однопользовательский режим. Вопрос передаётся через stdin, не через аргументы CLI. Соблюдайте корпоративные правила: OpenCode может хранить сессию."))
        measure = st.checkbox(tr("Измерить операции Wiki MCP в контролируемом интервале"), key="oc_measure_wiki")
        if measure:
            st.caption(tr("Только локальный Unix. Не запускайте параллельные задачи с этой установкой MCP. Измерения могут включать их обращения; данные остаются в памяти."))
        capture = st.checkbox(tr("Собрать исходные события инструментов для диагностики"), key="oc_capture")
        if capture:
            st.warning(tr("Сбор только для текущего запроса, в памяти. Используйте синтетическую Вики: данные не обезличиваются."))
    with question_slot:
        question = text_field(tr("Вопрос или задание") if current is None else tr("Уточнение"), "oc_wiki_question", height=150)
    prompt = instruction + "\n\n" + question if instruction else question
    delivery, workspace, delivery_ok = prepare_delivery()
    if delivery:
        prompt += "\n\n" + delivery
    with st.expander(tr("Точный текст запроса OpenCode")):
        st.text(prompt)
    approved = st.checkbox(tr("Подтверждаю профиль OpenCode и право доступа к нужным источникам."),
                           key="oc_approved")
    show_pending_cleanup_warnings()
    if st.button(tr("Создать файл OpenCode") if workspace is not None else tr("Спросить OpenCode"), key="oc_start", type="primary", disabled=not (approved and question.strip() and delivery_ok)):
        try:
            new_job = WikiJob(prompt, inventory_names=inventory_names(), approved=approved, capture_events=capture, measure_wiki=measure, previous=job,
                              **({"artifact_workspace": workspace} if workspace is not None else {}))
            # Job now owns the one-use folder, not the Streamlit form.
            st.session_state.pop("oc_pending_artifact", None)
            if job is not None:
                history = st.session_state.setdefault("oc_history", [])
                if current.artifact is not None:
                    st.session_state.setdefault("oc_artifact_history", {})[len(history)] = (
                        current.artifact, current.verification, export_diagnostics(current))
                else:
                    st.session_state.setdefault("oc_text_history", {})[len(history)] = (
                        current.verification, export_diagnostics(current))
                history.append(
                    (st.session_state["oc_current_question"], current.split_answer()[1]))
                job.discard_capture()
            st.session_state["oc_wiki_job"] = new_job
            st.session_state["oc_capture_reset"] = True
            st.session_state["oc_current_question"] = question
        except CliError as error:
            if error.code == "ARTIFACT_WORKSPACE_UNAVAILABLE":
                discard_pending()
                show_pending_cleanup_warnings()
            show_agent_error(error.code)
        else:
            st.rerun()
