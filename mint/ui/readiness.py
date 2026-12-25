"""Read existing diagnostics first. Never submit a model prompt or start an agent implicitly."""
import os
from pathlib import Path
import streamlit as st

from ..i18n import tr
from ..model_network import origin, permitted
from ..mcp_diagnostics import local_wiki_snapshot
from ..opencode_wiki import wiki_ui_enabled, inventory_context, wiki_config_candidates
from ..opencode_cli import CliError, cli_executable
from .opencode_wiki_ui import show_configured_wiki, show_agent_error


def render_readiness(cfg, server):
    with st.expander(tr("Проверка готовности MINT")):
        st.caption(tr("Показаны настройки и уже полученные сведения. Адрес сервиса не подтверждает доступность модели."))
        for name, url, model in (("LLM", cfg.llm_base, cfg.llm_model),
                                 ("Embeddings", cfg.embed_url, cfg.embed_model),
                                 ("Reranker", cfg.rerank_url, cfg.rerank_model)):
            if name == "Reranker" and not url:
                st.text(tr("Реранкер отключён"))
                continue
            address = origin(url)
            if not address or not permitted(url):
                st.warning(tr("{service} — проверьте адрес или MINT_MODEL_ORIGINS.", service=name))
                continue
            st.text(f"{name} · {address} · {model or '—'}")
            if address.startswith("http://"):
                st.warning(tr("{service} использует HTTP без TLS.", service=name))
        if cfg.tls_verify is False:
            st.error(tr("Проверка сертификатов отключена. Проверьте SSL_INSECURE."))
        elif cfg.ca_bundle and not Path(cfg.ca_bundle).is_file():
            st.info(tr("Файл CA недоступен. Используется стандартная проверка TLS."))
        else:
            st.text(tr("Проверка сертификатов включена"))
        proxies = sorted(k for k in os.environ if k.lower() in ("http_proxy", "https_proxy", "all_proxy") and os.environ[k])
        if proxies:
            st.caption(tr("Переменные прокси в окружении — {names}. Маршрут зависит от NO_PROXY.", names=", ".join(proxies)))
        if os.environ.get("MINT_MODEL_ORIGINS"):
            st.caption(tr("Для API моделей включён список разрешённых адресов. Переходы по редиректам отключены."))
        else:
            st.caption(tr("Список разрешённых адресов API не задан. Возможны HTTP-перенаправления."))
        if cfg.llm_model and cfg.llm_model in server.get("llm_models", ()):
            st.text(tr("Модель указана в полученном списке шлюза"))
        else:
            st.info(tr("Модель не подтверждена списком шлюза. Список может быть недоступен."))
        _, total, missing = local_wiki_snapshot(cfg.kb_path)
        st.text(str(cfg.kb_path))
        if total is None:
            st.info(tr("Не удалось прочитать манифест Вики. Проверьте путь или создайте базу."))
        else:
            st.text(tr("По манифесту документов {total}, без хеша {missing}.", total=total, missing=missing))
            if missing:
                st.warning(tr("Проверьте оригиналы и обновите индекс."))
        if not wiki_ui_enabled():
            st.caption(tr("Режим OpenCode выключен. Штатные функции MINT доступны отдельно."))
            return
        try:
            identity, _, env = inventory_context()
            cli_executable(env)
            st.text(tr("OpenCode найден в PATH"))
            cached = st.session_state.get("oc_mcp_inventory")
            if cached and cached[0] == identity:
                show_configured_wiki(*wiki_config_candidates(), mint_kb_path=cfg.kb_path, prefix="readiness")
            elif st.button(tr("Проверить MCP через OpenCode"), key="ready_probe",
                           help=tr("Команда opencode mcp list может запустить настроенные серверы.")):
                show_configured_wiki(*wiki_config_candidates(), mint_kb_path=cfg.kb_path, prefix="readiness")
        except CliError as exc:
            show_agent_error(exc.code)
