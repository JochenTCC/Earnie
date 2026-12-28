"""Ways in of the optimizer service per backend: HTTP listener and MQTT connection."""
from __future__ import annotations

import atexit
import logging
import secrets
import threading
import time

import config
from integrations.ess_min_soc_repeat import forget_decided
from integrations.mqtt_status import (
    STATE_CONFIG_ERROR,
    STATE_CONNECTED,
    STATE_CONNECTING,
    STATE_ERROR,
    STATE_STOPPED,
    LinkReport,
    load_mqtt_status,
)
from runtime_store.persist_paths import runtime_path
from settings.mqtt_settings import MqttSettings, MqttSettingsError, load_mqtt_settings

logger = logging.getLogger(__name__)

INSTANCE_FILENAME = "mqtt_instance_id"
# [s]
BROKER_WAIT_S = 10.0
BROKER_POLL_S = 0.2

_lock = threading.Lock()
_link = None
_link_settings: MqttSettings | None = None
_config_error = ""
_publisher = None
_state_publisher = None
_price_publisher = None
_ledger_at_start: dict[str, str] | None = None
_shut_down = False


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
    from runtime_store.ehal_setup import mqtt_deselected
    from runtime_store.shadow.mode import is_shadow_mode

    if _shut_down:
        return
    _sync_ledger()
    mqtt = ehal_live.is_mqtt_backend()
    start_ehal_request_http(config.get_ehal_http_port(), local_requests_only=mqtt)
    _withdraw_mqtt_confirmation()
    with _lock:
        if _shut_down:
            return
        if mqtt and not mqtt_deselected() and not is_shadow_mode():
            if _ledger_at_start is None:
                _report_locked_ledger()
            else:
                _setpoint_publisher().observe()
                _sync_link()
        else:
            _stop_link()
            if not is_shadow_mode():
                _report_no_link()


def wait_for_broker() -> bool:
    """Wait up to ``BROKER_WAIT_S`` for the broker connection; False when it is not up then."""
    link = _link
    if link is None:
        return False
    deadline = time.monotonic() + BROKER_WAIT_S
    while (reason := link.setpoint_error()) is not None:
        if time.monotonic() >= deadline:
            logger.warning("MQTT: Start ohne Verbindung zum Broker: %s", reason)
            return False
        time.sleep(BROKER_POLL_S)
    return True


def _report_locked_ledger() -> None:
    from integrations.ehal_write import PUBLISH_FILENAME

    reason = f"{PUBLISH_FILENAME} ist gesperrt, neuer Versuch in einer Minute"
    if load_mqtt_status().get("reason") != reason:
        LinkReport(None).state(STATE_ERROR, reason)


def _report_no_link() -> None:
    if load_mqtt_status().get("state") in (STATE_CONNECTED, STATE_CONNECTING):
        LinkReport(None).state(STATE_STOPPED)


def _sync_ledger() -> None:
    global _ledger_at_start
    from integrations.ehal_live_release import mqtt_unconfirmed
    from integrations.ehal_write import (
        adopt_unmarked_setpoints,
        drop_setpoints_of,
        drop_setpoints_of_other_backends,
        load_published_records,
        open_ledger,
    )

    if _ledger_at_start is None:
        if not open_ledger():
            return
        adopt_unmarked_setpoints()
        _ledger_at_start = {
            qid: record["published_at"] for qid, record in load_published_records().items()
        }
    drop_setpoints_of_other_backends()
    if mqtt_unconfirmed():
        drop_setpoints_of("mqtt")


def _withdraw_mqtt_confirmation() -> None:
    from runtime_store.ehal_setup import mqtt_deselected
    from runtime_store.shadow.mode import is_shadow_mode
    from settings.system_settings import withdraw_mqtt_setpoint_confirmation

    if mqtt_deselected() and not is_shadow_mode():
        withdraw_mqtt_setpoint_confirmation(config.LOCAL_SETTINGS_JSON_PATH)


def send_mqtt_heartbeat() -> None:
    """Publish the heartbeat of the service; nothing without a broker connection or another backend."""
    from integrations.ehal_live import is_mqtt_backend
    from runtime_store.ehal_setup import mqtt_deselected

    if not is_mqtt_backend() or mqtt_deselected():
        return
    if _publisher is not None:
        _publisher.observe()
    link = _link
    if link is not None:
        link.send_heartbeat()


