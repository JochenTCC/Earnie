"""Broker connection of the simulated smarthome (paho-mqtt)."""
from __future__ import annotations

import threading
from queue import Empty
from typing import Any

import paho.mqtt.client as paho

from .sim_config import MqttConfig
from .smarthome import SmartHome

# [s]
_KEEPALIVE_S = 30
_CONNECT_TIMEOUT_S = 10.0
_RETRY_S = 5.0
_POLL_S = 0.1


class HouseMqttClient:
    """Keeps the connection up and moves messages between broker and ``SmartHome``."""

    def __init__(self, config: MqttConfig, password: str, smarthome: SmartHome) -> None:
        self._config = config
        self._password = password
        self._smarthome = smarthome
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="house-mqtt", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=15.0)

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._smarthome.may_connect():
                self._stop.wait(_POLL_S)
                continue
            reason = self._connection()
            self._smarthome.report_connection(False, reason)
            if self._smarthome.may_connect():
                self._stop.wait(_RETRY_S)

    def _connection(self) -> str:
        answered, lost = threading.Event(), threading.Event()
        refused: list[str] = []
        client = self._client()

        def on_connect(_client: Any, _userdata: Any, _flags: Any, reason: Any, _properties: Any) -> None:
            if reason.is_failure:
                refused.append(str(reason))
            answered.set()

        def on_disconnect(*_args: Any) -> None:
            lost.set()
            answered.set()

        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        try:
            client.connect(self._config.host, self._config.port, keepalive=_KEEPALIVE_S)
        except OSError as exc:
            return f"Broker nicht erreichbar ({exc})"
        client.loop_start()
        try:
            if not answered.wait(_CONNECT_TIMEOUT_S):
                return "Broker antwortet nicht"
            if refused or lost.is_set():
                return f"Broker lehnt die Anmeldung ab ({refused[0] if refused else 'getrennt'})"
            return self._exchange(client, lost)
        finally:
            client.disconnect()
            client.loop_stop()

    def _client(self) -> paho.Client:
        client = paho.Client(
            paho.CallbackAPIVersion.VERSION2,
            client_id=self._config.client_id,
            clean_session=True,
            protocol=paho.MQTTv311,
            reconnect_on_failure=False,
        )
        if self._config.username:
            client.username_pw_set(self._config.username, self._password or None)
        client.connect_timeout = _CONNECT_TIMEOUT_S
        client.on_message = lambda _c, _u, m: self._smarthome.receive(m.topic, m.payload, m.retain)
        return client

    def _exchange(self, client: paho.Client, lost: threading.Event) -> str:
        self._drop_outbox()
        base = self._config.base_topic
        client.subscribe([(f"{base}/{name}", 1) for name in ("status", "heartbeat", "set/#")])
        self._smarthome.report_connection(True)
        while not lost.wait(_POLL_S):
            if self._stop.is_set():
                return "Simulator beendet"
            if not self._smarthome.may_connect():
                return "vom Smarthome getrennt"
            self._publish_outbox(client)
        return "Verbindung zum Broker verloren"

    def _publish_outbox(self, client: paho.Client) -> None:
        while True:
            try:
                message = self._smarthome.outbox.get_nowait()
            except Empty:
                return
            client.publish(message.topic, message.payload, qos=message.qos, retain=message.retain)

    def _drop_outbox(self) -> None:
        while not self._smarthome.outbox.empty():
            self._smarthome.outbox.get_nowait()
