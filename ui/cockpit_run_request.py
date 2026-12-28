"""Cockpit change to optimizer run: the request and the notice on the card."""
from __future__ import annotations

import logging

from ui import cockpit_demo as demo
from ui.frontend import st

logger = logging.getLogger(__name__)

_NOTICE_KEY = "cockpit_run_notice"
ABSENCE_CARD = "absence"
RUN_LATER = (
    "Gespeichert. Der Optimierer-Dienst ist gerade nicht erreichbar, deshalb gilt die "
    "Änderung erst ab seinem nächsten Lauf."
)


def ev_card(ev_id: str) -> str:
    return f"ev::{ev_id}"


def run_or_notice(card: str) -> str | None:
    """Ask the optimizer service for a run; the notice to show when it does not answer."""
    from runtime_store.optimize_request import OptimizeRequestError, request_run_after_cockpit_change

    try:
        request_run_after_cockpit_change()
    except OptimizeRequestError as exc:
        logger.warning("Cockpit: no early run after a change on card %s: %s", card, exc)
        return RUN_LATER
    return None


def request_run(card: str) -> None:
    """Ask the optimizer service for a run; without an answer ``card`` shows a notice."""
    if demo.active():
        return
    st.session_state.pop(_NOTICE_KEY, None)
    if run_or_notice(card) is not None:
        st.session_state[_NOTICE_KEY] = card


def render_notice(card: str) -> None:
    """Show once on ``card`` that its last change waits for the next run."""
    if st.session_state.get(_NOTICE_KEY) != card:
        return
    del st.session_state[_NOTICE_KEY]
    st.warning(RUN_LATER)