def _reported_link_error() -> str | None:
    from runtime_store.main_daemon import status as daemon_status

    if daemon_status().state != "running":
        return "der Optimierer-Dienst läuft nicht"
    state = load_mqtt_status()
    if state.get("state") != STATE_CONNECTED:
        return str(state.get("reason") or "keine Verbindung")
    return None


def broker_connected() -> bool:
    """Whether the running service is connected to the broker, for the UI."""
    from runtime_store.shadow.mode import is_shadow_mode

    return not is_shadow_mode() and _reported_link_error() is None


def setpoint_link_error() -> str | None:
    """Why setpoints do not reach the MQTT broker now, or None; works in service and UI."""
    from runtime_store.shadow.mode import is_shadow_mode

    if is_shadow_mode():
        return None
    link = _link
    if link is not None:
        reason = link.setpoint_error()
    else:
        reason = _reported_link_error()
        if reason is None and load_mqtt_status().get("sending") is False:
            reason = "der Optimierer-Dienst sendet erst ab dem nächsten Durchlauf"
    return None if reason is None else f"Sollwert nicht am MQTT-Broker angekommen: {reason}"


def shut_down_ehal_transport() -> None:
    """End of the service: release the setpoints at the broker, sign off, never connect again."""
    from integrations.ehal_live import is_mqtt_backend

    global _shut_down
    _shut_down = True
    link = _link
    if link is not None and is_mqtt_backend() and link.setpoint_error() is None:
        _release_at_broker(link)
    stop_ehal_transport()


def _release_at_broker(link) -> None:
    from integrations.ehal_live_release import RELEASE

    try:
        if RELEASE.release_before_stop() and not link.wait_until_delivered():
            logger.warning("MQTT: sichere Sollwerte beim Beenden nicht bestätigt.")
    except Exception:  # noqa: BLE001 — logged; the service still has to sign off
        logger.exception("MQTT: sichere Sollwerte beim Beenden nicht gesendet.")


def stop_ehal_transport() -> None:
    """Sign off at the broker and close the connection."""
    with _lock:
        _stop_link()


def _sync_link() -> None:
    global _link, _link_settings, _config_error
    from runtime_store.ehal_setup import mqtt_switched_off

    try:
        wanted = load_mqtt_settings(config.get("EHAL_MQTT"))
    except MqttSettingsError as exc:
        _stop_link()
        if str(exc) != _config_error:
            _config_error = str(exc)
            LinkReport(None).state(STATE_CONFIG_ERROR, _config_error)
        return
    _config_error = ""
    state = _get_state_publisher()
    state.set_enabled(wanted.publish_state and not mqtt_switched_off("publish_state"))
    prices = _get_price_publisher()
    prices.set_enabled(wanted.publish_prices and not mqtt_switched_off("publish_prices"))
    if _link is not None and wanted == _link_settings:
        return
    _stop_link()
    forget_decided()
    if config.awaits_mqtt_confirmation():
        logger.warning(
            "Backend MQTT: Earnie sendet noch keine Sollwerte an den Broker %s. Erst auf der Seite "
            "Optimierer-Dienst bestätigen, dass das Smarthome bei einem Ausfall selbst übernimmt.",
            wanted.broker,
        )
    state.try_again()
    prices.try_again()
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
    from integrations.mqtt_retained import RetainedGroups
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
        _setpoint_publisher(),
        RetainedGroups(_get_state_publisher(), _get_price_publisher()),
    )


def _setpoint_publisher():
    global _publisher
    from integrations.mqtt_setpoints import SetpointPublisher

    if _publisher is None:
        _publisher = SetpointPublisher(_ledger_at_start or {})
    return _publisher


def _get_state_publisher():
    global _state_publisher
    from integrations.mqtt_state import BOARD, StatePublisher

    if _state_publisher is None:
        _state_publisher = StatePublisher(BOARD)
    return _state_publisher


def _get_price_publisher():
    global _price_publisher
    from integrations.mqtt_prices import BOARD, PricePublisher

    if _price_publisher is None:
        _price_publisher = PricePublisher(BOARD)
    return _price_publisher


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


atexit.register(shut_down_ehal_transport)
