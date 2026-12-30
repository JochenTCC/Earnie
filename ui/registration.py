"""Registration of this installation in Info / About and together with an upload."""
from __future__ import annotations

import logging

import streamlit as st

from runtime_store.install_registration import (
    APPROVED,
    NONE,
    REQUESTED,
    REVOKED,
    poll_if_due,
    refresh,
    register,
    registration_state,
)
from runtime_store.support_upload import SupportUploadError, upload_available
from ui.support_upload_errors import error_text

REGISTRATION_TEXT = (
    "Ich stimme zu, dass Earnie die Kennung dieser Anlage (einen öffentlichen Schlüssel) an das Earnie-Projekt "
    "überträgt. Gespeichert werden Kennung, ein interner Kurzname und die Zeitpunkte von Anfrage und Bestätigung, "
    "bis zum Widerruf; unbeantwortete Anfragen höchstens 30 Tage. Die Zustimmung ist freiwillig und jederzeit "
    "widerrufbar: E-Mail mit der Kennung an support@earnie-hems.com."
)
_RESULT = "install_registration_result"
_STATE_TEXTS = {
    REQUESTED: "Registrierung angefragt. Earnie fragt die Bestätigung selbst ab.",
    APPROVED: "Diese Anlage ist registriert. Support-Pakete lassen sich ohne Upload-Code senden.",
    REVOKED: "Die Registrierung dieser Anlage ist gesperrt. Support-Pakete brauchen einen Upload-Code.",
}

logger = logging.getLogger(__name__)


def current_state() -> str | None:
    """Registration state, or ``None`` after a warning when the files of this installation cannot be read."""
    try:
        return registration_state()
    except (OSError, ValueError, TypeError) as exc:
        st.warning(f"Die Registrierung dieser Anlage ist nicht lesbar: {exc}")
        return None


def _run_request(request) -> None:
    try:
        with st.spinner("Server wird gefragt …"):
            state = request()
    except SupportUploadError as exc:
        st.session_state[_RESULT] = (False, error_text(exc.code))
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("Registrierung fehlgeschlagen: %s", exc)
        st.session_state[_RESULT] = (False, f"Die Registrierung ist fehlgeschlagen: {exc}")
    else:
        st.session_state[_RESULT] = (True, _STATE_TEXTS[state])


def send_registration(*, code: str = "") -> None:
    """Ask for the registration; ``render_registration_result`` shows the outcome."""
    _run_request(lambda: register(code=code))


def render_registration_result() -> None:
    """Outcome of the last request of this browser session."""
    result = st.session_state.get(_RESULT)
    if result is None:
        return
    ok, text = result
    (st.info if ok else st.error)(text)


def _render_failure() -> None:
    result = st.session_state.get(_RESULT)
    if result is not None and not result[0]:
        st.error(result[1])


def render_registration() -> None:
    """Registration controls in Info / About; nothing when this version cannot upload."""
    if not upload_available():
        return
    state = current_state()
    if state is None:
        return
    st.markdown("**Registrierung (freiwillig)**")
    if state == NONE:
        st.caption("Eine registrierte Anlage sendet Support-Pakete ohne Upload-Code.")
        consent = st.checkbox(REGISTRATION_TEXT, key="install_registration_consent")
        if st.button("Anlage registrieren", key="install_registration_btn", disabled=not consent, width="stretch"):
            send_registration()
            st.rerun()
        _render_failure()
        return
    if state == REQUESTED:
        poll_if_due()
    st.caption(_STATE_TEXTS[state])
    if st.button("Status jetzt abfragen", key="install_registration_refresh_btn", width="stretch"):
        _run_request(refresh)
        st.rerun()
    _render_failure()
