"""What the page „Smarthome-Backend“ does: search, test, save, import.

Runs in a process of its own (``scripts/smarthome_job.py``), never in the daemon: a search lasts
seconds to minutes, and saving loads the new configuration to check it, which must not happen
in the daemon during a planning cycle. The functions are those of the Streamlit page.
"""
from __future__ import annotations

from math import isfinite
from pathlib import Path
from typing import Any, Callable

from integrations.integration_scanner import DiscoveredBackend, parse_lan_subnet_cidr, resolve_scan_hosts
from integrations.loxone_greenfield_import import HeatingPowerRequiredError
from runtime_store.dotenv_io import loxone_dotenv_conflict, read_loxone_credentials
from runtime_store.ehal_setup import BACKEND_HA, BACKEND_LOXONE, BACKEND_OPENEMS, backend_label, default_adapter_id
from runtime_store.migration.gate import migration_blocks_normal_startup, plan_for_active_config
from runtime_store.persist_paths import (
    resolve_backtesting_scenarios_json_path, resolve_components_json_path, resolve_config_json_path,
    resolve_dotenv_path, resolve_house_profiles_json_path, resolve_local_settings_json_path,
)
from settings.mqtt_settings import read_mqtt_login
from settings import system_settings
from ui import ehal_connection, ehal_greenfield_import, mqtt_connection, setup_dotenv
from ui.house_config_io import load_main_config
from ui.pages import page_smarthome_backend as shared
from ui.web import write_test

PASSWORD_AGAIN = (
    "Bitte das Passwort neu eingeben: Das gespeicherte gilt nur für die bisherige Adresse "
    "und den bisherigen Benutzer."
)


def _text(params: dict[str, Any], key: str) -> str:
    value = params.get(key, "")
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        raise ValueError(f"'{key}' ist kein einzeiliger Text.")
    return value


def _password(params: dict[str, Any], stored: str, *, same_target: bool) -> str:
    entered = _text(params, "password")
    if entered or not stored:
        return entered
    if not same_target:
        raise ValueError(PASSWORD_AGAIN)
    return stored


# --- search and test -----------------------------------------------------------------------


def _hit(hit: DiscoveredBackend) -> dict[str, Any]:
    backend = shared._KIND_TO_BACKEND[hit.kind]
    return {
        "backend": backend,
        "text": f"**{backend_label(backend)}** ({shared._describe_hit(hit)})",
        "ip": shared._loxone_host_for_credentials(hit) if backend == BACKEND_LOXONE else None,
    }


def scan(params: dict[str, Any]) -> dict[str, Any]:
    active = params.get("active") is True
    reachable = resolve_scan_hosts() is not None
    if active and not reachable:
        raise ValueError("Erweiterte Suche erst nach Angabe von `EARNIE_LAN_SUBNET` möglich.")
    hits = shared._run_scan(active=active)
    return {
        "hits": [_hit(hit) for hit in hits],
        "nothing": None if hits else shared.NOTHING_FOUND,
        "lan_hint": None if reachable else shared.LAN_SUBNET_HINT,
        "ha_hint": shared.BRIDGE_HA_HINT if not hits and shared._offer_ha_on_bridge() else None,
        "active_hint": shared.ACTIVE_SCAN_HINT if not hits and reachable and not active else None,
    }


def verify(_params: dict[str, Any]) -> dict[str, Any]:
    return {"lines": setup_dotenv.loxone_verify_lines(*setup_dotenv.run_loxone_setup_verify())}


# --- save ----------------------------------------------------------------------------------


def save_loxone(params: dict[str, Any]) -> dict[str, Any]:
    ip, user = _text(params, "ip").strip(), _text(params, "user").strip()
    old_ip, old_user, stored = read_loxone_credentials()
    password = _password(params, stored, same_target=(ip, user) == (old_ip, old_user))
    if error := setup_dotenv._save_loxone_credentials(ip, user, password, select_loxone_backend=True):
        raise ValueError(error)
    return {"message": "Loxone-Zugangsdaten gespeichert."}


def save_ha(params: dict[str, Any]) -> dict[str, Any]:
    data = load_main_config()
    ha = ehal_connection._ehal_block(data).get("ha")
    ehal_connection._persist_ha_connection(
        data,
        ha if isinstance(ha, dict) else {},
        adapter_id=_text(params, "adapter_id").strip() or default_adapter_id(BACKEND_HA),
    )
    return {"message": ehal_connection.HA_SAVED}


def save_openems(params: dict[str, Any]) -> dict[str, Any]:
    data = load_main_config()
    old = ehal_connection._ehal_block(data).get("openems")
    old = old if isinstance(old, dict) else {}
    values = {key: _text(params, key).strip() for key in ("base_url", "username", "ess_component", "adapter_id")}
    same = all(values[key] == str(old.get(key) or "") for key in ("base_url", "username"))
    values["password"] = _password(params, str(old.get("password") or ""), same_target=same)
    values["ess_component"] = values["ess_component"] or "ess0"
    values["adapter_id"] = values["adapter_id"] or default_adapter_id(BACKEND_OPENEMS)
    if error := ehal_connection.openems_form_error(values):
        raise ValueError(error)
    ehal_connection._persist_openems_connection(data, values)
    return {"message": ehal_connection.OPENEMS_SAVED}


def _port(params: dict[str, Any]) -> int:
    text = _text(params, "port").strip()
    if not (text.isascii() and text.isdigit()):
        raise ValueError("Port: ganze Zahl von 1 bis 65535 erwartet.")
    return int(text)


