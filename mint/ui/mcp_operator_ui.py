"""Opt-in local MCP diagnostics. No model routing or configuration writes."""
import asyncio
from hashlib import sha256
import json

import streamlit as st

from ..i18n import tr
from ..mcp_client import MCPClientError, call, discover
from ..mcp_operator import operator_profiles, profile_fingerprint, restricted_profile, parse_mcp_arguments


def _mcp_key(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def render_mcp_operator():
    st.subheader(tr("Внешние инструменты MCP"))
    st.warning(tr("Только доверенный локальный однопользовательский запуск. Сервер выполняется с правами MINT. Не включайте интерфейс в общем веб-развёртывании."))
    st.caption(tr("Профили задаёт оператор в локальном JSON через MINT_MCP_CONFIG."))
    try:
        profiles = operator_profiles()
    except MCPClientError:
        st.error(tr("Не удалось прочитать локальную конфигурацию MCP."))
        return
    if not profiles:
        st.info(tr("Нет настроенных MCP-серверов."))
        return
    names = list(profiles)
    selected = st.selectbox(tr("MCP-сервер"), names, key="mcp_server_"+_mcp_key(names)[:12])
    server = profiles[selected]
    fingerprint = profile_fingerprint(server)
    prefix = "mcp_operator_"+fingerprint[:20]
    state = st.session_state.get("mcp_operator_state")
    if not state or state["fingerprint"] != fingerprint:
        state = {"fingerprint": fingerprint, "tools": None, "result": None, "result_key": None}
        st.session_state["mcp_operator_state"] = state
    st.caption(tr("Транспорт: локальный stdio. Таймаут: {n} с.", n=server.timeout))
    if not server.enabled:
        st.info(tr("Сервер отключён оператором."))
        return
    if not st.checkbox(tr("Подтверждаю доверие к этому локальному серверу"), key=prefix+"_trust"):
        state.update(tools=None, result=None, result_key=None)
        return
    if st.button(tr("Проверить подключение и получить инструменты"), key=prefix+"_discover"):
        state.update(tools=None, result=None, result_key=None)
        try:
            with st.spinner(tr("Подключение к MCP-серверу")):
                state["tools"] = asyncio.run(discover(restricted_profile(selected, fingerprint, [])))
        except (MCPClientError, OSError, RuntimeError, ValueError):
            st.error(tr("Ошибка подключения MCP. Проверьте SDK и конфигурацию."))
    tools = state["tools"]
    if tools is None:
        return
    st.success(tr("Подключение проверено. Инструментов: {n}.", n=len(tools)))
    if not tools:
        return
    by_name = {t["name"]: t for t in tools}
    st.dataframe([{tr("Инструмент MCP"): t["name"],
                   tr("Разрешён оператором"): t["name"] in server.allowed_tools} for t in tools],
                 hide_index=True, use_container_width=True)
    permitted = [name for name in by_name if name in server.allowed_tools]
    allowed = st.multiselect(tr("Разрешённые инструменты в этом сеансе"), permitted,
                             key=prefix+"_allowed_"+_mcp_key(permitted)[:12])
    tool = st.selectbox(tr("Инструмент для просмотра схемы"), list(by_name),
                        key=prefix+"_tool_"+_mcp_key(list(by_name))[:12])
    schema = by_name[tool]["inputSchema"]
    st.text(str(by_name[tool].get("description") or "")[:4000])
    st.code(json.dumps(schema, ensure_ascii=False, indent=2), language="json")
    if tool not in allowed:
        st.info(tr("Вызов не разрешён в этом сеансе."))
        return
    tool_key = _mcp_key([tool, schema])[:16]
    raw = st.text_area(tr("Аргументы инструмента JSON"), value="{}", key=prefix+"_args_"+tool_key)
    try:
        arguments = parse_mcp_arguments(raw)
    except MCPClientError:
        st.warning(tr("Аргументы должны быть корректным JSON-объектом допустимого размера."))
        return
    request_key = _mcp_key([tool, schema, arguments])
    confirm = st.checkbox(tr("Подтверждаю передачу аргументов и ручной вызов"), key=prefix+"_confirm_"+request_key[:20])
    if st.button(tr("Выполнить ручной вызов MCP"), key=prefix+"_call_"+request_key[:20], disabled=not confirm):
        state.update(result=None, result_key=None)
        try:
            current = restricted_profile(selected, fingerprint, allowed)
            with st.spinner(tr("Вызов MCP-инструмента")):
                result = asyncio.run(call(current, tool, arguments, expected_schema=schema))
            state.update(result=result, result_key=request_key)
        except (MCPClientError, OSError, RuntimeError, ValueError):
            st.error(tr("Вызов MCP не выполнен. Проверьте разрешения, схему и аргументы."))
    if state["result_key"] == request_key and confirm:
        st.caption(tr("Результат MCP не отправляется модели и не сохраняется в проект."))
        st.code(json.dumps(state["result"], ensure_ascii=False, indent=2), language="json")
        if st.button(tr("Очистить результат MCP"), key=prefix+"_clear_"+request_key[:20]):
            state.update(result=None, result_key=None)
            st.rerun()
