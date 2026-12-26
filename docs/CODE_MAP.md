# MINT — карта кода

Проверенная основа: `79cc06f1779395eb0137b5f0b60d59778e42d50e`. Код — источник истины. Исторические подробности: [архив карты](CODE_MAP_HISTORY.md) (читать только нужные фрагменты; не считать актуальной спецификацией). Правила: [AGENTS](../AGENTS.md), [CONTRIBUTING](../CONTRIBUTING.md).

## Дерево

```
app.py                 # запуск Streamlit
mint/                  # ядро
  ui/                  # вкладки и состояние сеанса
  prompts/             # RU/EN промпты
  i18n/                # переводы
tests/                 # регрессии; run_all.py
eval/                  # оценочные материалы
docs/                  # документация и схемы
tools/                 # инженерные утилиты
release/               # манифест релиза
static/                # статические ресурсы
.github/workflows/     # CI
.streamlit/            # настройки интерфейса
.claude/               # настройки агента
```

## Маршруты задачи → код → тесты

Пути ядра относительно mint/, тесты относительно tests/. UI-модули лежат в mint/ui/.

| Задача | Маршрут | Проверки |
|---|---|---|
| Чат | ui/tab_chat.py → chat.py → search.py, citations.py | test_app.py, test_answer_evaluation.py |
| Консультант | ui/tab_consult.py → consult.py или ui/opencode_wiki_ui.py → opencode_wiki.py | test_consult.py, test_opencode_wiki.py |
| Общие формы агентов | ui/agent_form_ui.py → ui/opencode_wiki_ui.py, ui/opencode_audit_ui.py, ui/opencode_document_ui.py; память сеанса и выбор исполнителя | test_opencode_wiki.py, test_agent_documents.py, UI preview |
| Аудит | ui/tab_audit.py → audit.py, deep_checks.py, audit_store.py | test_audit_quality.py, test_deep_checks.py, test_audit_noise.py |
| Контроль исправлений | ui/tab_review.py → review.py | test_app.py |
| Word (по умолчанию полный контекст) | ui/tab_template_draft.py → ui/draft_full_context_ui.py → draft_full_context.py, draft_direct_experiment.py | test_draft_full_context.py, test_draft_direct_experiment.py |
| Word: справка, правки, экспорт | draft_reference_context.py, draft_full_edit.py, draft_full_review.py, draft_full_word.py | test_draft_reference_context.py, test_document_steps.py |
| Word V2 (альтернатива) | ui/draft_wizard_ui.py → draft_target_analysis.py, draft_registry.py, draft_target_review.py | test_draft_target_analysis.py, test_draft_target_review.py |
| Word прежний режим | template_draft.py, evidence.py, draft_traceability.py, document_edit.py | test_template_draft.py, test_draft_traceability.py, test_document_edit.py |
| Индекс | ui/sidebar.py → parsing.py, kb.py → search.py, bm25.py | test_embedding_compatibility.py, test_app.py |
| Промпты и переводы | prompts/, i18n/, ui/prompts_page.py | test_prompts.py, test_i18n.py |
| Граф/MCP | graph_*.py, project_graph*.py, mcp_*.py, wiki_mcp.py; соответствующие UI | искать tests/test_*graph*, tests/test_*mcp*; CI mcp-smoke.yml |
| Офлайн-пилот | START-HERE.md, docs/ru/PILOT.md, tools/offline_bundle.py, install.sh, run_mint.sh, update.sh | test_offline_bundle.py, offline-pilot.yml |
| UI и установка | ui/app.py, install.sh, install.bat | test_streamlit_smoke.py, test_real_install.py |

## Назначение модулей ядра

