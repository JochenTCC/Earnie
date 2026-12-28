"""Simulated house: plant + device + events. Time is passed in by the caller."""
from __future__ import annotations

import threading
from collections import deque
from dataclasses import asdict
from datetime import datetime
from typing import Any, Callable

from .events import EventError, number, switch
from .fronius_gen24 import FroniusGen24
from .mqtt_devices import GridMeter, HybridInverter
from .plant import Plant
from .sim_config import MAX_EXTRA_LOAD_W, SimulatorConfig
from .smarthome import SmartHome

PROFILES = {"fronius_gen24": FroniusGen24}
_RESTART_S = 60.0
_LOG_SIZE = 500


class Simulator:
    """Thread-safe facade used by the loop, the web API and the Modbus server."""

    def __init__(self, config: SimulatorConfig, start: datetime) -> None:
        profile = PROFILES.get(config.device.profile)
        if profile is None:
            raise ValueError(
                f"unknown device profile {config.device.profile!r}; known: {', '.join(PROFILES)}"
            )
        self.config = config
        self.plant = Plant(config.true_plant)
        self.device = profile(
            config.device,
            noise_w=config.measurement.power_noise_w,
            seed=config.measurement.random_seed,
        )
        self.now = start
        self._elapsed_s = 0.0
        self._offline_until_s = 0.0
        self._load_until_s = 0.0
        self._delay_s = 0.0
        self._log: deque[dict[str, str]] = deque(maxlen=_LOG_SIZE)
        self._lock = threading.RLock()
        self.smarthome = self._build_smarthome()
        self.device.publish(self.plant.state)
        self._note("Simulator gestartet")

    def _build_smarthome(self) -> SmartHome | None:
        mqtt = self.config.mqtt
        if mqtt is None:
            return None
        devices = [
            GridMeter(mqtt.grid_id, self.device, self.is_online),
            HybridInverter(mqtt.inverter_id, mqtt.battery_id, self.device, self.is_online),
        ]
        return SmartHome(mqtt, devices, self._note)

    # --- time

    def step(self, now: datetime, dt_s: float) -> None:
        with self._lock:
            self.now = now
            self._elapsed_s += dt_s
            if self.plant.extra_load_w and self._elapsed_s >= self._load_until_s:
                self.plant.extra_load_w = 0.0
                self._note("Zusatzlast beendet")
            if self.smarthome is not None:
                self.smarthome.control(dt_s)
            for name, value in self.device.take_writes():
                self._note(f"Backend schreibt {name} = {value}")
            if self.device.advance(dt_s):
                self._note("Zeitlimit der Sollwerte abgelaufen, Gerät regelt wieder selbst")
            self.device.publish(self.plant.step(now, dt_s, self.device.control_window()))
            if self.smarthome is not None:
                self.smarthome.report(self.plant.state)

    # --- Modbus server hooks

    def is_online(self) -> bool:
        return self._elapsed_s >= self._offline_until_s

    def response_delay_s(self) -> float:
        return self._delay_s

    # --- events

    def trigger(self, event: Any) -> None:
        """Apply one event, e.g. ``{"type": "set_soc", "soc_pct": 20}``."""
        if not isinstance(event, dict):
            raise EventError("event: object expected")
        handler = self._handlers().get(str(event.get("type")))
        if handler is None:
            raise EventError(f"type: one of {', '.join(self._handlers())}")
        with self._lock:
            handler(event)

    def _handlers(self) -> dict[str, Callable[[dict], None]]:
        return {
            "set_soc": self._set_soc,
            "clouds": self._clouds,
            "extra_load": self._extra_load,
            "network_outage": self._network_outage,
            "device_restart": self._device_restart,
            "reject_writes": self._reject_writes,
            "response_delay": self._response_delay,
            **(self.smarthome.handlers() if self.smarthome else {}),
        }

    def _set_soc(self, event: dict) -> None:
        self.plant.state.soc_pct = number(event, "soc_pct", 0, 100)
        self._note(f"Ladestand auf {self.plant.state.soc_pct:g} % gesetzt")

    def _clouds(self, event: dict) -> None:
        self.plant.cloud_coverage_pct = number(event, "coverage_pct", 0, 100)
        self._note(f"Bewölkung {self.plant.cloud_coverage_pct:g} %")

    def _extra_load(self, event: dict) -> None:
        power = number(event, "power_w", 0, MAX_EXTRA_LOAD_W)
        minutes = number(event, "minutes", 0.1, 1440)
        self.plant.extra_load_w = power
        self._load_until_s = self._elapsed_s + 60 * minutes
        self._note(f"Zusatzlast {power:g} W für {minutes:g} min")

    def _network_outage(self, event: dict) -> None:
        minutes = number(event, "minutes", 0, 1440)
        self._offline_until_s = self._elapsed_s + 60 * minutes
        self._note(f"Netzwerk des Geräts {minutes:g} min unterbrochen" if minutes else "Netzwerk wieder da")

    def _device_restart(self, _event: dict) -> None:
        self.device.restart()
        self._offline_until_s = self._elapsed_s + _RESTART_S
        self._note("Gerät startet neu, Sollwerte zurückgesetzt")

    def _reject_writes(self, event: dict) -> None:
        self.device.reject_writes = switch(event, "active")
        self._note("Gerät lehnt Schreibzugriffe ab" if self.device.reject_writes else "Gerät nimmt Schreibzugriffe an")

    def _response_delay(self, event: dict) -> None:
        self._delay_s = number(event, "seconds", 0, 30)
        self._note(f"Antwortverzögerung {self._delay_s:g} s")

    # --- view

    def _note(self, text: str) -> None:
        self._log.append({"time": self.now.isoformat(timespec="seconds"), "text": text})

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            device = self.config.device
            return {
                "name": self.config.name,
                "time": self.now.isoformat(timespec="seconds"),
                "device": {
                    "manufacturer": device.manufacturer,
                    "model": device.model,
                    "firmware": device.firmware,
                    "battery": device.battery.model,
                    "online": self.is_online(),
                    "reject_writes": self.device.reject_writes,
                    "response_delay_s": self._delay_s,
                },
                "plant": asdict(self.plant.state),
                "cloud_coverage_pct": self.plant.cloud_coverage_pct,
                "control": self.device.control(),
                "window": asdict(self.device.control_window()),
                "mqtt": self.smarthome.snapshot() if self.smarthome else None,
                "log": list(reversed(self._log)),
            }
