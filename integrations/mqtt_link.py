"""The one broker connection of the optimizer service (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import logging
import socket
import struct
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from json import dumps, loads
from typing import Any, Callable

import paho.mqtt.client as paho

from integrations import mqtt_contract as contract
from integrations.mqtt_setpoints import SetpointPublisher, SetpointsNotConfirmedError
from integrations.mqtt_state import StatePublisher
from integrations.mqtt_status import (
    STATE_CONNECTED,
    STATE_CONNECTING,
    STATE_ERROR,
    STATE_IN_USE,
    STATE_STOPPED,
    LinkReport,
)
from settings.mqtt_settings import MqttSettings

logger = logging.getLogger(__name__)

# [s]
KEEPALIVE_S = 30
CONNECT_TIMEOUT_S = 10.0
RETAINED_WAIT_S = 1.0
RETRY_MIN_S = 1.0
RETRY_MAX_S = 60.0
POLL_S = 0.5
CONFIRM_POLL_S = 0.1
STOP_DELIVERY_S = 5.0

_REASON_TEXTS = {
    "Bad user name or password": "Benutzer oder Passwort falsch",
    "Not authorized": "Benutzer oder Passwort falsch oder keine Berechtigung",
    "Client identifier not valid": "Broker lehnt die Client-ID ab",
    "Server unavailable": "Broker meldet sich als nicht verfügbar",
    "Unsupported protocol version": "Broker unterstützt MQTT 3.1.1 nicht",
}


class MqttLinkError(RuntimeError):
    """The connection attempt failed; the text is for the user."""


class BaseTopicInUseError(MqttLinkError):
    """Another Earnie is online under the same ``base_topic``."""


@dataclass(frozen=True)
class LinkHandlers:
    """What the link does with the messages it accepts."""

    is_activated: Callable[[str], bool]
    record: Callable[[str, str, float | None], None]
    request_optimize: Callable[[], None]


def connect_error_text(exc: OSError | ValueError, settings: MqttSettings) -> str:
    """Reason of a failed connect in plain words."""
    import ssl

    if isinstance(exc, ssl.SSLCertVerificationError):
        return f"Zertifikat des Brokers nicht gültig ({exc.verify_message})"
    if isinstance(exc, ssl.SSLError):
        return f"TLS-Verbindung zu {settings.broker} fehlgeschlagen (Port ohne TLS?): {exc}"
    if isinstance(exc, socket.gaierror):
        return f"Name {settings.host!r} nicht gefunden"
    if isinstance(exc, ConnectionRefusedError):
        return f"{settings.broker} nimmt keine Verbindung an (Broker aus oder falscher Port)"
    if isinstance(exc, TimeoutError):
        return f"{settings.broker} antwortet nicht"
    return f"{settings.broker} nicht erreichbar: {exc}"


class _Session:
    """One MQTT connection from connect to disconnect."""

    def __init__(self, settings: MqttSettings, client_id: str, *, will_topic: str | None) -> None:
        self._settings = settings
        self._answered = threading.Event()
        self._subscribed = threading.Event()
        self._refused: str | None = None
        self._subscribe_error: str | None = None
        self._required = 0
        self._aborted = False
        self.optional_refused = False
        self.heartbeat_sent = False
        self.served = False
        self.lost = threading.Event()
        client = paho.Client(
            paho.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=True,
            protocol=paho.MQTTv311,
            reconnect_on_failure=False,
        )
        if settings.username:
            client.username_pw_set(settings.username, settings.password or None)
        if settings.tls:
            try:
                client.tls_set(ca_certs=settings.ca_file or None)
            except (OSError, ValueError) as exc:
                raise MqttLinkError(f"CA-Datei {settings.ca_file} nicht lesbar: {exc}") from exc
        if will_topic is not None:
            client.will_set(will_topic, contract.OFFLINE, qos=1, retain=True)
        client.connect_timeout = CONNECT_TIMEOUT_S
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_subscribe = self._on_subscribe
        self.client = client

    def open(
        self, topics: list[str], on_message: Callable[[Any], None], *, optional: tuple[str, ...] = ()
    ) -> None:
        """Connect and subscribe; ``MqttLinkError`` with the reason when the broker refuses."""
        self.client.on_message = lambda _client, _userdata, message: on_message(message)
        try:
            self.client.connect(self._settings.host, self._settings.port, keepalive=KEEPALIVE_S)
        except (OSError, ValueError) as exc:
            raise MqttLinkError(connect_error_text(exc, self._settings)) from exc
        self.client.loop_start()
        if not self._answered.wait(CONNECT_TIMEOUT_S):
            raise MqttLinkError(f"{self._settings.broker} antwortet nicht auf die MQTT-Anmeldung")
        if self._refused is not None:
            raise MqttLinkError(self._refused)
        self._required = len(topics)
        self.client.subscribe([(topic, 1) for topic in (*topics, *optional)])
        if not self._subscribed.wait(CONNECT_TIMEOUT_S):
            raise MqttLinkError("Broker bestätigt das Abonnement nicht")
        if self._subscribe_error is not None:
            raise MqttLinkError(f"{self._subscribe_error} ({', '.join(topics)})")

    def publish_retained(self, topic: str, payload: str) -> None:
        self.client.publish(topic, payload, qos=1, retain=True)

    def publish(self, topic: str, payload: str, *, qos: int, retain: bool = False) -> int:
        """Send one message; returns its message ID."""
        info = self.client.publish(topic, payload, qos=qos, retain=retain)
        if info.rc != paho.MQTT_ERR_SUCCESS:
            raise MqttLinkError("Verbindung zum Broker verloren")
        return info.mid

    def abort(self) -> None:
        """Drop the connection at once, with everything that is not delivered yet."""
        sock = self.client.socket()
        if sock is None:
            return
        try:
            linger = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            sock.close()
        except OSError as exc:
            logger.debug("MQTT: Verbindung schon getrennt: %s", exc)
        self._aborted = True
        self.lost.set()

    def close(self, *, status_topic: str | None = None) -> None:
        if status_topic is not None and not self._aborted and self.client.is_connected():
            info = self.client.publish(status_topic, contract.OFFLINE, qos=1, retain=True)
            try:
                info.wait_for_publish(2.0)
            except (RuntimeError, ValueError) as exc:
                logger.warning("MQTT: Abmeldung nicht zugestellt: %s", exc)
        self.client.disconnect()
        self.client.loop_stop()

    def _on_connect(self, _client, _userdata, _flags, reason, _properties) -> None:
        if reason.is_failure:
            name = str(reason)
            self._refused = _REASON_TEXTS.get(name, f"Broker lehnt die Anmeldung ab: {name}")
        self._answered.set()

    def _on_disconnect(self, _client, _userdata, _flags, reason, _properties) -> None:
        if not self._answered.is_set():
            self._refused = f"Verbindung bei der Anmeldung getrennt: {reason}"
            self._answered.set()
        if not self._subscribed.is_set():
            self._subscribe_error = "Verbindung beim Abonnieren getrennt"
            self._subscribed.set()
        self.lost.set()

    def _on_subscribe(self, _client, _userdata, _mid, reasons, _properties) -> None:
        self.optional_refused = any(reason.is_failure for reason in reasons[self._required :])
        if any(reason.is_failure for reason in reasons[: self._required]):
            self._subscribe_error = "Keine Leserechte am Broker"
        self._subscribed.set()


class MqttLink:
    """Keeps the connection up and hands every accepted message to the handlers."""

    def __init__(
        self,
        settings: MqttSettings,
        instance_id: str,
        version: str,
        handlers: LinkHandlers,
        report: LinkReport,
        setpoints: SetpointPublisher,
        state: StatePublisher,
    ) -> None:
        self._settings = settings
        self._instance = instance_id
        self._version = version
        self._handlers = handlers
        self._report = report
        self._setpoints = setpoints
        self._state = state
        self._state_error: tuple[str, str, int] | None = None
        self._stop = threading.Event()
        self._contested = threading.Event()
        self._delay = RETRY_MIN_S
        self._session: _Session | None = None
        self._online: _Session | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="earnie-mqtt", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    # -- setpoints

    def setpoint_error(self) -> str | None:
        """Why setpoints do not reach the broker now, or None."""
        online = self._online
        if online is not None and not online.lost.is_set():
            return None
        return self._report.reason() or "Verbindung wird aufgebaut"

    def send_heartbeat(self) -> None:
        """Publish the Unix time while the connection is up."""
        online = self._online
        if online is None or online.lost.is_set() or self._stop.is_set():
            return
        topic = contract.heartbeat_topic(self._settings.base_topic)
        online.publish(topic, str(int(time.time())), qos=0)
        online.heartbeat_sent = True

    def wait_until_delivered(self, timeout: float = STOP_DELIVERY_S) -> bool:
        """True when the broker has every valid setpoint within ``timeout`` [s]."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.setpoint_error() is not None:
                return False
            if self._setpoints.all_confirmed():
                return True
            time.sleep(0.05)
        return False

    # -- connection loop

    def _run(self) -> None:
        while not self._stop.is_set():
            self._report.state(STATE_CONNECTING)
            try:
                self._connect_and_read()
            except BaseTopicInUseError as exc:
                self._delay = RETRY_MAX_S
                self._forget_state()
                self._report.state(STATE_IN_USE, str(exc))
            except MqttLinkError as exc:
                self._report.state(STATE_ERROR, str(exc))
                self._note_loss()
            except Exception as exc:  # noqa: BLE001 — reported; the service must go on
                logger.exception("MQTT: unerwarteter Fehler der Broker-Verbindung")
                self._report.state(STATE_ERROR, f"Unerwarteter Fehler: {exc}")
            if self._stop.wait(self._delay):
                break
            self._delay = min(RETRY_MAX_S, self._delay * 2.0)
        self._report.state(STATE_STOPPED)

    def _connect_and_read(self) -> None:
        self._refuse_base_topic_in_use()
        if self._stop.is_set():
            return
        base = self._settings.base_topic
        session = _Session(
            self._settings, self._client_id(), will_topic=contract.status_topic(base)
        )
        self._contested.clear()
        self._session = session
        try:
            session.open(
                [
                    contract.telemetry_filter(base),
                    contract.request_optimize_topic(base),
                    contract.info_topic(base),
                ],
                self._on_message,
                optional=(contract.ack_filter(base),),
            )
            if self._stop.is_set():
                return
            if session.optional_refused:
                self._report.acks_refused(contract.ack_filter(base))
            self._setpoints.connected()
            self._state.connected(self._settings.broker, base)
            session.client.on_publish = lambda _c, _u, mid, _r, _p: self._confirmed(mid)
            self._pump_state(session)
            self._announce(session)
            self._online = session
            self._delay = RETRY_MIN_S
            self._report.state(STATE_CONNECTED)
            self._read_until_lost(session)
        except SetpointsNotConfirmedError as exc:
            self._report.state(STATE_ERROR, str(exc))
            session.abort()
            raise MqttLinkError(str(exc)) from exc
        finally:
            self._online = None
            self._session = None
            foreign = self._contested.is_set()
            if not foreign and not session.lost.is_set() and session.client.is_connected():
                self._sign_off_state(session)
            session.close(status_topic=None if foreign else contract.status_topic(base))

    def _read_until_lost(self, session: _Session) -> None:
        while not self._stop.is_set():
            if session.lost.wait(CONFIRM_POLL_S if self._setpoints.is_waiting() else POLL_S):
                raise MqttLinkError("Verbindung zum Broker verloren")
            if self._contested.is_set():
                raise BaseTopicInUseError(self._in_use_text())
            allowed = self._setpoints.pump(
                lambda qid, payload: session.publish(
                    contract.set_topic(self._settings.base_topic, qid), payload, qos=1
                )
            )
            self._report.sending(allowed)
            if session.heartbeat_sent and not session.served:
                session.served = not allowed or self._setpoints.all_confirmed()
            self._pump_state(session)
            self._report.flush()

    def _confirmed(self, mid: int) -> None:
        self._setpoints.confirm(mid)
        self._state.confirm(mid)

    def _note_loss(self) -> None:
        def note() -> bool:
            if self._state.connection_lost():
                self._delay = RETRY_MIN_S
            return False

        if not self._stop.is_set() and not self._contested.is_set():
            self._with_state(note)

    def _pump_state(self, session: _Session) -> None:
        self._report.state_given_up(self._state.given_up())
        publish = self._retained_publish(session)
        self._with_state(lambda: self._state.pump(publish, served=session.served))

    def _sign_off_state(self, session: _Session) -> None:
        def sign_off() -> bool:
            left = self._state.sign_off(self._retained_publish(session))
            if left:
                logger.warning(
                    "MQTT: beim Abmelden nicht vom Broker gelöscht: %s", ", ".join(left)
                )
            return not left

        try:
            self._with_state(sign_off)
        except MqttLinkError as exc:
            logger.warning("MQTT: Zustand und Plan nicht vom Broker gelöscht: %s", exc)

    def _forget_state(self) -> None:
        def forget() -> bool:
            self._state.forget_place(self._settings.broker, self._settings.base_topic)
            return True

        self._with_state(forget)

    def _with_state(self, action: Callable[[], bool]) -> None:
        try:
            if action():
                self._state_error = None
        except MqttLinkError:
            raise
        except Exception as exc:  # noqa: BLE001 — logged; setpoints must go on
            place = _place_of(exc)
            if place != self._state_error:
                self._state_error = place
                logger.exception("MQTT: Zustand und Plan nicht gesendet")

    @staticmethod
    def _retained_publish(session: _Session) -> Callable[[str, str], int]:
        return lambda topic, payload: session.publish(topic, payload, qos=1, retain=True)

    def _client_id(self) -> str:
        return f"earnie-{self._instance}"

    def _announce(self, session: _Session) -> None:
        base = self._settings.base_topic
        info = {
            "instance": self._instance,
            "version": self._version,
            "contract": contract.CONTRACT_VERSION,
            "setpoints": True,
        }
        session.publish_retained(contract.info_topic(base), dumps(info))
        session.publish_retained(contract.status_topic(base), contract.ONLINE)

    def _in_use_text(self) -> str:
        return (
            f"Unter dem Topic {self._settings.base_topic!r} läuft schon ein anderes Earnie. "
            "Bitte hier ein eigenes base_topic eintragen."
        )

    def _refuse_base_topic_in_use(self) -> None:
        base = self._settings.base_topic
        seen: dict[str, bytes] = {}
        both = threading.Event()

        def note(message: Any) -> None:
            if message.retain:
                seen[message.topic] = message.payload
                if len(seen) == 2:
                    both.set()

        session = _Session(self._settings, self._client_id(), will_topic=None)
        try:
            session.open([contract.info_topic(base), contract.status_topic(base)], note)
            both.wait(RETAINED_WAIT_S)
        finally:
            session.close()
        online = seen.get(contract.status_topic(base), b"") == contract.ONLINE.encode()
        other = _instance_of(seen.get(contract.info_topic(base), b""))
        if online and other != self._instance:
            raise BaseTopicInUseError(self._in_use_text())

    # -- messages

    def _on_message(self, message: Any) -> None:
        try:
            self._dispatch(message)
        except Exception:  # noqa: BLE001 — logged; the network thread must go on
            logger.exception("MQTT: Nachricht nicht verarbeitet")

    def _dispatch(self, message: Any) -> None:
        base = self._settings.base_topic
        try:
            topic = message.topic
        except UnicodeDecodeError:
            self._report.invalid_topic(repr(message))
            return
        if topic == contract.info_topic(base):
            self._on_info(message)
        elif topic == contract.request_optimize_topic(base):
            self._on_request(message)
        elif topic.startswith(f"{base}/ack/"):
            self._on_ack(topic, message)
        else:
            self._on_telemetry(topic, message)

    def _on_info(self, message: Any) -> None:
        other = _instance_of(message.payload)
        if message.retain or not other or other == self._instance:
            return
        session = self._session
        if other < self._instance or session is None:
            self._contested.set()
            return
        self._state.resend()
        self._announce(session)

    def _on_request(self, message: Any) -> None:
        if message.retain:
            self._report.retained_ignored("request_optimize")
        elif _text(message.payload) == contract.REQUEST_VALUE:
            self._report.readable("request_optimize")
            self._handlers.request_optimize()
        elif _text(message.payload) != contract.NO_REQUEST_VALUE:
            self._report.unreadable("request_optimize", repr(message.payload[:40]))

    def _on_ack(self, topic: str, message: Any) -> None:
        ehal_id = contract.ehal_id_of_topic(self._settings.base_topic, topic, "ack") or ""
        name = f"ack/{ehal_id}"
        text = _text(message.payload)
        value = None if text is None else contract.parse_number(text)
        if message.retain:
            self._report.retained_ignored(name)
        elif not self._setpoints.is_known(ehal_id):
            self._report.not_activated(name)
        elif value is None:
            self._report.unreadable(name, repr(message.payload[:40]))
        else:
            self._report.readable(name)
            self._setpoints.acknowledge(ehal_id, value)

    def _on_telemetry(self, topic: str, message: Any) -> None:
        from runtime_store.ehal_push_inbox import is_valid_ehal_id

        ehal_id = contract.ehal_id_of_topic(self._settings.base_topic, topic)
        if ehal_id is None or not is_valid_ehal_id(ehal_id):
            self._report.invalid_topic(topic)
        elif not self._handlers.is_activated(ehal_id):
            self._report.not_activated(ehal_id)
        elif message.retain:
            self._report.retained_ignored(ehal_id)
        else:
            self._accept(ehal_id, message.payload)

    def _accept(self, ehal_id: str, payload: bytes) -> None:
        text = _text(payload)
        value, accepted = (
            (None, False) if text is None else contract.parse_signal(ehal_id, text)
        )
        if accepted:
            self._report.readable(ehal_id)
        else:
            self._report.unreadable(ehal_id, repr(payload[:40]))
        self._handlers.record(ehal_id, text or "", value)


def _place_of(exc: Exception) -> tuple[str, str, int]:
    last = traceback.extract_tb(exc.__traceback__)[-1]
    return type(exc).__name__, last.filename, last.lineno or 0


def _text(payload: bytes) -> str | None:
    try:
        return payload.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None


def _instance_of(payload: bytes) -> str:
    try:
        info = loads(payload)
    except ValueError:
        return ""
    return str(info.get("instance") or "") if isinstance(info, dict) else ""