- **Основные сценарии:** `audit`, `audit_store`, `basis`, `cards`, `chat`, `citations`, `consult`, `deep_checks`, `evaluation`, `evidence`, `expert`, `expert_review`, `feedback`, `review`, `review_labels`. Назначения в том же порядке: Аудит и хранение результатов; основания; карточки; чат и ссылки; консультант; глубокие проверки; оценка; доказательства; эксперт и экспертная проверка; обратная связь; контроль исправлений и метки.
- **Поиск и инфраструктура:** `bm25`, `cache`, `config`, `devtools`, `glossary`, `kb`, `limits`, `logs`, `parallel`, `parsing`, `passages`, `pdfparse`, `search`, `sections`, `services`, `stemmer`, `text`, `version`. Назначения в том же порядке: BM25; кэш; настройки; диагностика; словарь; индекс и оригиналы; лимиты; журналы; параллелизм; парсинг; контекст; PDF; поиск; разделы; HTTP к моделям; стемминг; текст; версия.
- **Документы:** `document_context`, `document_edit`, `document_quality_benchmark`, `document_window`, `template_draft`, `requirement_scope`. Назначения в том же порядке: Целевой контекст; правки; бенчмарк; окно документа; прежний генератор; применимость.
- **Word: полный контекст:** `draft_full_context`, `draft_direct_experiment`, `draft_full_edit`, `draft_full_review`, `draft_full_word`, `draft_reference_context`, `draft_graph_context`. Назначения в том же порядке: Полные основания; прямой эксперимент A2; диалог и патчи; валидация; сборка Word; справочный RAG; графовый контекст.
- **Word: реестры и эксперименты:** `draft_atomic`, `draft_change_analysis`, `draft_checkpoint`, `draft_derivation`, `draft_dossiers`, `draft_function_analysis`, `draft_pilot_report`, `draft_progress`, `draft_references`, `draft_registry`, `draft_registry_workbook`, `draft_review`, `draft_section_pilot`, `draft_semantic`, `draft_target_analysis`, `draft_target_review`, `draft_traceability`, `draft_v3_functions`, `draft_v3_section`, `draft_word_references`, `draft_working_rows`. Назначения в том же порядке: Атомарные записи; анализ изменений; контрольные точки; вывод требований; досье; функции; отчёт; прогресс; ссылки; реестр; Excel; экспертный разбор; пилот раздела; семантика; целевой анализ; согласование; трассировка; функции V3; разделы V3; ссылки Word; рабочие строки.
- **Граф и MCP:** `graph_catalog`, `graph_experiments`, `graph_records`, `graph_retrieval`, `graph_view`, `mcp_client`, `mcp_operator`, `neo4j_graph_store`, `project_graph`, `project_graph_store`, `wiki_mcp`. Назначения в том же порядке: Каталог; эксперименты; записи; поиск; представление; клиент MCP; оператор MCP; Neo4j; проектный граф; хранилище графа; Вики MCP.

UI: app — маршрутизация; tab_* — пользовательские сценарии; draft_*_ui — интерфейс одноимённого ядра; draft_wizard_state — переходы и сброс; draft_review_view — области согласования; document_edit_chat — правки старого Word; graph_*_ui, project_graph_ui, mcp_operator_ui — граф и MCP; common, theme — общие элементы и оформление; sidebar — база и настройки; audit_review — разбор аудита; cards_page — карточки; feedback — обратная связь; prompts_page — промпты; quality — диагностика.

## OpenCode (эксперимент)

21.4.71: общий confirm_workspace_reset в ui/agent_form_ui.py защищает результаты трёх рабочих пространств OpenCode от случайного сброса; отмена сохраняет сеанс и редакции, подтверждение очищает только соответствующий раздел. ui/opencode_artifact_ui.py сообщает категории ошибок подготовки файлов без исходных путей; ui/opencode_wiki_ui.py отличает отсутствие зарегистрированных вызовов инструментов от неопределённой диагностики. Тесты test_agent_documents.py, test_agent_artifact.py, test_opencode_wiki.py.

