"""Monitor page (``url_path`` ``monitor``): Sunset-2-Sunset view for experts."""
from __future__ import annotations

import streamlit as st

from integrations import ehal_live
from ui.auto_refresh import setup_auto_refresh
from ui.countdown import render_countdown_block
from ui.help_hint import render_page_title_with_help
from ui.history_navigation import is_live_s2_window
from ui.live_mode import render_optimization_savings_and_chart
from ui.main_py_sync import poll_main_py_sync_if_pending
from ui.runtime_config import reload_runtime_config
from ui.start_page_control import render_start_page_control

_PAGE_TITLE = "🔋 Monitor"
_COCKPIT_HELP = (
    "Produktiv-Cockpit **Sunset-2-Sunset**: Vergangenheit und Vorausschau. "
    "Desktop: ein Fenster SA₀→SA₂; Mobil: Segmente SA₀→SA₁ / SA₁→SA₂."
)


def _render_absent_mode_hint() -> None:
    from optimizer.absent_mode import resolve_absent_status

    try:
        status = resolve_absent_status()
    except Exception:
        return
    if not status.get("effective"):
        return
    source = status.get("source") or ""
    suffix = f" (Quelle: {source})" if source else ""
    st.info(f"Abwesenheitsmodus aktiv{suffix}.")


def render() -> None:
    reload_runtime_config()
    if is_live_s2_window():
        setup_auto_refresh()
        poll_main_py_sync_if_pending()

    render_page_title_with_help(
        _PAGE_TITLE,
        _COCKPIT_HELP,
        key="cockpit_scope_help",
        page_docs_key="monitor",
    )
    _render_absent_mode_hint()
    from ui.ev_assignment_panel import render_ev_assignment_panel

    render_ev_assignment_panel()
    from ui.pv_snow_panel import render_pv_snow_panel

    render_pv_snow_panel()

    current_soc = ehal_live.read_ess_soc()
    from runtime_store.optimization_history import HistoryReadError
    from ui.history_read_error import show_history_read_error

    try:
        render_optimization_savings_and_chart(current_soc)
    except HistoryReadError as exc:
        show_history_read_error(exc, what="Chart und Ersparnis")
    render_countdown_block()
    render_start_page_control("monitor")
