"""UI of the user test environment: consent page, automatic storing, reset for the next person."""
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
    finished_log,
    has_consent,
    is_simulation_running,
    record_consent,
    request_reset,
    reset_requested,
    store_result,
    stored_run_of,
)
from ui.doc_links import PRIVACY_URL

_log = logging.getLogger(__name__)

# Changing this text needs a new CONSENT_TEXT_VERSION in runtime_store/user_test.py.
CONSENT_TEXT = f"""
Sie richten jetzt Earnie für Ihr Haus oder für ein Beispielhaus ein. Danach rechnet Earnie, was
der Strom mit Ihren bisherigen Tarifen und mit den dynamischen Tarifen der vkw kostet.

**Was wird gespeichert?** Ihre Antworten zu Haus, Haushalt, Geräten, E-Auto, Heizung, PV-Anlage,
Batterie und Stromtarif, die daraus erstellte Konfiguration und das Rechenergebnis. Ihr Name wird
nicht gespeichert. Den Ort speichern wir nur ungenau: auf etwa 10 km gerundet, ohne Ortsnamen,
dazu das Netzgebiet.

**Wofür?** Um zu verstehen, wo der Einrichtungsassistent gut funktioniert und wo nicht, und um
ihn zu verbessern.

**Wo und wie lange?** Auf dem Computer, an dem Sie den Test machen, höchstens {RETENTION_DAYS} Tage.
Die Ergebnisse werden nicht veröffentlicht.

**Was verlässt den Computer?** Der Ort, den Sie suchen, und seine Koordinaten gehen an den
Wetterdienst Open-Meteo. Die Karte lädt Ihr Browser von OpenStreetMap.

**Freiwillig:** Die Teilnahme ist freiwillig, Sie können jederzeit aufhören. Ihre Einwilligung
können Sie später widerrufen; dann löschen wir Ihr Ergebnis. Dafür brauchen wir die Kennung, die
Sie am Ende sehen, bitte notieren Sie sie. Ohne Kennung können wir Ihr Ergebnis nicht zuordnen.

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
    if st.button("Test starten", type="primary", disabled=not agreed, key="user_test_start"):
        record_consent(root, now=_now())
        st.rerun()


def render_status(root: Path) -> None:
    """Store a finished simulation and show its id; the reset sits in the sidebar."""
    unsaved = _store_finished(root)
    with st.sidebar.expander("Test beenden"):
        _render_reset(root, unsaved=unsaved)


def _store_finished(root: Path) -> bool:
    """True while a finished simulation is not stored (the error is shown)."""
    try:
        log = finished_log(root)
        if log is None:
            return False
        if stored_run_of(root, log) is None:
            from ui.backtesting import log_stale_reason

            store_result(root, now=_now(), config_matches_run=log_stale_reason(log) is None)
        result_id = current_id(root)
    except Exception as exc:  # shown, never swallowed: the pages and the reset must stay usable
        if not isinstance(exc, UserTestError):
            _log.exception("user test: storing failed")
        reason = str(exc) if isinstance(exc, UserTestError) else repr(exc)
        st.error(f"Ergebnis nicht gespeichert. {reason}")
        st.button("Erneut speichern", key="user_test_store_again")  # any rerun tries again
        return True
    st.success(f"Ihr Ergebnis ist gespeichert als **{result_id}**. Bitte notieren Sie die Kennung.")
    return False


def _render_reset(root: Path, *, unsaved: bool) -> None:
    if is_simulation_running(root):
        st.caption("Gesperrt, solange Earnie rechnet.")
        return
    if unsaved:
        st.warning("Das Ergebnis dieser Person ist nicht gespeichert und ginge verloren.")
        question = "Ohne gespeichertes Ergebnis fortfahren"
    elif current_id(root) is None:
        st.warning("Für diese Person gibt es noch kein Ergebnis.")
        question = "Ohne Ergebnis fortfahren"
    else:
        question = "Eingaben dieser Person löschen, Ergebnis behalten"
    confirmed = st.checkbox(question, key="user_test_reset_confirm")
    if st.button("Nächste Testperson", disabled=not confirmed, key="user_test_reset"):
        try:
            request_reset(root)
        except UserTestError as exc:
            st.error(str(exc))
            return
        st.rerun()
