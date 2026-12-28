"""Daemon Control: Start/Stop/Restart des main.py-Optimierer-Dienstes."""
from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import config
from runtime_store import run_state, ui_variant
from runtime_store.optimize_request import (
    OptimizeRequestError,
    plan_inputs_changed_since_last_run,
    request_optimize,
)
from runtime_store.main_daemon import (
    DaemonError,
    DaemonStatus,
    restart,
    start,
    status,
    stop,
)
from runtime_store.persist_paths import log_file, resolve_local_settings_json_path
from runtime_store.shadow.mode import is_shadow_mode
from settings.system_settings import confirm_mqtt_setpoints, write_silent_mode_to_local_settings
from ui.frontend import is_web_editor, st
from ui.number_format import format_decimal
from ui.flash import flash
from ui.help_hint import render_page_title_with_help
from ui.runtime_config import reload_runtime_config

_HELP = (
    "Startet, stoppt oder startet den Hintergrunddienst `main.py` neu. "
    "Produktions-Steuerwerte schreibt nur der laufende Dienst. "
    "Vor dem Start wird geprüft, ob bereits eine Instanz läuft (`runtime/main.lock`). "
    "Das Dienst-Log (`earnie.log`) zeigt die letzten Zeilen zum Diagnose-Blick; "
    "Log-Level sind filterbar (Standard: INFO und höher); die Anzeige aktualisiert "
    "sich alle 10 Sekunden."
)

PAGE_TITLE = "🛠️ Optimierer-Dienst"
_STATE_LABELS = {
    "running": "läuft",
    "stopped": "gestoppt",
    "unknown": "unbekannt",
}

_LOG_TAIL_LINES = 200
_LOG_TAIL_READ_BYTES = 256 * 1024
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_LOG_LEVELS_DEFAULT = ["INFO", "WARNING", "ERROR", "CRITICAL"]
_LOG_LEVEL_RE = re.compile(r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]")
_LOG_FRAGMENT_RUN_EVERY = timedelta(seconds=10)
_LOG_ANCHOR_ID = "daemon-log-top"
_LOG_SCROLL_PENDING_KEY = "daemon_log_scroll_top"


def parse_log_level(line: str) -> str | None:
    """Return bracket log level from a line, or None if absent."""
    match = _LOG_LEVEL_RE.search(line)
    return match.group(1) if match else None


def filter_log_lines(text: str, levels: set[str]) -> str:
    """Keep lines whose ``[LEVEL]`` is in ``levels``; lines without a level stay."""
    if not text:
        return text
    kept: list[str] = []
    for line in text.splitlines():
        level = parse_log_level(line)
        if level is None or level in levels:
            kept.append(line)
    return "\n".join(kept)


def read_earnie_log_tail(
    path: str | Path | None = None,
    *,
    max_lines: int = _LOG_TAIL_LINES,
    max_bytes: int = _LOG_TAIL_READ_BYTES,
) -> tuple[str | None, str | None]:
    """Return ``(tail_text, error)``. Missing/unreadable → ``(None, message)``."""
    if max_lines < 1:
        raise ValueError("max_lines must be >= 1")
    if max_bytes < 1:
        raise ValueError("max_bytes must be >= 1")
    target = Path(path) if path is not None else Path(log_file())
    if not target.is_file():
        return None, f"Logdatei nicht gefunden: `{target}`"
    try:
        size = target.stat().st_size
        with target.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
                chunk = handle.read(max_bytes)
                nl = chunk.find(b"\n")
                if nl >= 0:
                    chunk = chunk[nl + 1 :]
            else:
                chunk = handle.read()
        text = chunk.decode("utf-8", errors="replace")
    except OSError as exc:
        return None, f"Logdatei nicht lesbar: {exc}"
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    return "\n".join(lines), None


