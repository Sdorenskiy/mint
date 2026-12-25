"""Storage dashboard. Never delete an entire directory or touch the Wiki."""
import streamlit as st

from ..audit_store import audits_root
from ..feedback import feedback_path
from ..i18n import tr
from ..logs import storage_size


def render_data(cfg):
    with st.expander(tr("Локальные данные")):
        st.caption(tr("В журнале MINT по умолчанию остаются время, уровень и место события. Полные журналы включаются через MINT_VERBOSE_LOG=1 при запуске."))
        for label, path in ((tr("История аудитов"), audits_root(cfg)),
                            (tr("Отзывы"), feedback_path(cfg)),
                            (tr("Текущий журнал"), cfg.log_path / "mint_system.log")):
            size = storage_size(path)
            st.text(f"{label} · {size:,} B" if size is not None else label + " · —")
            st.text(str(path))
        st.caption(tr("Удаляйте сохранённые проверки по одной в разделе аудита. Вики и сессии OpenCode управляются отдельно. Размер журнала указан без архивов."))
