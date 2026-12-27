"""Send a finished support package to the Earnie support (code, consent, progress, result)."""
from __future__ import annotations

import logging

import streamlit as st

from runtime_store.support_upload import SupportUploadError, send_support_package, upload_available

logger = logging.getLogger("app")

CONSENT_TEXT = (
    "Ich stimme zu, dass die Datei verschlüsselt an das Earnie-Projekt übertragen und zur Bearbeitung "
    "meiner Support-Anfrage ausgewertet wird. Sie kann Konfiguration, Lastprofile und Logs der Anlage "
    "enthalten. Auf dem Server in Österreich liegt sie höchstens 7 Tage und nur verschlüsselt; spätestens "
    "sechs Monate nach Abschluss der Anfrage wird sie überall gelöscht. Die Zustimmung ist freiwillig und "
    "jederzeit widerrufbar: E-Mail mit der Upload-ID an support@earnie-hems.com."
)
_ERROR_TEXTS = {
    "code_invalid": "Der Upload-Code ist nicht gültig. Bitte die Eingabe prüfen.",
    "code_expired": "Der Upload-Code ist abgelaufen. Der Support schickt gerne einen neuen.",
    "code_exhausted": "Der Upload-Code ist aufgebraucht. Der Support schickt gerne einen neuen.",
    "too_large": "Das Paket ist zu groß für diesen Upload-Code.",
    "http_413": "Das Paket ist zu groß für den Upload.",
    "rate_limited": "Zu viele Versuche. Bitte in 10 Minuten erneut versuchen.",
    "consent_version": "Der Zustimmungstext hat sich geändert. Bitte Earnie aktualisieren.",
    "storage_full": "Der Server nimmt gerade keine Pakete an. Bitte später erneut versuchen.",
    "checksum": "Das Paket kam beschädigt an. Bitte erneut senden.",
    "incomplete": "Die Übertragung wurde abgebrochen. Bitte erneut senden.",
    "closed": "Der Support-Upload ist derzeit nicht geöffnet.",
    "offline": "Der Server ist nicht erreichbar. Bitte die Internetverbindung prüfen und erneut senden.",
}
_SESSION_SENT = "support_upload_sent"


def error_text(code: str) -> str:
    """User message for a refused or failed upload."""
    return _ERROR_TEXTS.get(code, f"Der Server hat das Paket abgelehnt ({code}).")


def render_send_support_package(zip_path: str) -> None:
    """Controls that send the package at ``zip_path``; nothing when this version cannot upload."""
    if not upload_available():
        return
    st.markdown("**An Earnie senden**")
    sent = st.session_state.get(_SESSION_SENT)
    if sent and sent["path"] == zip_path:
        st.success(f"Gesendet, vielen Dank! Upload-ID: `{sent['upload_id']}`")
        return
    st.caption(
        "Überträgt das Support-Paket verschlüsselt an den Support. Nur der Support kann es lesen. "
        "Den Upload-Code gibt es vom Support."
    )
    code = st.text_input("Upload-Code", key="support_upload_code", placeholder="XXXX-XXXX-XXXX")
    consent = st.checkbox(CONSENT_TEXT, key="support_upload_consent")
    if not st.button("Verschlüsselt senden", key="support_upload_send_btn", width="stretch"):
        return
    if not code.strip():
        st.error("Bitte den Upload-Code eingeben.")
        return
    if not consent:
        st.error("Zum Senden ist die Zustimmung nötig.")
        return
    bar = st.progress(0.0, text="Paket wird gesendet …")
    shown = 0

    def progress(share: float) -> None:
        nonlocal shown
        percent = int(share * 100)
        if percent > shown:
            shown = percent
            bar.progress(percent, text=f"Paket wird gesendet … {percent} %")

    try:
        receipt = send_support_package(zip_path, code=code, progress=progress)
    except SupportUploadError as exc:
        logger.warning("Support-Upload fehlgeschlagen: %s", exc.code)
        st.error(error_text(exc.code))
    except (OSError, ValueError) as exc:
        logger.exception("Support-Upload fehlgeschlagen")
        st.error(f"Das Paket konnte nicht gesendet werden: {exc}")
    else:
        st.session_state[_SESSION_SENT] = {"path": zip_path, "upload_id": receipt.upload_id}
        st.rerun()
    finally:
        bar.empty()