def format_last_run() -> str:
    state = run_state.load_run_state()
    if not state:
        return "kein Laufzustand vorhanden"
    completed = state.get("completed_at")
    if not completed:
        return "kein completed_at"
    age = run_state.age_seconds(state)
    if age is None:
        return str(completed)
    if age < 120:
        return f"{completed} (vor {age:.0f} s)"
    if age < 3600:
        return f"{completed} (vor {age / 60:.0f} min)"
    return f"{completed} (vor {format_decimal(age / 3600, 1)} h)"


def status_text(daemon: DaemonStatus) -> str:
    label = _STATE_LABELS.get(daemon.state, daemon.state)
    pid_text = str(daemon.pid) if daemon.pid is not None else "—"
    return (
        f"**Status:** {label}  \n"
        f"**PID:** {pid_text}  \n"
        f"**Lock:** `{daemon.lock_path}`  \n"
        f"**Letzter Optimierungslauf:** {format_last_run()}"
    )


def _render_status(daemon: DaemonStatus) -> None:
    st.markdown(status_text(daemon))


SILENT_LABEL = "Silent-Modus"
SILENT_HELP = "Persistiert in runtime/local_settings.json (silent_mode)."


MQTT_RELEASE_WARNING = (
    "Mit der Freigabe steuert Earnie Batterie, Wallbox und Verbraucher über den MQTT-Broker. "
    "Fällt Earnie aus, bleibt ohne Rückfall im Smarthome der letzte Sollwert im Gerät stehen, "
    "z. B. eine erzwungene Entladung. Einrichtung: Doku „MQTT-Broker“, Abschnitt "
    "„Rückfall im Smarthome“."
)
MQTT_RELEASE_CHECK = (
    "Mein Smarthome nimmt eigene sichere Werte, wenn `status` nicht `online` ist oder der "
    "Heartbeat länger als 60 Sekunden ausbleibt."
)
MQTT_RELEASE_BUTTON = "Sollwerte über MQTT freigeben"
MQTT_RELEASED = (
    "Loud-Modus: Earnie sendet Sollwerte über MQTT, sobald der nächste Durchlauf fertig ist."
)


def silent_caption(shadow: bool, unconfirmed: bool) -> str:
    if shadow:
        return (
            "Shadow-Modus (`EARNIE_SHADOW=1`): Silent-Umschalter deaktiviert — "
            "keine Sollwert-Schreibzugriffe."
        )
    if unconfirmed:
        return (
            "Backend MQTT: Earnie liest und plant, sendet aber noch keine Sollwerte. "
            "Der Silent-Modus bleibt eingeschaltet, bis du das Senden unten freigibst."
        )
    return (
        "Silent-Modus: keine Sollwert-Schreibzugriffe. "
        "Loud-Modus: Schreiben nur, solange der Optimierer-Dienst läuft."
    )


def _render_silent_mode_toggle() -> None:
    shadow = is_shadow_mode()
    unconfirmed = config.awaits_mqtt_confirmation()
    current = bool(config.is_silent_mode())
    st.subheader("Schreibzugriffe")
    st.caption(silent_caption(shadow, unconfirmed))
    st.session_state["daemon_silent_mode"] = current
    st.toggle(
        SILENT_LABEL,
        disabled=shadow or unconfirmed,
        key="daemon_silent_mode",
        on_change=_save_silent_mode,
        help=SILENT_HELP,
    )
    if unconfirmed and not shadow:
        _render_mqtt_confirmation()


def _render_mqtt_confirmation() -> None:
    st.warning(MQTT_RELEASE_WARNING)
    ready = st.checkbox(MQTT_RELEASE_CHECK, key="daemon_mqtt_fallback_ready")
    st.button(
        MQTT_RELEASE_BUTTON,
        key="daemon_mqtt_confirm",
        disabled=not ready,
        on_click=_allow_mqtt_setpoints,
    )


