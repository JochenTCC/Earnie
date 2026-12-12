"""Cockpit page (``url_path`` ``cockpit``): everyday view for households.

Epic Cockpit: P1 the page frame and the start page choice, P3 the inputs E1–E4
(``ui/cockpit_inputs_panel.py``). Status sentence and the prototypes follow (backlog: Epic
Cockpit).
"""
from __future__ import annotations

import streamlit as st

from ui.help_hint import render_page_title_with_help
from ui.start_page_control import render_start_page_control

_PAGE_TITLE = "🏡 Cockpit"
_HELP = (
    "Das Cockpit zeigt in einfachen Worten, was Earnie gerade tut und was es plant. "
    "Die ausführliche Ansicht mit allen Charts ist der **Monitor**."
)


def render() -> None:
    render_page_title_with_help(
        _PAGE_TITLE,
        _HELP,
        key="home_scope_help",
        page_docs_key="cockpit",
    )
    from ui.navigation import nav_page

    st.page_link(nav_page("monitor"), label="Zum Monitor", icon="🔋")
    from ui.cockpit_inputs_panel import render_cockpit_inputs

    render_cockpit_inputs()
    render_start_page_control("cockpit")
