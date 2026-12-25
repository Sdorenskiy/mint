"""Интерфейс: страница целиком."""

import inspect

import streamlit as st

from ..cache import _file_sig
from ..config import _load_env_files, config_file_path, env_file_candidates
from ..i18n import LANGS, default_lang, normalize_lang, set_lang, tr
from ..kb import load_glossary
from ..logs import setup_logging
from ..mcp_operator import mcp_ui_enabled
from .mcp_operator_ui import render_mcp_operator
from .graph_operator_ui import render_graph_operator
from ..prompts import PROFILES, normalize_profile, set_profile, set_session_prompts
from ..services import apply_tls_policy
from ..version import MINT_VERSION
from .cards_page import OPEN as CARDS_OPEN, render_cards
from .common import btn_w, _base_settings, _conn_sig, _server_info_cached
from .feedback import render_feedback_panel
from .prompts_page import OPEN as PROMPTS_OPEN, SESSION as PROMPT_SESSION, render_prompts, render_prompts_entry
from .quality import OPEN, render_quality, render_quality_entry
from .sidebar import render_glossary, render_knowledge_base, render_settings
from .tab_audit import on_profile_change, render_audit_tab
from .tab_consult import render_consult_tab
from .tab_review import render_review_tab
from .tab_template_draft import render_template_draft_tab
from .theme import inject_theme, render_header
from .opencode_wiki_ui import show_running_status


def _navigate(page):
    st.session_state["mint_page"] = page
    for overlay in (OPEN, PROMPTS_OPEN, CARDS_OPEN):
        st.session_state.pop(overlay, None)


def _background_status(job, *, audit=False, documents=False):
    """Only poll the existing job. Never create or restart a job during navigation."""
    @st.fragment(run_every=1)
    def poll():
        snapshot = job.snapshot()
        if snapshot.status not in ("RUNNING", "VERIFYING"):
            st.rerun()
            return
        st.caption(tr("Документы") if documents else tr("Аудит документа") if audit else tr("Консультант"))
        show_running_status(job, snapshot, sidebar=True,
                            cancel_key="nav_cancel_document" if documents else "nav_cancel_audit" if audit else "nav_cancel_job")
    poll()


def _retain_inputs(page):
    """Detach inputs of inactive workspaces from Streamlit's widget cleanup.

    Leave the active workspace alone: its own wizard must be able to discard
    controls between steps. Do not retain button triggers or approval widgets.
    """
    state = st.session_state
    groups = {
        "settings": ("cfg_llm_model", "cfg_temperature", "cfg_top_k"),
        "audit": ("tab2_special_focus", "tab2_user_focus", "tab2_wiki_rag",
                  "tab2_deep", "tab2_whole", "tab2_reference"),
        "review": ("tab3_remarks_area", "tab3_wiki_rag_toggle"),
        "draft": ("draft_engine", "draft_mode", "draft_registry_only", "draft_sources",
                  "full_sources", "atomic_sources", "wizard_sources", "wizard_reference_sources"),
        "consult": ("oc_artifact_kind",),
    }
    for owner, keys in groups.items():
        if (page != owner or (owner == "audit" and state.get("audit_executor") == "opencode")
                or (owner == "consult" and state.get("consult_executor") != "opencode")
                or (owner == "draft" and state.get("draft_executor") == "opencode")):
            for key in keys:
                if key in state:
                    state[key] = state[key]
    if page != "draft" or state.get("draft_executor") == "opencode":
        # Document-specific role, section, prompt and context keys include hashes.
        for key in list(state):
            if key.startswith(("full_", "wizard_role_", "draft_pilot_role_", "target_review_note_")):
                value = state[key]
                if isinstance(value, str) or (isinstance(value, list) and
                                              all(isinstance(v, (str, int)) for v in value)):
                    state[key] = value


def _navigation():
    pages = {
        "consult": (tr("Консультант"), "forum"),
        "audit": (tr("Аудит документа"), "fact_check"),
        "draft": (tr("Документы"), "description"),
        "review": (tr("Контроль исправлений"), "checklist"),
        "kb": (tr("База знаний"), "folder_open"),
        "graph": (tr("Граф систем"), "hub"),
    }
    if mcp_ui_enabled():
        pages["mcp"] = ("MCP", "extension")
    pages["settings"] = (tr("Настройки"), "settings")
    icons = "icon" in inspect.signature(st.button).parameters
    page = st.session_state.get("mint_page", "consult")
    if page not in pages:
        page = "consult"
    for key, (label, symbol) in pages.items():
        if key == "kb":
            st.write("---")
        options = {"icon": f":material/{symbol}:"} if icons else {}
        st.button(label, key="nav_" + key, on_click=_navigate, args=(key,),
                  type="primary" if key == page else "secondary", **options, **btn_w)
    return page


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
        render_header()
        page = _navigation()
        overlay = any(st.session_state.get(key) for key in (OPEN, PROMPTS_OPEN, CARDS_OPEN))
        visible_page = None if overlay else page
        job = st.session_state.get("oc_wiki_job")
        if job is not None and visible_page != "consult":
            status = job.snapshot().status
            if status in ("RUNNING", "VERIFYING"):
                _background_status(job)
            else:
                st.caption(tr("OpenCode · результат в Консультанте"))
        audit_job = st.session_state.get("oca_job")
        if audit_job is not None and visible_page != "audit":
            if audit_job.snapshot().status in ("RUNNING", "VERIFYING"):
                _background_status(audit_job, audit=True)
            else:
                st.caption(tr("OpenCode · результат в Аудите"))
        document_job = st.session_state.get("ocd_job")
        if document_job is not None and visible_page != "draft":
            if document_job.snapshot().status in ("RUNNING", "VERIFYING"):
                _background_status(document_job, documents=True)
            else:
                st.caption(tr("OpenCode · результат в Документах"))
        options = st.expander(tr("Язык и профиль"), expanded=False)
        st.caption(tr("Версия MINT: {v}", v=MINT_VERSION))
    with options:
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

    overlay = any(st.session_state.get(key) for key in (OPEN, PROMPTS_OPEN, CARDS_OPEN))
    _retain_inputs(None if overlay else page)
    settings = page == "settings" and not overlay
    cfg = render_settings(base_cfg, config_notes, server, manual, manual_limits, interactive=settings)
    if settings:
        from .readiness import render_readiness
        render_readiness(cfg, server)
        render_quality_entry()
        render_prompts_entry()
        render_feedback_panel(cfg)
        from .local_data import render_data
        render_data(cfg)
    if page == "kb" and not overlay:
        st.header(tr("База знаний"))
        from .wiki_transfer_ui import render_transfer
        render_transfer(cfg)
        render_knowledge_base(cfg)
        render_glossary(cfg)

    if st.session_state.get(OPEN):
        render_quality(cfg)
    elif st.session_state.get(PROMPTS_OPEN):
        render_prompts(cfg)
    elif st.session_state.get(CARDS_OPEN):
        render_cards(cfg)
    elif page == "consult":
        render_consult_tab(cfg, load_glossary(cfg), include_chat=True)
    elif page == "audit":
        render_audit_tab(cfg, load_glossary(cfg))
    elif page == "review":
        render_review_tab(cfg, load_glossary(cfg))
    elif page == "draft":
        render_template_draft_tab(cfg, load_glossary(cfg),
                                  server_window=(server.get("llm_context") or {}).get(cfg.llm_model))
    elif page == "graph":
        render_graph_operator(cfg)
    elif page == "mcp":
        render_mcp_operator()