PR139: ui/tab_template_draft.py → ui/opencode_document_ui.py → agent_documents.py, WikiJob, agent_artifact.py. Отдельный исполнитель в «Документах», нативные генераторы сохранены. Два поля передаются дословно, затем видимые технические контракты. Обязательное задание, необязательные оригинальные файлы шаблона/оснований; путь фиксированной копии и роль в JSON-приложении; копии записываются только при отправке и удаляются по возможности. Повторно передаётся именно текущая версия Word и исходные приложения; в чат-запросе нет обязательного файла результата. PR143: проверенный результат автоматически становится текущей версией, откат восстанавливает точные байты любой версии; история только в памяти. Продолжение по ID передаёт инструкцию действия и исходное задание отдельным приложением, без повтора базовой инструкции; явный рестарт возвращает базовую инструкцию. Редактируемые инструкции действий и явный контракт результата. Общая локальная библиотека двухчастных промптов для OpenCode в Консультанте, Аудите (инструкция и критерии) и Документах: prompt_library.py → ui/prompt_library_ui.py; явно сохраняемые JSON в домашней папке, импорт в поля без отправки, экспорт/удаление. Не меняет prompts.yaml или конфигурацию. Тесты test_agent_documents.py, test_agent_artifact.py, test_opencode_wiki.py и Chromium. Смысл, оформление и права корпоративного агента требуют испытаний.

21.4.65. prompt_library → ui/prompt_library_ui: раздельные JSON/TXT/MD и умолчания ~/.mint/prompt-library/defaults по языку и разделу. opencode_inventory → три рабочих пространства и check_install.py --opencode. source_verification → agent_diagnostics: статусы цитат, наружу только счётчики. ui/project_graph_ui → project_graph_store → wiki_mcp: явный --graph-signature открывает graph_search и graph_links для сохранённого снимка в пределах списка разрешённых оригиналов. Тесты test_opencode_wiki, test_check_install, test_wiki_mcp и test_graph_catalog_ui.

PR144: ui/opencode_document_ui.py — единая переписка, привязка карточки Word к конкретному ходу, текущая версия и история, отдельный экран предпросмотра и возврат без запроса. ui/opencode_artifact_ui.py → docx_preview.py строит структурированный HTML только из проверенных байтов (экранирование текста, без загрузки ресурсов), предупреждает об отличиях от Word, сохраняет полный извлечённый текст и скачивание оригинала. Тесты test_agent_artifact.py и test_agent_documents.py.

PR142: opencode_inventory.py → ui/opencode_wiki_ui.py (Консультант, Аудит и Документы). Снимок mcp list хранится в сеансе, имена для сравнения с событиями фиксируются при отправке. Отдельная инструкция opencode_document_instruction. Проверки test_opencode_wiki.py и test_agent_documents.py.

PR135: `offline-pilot.yml` формирует опциональный архив штатного MINT с Wheels ядра и проверенным MCP SDK для Linux x86_64 CPython 3.11; проверяет установку без сети на Debian 12, реальный локальный stdio MCP и Wiki smoke. `tools/offline_bundle.py` проверяет хеши и точный список пакетов; `install.sh` проверяет явно выбранный комплект и устанавливает совместно фиксированные пакеты, `update.sh` проверяет комплект до замены кода, `check_install.py --local-only` отделяет установку от запросов к шлюзу и запуска страницы. Проверки: test_offline_bundle.py, test_check_install.py, test_update.py, test_real_install.py. Не меняет основной lock, настройки OpenCode или Wiki; Astra проверяется отдельно. Повторный аудит: корневая метка MINT-OFFLINE-PILOT сохраняет обязательность проверки при потере метаданных; исправная .venv определяет Python для обновления и установки; CI дополнительно проверяет реальную установку 21.4.54 и обновление ZIP без сети с сохранением настроек, окружения и данных.

PR138: ui/opencode_wiki_ui.py → ui/opencode_artifact_ui.py → WikiJob → agent_artifact.py. В Консультанте текст/Markdown; общий механизм также поддерживает DOCX для Документов, отдельный фиксированный файл в уникальной временной папке, штатный cwd и профиль. Без чтения произвольных путей из ответа; проверка обычного файла/идентичности, структуры DOCX без распаковки на диск, неизменяемая копия байтов, текстовый предпросмотр и сверка источников по извлечённому тексту. Удаление рабочей папки с отчётом о сбое, сохранение копий в истории сеанса. Папка не является песочницей; не доказаны безопасность и смысловая полнота. Тесты test_agent_artifact.py, test_opencode_cli.py.

