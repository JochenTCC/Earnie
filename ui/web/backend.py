"""Page „Smarthome-Backend“ for the browser: connection to Loxone, Home Assistant, OpenEMS or MQTT.

Passwords never go to the browser, only whether one is stored. The actions run in a process of
their own (``ui/web/backend_jobs.py``).
"""
from __future__ import annotations

import json
import threading
from typing import Any

from runtime_store.dotenv_io import loxone_dotenv_conflict, read_loxone_credentials
from runtime_store.ehal_setup import (
    BACKEND_HA, BACKEND_LOXONE, BACKEND_MQTT, BACKEND_OPENEMS, active_ehal_backend, backend_label,
    resolve_adapter_id,
)
from runtime_store.loxone_auth_error import needs_loxone_auth_recovery
from runtime_store.loxone_callback_status import format_loxone_callback_caption
from runtime_store.persist_paths import resolve_dotenv_path
from runtime_store.shadow.mode import is_shadow_config_readonly, is_shadow_mode
from settings.mqtt_settings import DEFAULT_BASE_TOPIC, PORT_PLAIN, read_mqtt_login
from ui import doc_links, ehal_connection, ehal_greenfield_import, mqtt_connection, setup_dotenv
from ui.house_config_io import load_main_config
from ui.pages import page_smarthome_backend as shared
from ui.setup_readiness import is_sb_configured
from ui.web.jobs import run_script
from ui.web.restart import RESTARTING, check_no_upload, check_restart, restart_soon
from ui.web.service import mqtt_unconfirmed

_JOB_TIMEOUT_SEC = 600  # the port scan of a whole home network takes some minutes
# Without a restart afterwards; the write test belongs to the page EHAL-Com.
_READING = ("scan", "verify", "save_lan", "write_test")
_WRITING = ("save_loxone", "save_ha", "save_openems", "save_mqtt", "take_over", "import")
_job_running = threading.Lock()


def _field(key: str, label: str, value: str = "", **more: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "value": value, **more}


def _password_field(stored: bool) -> dict[str, Any]:
    hint = "gesetzt — leer lassen, um es zu behalten" if stored else "fehlt"
    return _field("password", "Passwort", type="password", placeholder=hint)


def _mqtt_form(block: dict[str, Any]) -> dict[str, Any]:
    texts = mqtt_connection
    user, password = read_mqtt_login()
    return {
        "captions": [texts.FORM_CAPTION],
        "fields": [
            _field("host", texts.HOST_LABEL, str(block.get("host") or ""), placeholder="192.168.1.20", help=texts.HOST_HELP),
            _field("port", "Port", str(block.get("port") or PORT_PLAIN), type="number", min=1, max=65535, help=texts.PORT_HELP),
            _field("tls", texts.TLS_LABEL, type="checkbox", checked=block.get("tls") is True, help=texts.TLS_HELP),
            _field("ca_file", texts.CA_LABEL, str(block.get("ca_file") or ""), help=texts.CA_HELP),
            _field("base_topic", texts.TOPIC_LABEL, str(block.get("base_topic") or DEFAULT_BASE_TOPIC), help=texts.TOPIC_HELP),
            _field("username", "Benutzer", user),
            _password_field(bool(password)),
        ],
    }


def _forms() -> dict[str, dict[str, Any]]:
    data = load_main_config()
    ehal = ehal_connection._ehal_block(data)
    openems = ehal.get("openems") if isinstance(ehal.get("openems"), dict) else {}
    ip, user, password = read_loxone_credentials()

    def adapter(backend: str) -> dict[str, Any]:
        return _field("adapter_id", "adapter_id", resolve_adapter_id(ehal.get("adapter_id"), backend))

    return {
        BACKEND_LOXONE: {
            "captions": [f"Zieldatei: `{resolve_dotenv_path()}`"],
            "fields": [
                _field("ip", "Miniserver-IP", ip, placeholder="192.168.178.1", help=setup_dotenv.LOXONE_IP_HELP),
                _field("user", "Benutzername", user),
                _password_field(bool(password)),
            ],
        },
        BACKEND_HA: {"captions": [ehal_connection.HA_CAPTION], "fields": [adapter(BACKEND_HA)]},
        BACKEND_OPENEMS: {
            "captions": [ehal_connection.OPENEMS_CAPTION, ehal_connection.OPENEMS_WALLBOX_CAPTION],
            "fields": [
                _field("base_url", "OpenEMS Base-URL", str(openems.get("base_url") or ""),
                       placeholder="http://openems-edge:8084", help=ehal_connection.OPENEMS_URL_HELP),
                _field("username", "Benutzername", str(openems.get("username") or "")),
                _password_field(bool(openems.get("password"))),
                _field("ess_component", "ESS-Komponente", str(openems.get("ess_component") or "ess0")),
                adapter(BACKEND_OPENEMS),
            ],
        },
        BACKEND_MQTT: _mqtt_form(mqtt_connection.saved_broker_block(data)),
    }


