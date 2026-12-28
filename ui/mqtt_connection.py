"""MQTT broker: connection form and state of the connection."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import config
from integrations.ehal_live import reset_adapter_cache
from integrations.ehal_write import drop_setpoints_of
from integrations.mqtt_status import (
    STATE_CONFIG_ERROR,
    STATE_CONNECTED,
    STATE_CONNECTING,
    STATE_ERROR,
    STATE_IN_USE,
    load_mqtt_status,
)
from runtime_store.dotenv_io import write_mqtt_dotenv
from runtime_store.ehal_setup import BACKEND_MQTT, mqtt_settings_error, resolve_adapter_id
from runtime_store.main_daemon import status as daemon_status
from runtime_store.persist_paths import resolve_local_settings_json_path
from settings.mqtt_settings import (
    DEFAULT_BASE_TOPIC,
    PASSWORD_ENV,
    PORT_PLAIN,
    PORT_TLS,
    USER_ENV,
    MqttSettingsError,
    parse_mqtt_block,
    read_mqtt_login,
)
from settings.system_settings import withdraw_mqtt_setpoint_confirmation
from ui.flash import flash
from ui.frontend import st
from ui.house_config_io import load_main_config, save_main_config

Notice = tuple[str, str]

UNCONFIRMED_NOTICE = (
    "Sollwerte über MQTT sind noch nicht freigegeben: Earnie liest und plant, die Anlage wird "
    "**nicht** gesteuert. Erst im Smarthome den Rückfall einrichten, dann auf der Seite "
    "**Optimierer-Dienst** freigeben."
)
FORM_CAPTION = (
    "Die Adresse steht in `config.json` unter `ehal.mqtt`, Benutzer und Passwort in "
    "`config/.env`."
)
HOST_LABEL, HOST_HELP = "Adresse des Brokers", "Name oder IP-Adresse, ohne `mqtt://`."
PORT_HELP = f"Üblich: {PORT_PLAIN}, mit TLS {PORT_TLS}."
TLS_LABEL, TLS_HELP = "Verschlüsselt (TLS)", "Das Zertifikat des Brokers wird immer geprüft."
CA_LABEL = "CA-Datei (nur mit TLS)"
CA_HELP = "Dateiname im Config-Verzeichnis. Leer: Zertifikate des Systems."
TOPIC_LABEL = "Topic-Präfix"
TOPIC_HELP = "Jedes Earnie am selben Broker braucht ein eigenes Präfix."
MQTT_SAVED = (
    "MQTT gespeichert (`ehal.backend=mqtt`). Der Optimierer-Dienst verbindet sich "
    "innerhalb einer Minute nach dem nächsten Lauf oder sofort nach einem Neustart."
)
NO_LOGIN_WARNING = (
    "Der Broker wird **ohne Anmeldung** benutzt. Jedes Gerät im Heimnetz kann Earnie falsche "
    "Messwerte und dem Smarthome falsche Sollwerte vorgeben. Besser: am Broker einen Benutzer für Earnie anlegen und hier eintragen."
)


def _form_inputs(form_key: str, block: dict[str, Any]) -> tuple[dict[str, Any], str, str, bool]:
    user, password = read_mqtt_login()
    with st.form(form_key):
        host = st.text_input(
            HOST_LABEL,
            value=str(block.get("host") or ""),
            key=f"{form_key}_host",
            placeholder="192.168.1.20",
            help=HOST_HELP,
        )
        port = st.number_input(
            "Port",
            min_value=1,
            max_value=65535,
            value=int(block.get("port") or PORT_PLAIN),
            key=f"{form_key}_port",
            help=PORT_HELP,
        )
        tls = st.checkbox(
            TLS_LABEL,
            value=bool(block.get("tls", False)),
            key=f"{form_key}_tls",
            help=TLS_HELP,
        )
        ca_file = st.text_input(
            CA_LABEL,
            value=str(block.get("ca_file") or ""),
            key=f"{form_key}_ca_file",
            help=CA_HELP,
        )
        base_topic = st.text_input(
            TOPIC_LABEL,
            value=str(block.get("base_topic") or DEFAULT_BASE_TOPIC),
            key=f"{form_key}_base_topic",
            help=TOPIC_HELP,
        )
        username = st.text_input("Benutzer", value=user, key=f"{form_key}_username")
        new_password = st.text_input(
            "Passwort", value=password, type="password", key=f"{form_key}_password"
        )
        submitted = st.form_submit_button("Speichern", type="primary", key=f"{form_key}_submit")
    values = broker_block(host, int(port), tls=bool(tls), ca_file=ca_file, base_topic=base_topic)
    return values, username.strip(), new_password, bool(submitted)


def broker_block(host: str, port: int, *, tls: bool, ca_file: str, base_topic: str) -> dict[str, Any]:
    """``ehal.mqtt`` as it is stored."""
    block: dict[str, Any] = {"host": host.strip(), "port": port, "tls": tls, "base_topic": base_topic.strip()}
    if ca_file.strip():
        block["ca_file"] = ca_file.strip()
    return block


def saved_broker_block(data: dict[str, Any]) -> dict[str, Any]:
    ehal = data.get("ehal") if isinstance(data.get("ehal"), dict) else {}
    return ehal.get("mqtt") if isinstance(ehal.get("mqtt"), dict) else {}


def save_broker(data: dict[str, Any], block: dict[str, Any], username: str, password: str) -> None:
    """Check and store address and login, backend=mqtt; ``MqttSettingsError`` / OSError on failure."""
    parse_mqtt_block(block, username=username, password=password)
    _persist(data, block, username, password)


def _persist(data: dict[str, Any], block: dict[str, Any], username: str, password: str) -> None:
    from ui.ehal_connection import _activate_battery_signals

    write_mqtt_dotenv(username, password)
    os.environ[USER_ENV] = username
    os.environ[PASSWORD_ENV] = password
    ehal = dict(data.get("ehal") or {})
    if ehal.get("backend") != BACKEND_MQTT:
        withdraw_mqtt_setpoint_confirmation(resolve_local_settings_json_path())
        drop_setpoints_of(BACKEND_MQTT)
    ehal["backend"] = BACKEND_MQTT
    ehal["adapter_id"] = resolve_adapter_id(ehal.get("adapter_id"), BACKEND_MQTT)
    ehal["mqtt"] = block
    _activate_battery_signals(BACKEND_MQTT)
    save_main_config({**data, "ehal": ehal})
    reset_adapter_cache()
    config.reinit_config(require_loxone_credentials=False)


def render_mqtt_connection_form(*, form_key: str = "ehal_mqtt_form") -> None:
    """Form that saves ``ehal.mqtt``, the login and backend=mqtt."""
    data = load_main_config()
    st.caption(FORM_CAPTION)
    values, username, password, submitted = _form_inputs(form_key, saved_broker_block(data))
    if not submitted:
        return
    try:
        save_broker(data, values, username, password)
    except MqttSettingsError as exc:
        st.error(str(exc))
        return
    except OSError as exc:
        st.error(f"Speichern fehlgeschlagen: {exc}")
        return
    flash("success", MQTT_SAVED)
    st.session_state.pop("sb_chosen_backend", None)
    st.rerun()


def _since_text(status: dict[str, Any]) -> str:
    try:
        since = datetime.fromisoformat(str(status.get("since")))
    except ValueError:
        return ""
    return f" seit {since.astimezone().strftime('%d.%m. %H:%M:%S')}"


def _state_notice(status: dict[str, Any]) -> Notice:
    state = status.get("state")
    broker = status.get("broker") or "?"
    if state == STATE_CONNECTED:
        return "success", (
            f"Verbunden mit `{broker}`{_since_text(status)}, Topics unter "
            f"`{status.get('base_topic')}/`."
        )
    if state in (STATE_ERROR, STATE_IN_USE, STATE_CONFIG_ERROR):
        return "error", f"Keine Verbindung zum MQTT-Broker{_since_text(status)}: {status.get('reason')}"
    if state == STATE_CONNECTING:
        return "info", f"Verbindung zu `{broker}` wird aufgebaut …"
    return "info", "Noch keine Verbindung zum MQTT-Broker gemeldet."


def _id_list(found: dict[str, Any]) -> str:
    return ", ".join(f"`{key}`" for key in sorted(found))


def _finding_notices(status: dict[str, Any]) -> list[Notice]:
    notices: list[Notice] = []
    if unreadable := status.get("unreadable"):
        values = ", ".join(f"`{key}` = `{raw}`" for key, raw in sorted(unreadable.items()))
        notices.append(("warning", (
            "Nicht lesbar (erwartet wird nur die Zahl, ohne Einheit, mit Dezimalpunkt): " + values
        )))
    if retained := status.get("retained_ignored"):
        notices.append(("warning", (
            "Gespeicherte Werte ignoriert — beim Sender „retain“ ausschalten: " + _id_list(retained)
        )))
    if not_activated := status.get("not_activated"):
        notices.append(("info", (
            "Empfangen, aber nicht aktiviert (unten in der Signalliste einschalten): "
            + _id_list(not_activated)
        )))
    if invalid := status.get("invalid_topics"):
        notices.append(("info", "Topics ohne gültige EHAL-ID: " + _id_list(invalid)))
    return notices


def mqtt_status_notices(*, unconfirmed: bool, findings: bool = True) -> list[Notice]:
    """Connection state, what was ignored, and the standing notices of the MQTT backend."""
    notices: list[Notice] = [("info", UNCONFIRMED_NOTICE)] if unconfirmed else []
    error = mqtt_settings_error(load_main_config().get("ehal") or {})
    if error is not None:
        return [*notices, ("error", error)]
    if not read_mqtt_login()[0]:
        notices.append(("warning", NO_LOGIN_WARNING))
    if daemon_status().state != "running":
        text = "Der Optimierer-Dienst läuft nicht — nur er verbindet sich mit dem Broker."
        return [*notices, ("warning", text)]
    status = load_mqtt_status()
    return [*notices, _state_notice(status), *(_finding_notices(status) if findings else [])]


def render_mqtt_status(*, findings: bool = True) -> None:
    """Draw ``mqtt_status_notices``."""
    draw = {"success": st.success, "info": st.info, "warning": st.warning, "error": st.error}
    for kind, text in mqtt_status_notices(unconfirmed=config.awaits_mqtt_confirmation(), findings=findings):
        draw[kind](text)
