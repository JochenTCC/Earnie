"""UI of the user test environment: consent page, storing the house, reset for the next person."""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import streamlit as st

from runtime_store.user_test import (
    RETENTION_DAYS,
    UserTestError,
    active_root,
    current_id,
    has_consent,
    has_unstored_changes,
    is_applied,
    record_consent,
    request_reset,
    reset_requested,
    run_folders,
    store_house,
)
from ui.doc_links import PRIVACY_URL

_log = logging.getLogger(__name__)
_CHANGES_FAILED_KEY = "user_test_changes_failed"

# Changing this text needs a new CONSENT_TEXT_VERSION in runtime_store/user_test.py.
CONSENT_TEXT = f"""
Sie richten jetzt Earnie für Ihr Haus oder für ein Beispielhaus ein. Nach dem Termin rechnen wir aus
den gespeicherten Angaben, was der Strom mit Ihren bisherigen Tarifen und mit den dynamischen
Tarifen der vkw kostet.

**Was wird gespeichert?** Ihre Antworten zu Haus, Haushalt, Geräten, E-Auto, Heizung, PV-Anlage,
Batterie und Stromtarif, die daraus erstellte Konfiguration und später das Rechenergebnis. Nach Ihrem Namen
fragen wir nicht. Den Ort speichern wir nur ungenau: auf etwa 10 km gerundet, ohne Ortsnamen, dazu
das Netzgebiet. Ihre genauen Eingaben löschen wir gleich nach dem Test.

**Notizen:** Während des Tests machen wir uns Notizen dazu, wo Sie zögern und was Sie dazu sagen, ohne
Ihren Namen. Bild oder Ton nehmen wir nicht auf.

**Ergebnis per E-Mail:** Auf Wunsch schicken wir Ihnen Ihr Ergebnis nach dem Termin gerne per E-Mail. Nur
in diesem Fall speichern wir zusätzlich Ihre E-Mail-Adresse und den Namen des Ortes.

**Wofür?** Um zu verstehen, wo der Einrichtungsassistent gut funktioniert und wo nicht, und um
ihn zu verbessern.

**Wo und wie lange?** Auf dem Computer von Earnie, auf dem der Test läuft, höchstens
{RETENTION_DAYS} Tage. Das gilt auch für die Notizen, die E-Mail-Adresse und den Ort. Die Ergebnisse
werden nicht veröffentlicht.

**Was verlässt den Computer?** Der Ort, den Sie suchen, und seine Koordinaten gehen an den
Wetterdienst Open-Meteo. Die Karte lädt Ihr Browser von OpenStreetMap.

**Freiwillig:** Die Teilnahme ist freiwillig, Sie können jederzeit aufhören. Ihre Einwilligung
können Sie später widerrufen; dann löschen wir Ihr Ergebnis. Dafür brauchen wir die Kennung, die
Sie nach dem Einrichten sehen, bitte notieren Sie sie. Ohne Kennung oder gespeicherte E-Mail-Adresse können wir
Ihr Ergebnis nicht zuordnen.

Verantwortlich und erreichbar: siehe [Datenschutzerklärung]({PRIVACY_URL}).
"""


# Streamlit does not bring an open tab back after a restart in reasonable time, and the tab may
# show a page that the empty environment does not have: wait until the app was gone and answers
# again, then load the start page.
_RELOAD_AFTER_RESTART = """
<script>
(function () {
  if (window.__earnieUserTestReload) return;
  window.__earnieUserTestReload = true;
  var wasGone = false;
  async function check() {
    var up = false;
    try {
      up = (await fetch('/_stcore/health', {cache: 'no-store'})).ok;
    } catch (e) { up = false; }
    if (!up) wasGone = true;
    if (up && wasGone) { window.location.replace('/'); return; }
    setTimeout(check, 300);
  }
  check();
})();
</script>
"""


def _now() -> datetime:
    return datetime.now().astimezone()


def render_gate() -> Path:
    """The test folder once consent is given; before that the consent page and ``st.stop()``."""
    try:
        root = active_root()
    except UserTestError as exc:
        st.error(str(exc))
        st.stop()
    if reset_requested(root):
        st.info("Die Umgebung wird geleert. Die Seite lädt danach von selbst neu.")
        st.html(_RELOAD_AFTER_RESTART, unsafe_allow_javascript=True)
        st.stop()
    if not has_consent(root):
        _render_consent(root)
        st.stop()
    return root