def _shadow_text() -> str | None:
    if not is_shadow_mode():
        return None
    return f"Shadow — Feed (kein Backend-Probe)\n\n{shared.shadow_caption(is_shadow_config_readonly())}"


def _import_section(backend: str) -> dict[str, Any]:
    if backend != BACKEND_LOXONE:
        return {"note": shared.no_import_text(backend)}
    areas = ehal_greenfield_import.new_profile_grid_areas()
    return {
        "note": None,
        "caption": ehal_greenfield_import.IMPORT_CAPTION,
        "hint": ehal_greenfield_import._IMPORT_HINT,
        "area_label": ehal_greenfield_import.GRID_AREA_LABEL,
        "area_help": ehal_greenfield_import.GRID_AREA_HELP,
        "power_label": ehal_greenfield_import.HEATING_POWER_LABEL,
        "power_help": ehal_greenfield_import.HEATING_POWER_HELP,
        "areas": None if areas is None else [[key, area["label"]] for key, area in areas.items()],
    }


def _conflicts() -> list[dict[str, str]]:
    conflict = loxone_dotenv_conflict()
    if not conflict:
        return []
    return [
        {
            "label": item["label"],
            "path": item["path"],
            "text": setup_dotenv.loxone_conflict_text(item["path"], conflict["canonical_path"]),
        }
        for item in conflict["conflicts"]
    ]


def _status_notices(backend: str) -> list[dict[str, str]]:
    if backend != BACKEND_MQTT:
        return []
    found = mqtt_connection.mqtt_status_notices(unconfirmed=mqtt_unconfirmed(), findings=False)
    return [{"kind": kind, "text": text} for kind, text in found]


def page() -> dict[str, Any]:
    backend, configured = active_ehal_backend(), is_sb_configured()
    shadow = _shadow_text()
    docs = doc_links.get_page_docs("smarthome-backend")
    return {
        "title": shared.PAGE_TITLE,
        "help": f"{shared._SB_HELP}\n\n{doc_links.markdown_doc_link(docs.primary)}",
        "shadow": shadow,
        "configured": configured,
        "active": backend if configured else None,
        "status": shared.chosen_text(backend) if configured else None,
        "notices": _status_notices(backend) if configured else [],
        "released": shared.RELEASED_CAPTION,
        "callback": format_loxone_callback_caption() if backend == BACKEND_LOXONE else None,
        "recovery": needs_loxone_auth_recovery(),
        "labels": {key: backend_label(key) for key in (BACKEND_LOXONE, BACKEND_HA, BACKEND_OPENEMS, BACKEND_MQTT)},
        "forms": _forms(),
        "conflicts": _conflicts(),
        "import": _import_section(backend) if configured and not shadow else None,
    }


def run_job(raw: bytes) -> dict[str, Any]:
    """One action at a time; the server calls this outside its builder thread."""
    params = json.loads(raw)
    job = params.get("job") if isinstance(params, dict) else None
    if job not in (*_READING, *_WRITING):
        raise ValueError(f"Unbekannte Aktion: {job!r}.")
    if is_shadow_mode():
        raise ValueError(shared.shadow_caption(is_shadow_config_readonly()))
    if not _job_running.acquire(blocking=False):
        raise ValueError("Es läuft schon eine Suche, ein Test oder ein Speichern. Bitte kurz warten.")
    try:
        if job in _WRITING:
            check_no_upload()
            check_restart()  # before anything is written
        answer = run_script("scripts.smarthome_job", raw, timeout_sec=_JOB_TIMEOUT_SEC, name="Der Vorgang")
        if job in _WRITING and "needs_heating_power" not in answer:
            restart_soon()
            answer = {"message": f"{answer['message']} {RESTARTING}", "done": answer["message"], "restarting": True}
        return answer
    finally:
        _job_running.release()