PR137: ui/tab_audit.py → ui/opencode_audit_ui.py → WikiJob. Отдельная сессия аудита, полный извлечённый текст при первом запросе, уточнения по ID, тесты test_opencode_wiki.py.

PR136: ui/app.py выбирает один экран через mint_page. ui/tab_consult.py объединяет чат Вики, анализ и опциональный OpenCode. Вне Консультанта активное задание OpenCode доступно через статус и отмену в меню. ui/common.py сохраняет выбор файлов в сеансе. ui/sidebar.py вычисляет конфигурацию и без отрисовки настроек. Переходы проверяют test_streamlit_smoke.py и tools/ui_preview/run_preview.py.

PR134: ui/app.py больше не создаёт отдельную вкладку OpenCode; ui/tab_consult.py выбирает исполнителя MINT по умолчанию или OpenCode при явном opt-in MINT_OPENCODE_UI. Переиспользует render_opencode_wiki и его состояние, не смешивая consult_messages с oc_history. Переключение заблокировано во время исполнения/сверки; после завершения сохраняются оба диалога, без автоматического fallback. База MINT и найденные пути MCP показаны отдельно; выбор исполнителя не меняет профиль или базу OpenCode, фактическое совпадение снимка проверяется только по событиям. Регрессии test_consult.py, test_opencode_wiki.py (AppTest).

PR133: agent_backend.run принимает необязательный session_id; opencode_cli передаёт --session только для проверенного идентификатора OpenCode вместо --archived, коррелирует поток с запрошенной сессией с первого события. WikiJob разрешает один следующий ход только после DONE в том же рабочем каталоге и при неизменных селекторах окружения агента. UI хранит завершённые пары вопрос–ответ в памяти Streamlit, диагностику — для последнего хода; новый чат очищает локальное состояние, не удаляя серверную сессию. Содержимое сессии восстанавливает OpenCode, не MINT; совпадение ID не доказывает сохранность истории. Тесты test_opencode_cli.py, test_opencode_wiki.py.

PR132: wiki_metrics — локальный коллектор Unix, запускаемый по явной опции WikiJob только на время исполнения агента; wiki_mcp.safe_call сообщает разрешённые агрегаты через локальный сокет, покрытие страниц объединяется по временным ключам. opencode_wiki.export_diagnostics (schema 2) отделяет измерения интервала от событий OpenCode и не приписывает их запросу. test_wiki_mcp.py, test_opencode_wiki.py.

PR131: agent_diagnostics.diagnostic_report и verification_report агрегируют только разрешённые числовые показатели и категории, opencode_wiki.export_diagnostics формирует версионированный JSON после завершения/ошибки/отмены. UI сворачивает детали, оставляет ответ и предупреждения, предлагает отдельную выгрузку без произвольных строк. Регрессии: test_opencode_wiki.py.

PR130: wiki_mcp.WikiAccess хранит LRU преобразованного Markdown только в памяти экземпляра с бюджетом 64 МиБ текста; каждое чтение повторно проверяет оригинал и редакцию. Отдельные timing_ms измеряют чтение/хеширование, преобразование, снимок и поиск, total_ms на границе MCP. local_wiki_snapshot → WikiCandidate → UI предупреждает о пропущенных хешах всего локального манифеста; результаты инструментов содержат счётчик в выбранной области. Регрессии: test_wiki_mcp.py, test_opencode_wiki.py.

PR129: wiki_mcp.create_wiki_server уточняет описания выдачи (items[].indexed_context, documents[], text). mcp_diagnostics распаковывает строгие fulfilled/value и отделяет rejected. opencode_trace → agent_diagnostics → ui/opencode_wiki_ui разделяют усечение, неполные сведения о чтении, неподтверждённую выдачу и no_matches. Префикс инструмента не удостоверяет сервер. Регрессии: test_wiki_mcp.py и test_opencode_wiki.py.

