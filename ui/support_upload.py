"""Send a finished support package to the Earnie support (code, consent, progress, result)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from runtime_store.support_upload import (
    SupportUploadError,
    UploadJob,
    last_sent,
    start_upload,
    upload_available,
)
from ui.frontend import st

Notice = tuple[str, str]

TITLE = "An Earnie senden"
INTRO = (
    "Überträgt das Support-Paket verschlüsselt an den Support. Nur der Support kann es lesen. "
    "Den Upload-Code gibt es vom Support."
)
CODE_LABEL, CODE_PLACEHOLDER = "Upload-Code", "XXXX-XXXX-XXXX"
SEND_LABEL = "Verschlüsselt senden"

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
    "unconfirmed": (
        "Die Verbindung brach nach dem Senden ab. Das Paket ist möglicherweise angekommen; "
        "bitte beim Support nachfragen oder erneut senden."
    ),
    "certificate": (
        "Die sichere Verbindung zum Server kam nicht zustande (Zertifikat). "
        "Bitte Datum und Uhrzeit des Geräts prüfen."
    ),
    "offline": "Der Server ist nicht erreichbar. Bitte die Internetverbindung prüfen und erneut senden.",
}
_SESSION_JOB = "support_upload_job"
_FORM_KEYS = ("support_upload_code", "support_upload_consent")
_POLL_SEC = 0.5


def error_text(code: str) -> str:
    """User message for a refused or failed upload."""
    return _ERROR_TEXTS.get(code, f"Der Server hat das Paket abgelehnt ({code}).")


def _error_message(error: Exception) -> str:
    if isinstance(error, SupportUploadError):
        return error_text(error.code)
    return f"Das Paket konnte nicht gesendet werden: {error}"


def input_error(code: str, consent: bool) -> str | None:
    """Why the package cannot be sent with this input."""
    if not code.strip():
        return "Bitte den Upload-Code eingeben."
    return None if consent else "Zum Senden ist die Zustimmung nötig."


def progress_text(percent: int) -> str:
    return f"Paket wird gesendet … {percent} %" if percent else "Paket wird verschlüsselt …"


def result_notices(job: UploadJob) -> list[Notice]:
    """What came out of a finished upload."""
    if job.receipt is None:
        return [("error", _error_message(job.error))]
    notices = [("success", f"Gesendet, vielen Dank! Upload-ID: `{job.receipt.upload_id}`")]
    if not job.receipt.stored:
        notices.append(("warning", "Die Upload-ID konnte nicht gespeichert werden. Bitte jetzt notieren."))
    return notices


def last_sent_notice(folder: str) -> Notice | None:
    """The latest stored upload ID of the packages sent from ``folder``."""
    try:
        sent = last_sent(folder)
    except (OSError, ValueError) as exc:
        return "warning", f"Die Liste der gesendeten Pakete ist nicht lesbar: {exc}"
    if sent is None:
        return None
    moment = datetime.fromisoformat(sent["sent_at"]).strftime("%d.%m.%Y %H:%M")
    return "caption", f"Letzte gespeicherte Upload-ID: `{sent['upload_id']}` ({moment}, `{sent['file_name']}`)"


@st.fragment(run_every=_POLL_SEC)
def _render_running(job: UploadJob) -> None:
    if job.done.is_set():
        st.rerun()
    percent = int(job.share * 100)
    st.progress(percent, text=progress_text(percent))


def render_last_sent(folder: str) -> None:
    """Draw ``last_sent_notice``."""
    if notice := last_sent_notice(folder):
        kind, text = notice
        (st.caption if kind == "caption" else st.warning)(text)


def _keep_form_values() -> None:
    for key in _FORM_KEYS:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]


def _render_send_form(zip_path: str) -> None:
    code = st.text_input(CODE_LABEL, key="support_upload_code", placeholder=CODE_PLACEHOLDER)
    consent = st.checkbox(CONSENT_TEXT, key="support_upload_consent")
    if not st.button(SEND_LABEL, key="support_upload_send_btn", width="stretch"):
        return
    if error := input_error(code, consent):
        st.error(error)
        return
    st.session_state[_SESSION_JOB] = start_upload(zip_path, code=code)
    st.rerun()


def render_send_support_package(zip_path: str) -> None:
    """Controls that send the package at ``zip_path``; nothing when this version cannot upload."""
    if not upload_available():
        return
    st.markdown(f"**{TITLE}**")
    job: UploadJob | None = st.session_state.get(_SESSION_JOB)
    if job is not None and not job.done.is_set():
        _keep_form_values()
        _render_running(job)
        return
    if job is not None and job.zip_path == zip_path:
        for kind, text in result_notices(job):
            {"success": st.success, "warning": st.warning, "error": st.error}[kind](text)
        if job.receipt is not None:
            return
    elif job is not None and job.error is not None:
        st.error(f"{Path(job.zip_path).name}: {_error_message(job.error)}")
    st.caption(INTRO)
    _render_send_form(zip_path)
