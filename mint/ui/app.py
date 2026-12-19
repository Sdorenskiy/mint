"""Интерфейс: страница целиком."""

import streamlit as st

from ..cache import _file_sig
from ..config import _load_env_files, config_file_path, env_file_candidates
from ..i18n import LANGS, default_lang, normalize_lang, set_lang, tr
from ..logs import setup_logging
from ..mcp_operator import mcp_ui_enabled
from ..opencode_wiki import wiki_ui_enabled
from .opencode_wiki_ui import render_opencode_wiki
from .mcp_operator_ui import render_mcp_operator
from .graph_operator_ui import render_graph_operator
from ..prompts import PROFILES, normalize_profile, set_profile, set_session_prompts
from ..services import apply_tls_policy
from ..version import MINT_VERSION
from .cards_page import OPEN as CARDS_OPEN, render_cards
from .common import _base_settings, _conn_sig, _server_info_cached
from .feedback import render_feedback_panel
from .prompts_page import OPEN as PROMPTS_OPEN, SESSION as PROMPT_SESSION, render_prompts, render_prompts_entry
from .quality import OPEN, render_quality, render_quality_entry
from .sidebar import render_glossary, render_knowledge_base, render_settings
from .tab_audit import on_profile_change, render_audit_tab
from .tab_chat import render_chat_tab
from .tab_consult import render_consult_tab
from .tab_review import render_review_tab
from .tab_template_draft import render_template_draft_tab
from .theme import inject_theme, render_header


def main():
    st.set_page_config(page_title="MINT", page_icon="🌿", layout="wide")
    inject_theme()
    _load_env_files()        # MINT_LANG из .env нужен до выбора языка
    lang = set_lang(normalize_lang(st.session_state.get("ui_lang")) or default_lang())
    set_session_prompts(st.session_state.get(PROMPT_SESSION))   # правки промптов «на время сеанса»
    base_cfg, config_notes = _base_settings(_file_sig(config_file_path(), *env_file_candidates()), lang)
    setup_logging(base_cfg)
    apply_tls_policy(base_cfg)
    if st.session_state.get("mint_profile") not in PROFILES:            # профиль сеанса: по умолчанию — config.yaml
        st.session_state["mint_profile"] = normalize_profile(base_cfg.profile)
    set_profile(st.session_state["mint_profile"])

    manual = st.session_state.setdefault("mint_manual", {})
    manual_limits = st.session_state.setdefault("mint_manual_limits", {})
    server = _server_info_cached(base_cfg.llm_base, base_cfg.embed_url, base_cfg.rerank_url,
                                 base_cfg.embed_model, base_cfg.rerank_model, _conn_sig(base_cfg), lang, base_cfg)

    with st.sidebar:
        codes = list(LANGS)
        st.selectbox("🌐 Язык / Language", options=codes, index=codes.index(lang), format_func=LANGS.get,
                     key="ui_lang", help="Интерфейс и ответы моделей / interface and model answers. "
                                         "По умолчанию / default: MINT_LANG в .env или язык системы / or the OS language.")
        # подписи — словарём на языке этого прогона: format_func могут вызвать вне потока страницы (AppTest), где язык
        # сеанса не задан
        profile_labels = {p: tr(label) for p, label in PROFILES.items()}
        st.selectbox(tr("🧭 Профиль:"), list(PROFILES), key="mint_profile", format_func=profile_labels.get,
                     on_change=lambda: on_profile_change(st.session_state["mint_profile"]),
                     help=tr("Набор промптов для чата, аудита и контроля исправлений. «Архитектура и ИТ-решения» — для "
                             "проектной документации: роли архитектурного комитета и архитектурные критерии аудита. "
                             "«Универсальный» — для любых документов: договоров, положений, отчётов, инструкций. Профиль "
                             "по умолчанию — profile в config.yaml (не задан — архитектурный); тексты профиля — на "
                             "странице «📝 Промпты»."))
        cfg = render_settings(base_cfg, config_notes, server, manual, manual_limits)
        gl = render_glossary(cfg)
        render_quality_entry()
        render_prompts_entry()
        render_knowledge_base(cfg)
        render_feedback_panel(cfg)
        st.caption(tr("Версия MINT: {v}", v=MINT_VERSION))

    # ==========================================
    # ОСНОВНАЯ ОБЛАСТЬ
    # ==========================================
    render_header()
    if st.session_state.get(OPEN):
        render_quality(cfg)       # проверка качества занимает основную область вместо вкладок
        return
    if st.session_state.get(PROMPTS_OPEN):
        render_prompts(cfg)       # и страница промптов — тоже
        return
    if st.session_state.get(CARDS_OPEN):
        render_cards(cfg)         # и черновик карточки системы
        return

    tab_labels = [
        tr("💬 Интерактивный чат (RAG)"),
        tr("🧠 Консультант"),
        tr("📋 Аудит документа"),
        tr("🔄 Контроль исправления замечаний"),
        tr("📝 Документ по шаблону"),
    ]
    mcp_tab_enabled = mcp_ui_enabled()
    if mcp_tab_enabled:
        tab_labels.append(tr("🔌 MCP"))
    tab_labels.append(tr("🕸 Граф систем"))
    opencode_enabled = wiki_ui_enabled()
    if opencode_enabled:
        tab_labels.append(tr("OpenCode (эксперимент)"))
    tab_chat, tab_consult, tab_audit, tab_review, tab_draft, *extra_tabs = st.tabs(tab_labels)

    with tab_chat:
        render_chat_tab(cfg, gl)
    with tab_consult:
        render_consult_tab(cfg, gl)
    with tab_audit:
        render_audit_tab(cfg, gl)
    with tab_review:
        render_review_tab(cfg, gl)

    with tab_draft:
        render_template_draft_tab(cfg, gl, server_window=(server.get("llm_context") or {}).get(cfg.llm_model))

    if mcp_tab_enabled:
        with extra_tabs[0]:
            render_mcp_operator()
    with extra_tabs[int(mcp_tab_enabled)]:
        render_graph_operator(cfg)

    if opencode_enabled:
        with extra_tabs[-1]:
            render_opencode_wiki()
