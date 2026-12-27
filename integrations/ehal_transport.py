"""Ways in of the optimizer service per backend: HTTP listener and MQTT connection."""
from __future__ import annotations

import atexit
import logging
import secrets
import threading

import config
from integrations.mqtt_status import STATE_CONFIG_ERROR, LinkReport
from runtime_store.persist_paths import runtime_path
from settings.mqtt_settings import MqttSettings, MqttSettingsError, load_mqtt_settings

logger = logging.getLogger(__name__)

INSTANCE_FILENAME = "mqtt_instance_id"

_lock = threading.Lock()
_link = None
_link_settings: MqttSettings | None = None
_config_error = ""


def instance_id() -> str:
    """Random ID of this install on the broker, created once."""
    path = runtime_path(INSTANCE_FILENAME)
    try:
        with open(path, encoding="utf-8") as handle:
            stored = handle.read().strip()
    except FileNotFoundError:
        stored = ""
    if stored:
        return stored
    created = secrets.token_hex(8)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(created + "\n")
    return created


def sync_ehal_transport() -> None:
    """Start, change or stop listener and broker connection to match the loaded configuration."""
    from integrations import ehal_live
    from integrations.ehal_request_http import start_ehal_request_http
    from runtime_store.shadow.mode import is_shadow_mode

    mqtt = ehal_live.is_mqtt_backend()
    start_ehal_request_http(config.get_ehal_http_port(), local_requests_only=mqtt)
    with _lock:
        if mqtt and not is_shadow_mode():
            _sync_link()
        else:
            _stop_link()


def stop_ehal_transport() -> None:
    """Sign off at the broker and close the connection."""
    with _lock:
        _stop_link()


def _sync_link() -> None:
    global _link, _link_settings, _config_error
    try:
        wanted = load_mqtt_settings(config.get("EHAL_MQTT"))
    except MqttSettingsError as exc:
        _stop_link()
        if str(exc) != _config_error:
            _config_error = str(exc)
            LinkReport(None).state(STATE_CONFIG_ERROR, _config_error)
        return
    _config_error = ""
    if _link is not None and wanted == _link_settings:
        return
    _stop_link()
    logger.warning(
        "Backend MQTT: Earnie liest Messwerte vom Broker %s. Sollwerte werden mit MQTT noch "
        "nicht gesendet, die Anlage wird nicht gesteuert.",
        wanted.broker,
    )
    _link = _new_link(wanted)
    _link_settings = wanted
    _link.start()


def _stop_link() -> None:
    global _link, _link_settings
    if _link is not None:
        _link.stop()
    _link = None
    _link_settings = None


def _new_link(settings: MqttSettings):
    from integrations.mqtt_link import LinkHandlers, MqttLink
    from version import __version__

    peer = f"mqtt {settings.broker}"
    return MqttLink(
        settings,
        instance_id(),
        __version__,
        LinkHandlers(
            is_activated=_is_activated,
            record=lambda ehal_id, raw, value: _record(ehal_id, raw, value, peer),
            request_optimize=lambda: _request_optimize(peer),
        ),
        LinkReport(settings),
    )


def _is_activated(ehal_id: str) -> bool:
    from ehal.loxone_push_source import get_ehal_index
    from ehal.push_signals import HEARTBEAT_ID, HUB_WRITE_FAILED_ID

    return ehal_id in (HEARTBEAT_ID, HUB_WRITE_FAILED_ID) or ehal_id in get_ehal_index()


def _record(ehal_id: str, raw: str, value: float | None, peer: str) -> None:
    from runtime_store.ehal_push_inbox import record_parsed_push

    record_parsed_push(ehal_id, raw, value, peer)


def _request_optimize(peer: str) -> None:
    from integrations.ehal_request_http import accept_optimize_request

    accept_optimize_request(peer)


atexit.register(stop_ehal_transport)