def _render_consent(root: Path) -> None:
    st.title("Willkommen zum Test von Earnie")
    st.markdown(CONSENT_TEXT)
    agreed = st.checkbox(
        "Ich habe das gelesen und bin mit der Speicherung einverstanden.", key="user_test_consent"
    )
    wants_mail = st.checkbox(
        "Bitte schicken Sie mir mein Ergebnis per E-Mail. Ich bin einverstanden, dass dafür meine "
        "E-Mail-Adresse und der Ort gespeichert werden. (freiwillig)",
        key="user_test_wants_mail",
    )
    mail = st.text_input("E-Mail-Adresse", key="user_test_mail") if wants_mail else None
    if st.button("Test starten", type="primary", disabled=not agreed, key="user_test_start"):
        try:
            record_consent(root, now=_now(), result_mail=mail)
        except UserTestError as exc:
            st.error(str(exc))
            return
        st.rerun()


def render_status(root: Path) -> None:
    """Store the house after „Übernehmen“ and show its id; the reset sits in the sidebar."""
    try:
        stored = _store_once(root)
        changed = stored and has_unstored_changes(root)
    except Exception as exc:  # shown, never swallowed: the pages and the reset must stay usable
        _show_store_error(exc)
        st.button("Erneut speichern", key="user_test_store_again")  # any rerun tries again
        with st.sidebar.expander("Test beenden"):
            _render_lossy_reset(root, "Die Angaben dieser Person sind nicht gespeichert.")
        return
    if stored:
        st.success(
            f"Ihre Angaben sind gespeichert als **{current_id(root)}**. "
            "Bitte notieren Sie die Kennung."
        )
    with st.sidebar.expander("Test beenden"):
        if stored:
            _render_reset(root, changed=changed)
        else:
            _render_lossy_reset(root, "Für diese Person ist noch nichts gespeichert.")


def render_applied() -> None:
    """Below „Übernehmen“: done, with the id (the message at the top may be out of sight)."""
    root = active_root()
    result_id = current_id(root)
    if result_id is None or not run_folders(root, result_id):
        st.error("Ihre Angaben sind noch nicht gespeichert, siehe Meldung oben auf der Seite.")
        return
    st.success(
        f"Übernommen: Ihr Haus ist fertig eingerichtet und als **{result_id}** gespeichert. "
        "Bitte notieren Sie diese Kennung. Die Kosten rechnen wir nach dem Termin."
    )


def _store_once(root: Path) -> bool:
    """True when the person's house is stored; the first „Übernehmen“ stores it at once.

    Later changes are stored with „Nächste Testperson“, not with every edit of a form.
    """
    if not is_applied(root):
        return False
    known = current_id(root)
    if known is None or not run_folders(root, known):
        store_house(root, now=_now())
    return True


def _show_store_error(exc: Exception) -> None:
    if not isinstance(exc, UserTestError):
        _log.exception("user test: storing failed", exc_info=exc)
    st.error(f"Angaben nicht gespeichert. {_reason(exc)}")


def _reason(exc: Exception) -> str:
    return str(exc) if isinstance(exc, UserTestError) else repr(exc)


def _render_reset(root: Path, *, changed: bool) -> None:
    failed = st.session_state.get(_CHANGES_FAILED_KEY)
    if failed:
        st.error(f"Änderungen nicht gespeichert. {failed}")
        if st.button("Erneut versuchen", key="user_test_store_changes_again"):
            st.session_state.pop(_CHANGES_FAILED_KEY)
            st.rerun()
        _render_lossy_reset(root, "Die letzten Änderungen sind nicht gespeichert.")
        return
    if changed:
        st.caption("Die Änderungen seit dem Übernehmen werden dabei mitgespeichert.")
    confirmed = st.checkbox(
        "Eingaben dieser Person löschen, gespeicherte Angaben behalten",
        key="user_test_reset_confirm",
    )
    if not st.button("Nächste Testperson", disabled=not confirmed, key="user_test_reset"):
        return
    try:
        store_house(root, now=_now())  # writes nothing without a change
    except Exception as exc:  # shown on the rerun, with the explicit choice to go on without
        _log.exception("user test: storing the changes failed")
        st.session_state[_CHANGES_FAILED_KEY] = _reason(exc)
    else:
        request_reset(root)
    st.rerun()


def _render_lossy_reset(root: Path, warning: str) -> None:
    st.warning(f"{warning} Sie gehen beim Fortfahren verloren.")
    confirmed = st.checkbox("Trotzdem fortfahren", key="user_test_lossy_confirm")
    if st.button("Nächste Testperson", disabled=not confirmed, key="user_test_lossy_reset"):
        request_reset(root)
        st.rerun()