PR128: `opencode_trace.py` дополнительно распознаёт наблюдавшийся формат `null + Logs:` с метаданными вызовов и отдельными именованными однострочными JSON-результатами. Неполный/некорректный JSON отмечается отдельно от неизвестного состава результатов и ошибок; поля из него не извлекаются, подписи и порядок не связывают результат с вызовом. `agent_diagnostics.py` считает такие наблюдения и число поисков с сообщённой уверенностью; UI предупреждает, что ноль выявленных ошибок не подтверждает успех всех вызовов. Регрессии в test_opencode_wiki.py; реальные журналы проверяются локально и не публикуются.

PR127: адаптер OpenCode отдельно читает `state.metadata.metadata.toolCalls` и строго распознаваемые значения именованного объекта `state.output`; дублирующий metadata.content не используется. Не сопоставляет по порядку и не приписывает безымянные ошибки серверу. Общая сводка разделяет внешние события, вложенные имена вызовов, статусы, результаты, низкую уверенность поиска, полные одностраничные чтения и неполные метаданные; результаты с отпечатками и хешами поступают в существующую локальную сверку. Неизвестный формат не считается доказательством отсутствия вызовов. Регрессии в test_opencode_wiki.py; частный журнал не входит в репозиторий.

PR126: `agent_diagnostics.py` — общий формат наблюдений и сводка; `mcp_diagnostics.py` — парсер результатов Wiki MCP и отпечаток снимка; `opencode_trace.py` — адаптер корпоративного/обычного OpenCode, конфигурация и обёртка execute. `source_verification.py` — независимая сверка оригиналов по хешу в одном снимке, точные имена файлов, заголовки и идентификаторы с редакцией из наблюдавшихся search/read-источников; `opencode_verify.py` — совместимые импорты. Неоднозначность не считается подтверждением. Опциональный захват коррелированных исходных tool_use JSONL через on_raw_tool, отдельно от общего отчёта; только по согласию, в памяти одной WikiJob, экспорт и удаление явным действием, сброс согласия на следующий запрос. Исходные события не обезличены; не публиковать рабочие логи. UI не меняет параметры исполнения. Тесты test_opencode_wiki.py и test_opencode_cli.py.

После PR124: `opencode_trace` выделяет структурированные признаки ошибок внутри execute без вывода сырых данных; UI отдельно показывает нераспознанные результаты и ошибки, нативный индикатор выполнения. `opencode_verify` — локальная постпроверка окончательного ответа, только при однозначном совпадении одного снимка; проверяет явные имена в манифесте, читает только оригиналы с однозначным хешем из событий через существующий WikiAccess, сопоставляет распознанные дословные цитаты с указанным источником. Нераспознанные ссылки, смысл и разделы не проверяются. Отмена сверки не отменяет уже полученный ответ; нет повторных LLM-вызовов, изменения промпта или MCP/RAG. Регрессии в test_opencode_wiki.py.

PR124: транспорт stdin/stdout и полный AgentResult.text без изменений; optional on_step передаёт границы шага и число инструментов в WikiJob. Последовательность завершающих stop-шагов без инструментов отображается как итог, предыдущий текст — ход работы; при неоднозначности весь текст сохраняется. Markdown в UI без сырого HTML и автоматических внешних картинок, исходный текст доступен. Для execute распознаются только структурированные результаты с сигнатурами существующего wiki_mcp; неизвестный формат помечается, показана только обезличенная форма полей. Совпадение отпечатка — наблюдение результата, не подтверждение прямого вызова MCP. Тесты: test_opencode_wiki.py.

`mint/opencode_trace.py` — только чтение узнаваемых локальных настроек и отпечатков снимков по формуле wiki_mcp, без изменения профиля или базы; метаданные из коррелированных tool_use событий CLI через WikiJob отображаются в ui/opencode_wiki_ui.py отдельно от кандидатов конфигурации. Отсутствие результата, неизвестный формат или неоднозначное совпадение не подтверждают подключение. Регрессии в test_opencode_wiki.py.