def _allow_mqtt_setpoints() -> None:
    if is_shadow_mode() or not st.session_state.get("daemon_mqtt_fallback_ready"):
        return
    confirm_mqtt_setpoints(resolve_local_settings_json_path())
    reload_runtime_config()
    flash("warning", MQTT_RELEASED)


def _save_silent_mode() -> None:
    if is_shadow_mode() or config.awaits_mqtt_confirmation():
        return
    silent = bool(st.session_state["daemon_silent_mode"])
    write_silent_mode_to_local_settings(resolve_local_settings_json_path(), silent)
    reload_runtime_config()
    if silent:
        flash("success", "Silent-Modus aktiv — keine Schreibzugriffe.")
    else:
        flash(
            "warning",
            "Loud-Modus: Die Anlage erhält Sollwerte, sobald der Optimierer-Dienst läuft.",
        )


def _scroll_to_log_top() -> None:
    st.html(
        f"""
        <script>
        (function() {{
          const el = document.getElementById('{_LOG_ANCHOR_ID}');
          if (el) {{
            el.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
            return;
          }}
          const main = window.parent.document.querySelector('section.main');
          if (main) {{
            main.scrollTo({{ top: 0, behavior: 'smooth' }});
          }}
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def _render_filtered_log(text: str, levels: set[str]) -> None:
    filtered = filter_log_lines(text, levels)
    total = len(text.splitlines())
    shown = len(filtered.splitlines()) if filtered else 0
    if shown < total:
        st.caption(f"Anzeige: {shown} von {total} Zeilen (Level-Filter).")
    st.code(filtered, language="log")


@st.fragment(run_every=_LOG_FRAGMENT_RUN_EVERY)
def _render_log_tail_fragment() -> None:
    st.markdown(
        f'<div id="{_LOG_ANCHOR_ID}"></div>',
        unsafe_allow_html=True,
    )
    if st.session_state.pop(_LOG_SCROLL_PENDING_KEY, False):
        _scroll_to_log_top()
    selected = st.multiselect(
        "Log-Level",
        options=list(_LOG_LEVELS),
        default=_LOG_LEVELS_DEFAULT,
        key="daemon_log_levels",
        help="Zeilen ohne [LEVEL] bleiben immer sichtbar.",
    )
    if st.button("Aktualisieren", key="daemon_log_refresh_top"):
        st.rerun()
    text, err = read_earnie_log_tail(log_file())
    if err:
        st.info(err)
    elif not text:
        st.caption("Logdatei ist leer.")
    else:
        _render_filtered_log(text, set(selected))
    col_refresh, col_top = st.columns(2)
    with col_refresh:
        if st.button("Aktualisieren", key="daemon_log_refresh_bottom", width="stretch"):
            st.rerun()
    with col_top:
        if st.button("Gehe nach Oben", key="daemon_log_go_top", width="stretch"):
            st.session_state[_LOG_SCROLL_PENDING_KEY] = True
            st.rerun()


def _render_log_section() -> None:
    st.subheader("Dienst-Log")
    path = log_file()
    with st.expander(
        f"earnie.log — letzte {_LOG_TAIL_LINES} Zeilen",
        expanded=False,
        key="daemon_log_expander",
    ):
        st.caption(f"Pfad: `{path}` · Auto-Aktualisierung alle 10 s")
        _render_log_tail_fragment()


def ehal_write_error_text() -> str | None:
    from integrations.ehal_live import load_write_error

    ehal_err = load_write_error()
    if not ehal_err:
        return None
    return (
        f"EHAL Schreibfehler: {ehal_err.get('message', '?')} "
        f"({', '.join(ehal_err.get('failed_fields') or [])})"
    )


def _warn_ehal_write_error() -> None:
    if text := ehal_write_error_text():
        st.warning(text)


def _render_lifecycle_buttons(*, running: bool, stopped: bool) -> tuple[bool, bool, bool]:
    col_start, col_stop, col_restart = st.columns(3)
    with col_start:
        do_start = st.button(
            "Start",
            type="primary",
            disabled=running,
            width="stretch",
            key="daemon_start",
        )
    with col_stop:
        do_stop = st.button(
            "Stop",
            disabled=stopped,
            width="stretch",
            key="daemon_stop",
        )
    with col_restart:
        do_restart = st.button(
            "Neustart",
            width="stretch",
            key="daemon_restart",
        )
    return do_start, do_stop, do_restart


def _run_lifecycle_actions(*, do_start: bool, do_stop: bool, do_restart: bool) -> None:
    try:
        if do_start:
            with st.spinner("Starte main.py …"):
                start()
            flash("success", "main.py gestartet.")
            st.rerun()
        if do_stop:
            with st.spinner("Stoppe main.py …"):
                stop()
            flash("success", "main.py gestoppt.")
            st.rerun()
        if do_restart:
            with st.spinner("Starte main.py neu …"):
                restart()
            flash("success", "main.py neu gestartet.")
            st.rerun()
    except DaemonError as exc:
        st.error(str(exc))


RECOMPUTE_LABEL = "Jetzt neu berechnen"
RECOMPUTE_DONE = "Neuberechnung angefordert."
RECOMPUTE_HELP = (
    "Startet sofort einen Optimierungslauf, statt auf den nächsten "
    "Viertelstunden-Takt zu warten. Aktiv, sobald eine Konfigurationsdatei "
    "seit dem letzten Lauf geändert wurde und der Dienst läuft."
)


SWITCH_TO_STREAMLIT = "Zur Streamlit-Oberfläche wechseln (Entwicklung)"
SWITCH_TO_WEB = "Zur neuen Oberfläche wechseln (Entwicklung)"
SWITCHING = "Earnie startet mit der anderen Oberfläche neu. Das dauert bis zu einer Minute."


def _render_ui_switch() -> None:
    if is_web_editor() or not ui_variant.switch_available():
        return
    if not st.button(SWITCH_TO_WEB, width="stretch", key="daemon_switch_ui"):
        return
    try:
        with st.spinner("Stoppe main.py …"):
            stop()
        ui_variant.choose(ui_variant.WEB)
    except (DaemonError, ValueError, OSError) as exc:
        st.error(str(exc))
        return
    ui_variant.restart_with_chosen_variant()
    st.info(f"{SWITCHING} Bitte die Seite danach neu laden.")


def _render_recompute_button(*, running: bool) -> None:
    changed = running and plan_inputs_changed_since_last_run()
    if st.button(
        RECOMPUTE_LABEL,
        disabled=not changed,
        width="stretch",
        key="daemon_recompute",
        help=RECOMPUTE_HELP,
    ):
        try:
            request_optimize()
        except OptimizeRequestError as exc:
            st.error(str(exc))
        else:
            flash("success", RECOMPUTE_DONE)
            st.rerun()


def render() -> None:
    reload_runtime_config()
    render_page_title_with_help(
        PAGE_TITLE,
        _HELP,
        key="daemon_help",
        page_docs_key="optimizer-daemon",
    )
    st.caption("Lebenszyklus von `main.py` (Start / Stop / Neustart).")
    _warn_ehal_write_error()

    daemon = status()
    _render_status(daemon)
    _render_silent_mode_toggle()
    do_start, do_stop, do_restart = _render_lifecycle_buttons(
        running=daemon.state == "running",
        stopped=daemon.state == "stopped",
    )
    _run_lifecycle_actions(do_start=do_start, do_stop=do_stop, do_restart=do_restart)
    _render_recompute_button(running=daemon.state == "running")
    _render_ui_switch()
    st.divider()
    from ui.solver_performance_view import render_solver_performance

    render_solver_performance()
    st.divider()
    _render_log_section()
    st.divider()
    from ui.earnie_points_view import render_earnie_points
    from ui.usage_ping_consent import render_usage_ping_settings

    render_usage_ping_settings()
    render_earnie_points()
