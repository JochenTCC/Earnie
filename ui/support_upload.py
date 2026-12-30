"""Send a finished support package to the Earnie support (code, consent, progress, result)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import streamlit as st

from runtime_store.install_registration import APPROVED, NONE, apply_refusal
from runtime_store.support_upload import (
    SupportUploadError,
    UploadJob,
    last_sent,
    start_upload,
    upload_available,
)
from ui.registration import REGISTRATION_TEXT, current_state, render_registration_result, send_registration
from ui.support_upload_errors import error_text

CONSENT_TEXT = (
    "Ich stimme zu, dass die Datei verschlüsselt an das Earnie-Projekt übertragen und zur Bearbeitung "
    "meiner Support-Anfrage ausgewertet wird. Sie kann Konfiguration, Lastprofile und Logs der Anlage "
    "enthalten. Auf dem Server in Österreich liegt sie höchstens 7 Tage und nur verschlüsselt; spätestens "
    "sechs Monate nach Abschluss der Anfrage wird sie überall gelöscht. Die Zustimmung ist freiwillig und "
    "jederzeit widerrufbar: E-Mail mit der Upload-ID an support@earnie-hems.com."
)
_SESSION_JOB = "support_upload_job"
_FORM_KEYS = ("support_upload_code", "support_upload_consent", "support_upload_register")
_POLL_SEC = 0.5


def _error_message(error: Exception) -> str:
    if isinstance(error, SupportUploadError):
        return error_text(error.code)
    return f"Das Paket konnte nicht gesendet werden: {error}"


@st.fragment(run_every=_POLL_SEC)
def _render_running(job: UploadJob) -> None:
    if job.done.is_set():
        st.rerun()
    percent = int(job.share * 100)
    text = f"Paket wird gesendet … {percent} %" if percent else "Paket wird verschlüsselt …"
    st.progress(percent, text=text)


def render_last_sent(folder: str) -> None:
    """Caption with the latest stored upload ID of the packages sent from ``folder``."""
    try:
        sent = last_sent(folder)
    except (OSError, ValueError) as exc:
        st.warning(f"Die Liste der gesendeten Pakete ist nicht lesbar: {exc}")
        return
    if sent is None:
        return
    moment = datetime.fromisoformat(sent["sent_at"]).strftime("%d.%m.%Y %H:%M")
    st.caption(f"Letzte gespeicherte Upload-ID: `{sent['upload_id']}` ({moment}, `{sent['file_name']}`)")


def _keep_form_values() -> None:
    for key in _FORM_KEYS:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]


def _render_send_form(zip_path: str, state: str | None) -> None:
    registered = state == APPROVED
    label = "Upload-Code (nicht nötig, diese Anlage ist registriert)" if registered else "Upload-Code"
    code = st.text_input(label, key="support_upload_code", placeholder="XXXX-XXXX-XXXX")
    consent = st.checkbox(CONSENT_TEXT, key="support_upload_consent")
    also_register = state == NONE and st.checkbox(
        f"Anlage mitregistrieren (künftig ohne Upload-Code senden). {REGISTRATION_TEXT}", key="support_upload_register"
    )
    if not st.button("Verschlüsselt senden", key="support_upload_send_btn", width="stretch"):
        return
    if not code.strip() and not registered:
        st.error("Bitte den Upload-Code eingeben.")
        return
    if not consent:
        st.error("Zum Senden ist die Zustimmung nötig.")
        return
    job = start_upload(zip_path, code=code)
    job.register_code = code if also_register else None
    st.session_state[_SESSION_JOB] = job
    st.rerun()


def _finish_job(job: UploadJob) -> None:
    if job.receipt is not None and job.register_code is not None and not job.registered:
        job.registered = True
        send_registration(code=job.register_code)
    if isinstance(job.error, SupportUploadError) and not job.refusal_applied:
        job.refusal_applied = True
        try:
            apply_refusal(job.error.code)
        except (OSError, ValueError) as exc:
            st.warning(f"Der Stand der Registrierung konnte nicht gespeichert werden: {exc}")


def _render_outcome(job: UploadJob, *, same_package: bool) -> None:
    if job.error is not None:
        prefix = "" if same_package else f"{Path(job.zip_path).name}: "
        st.error(prefix + _error_message(job.error))
    elif same_package:
        st.success(f"Gesendet, vielen Dank! Upload-ID: `{job.receipt.upload_id}`")
        if not job.receipt.stored:
            st.warning("Die Upload-ID konnte nicht gespeichert werden. Bitte jetzt notieren.")
    if job.registered:
        render_registration_result()


def render_send_support_package(zip_path: str) -> None:
    """Controls that send the package at ``zip_path``; nothing when this version cannot upload."""
    if not upload_available():
        return
    st.markdown("**An Earnie senden**")
    job: UploadJob | None = st.session_state.get(_SESSION_JOB)
    if job is not None and not job.done.is_set():
        _keep_form_values()
        _render_running(job)
        return
    if job is not None:
        _finish_job(job)
        same_package = job.zip_path == zip_path
        _render_outcome(job, same_package=same_package)
        if same_package and job.receipt is not None:
            return
    st.caption(
        "Überträgt das Support-Paket verschlüsselt an den Support. Nur der Support kann es lesen. "
        "Den Upload-Code gibt es vom Support."
    )
    _render_send_form(zip_path, current_state())
