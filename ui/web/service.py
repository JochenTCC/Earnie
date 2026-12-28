"""Page „Optimierer-Dienst“ for the browser: state, write access, restart, solver, log, statistics.

Texts and rules come from ``ui/pages/page_daemon.py`` and the views it uses.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import config
from runtime_store import ui_variant
from runtime_store.ehal_setup import BACKEND_MQTT, active_ehal_backend
from runtime_store.main_daemon import status
from runtime_store.optimize_request import (
    OptimizeRequestError, plan_inputs_changed_since_last_run, request_optimize,
)
from runtime_store.persist_paths import log_file
from runtime_store.shadow.mode import is_shadow_mode
from runtime_store.usage_ping import is_kill_switch_off, load_state, set_consent
from settings import system_settings
from settings.json_io import read_json_dict
from ui import doc_links
from ui import earnie_points_view as points
from ui import usage_ping_consent as usage
from ui.pages import page_daemon as shared
from ui.solver_performance_view import performance_lines
from ui.web import consumption
from ui.web.panels import flag
from ui.web.restart import RESTARTING, check_no_upload, restart_soon

HELP = (
    "Der Optimierer-Dienst `main.py` plant und schreibt die Steuerwerte. Er liefert auch diese "
    "Oberfläche aus und läuft deshalb, solange du sie siehst: Du kannst ihn hier neu starten, aber "
    "nicht anhalten. Damit Earnie nichts an die Anlage schreibt, schalte den Silent-Modus ein."
)


def mqtt_unconfirmed() -> bool:
    """True with MQTT until setpoints are allowed; read from the files like ``silent_mode``."""
    if active_ehal_backend(read_json_dict(config.CONFIG.config_path)) != BACKEND_MQTT:
        return False
    path = config.CONFIG.local_settings_path
    return not system_settings.load_mqtt_setpoints_confirmed(
        system_settings.load_local_settings_document(path), path
    )


def silent_mode() -> bool:
    """Read from the files: this process keeps its configuration until the next planning cycle."""
    if is_shadow_mode() or mqtt_unconfirmed():
        return True
    path = config.CONFIG.local_settings_path
    return system_settings.load_silent_mode(
        read_json_dict(config.CONFIG.config_path), system_settings.load_local_settings_document(path), path
    )


def _performance() -> dict[str, Any]:
    try:
        lines, warning = performance_lines(datetime.now())
    except (OSError, ValueError) as exc:
        return {"lines": [], "warning": f"Laufstatistik nicht lesbar: {exc}"}
    return {"lines": lines, "warning": warning}


def _usage() -> dict[str, Any]:
    kill = is_kill_switch_off()
    try:
        preview, error = usage.payload_json(), None
    except ValueError as exc:
        preview, error = None, f"Vorschau nicht möglich (Zustand in runtime/usage_ping.json prüfen): {exc}"
    return {
        "on": str(load_state().get("consent") or "unset") == "on",
        "disabled": kill,
        "label": usage.TOGGLE_LABEL,
        "caption": usage.settings_caption(kill),
        "help": usage.TOGGLE_HELP,
        "fields": usage.FIELDS_CAPTION,
        "preview": preview,
        "error": error,
        "points": usage.POINTS_EXPLANATION,
    }


def _points() -> dict[str, Any]:
    result, error = points.points_or_error()
    return {
        "caption": points.POINTS_CAPTION,
        "error": error,
        "total": None if result is None else int(result["total"]),
        "rows": [] if result is None else [list(row.values()) for row in points.breakdown_rows(result)],
    }


def _mqtt_release() -> dict[str, str]:
    return {
        "warning": shared.MQTT_RELEASE_WARNING,
        "check": shared.MQTT_RELEASE_CHECK,
        "button": shared.MQTT_RELEASE_BUTTON,
    }


def page(message: str | None = None) -> dict[str, Any]:
    daemon, shadow, unconfirmed = status(), is_shadow_mode(), mqtt_unconfirmed()
    docs = doc_links.get_page_docs("optimizer-daemon")
    return {
        "title": shared.PAGE_TITLE,
        "help": f"{HELP}\n\n{doc_links.markdown_doc_link(docs.primary)}",
        "message": message,
        "error": shared.ehal_write_error_text(),
        "status": shared.status_text(daemon),
        "silent": {
            "on": silent_mode(),
            "disabled": shadow or unconfirmed,
            "label": shared.SILENT_LABEL,
            "caption": shared.silent_caption(shadow, unconfirmed),
        },
        "mqtt_release": _mqtt_release() if unconfirmed and not shadow else None,
        "recompute": {
            "enabled": plan_inputs_changed_since_last_run(),
            "label": shared.RECOMPUTE_LABEL,
            "help": shared.RECOMPUTE_HELP,
        },
        "consumption": consumption.section(),
        "performance": _performance(),
        "usage": _usage(),
        "points": _points(),
        "switch_ui": shared.SWITCH_TO_STREAMLIT if ui_variant.switch_available() else None,
        "log": {"levels": list(shared._LOG_LEVELS), "shown": shared._LOG_LEVELS_DEFAULT,
                "lines": shared._LOG_TAIL_LINES, "path": log_file()},
    }


def log(params: dict[str, str]) -> dict[str, Any]:
    """Tail of the service log; ``levels`` is a list with commas."""
    levels = set(filter(None, params.get("levels", "").split(",")))
    if unknown := levels - set(shared._LOG_LEVELS):
        raise ValueError(f"Unbekannte Log-Level: {', '.join(sorted(unknown))}.")
    text, error = shared.read_earnie_log_tail(log_file())
    if error:
        return {"text": None, "note": error}
    if not text:
        return {"text": None, "note": "Logdatei ist leer."}
    shown = shared.filter_log_lines(text, levels)
    total, count = len(text.splitlines()), len(shown.splitlines())
    note = f"Anzeige: {count} von {total} Zeilen (Level-Filter)." if count < total else None
    return {"text": shown, "note": note}


# --- inputs --------------------------------------------------------------------------------


def _with_run(text: str) -> str:
    try:
        request_optimize()
    except OptimizeRequestError as exc:
        return f"{text} Das gilt erst ab dem nächsten Takt ({exc})."
    return f"{text} Das gilt ab dem Lauf, der jetzt startet."


def _change_silent(body: dict[str, Any]) -> str:
    if is_shadow_mode():
        raise ValueError("Im Shadow-Modus lässt sich der Silent-Modus nicht umschalten.")
    if mqtt_unconfirmed():
        raise ValueError("Sollwerte über MQTT sind noch nicht freigegeben: Der Silent-Modus bleibt eingeschaltet.")
    silent = flag(body)
    system_settings.write_silent_mode_to_local_settings(config.CONFIG.local_settings_path, silent)
    text = (
        "Silent-Modus aktiv — keine Schreibzugriffe."
        if silent else "Loud-Modus: Die Anlage erhält Sollwerte."
    )
    return _with_run(text)


def _release_mqtt(body: dict[str, Any]) -> str:
    if is_shadow_mode():
        raise ValueError("Im Shadow-Modus lassen sich Sollwerte nicht freigeben.")
    if not mqtt_unconfirmed():
        raise ValueError("Es gibt nichts freizugeben. Bitte die Seite neu laden.")
    if body.get("fallback_ready") is not True:
        raise ValueError("Bitte zuerst bestätigen, dass der Rückfall im Smarthome eingerichtet ist.")
    system_settings.confirm_mqtt_setpoints(config.CONFIG.local_settings_path)
    return _with_run("Loud-Modus: Earnie sendet Sollwerte über MQTT.")


def _recompute(_body: dict[str, Any]) -> str:
    try:
        request_optimize()
    except OptimizeRequestError as exc:
        raise ValueError(str(exc)) from exc
    return shared.RECOMPUTE_DONE


def _restart(_body: dict[str, Any]) -> str:
    check_no_upload()
    restart_soon()
    return RESTARTING


def _switch_ui(_body: dict[str, Any]) -> str:
    check_no_upload()
    ui_variant.choose(ui_variant.STREAMLIT)
    ui_variant.restart_with_chosen_variant()
    return shared.SWITCHING


def _change_usage(body: dict[str, Any]) -> None:
    if is_kill_switch_off():
        raise ValueError("Die Nutzungsstatistik ist mit EARNIE_USAGE_PING=off abgeschaltet.")
    set_consent("on" if flag(body) else "off")


INPUTS = {"silent": _change_silent, "mqtt_release": _release_mqtt, "recompute": _recompute, "restart": _restart, "switch_ui": _switch_ui, "usage_ping": _change_usage}


def change(body: dict[str, Any]) -> dict[str, Any]:
    kind = body["kind"]
    answer = page(INPUTS[kind](body))
    return {**answer, "restarting": kind == "restart", "switching": kind == "switch_ui"}