def _broker_password(params: dict[str, Any], block: dict[str, Any], old: dict[str, Any], user: str) -> str:
    if not user:
        return _text(params, "password")
    old_user, stored = read_mqtt_login()
    target = ("host", "port", "tls", "ca_file")
    known = mqtt_connection.broker_block(
        str(old.get("host") or ""), old.get("port"), tls=old.get("tls") is True,
        ca_file=str(old.get("ca_file") or ""), base_topic="",
    )
    same = user == old_user and all(block.get(key) == known.get(key) for key in target)
    return _password(params, stored, same_target=same)


def save_mqtt(params: dict[str, Any]) -> dict[str, Any]:
    data = load_main_config()
    block = mqtt_connection.broker_block(
        _text(params, "host"), _port(params), tls=params.get("tls") == "on",
        ca_file=_text(params, "ca_file"), base_topic=_text(params, "base_topic"),
    )
    user = _text(params, "username").strip()
    password = _broker_password(params, block, mqtt_connection.saved_broker_block(data), user)
    mqtt_connection.save_broker(data, block, user, password)
    return {"message": "MQTT gespeichert (`ehal.backend=mqtt`)."}


def take_over(params: dict[str, Any]) -> dict[str, Any]:
    """Credentials of another .env; only of a file the page has named."""
    label, conflict = _text(params, "label"), loxone_dotenv_conflict() or {"conflicts": []}
    path = next((item["path"] for item in conflict["conflicts"] if item["label"] == label), None)
    if path is None:
        raise ValueError("Diese Datei hat keine abweichenden Zugangsdaten mehr.")
    return {"message": setup_dotenv.take_over_loxone_dotenv(path, conflict["canonical_path"])}


def save_lan(params: dict[str, Any]) -> dict[str, Any]:
    cidr = _text(params, "cidr").strip()
    if parse_lan_subnet_cidr(cidr) is None:
        raise ValueError(shared.LAN_SUBNET_INVALID)
    shared._persist_lan_subnet(cidr)
    return {"message": f"EARNIE_LAN_SUBNET={cidr} gespeichert."}


def _heating_power(params: dict[str, Any]) -> float | None:
    value = params.get("heating_power_kw")
    if value is None:
        return None
    if type(value) not in (int, float) or not isfinite(value) or value < ehal_greenfield_import.HEATING_POWER_MIN_KW:
        raise ValueError(f"Heizleistung muss mindestens 0,1 kW sein (ist {value!r}).")
    return float(value)


def import_loxone(params: dict[str, Any]) -> dict[str, Any]:
    areas = ehal_greenfield_import.new_profile_grid_areas()
    area = _text(params, "grid_area")
    if areas is not None and area not in areas:
        raise ValueError("Netzbereich wählen — erst dann ist der Import möglich.")
    try:
        report = ehal_greenfield_import.import_from_miniserver(
            None if areas is None else area, _heating_power(params)
        )
    except HeatingPowerRequiredError:
        return {"needs_heating_power": ehal_greenfield_import.HEATING_POWER_MISSING}
    text = ehal_greenfield_import.report_text(report)
    return {"message": f"{ehal_greenfield_import._IMPORT_SAVED_FLASH}\n\n{text}"}


def _written_files() -> list[Path]:
    return [Path(path) for path in (
        resolve_dotenv_path(), resolve_config_json_path(), resolve_components_json_path(),
        resolve_house_profiles_json_path(), resolve_backtesting_scenarios_json_path(),
    )]


def _is_mqtt_released() -> bool:
    path = resolve_local_settings_json_path()
    return system_settings.load_mqtt_setpoints_confirmed(system_settings.load_local_settings_document(path), path)


def _check_start() -> None:
    plan = plan_for_active_config()
    if migration_blocks_normal_startup(plan):
        raise ValueError(
            "Das Ergebnis bräuchte zuerst eine Migration der Konfiguration "
            f"({', '.join(plan.pending_step_ids)}), sonst startet Earnie nicht mehr."
        )


def _contents() -> dict[Path, bytes | None]:
    return {path: path.read_bytes() if path.is_file() else None for path in _written_files()}


def _put_back(before: dict[Path, bytes | None], was_released: bool) -> bool:
    now = _contents()
    changed = [path for path, old in before.items() if now[path] != old]
    for path in changed:
        if before[path] is None:
            path.unlink()
        else:
            path.write_bytes(before[path])
    withdrawn = was_released and not _is_mqtt_released()
    if withdrawn:
        system_settings.restore_mqtt_setpoint_confirmation(resolve_local_settings_json_path())
    return bool(changed) or withdrawn


def run(params: dict[str, Any]) -> dict[str, Any]:
    """Run ``params["job"]``. A saving one leaves every file as it was when it fails."""
    if params["job"] in READING:
        return READING[params["job"]](params)
    before, was_released = _contents(), _is_mqtt_released()
    try:
        answer = WRITING[params["job"]](params)
        _check_start()
        return answer
    except Exception as exc:
        if not _put_back(before, was_released):
            raise
        raise ValueError(f"Nicht gespeichert, die bisherige Konfiguration gilt weiter. Grund: {exc}") from exc


READING: dict[str, Callable] = {"scan": scan, "verify": verify, "save_lan": save_lan, "write_test": write_test.run}
# After these the daemon needs a restart: it reads .env and checks the backend at its start only.
WRITING: dict[str, Callable] = {
    "save_loxone": save_loxone,
    "save_ha": save_ha,
    "save_openems": save_openems,
    "save_mqtt": save_mqtt,
    "take_over": take_over,
    "import": import_loxone,
}
