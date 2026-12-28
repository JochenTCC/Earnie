"""MQTT broker: connection form and state of the connection."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import streamlit as st

import config
from integrations.ehal_live import reset_adapter_cache
from integrations.ehal_write import drop_setpoints_of
from integrations.mqtt_status import (
    STATE_CONFIG_ERROR,
    STATE_CONNECTED,
    STATE_CONNECTING,
    STATE_ERROR,
    STATE_IN_USE,
    given_up_text,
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
from ui.house_config_io import load_main_config, save_main_config

UNCONFIRMED_NOTICE = (
    "Sollwerte über MQTT sind noch nicht freigegeben: Earnie liest und plant, die Anlage wird "
    "**nicht** gesteuert. Erst im Smarthome den Rückfall einrichten, dann auf der Seite "
    "**Optimierer-Dienst** freigeben."
)
NO_LOGIN_WARNING = (
    "Der Broker wird **ohne Anmeldung** benutzt. Jedes Gerät im Heimnetz kann Earnie falsche "
    "Messwerte und dem Smarthome falsche Sollwerte vorgeben. Besser: am Broker einen Benutzer für Earnie anlegen und hier eintragen."
)


STATE_LABEL = "Zustand und Plan veröffentlichen"
PRICES_LABEL = "Preise veröffentlichen"
STATE_PRIVACY_NOTE = (
    "Aus dem Plan lässt sich ablesen, wann niemand zu Hause ist: Jeder mit Leserechten am Broker "
    "kann ihn mitlesen."
)


def _form_inputs(form_key: str, block: dict[str, Any]) -> tuple[dict[str, Any], str, str, bool]:
    user, password = read_mqtt_login()
    with st.form(form_key):
        host = st.text_input(
            "Adresse des Brokers",
            value=str(block.get("host") or ""),
            key=f"{form_key}_host",
            placeholder="192.168.1.20",
            help="Name oder IP-Adresse, ohne `mqtt://`.",
        )
        port = st.number_input(
            "Port",
            min_value=1,
            max_value=65535,
            value=int(block.get("port") or PORT_PLAIN),
            key=f"{form_key}_port",
            help=f"Üblich: {PORT_PLAIN}, mit TLS {PORT_TLS}.",
        )
        tls = st.checkbox(
            "Verschlüsselt (TLS)",
            value=bool(block.get("tls", False)),
            key=f"{form_key}_tls",
            help="Das Zertifikat des Brokers wird immer geprüft.",
        )
        ca_file = st.text_input(
            "CA-Datei (nur mit TLS)",
            value=str(block.get("ca_file") or ""),
            key=f"{form_key}_ca_file",
            help="Dateiname im Config-Verzeichnis. Leer: Zertifikate des Systems.",
        )
        base_topic = st.text_input(
            "Topic-Präfix",
            value=str(block.get("base_topic") or DEFAULT_BASE_TOPIC),
            key=f"{form_key}_base_topic",
            help="Jedes Earnie am selben Broker braucht ein eigenes Präfix.",
        )
        username = st.text_input("Benutzer", value=user, key=f"{form_key}_username")
        new_password = st.text_input(
            "Passwort", value=password, type="password", key=f"{form_key}_password"
        )
        publish_state = st.checkbox(
            STATE_LABEL,
            value=block.get("publish_state") is True,
            key=f"{form_key}_publish_state",
            help="Sendet Plan, aktuelle Entscheidungen, Betriebszustand und Ersparnis unter "
            "`<Topic-Präfix>/plan` und `<Topic-Präfix>/state/`. Beim Ausschalten löscht Earnie sie "
            "am Broker.",
        )
        st.caption(STATE_PRIVACY_NOTE)
        publish_prices = st.checkbox(
            PRICES_LABEL,
            value=block.get("publish_prices") is True,
            key=f"{form_key}_publish_prices",
            help="Sendet Bezugs- und Einspeisepreis des aktiven Tarifs unter "
            "`<Topic-Präfix>/price/`. Earnie braucht dort am Broker Schreibrechte. Beim "
            "Ausschalten löscht Earnie sie am Broker.",
        )
        submitted = st.form_submit_button("Speichern", type="primary", key=f"{form_key}_submit")
    values: dict[str, Any] = {
        "host": host.strip(),
        "port": int(port),
        "tls": bool(tls),
        "base_topic": base_topic.strip(),
    }
    if publish_state:
        values["publish_state"] = True
    if publish_prices:
        values["publish_prices"] = True
    if ca_file.strip():
        values["ca_file"] = ca_file.strip()
    return values, username.strip(), new_password, bool(submitted)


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
    ehal = data.get("ehal") if isinstance(data.get("ehal"), dict) else {}
    block = ehal.get("mqtt") if isinstance(ehal.get("mqtt"), dict) else {}
    st.caption(
        "Die Adresse steht in `config.json` unter `ehal.mqtt`, Benutzer und Passwort in "
        "`config/.env`."
    )
    values, username, password, submitted = _form_inputs(form_key, block)
    if not submitted:
        return
    try:
        parse_mqtt_block(values, username=username, password=password)
        _persist(data, values, username, password)
    except MqttSettingsError as exc:
        st.error(str(exc))
        return
    except OSError as exc:
        st.error(f"Speichern fehlgeschlagen: {exc}")
        return
    flash(
        "success",
        "MQTT gespeichert (`ehal.backend=mqtt`). Der Optimierer-Dienst verbindet sich "
        "innerhalb einer Minute nach dem nächsten Lauf oder sofort nach einem Neustart.",
    )
    st.session_state.pop("sb_chosen_backend", None)
    st.rerun()


def _since_text(status: dict[str, Any]) -> str:
    try:
        since = datetime.fromisoformat(str(status.get("since")))
    except ValueError:
        return ""
    return f" seit {since.astimezone().strftime('%d.%m. %H:%M:%S')}"


def _render_state(status: dict[str, Any]) -> None:
    state = status.get("state")
    broker = status.get("broker") or "?"
    if state == STATE_CONNECTED:
        st.success(
            f"Verbunden mit `{broker}`{_since_text(status)}, Topics unter "
            f"`{status.get('base_topic')}/`."
        )
    elif state in (STATE_ERROR, STATE_IN_USE, STATE_CONFIG_ERROR):
        st.error(f"Keine Verbindung zum MQTT-Broker{_since_text(status)}: {status.get('reason')}")
    elif state == STATE_CONNECTING:
        st.info(f"Verbindung zu `{broker}` wird aufgebaut …")
    else:
        st.info("Noch keine Verbindung zum MQTT-Broker gemeldet.")


def _render_findings(status: dict[str, Any]) -> None:
    unreadable = status.get("unreadable") or {}
    if unreadable:
        st.warning(
            "Nicht lesbar (erwartet wird nur die Zahl, ohne Einheit, mit Dezimalpunkt): "
            + ", ".join(f"`{key}` = `{raw}`" for key, raw in sorted(unreadable.items()))
        )
    retained = status.get("retained_ignored") or {}
    if retained:
        st.warning(
            "Gespeicherte Werte ignoriert — beim Sender „retain“ ausschalten: "
            + ", ".join(f"`{key}`" for key in sorted(retained))
        )
    not_activated = status.get("not_activated") or {}
    if not_activated:
        st.info(
            "Empfangen, aber nicht aktiviert (unten in der Signalliste einschalten): "
            + ", ".join(f"`{key}`" for key in sorted(not_activated))
        )
    invalid = status.get("invalid_topics") or {}
    if invalid:
        st.info(
            "Topics ohne gültige EHAL-ID: " + ", ".join(f"`{key}`" for key in sorted(invalid))
        )


def _render_state_given_up(status: dict[str, Any]) -> None:
    if status.get("state") != STATE_CONNECTED:
        return
    for place in status.get("state_given_up") or []:
        st.warning(given_up_text(str(status.get("broker")), place))


def render_mqtt_status(*, findings: bool = True) -> None:
    """Connection state, what was ignored, and the standing notices of the MQTT backend."""
    if config.awaits_mqtt_confirmation():
        st.info(UNCONFIRMED_NOTICE)
    ehal = load_main_config().get("ehal") or {}
    error = mqtt_settings_error(ehal)
    if error is not None:
        st.error(error)
        return
    if not read_mqtt_login()[0]:
        st.warning(NO_LOGIN_WARNING)
    if daemon_status().state != "running":
        st.warning("Der Optimierer-Dienst läuft nicht — nur er verbindet sich mit dem Broker.")
        return
    status = load_mqtt_status()
    _render_state(status)
    _render_state_given_up(status)
    if findings:
        _render_findings(status)