PR122: опциональная вкладка через MINT_OPENCODE_UI и операторский MINT_OPENCODE_CWD: ui/app.py → ui/opencode_wiki_ui.py → opencode_wiki.py → opencode_cli.py. OpenCode сам выбирает существующие инструменты wiki_mcp из корпоративного профиля; модель, RAG и MCP не меняются. Сеансовая фоновая задача, поток текста, ручная отмена, полное замещение инструкции, хеш точного промпта. Произвольный разрешённый корпоративными правилами текст передаётся в UTF-8 по stdin, без argv и временных файлов; переменные из .env самого MINT не наследуются CLI. Тесты: test_opencode_wiki.py и test_opencode_cli.py.

`mint/agent_backend.py` — минимальный контракт результата и расхода (таймаут необязателен); `mint/opencode_cli.py` — экспериментальный opt-in CLI через штатную конфигурацию без лимитов объёма, строки, числа событий и шагов, с потоковым чтением, корреляцией, суммой заявленного расхода, ручной отменой (без гарантии остановки фоновой задачи). Запрос передаётся через stdin параллельно чтению stdout без лимита длины; при ошибке записи нет повтора или перехода на argv. Это не изоляция процессов: OpenCode может сохранять сессии. `tools/opencode_smoke.py --cli-pilot` — отдельный публичный синтетический запрос OK и проверка результата; обезличенный отчёт хранит последние 64 записи и общие счётчики, не прерывая агент; замеченные неизвестные события и инструменты делают пилот неподтверждённым. `tests/test_opencode_cli.py` — длинные и многошаговые синтетические потоки, отмена, отчёты; HTTP V1 независим.

`tools/opencode_smoke.py` и `tools/opencode_smoke/` — диагностика уже запущенного корпоративного OpenCode без установки, изменения настроек и вызовов LLM/MCP. `.github/workflows/opencode-smoke-kit.yml` собирает универсальный комплект исходников (Linux SH и Windows BAT) и проверяет имитации на обеих ОС. `discover_public_health()` — один GET health на явно указанном loopback без пароля; `discover_version()` сохраняет парольную авторизацию. CLI --version/--help только при Linux-изоляции bwrap/seccomp, иначе пропуск; отчёт схемы 3 без сырых ответов. Регрессии в `tests/test_opencode_client.py`; V1 — кандидат на совместимость.

`mint/opencode_client.py` — опциональная проверка V1 health и точной версии; `tests/test_opencode_client.py`; [настройка](OPENCODE.md). Экспериментальное создание сессий, статус и отмена; экспериментальная асинхронная отправка и чтение сообщений за отдельным флагом; один запрос на сессию, корреляция завершённого текстового ответа; run_text — ожидание с таймаутом, отмена и удаление сессии; проверка шлюза, запрет инструментов и контроль заявленного расхода токенов; не для эксплуатации.

## Данные и ограничения

- KB_DIR: sources/ (оригиналы), parent_store.json, child_index.faiss, child_metadata.pkl, bm25_index.pkl, manifest.json. Несовместимые эмбеддинги не смешивать; BM25 доступен отдельно.
- LOG_DIR: локальные журналы, аудиты, контрольные точки и разборы; не публиковать. .env и config.yaml локальные; публичны только безопасные примеры.
- services.py — общий OpenAI-совместимый шлюз. Ядро не зависит от Streamlit UI. Справочные материалы не подменяют основания. Формальная проверка ссылок не доказывает смысловую правильность.
- Перед релизом вручную сверять карту и схемы; tools/diagrams/README.md, tests/test_diagrams.py, tools/diagrams/check_release.py. Синхронизировать release/manifest.json и mint/version.py. Офлайн-тесты не доказывают качество реальной модели.
- При изменении структуры обновить инвентарь ниже командой python tools/check_code_map.py --write и смысловые описания вручную. CI проверяет инвентарь, не смысл.

