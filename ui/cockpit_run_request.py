"""Cockpit change to optimizer run: the request and the notice on the card."""
from __future__ import annotations

import logging

import streamlit as st

from ui import cockpit_demo as demo

logger = logging.getLogger(__name__)

_NOTICE_KEY = "cockpit_run_notice"
ABSENCE_CARD = "absence"


def ev_card(ev_id: str) -> str:
    return f"ev::{ev_id}"


def request_run(card: str) -> None:
    """Ask the optimizer service for a run; without an answer ``card`` shows a notice."""
    if demo.active():
        return
    from runtime_store.optimize_request import OptimizeRequestError, request_run_after_cockpit_change

    st.session_state.pop(_NOTICE_KEY, None)
    try:
        request_run_after_cockpit_change()
    except OptimizeRequestError as exc:
        logger.warning("Cockpit: no early run after a change on card %s: %s", card, exc)
        st.session_state[_NOTICE_KEY] = card


def render_notice(card: str) -> None:
    """Show once on ``card`` that its last change waits for the next run."""
    if st.session_state.get(_NOTICE_KEY) != card:
        return
    del st.session_state[_NOTICE_KEY]
    st.warning(
        "Gespeichert. Der Optimierer-Dienst ist gerade nicht erreichbar, deshalb gilt die "
        "Änderung erst ab seinem nächsten Lauf."
    )
