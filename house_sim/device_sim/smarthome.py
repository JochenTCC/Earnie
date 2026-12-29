"""Simulated smarthome on the MQTT contract: telemetry, setpoints, fallback (internal doc ``house-sim``)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from queue import Empty, SimpleQueue
from typing import Any, Callable

from .events import EventError
from .mqtt_devices import DeviceRefusedError, MqttDevice
from .mqtt_faults import MqttFaults, render
from .plant import PlantState
from .sim_config import MqttConfig

HEARTBEAT_SIGNAL = "heartbeat_smarthome"
WRITE_FAILED_SIGNAL = "hub_write_failed"
ONLINE = "online"
# [s], limits of the topic contract
HEARTBEAT_LIMIT_S = 60.0
SETPOINT_LIMIT_S = 90.0

_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


@dataclass(frozen=True)
class Message:
    topic: str
    payload: str
    qos: int = 0
    retain: bool = False


@dataclass
class _Setpoint:
    value: float
    at_s: float


def _parse(payload: bytes) -> float | None:
    text = payload.decode("utf-8", errors="replace").strip()
    if not _NUMBER.match(text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


class SmartHome:
    """Runs in the simulator step; the MQTT client only fills and empties the queues."""

    def __init__(
        self, config: MqttConfig, devices: list[MqttDevice], note: Callable[[str], None]
    ) -> None:
        self.config = config
        self._devices = devices
        self._note = note
        self._rules = {name: rule for device in devices for name, rule in device.rules.items()}
        device_signals = (name for device in devices for name in device.signals)
        signals = (HEARTBEAT_SIGNAL, *device_signals, WRITE_FAILED_SIGNAL)
        self.faults = MqttFaults(signals=signals, note=note)
        self._inbox: SimpleQueue[tuple[str, Any, Any]] = SimpleQueue()
        self.outbox: SimpleQueue[Message] = SimpleQueue()
        self._connected = False
        self._reason = "noch nicht verbunden"
        self._elapsed_s = 0.0
        self._status: str | None = None
        self._heartbeat_s: float | None = None
        self._setpoints: dict[str, _Setpoint] = {}
        self._received: set[str] = set()
        self._kept: dict[str, float] = {}
        self._applied: dict[str, float] = {}
        self._acks: list[tuple[float, str, float]] = []
        self._to_acknowledge: set[str] = set()
        self._refused: str | None = None
        self._controlled = False
        self._send_at_s = 0.0
        self._stored: set[str] = set()
        self._sent: dict[str, str] = {}
        self._warned: set[str] = set()

    # --- called by the MQTT client

    def receive(self, topic: str, payload: bytes, retained: bool) -> None:
        self._inbox.put((topic, payload, retained))

    def report_connection(self, connected: bool, reason: str = "") -> None:
        self._inbox.put(("", connected, reason))

    def may_connect(self) -> bool:
        return self._elapsed_s >= self.faults.offline_until_s

    # --- called by the simulator

    def handlers(self) -> dict[str, Callable[[dict], None]]:
        return {**self.faults.handlers(), "mqtt_request_run": self._request_run}

    def control(self, dt_s: float) -> None:
        """Take over the messages and write the valid setpoints or the safe values into the devices."""
        self._elapsed_s += dt_s
        self.faults.now_s = self._elapsed_s
        self._read_inbox()
        reason = self.fallback_reason()
        self._note_change_of_control(reason)
        use_setpoints = reason is None and not self.faults.ignore_setpoints
        values = {name: self._value(name, use_setpoints) for name in self._rules}
        applied, refused = dict(self._applied), None
        for device in self._devices:
            try:
                applied.update(device.apply({name: values[name] for name in device.rules}))
            except DeviceRefusedError as exc:
                refused = str(exc)
        if refused != self._refused:
            self._note(f"Sollwerte nicht übernommen: {refused}" if refused else "Sollwerte wieder übernommen")
            self._refused = refused
        self._acknowledge(applied)

    def report(self, state: PlantState) -> None:
        """Queue the due telemetry and acknowledgements."""
        if not self._connected:
            return
        self._send_acks()
        if self._elapsed_s < self._send_at_s:
            return
        self._send_at_s = self._elapsed_s + self.config.interval_s
        values: dict[str, float | str] = {HEARTBEAT_SIGNAL: 1.0}
        for device in self._devices:
            values.update(device.telemetry(state))
        if self._refused:
            values[WRITE_FAILED_SIGNAL] = 1.0
        for name in sorted(self._stored - self.faults.retained):
            self._send(f"telemetry/{name}", "", retain=True)
        self._stored &= self.faults.retained
        self._sent = {}
        for name, value in values.items():
            if name in self.faults.silent:
                continue
            text = render(name, value, self.faults.formats.get(name, "normal"))
            retain = name in self.faults.retained
            self._send(f"telemetry/{name}", text, retain=retain)
            self._sent[name] = text
            if retain:
                self._stored.add(name)

    def fallback_reason(self) -> str | None:
        """Why the safe values apply, or None while the setpoints of Earnie apply."""
        if self._status != ONLINE:
            return f"status ist {self._status}" if self._status else "status noch nicht empfangen"
        if self._heartbeat_s is None:
            return "noch kein Heartbeat empfangen"
        if self._elapsed_s - self._heartbeat_s >= HEARTBEAT_LIMIT_S:
            return f"letzter Heartbeat vor mehr als {HEARTBEAT_LIMIT_S:.0f} s"
        return None

    def snapshot(self) -> dict[str, Any]:
        reason = self.fallback_reason()
        heartbeat = self._heartbeat_s
        return {
            "broker": f"{self.config.host}:{self.config.port}",
            "base_topic": self.config.base_topic,
            "connected": self._connected,
            "reason": self._reason,
            "earnie_status": self._status,
            "heartbeat_age_s": None if heartbeat is None else round(self._elapsed_s - heartbeat, 1),
            "fallback": reason is not None,
            "fallback_reason": reason,
            "write_error": self._refused,
            "setpoints": [self._setpoint_row(name) for name in self._rules],
            "telemetry": dict(self._sent),
            "signals": list(self.faults.signals),
            "faults": self.faults.as_dict(),
        }

    # --- messages from Earnie

    def _read_inbox(self) -> None:
        while True:
            try:
                topic, payload, extra = self._inbox.get_nowait()
            except Empty:
                return
            if topic:
                self._on_message(topic, payload, extra)
            else:
                self._on_connection(payload, extra)

    def _on_connection(self, connected: bool, reason: str) -> None:
        if (connected, reason) != (self._connected, self._reason):
            self._note("Mit dem Broker verbunden" if connected else f"Nicht mit dem Broker verbunden: {reason}")
        self._connected, self._reason = connected, reason
        self._send_at_s = self._elapsed_s

    def _on_message(self, topic: str, payload: bytes, retained: bool) -> None:
        name = topic.removeprefix(f"{self.config.base_topic}/")
        if name == "status":
            self._status = payload.decode("utf-8", errors="replace")
            if self._status != ONLINE:
                self._drop_setpoints()
        elif retained:
            self._warn_once(name, "gespeicherter Wert ignoriert")
        elif name == "heartbeat":
            self._heartbeat_s = self._elapsed_s
        elif name.startswith("set/"):
            self._on_setpoint(name.removeprefix("set/"), payload)

    def _on_setpoint(self, name: str, payload: bytes) -> None:
        rule, value = self._rules.get(name), _parse(payload)
        if rule is None:
            self._warn_once(name, "Sollwert ohne passendes Gerät")
        elif value is None or not rule.accepts(value):
            self._warn_once(name, f"Sollwert nicht verwendbar: {payload[:40]!r}")
        else:
            previous = self._setpoints.get(name)
            if previous is None or previous.value != value:
                self._note(f"Earnie sendet {name} = {value:g}")
                self._to_acknowledge.add(name)
            self._setpoints[name] = _Setpoint(value, self._elapsed_s)
            self._received.add(name)

    def _warn_once(self, name: str, text: str) -> None:
        if (key := f"{name}: {text}") not in self._warned:
            self._warned.add(key)
            self._note(key)

    # --- setpoints

    def _is_valid(self, name: str) -> bool:
        setpoint = self._setpoints.get(name)
        return setpoint is not None and self._elapsed_s - setpoint.at_s < SETPOINT_LIMIT_S

    def _value(self, name: str, use_setpoints: bool) -> float | None:
        safe = self._rules[name].safe
        value = self._setpoints[name].value if use_setpoints and self._is_valid(name) else safe
        if safe is not None:
            return value
        if value is not None:
            self._kept[name] = value
        return self._kept.get(name)

    def _note_change_of_control(self, reason: str | None) -> None:
        if (reason is None) != self._controlled:
            self._controlled = reason is None
            if not self._controlled:
                self._drop_setpoints()
            self._note("Earnie steuert, Rückfall beendet" if reason is None else f"Rückfall aktiv: {reason}")

    def _drop_setpoints(self) -> None:
        self._setpoints = {
            name: setpoint for name, setpoint in self._setpoints.items() if self._rules[name].safe is None
        }

    def _setpoint_row(self, name: str) -> dict[str, Any]:
        setpoint = self._setpoints.get(name)
        return {
            "id": name,
            "value": setpoint.value if setpoint else None,
            "age_s": round(self._elapsed_s - setpoint.at_s, 1) if setpoint else None,
            "valid": self._is_valid(name) or name in self._kept,
            "applied": self._applied.get(name),
        }

    # --- messages to Earnie

    def _send(self, topic: str, payload: str, *, qos: int = 0, retain: bool = False) -> None:
        self.outbox.put(Message(f"{self.config.base_topic}/{topic}", payload, qos, retain))

    def _acknowledge(self, applied: dict[str, float]) -> None:
        changed = {name for name, value in applied.items() if self._applied.get(name) != value}
        due = (changed | self._to_acknowledge) & self._received
        self._applied = applied
        self._to_acknowledge = set()
        if not self.config.acknowledge or self.faults.ack_mode == "off":
            self._acks = []
            return
        self._acks += [(self._elapsed_s, name, applied[name]) for name in sorted(due) if name in applied]

    def _send_acks(self) -> None:
        newest = self._elapsed_s - self.faults.ack_delay_s
        due = [ack for ack in self._acks if ack[0] <= newest]
        self._acks = [ack for ack in self._acks if ack[0] > newest]
        for _at, name, value in due:
            self._send(f"ack/{name}", render(name, value, "normal"), qos=1)

    def _request_run(self, _event: dict) -> None:
        if not self._connected:
            raise EventError("no connection to the broker")
        self._send("cmd/request_optimize", "1", qos=1)
        self._note("Smarthome fordert einen Lauf an")