## Инвентарь путей (генерируется; не редактировать вручную)

<!-- inventory:start -->
- .github/workflows/agent-ui-regression.yml
- .github/workflows/code-map.yml
- .github/workflows/docx-parity.yml
- .github/workflows/install.yml
- .github/workflows/mcp-smoke.yml
- .github/workflows/neo4j-local-install.yml
- .github/workflows/neo4j-smoke.yml
- .github/workflows/offline-pilot.yml
- .github/workflows/opencode-smoke-kit.yml
- .github/workflows/optional-graph-lab.yml
- .github/workflows/publish-release.yml
- .github/workflows/tests.yml
- .github/workflows/ui-preview.yml
- app.py
- check_install.py
- eval_search.py
- kb_stats.py
- mint/__init__.py
- mint/agent_artifact.py
- mint/agent_backend.py
- mint/agent_diagnostics.py
- mint/agent_documents.py
- mint/audit.py
- mint/audit_store.py
- mint/basis.py
- mint/bm25.py
- mint/cache.py
- mint/cards.py
- mint/chat.py
- mint/citations.py
- mint/config.py
- mint/consult.py
- mint/deep_checks.py
- mint/devtools.py
- mint/document_context.py
- mint/document_edit.py
- mint/document_quality_benchmark.py
- mint/document_window.py
- mint/docx_preview.py
- mint/draft_atomic.py
- mint/draft_change_analysis.py
- mint/draft_checkpoint.py
- mint/draft_derivation.py
- mint/draft_direct_experiment.py
- mint/draft_dossiers.py
- mint/draft_full_context.py
- mint/draft_full_edit.py
- mint/draft_full_review.py
- mint/draft_full_word.py
- mint/draft_function_analysis.py
- mint/draft_graph_context.py
- mint/draft_pilot_report.py
- mint/draft_progress.py
- mint/draft_reference_context.py
- mint/draft_references.py
- mint/draft_registry.py
- mint/draft_registry_workbook.py
- mint/draft_review.py
- mint/draft_section_pilot.py
- mint/draft_semantic.py
- mint/draft_target_analysis.py
- mint/draft_target_review.py
- mint/draft_traceability.py
- mint/draft_v3_functions.py
- mint/draft_v3_section.py
- mint/draft_word_references.py
- mint/draft_working_rows.py
- mint/evaluation.py
- mint/evidence.py
- mint/expert.py
- mint/expert_review.py
- mint/feedback.py
- mint/glossary.py
- mint/graph_catalog.py
- mint/graph_experiments.py
- mint/graph_records.py
- mint/graph_retrieval.py
- mint/graph_view.py
- mint/i18n/__init__.py
- mint/i18n/en.py
- mint/kb.py
- mint/limits.py
- mint/logs.py
- mint/mcp_client.py
- mint/mcp_diagnostics.py
- mint/mcp_operator.py
- mint/model_network.py
- mint/neo4j_graph_store.py
- mint/opencode_cli.py
- mint/opencode_client.py
- mint/opencode_inventory.py
- mint/opencode_trace.py
- mint/opencode_verify.py
- mint/opencode_wiki.py
- mint/parallel.py
- mint/parsing.py
- mint/passages.py
- mint/pdfparse.py
- mint/project_graph.py
- mint/project_graph_store.py
- mint/prompt_library.py
- mint/prompts/__init__.py
- mint/requirement_scope.py
- mint/review.py
- mint/review_labels.py
- mint/search.py
- mint/sections.py
- mint/services.py
- mint/source_verification.py
- mint/stemmer.py
- mint/template_draft.py
- mint/text.py
- mint/ui/__init__.py
- mint/ui/agent_form_ui.py
- mint/ui/app.py
- mint/ui/audit_review.py
- mint/ui/cards_page.py
- mint/ui/common.py
- mint/ui/document_edit_chat.py
- mint/ui/draft_atomic_ui.py
- mint/ui/draft_change_analysis_ui.py
- mint/ui/draft_context_ui.py
- mint/ui/draft_full_context_ui.py
- mint/ui/draft_full_edit_ui.py
- mint/ui/draft_full_review_ui.py
- mint/ui/draft_full_word_ui.py
- mint/ui/draft_graph_context_ui.py
- mint/ui/draft_pilot_report_ui.py
- mint/ui/draft_progress_ui.py
- mint/ui/draft_reference_context_ui.py
- mint/ui/draft_review_ui.py
- mint/ui/draft_review_view.py
- mint/ui/draft_target_ui.py
- mint/ui/draft_traceability_ui.py
- mint/ui/draft_v3_flow_ui.py
- mint/ui/draft_wizard_state.py
- mint/ui/draft_wizard_ui.py
- mint/ui/draft_working_rows_ui.py
- mint/ui/feedback.py
- mint/ui/graph_catalog_ui.py
- mint/ui/graph_experiments_ui.py
- mint/ui/graph_operator_ui.py
- mint/ui/graph_search_ui.py
- mint/ui/local_data.py
- mint/ui/mcp_operator_ui.py
- mint/ui/opencode_artifact_ui.py
- mint/ui/opencode_audit_ui.py
- mint/ui/opencode_document_ui.py
- mint/ui/opencode_wiki_ui.py
- mint/ui/project_graph_ui.py
- mint/ui/prompt_library_ui.py
- mint/ui/prompts_page.py
- mint/ui/quality.py
- mint/ui/readiness.py
- mint/ui/safe_markdown.py
- mint/ui/sidebar.py
- mint/ui/tab_audit.py
- mint/ui/tab_chat.py
- mint/ui/tab_consult.py
- mint/ui/tab_review.py
- mint/ui/tab_template_draft.py
- mint/ui/theme.py
- mint/ui/wiki_transfer_ui.py
- mint/version.py
- mint/wiki_mcp.py
- mint/wiki_metrics.py
- mint/wiki_transfer.py
<!-- inventory:end -->

21.4.66. Общие индикаторы и предупреждения OpenCode: ui/opencode_wiki_ui.py (сравнение путей настроек и отдельно отпечатков результатов, время, отмена, история диагностики), opencode_wiki.py (время до завершения); вызовы из Консультанта, Аудита, Документов и бокового меню. Проверки test_opencode_wiki.py и tools/ui_preview/run_preview.py.

21.4.67. Безопасный вывод Markdown и проверка сети браузера. tests/test_pilot_security.py и отдельный запуск test_offline_bundle.py.

21.4.68. Журнал MINT без текста по умолчанию, явное сохранение штатного аудита. ui/local_data.py показывает объём данных.

21.4.69. Перенос доверенной Вики с проверкой SHA-256 и профиля в отдельную папку. wiki_transfer.py, ui/wiki_transfer_ui.py, test_wiki_transfer.py.

21.4.70. Настройки готовности, опциональная политика адресов API. model_network.py, ui/readiness.py, test_model_network.py.

21.4.72. Основное поле задачи выше вспомогательных настроек, диагностика в одном блоке, без повторной кнопки текущего Word. ui/opencode_document_ui.py, ui/opencode_wiki_ui.py; test_agent_documents.py, UI preview.

21.4.73. update.sh: приватная резервная копия изменяемых путей перед обновлением, восстановление при ошибке копирования или установки; явный список файлов дистрибутива (пополнять при изменении состава), безопасная распаковка, проверка ссылок до замены, защита локального профиля и секретов; test_update.py.

21.4.74. Офлайн CI: реальное повторное обновление актуальным updater, проверка локальных настроек, ссылок и восстановления .venv при сбое, живой MCP; offline-pilot.yml. Браузерная регрессия трёх форм агента RU/EN: agent-ui-regression.yml, tools/ui_preview/run_preview.py --agent-only. Чек-лист приёмки и обратной связи: START-HERE.md, docs/{ru/,}PILOT.md.
