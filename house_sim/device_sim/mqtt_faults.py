"""Faults of the simulated smarthome on the MQTT side."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .events import choice, number, switch

ALL = "all"
FORMATS = ("normal", "unit", "comma")
ACK_MODES = ("normal", "off", "late")
_ACTIVE_TEXT = {True: "ein", False: "aus"}
_FORMAT_TEXT = {"normal": "normal", "unit": "mit Einheit", "comma": "mit Dezimalkomma"}


def _with_unit(signal: str, value: float) -> str:
    kind = signal.rsplit(".", 1)[-1]
    if kind.endswith(("_soc", "_soc_act")):
        return f"{value:.1f} %"
    if "_energy_" in kind or kind.endswith(("_energy", "_capacity")):
        return f"{value:.2f} kWh"
    if "_temperature_" in kind:
        return f"{value:.1f} {'K' if kind.endswith('_tolerance') else '°C'}"
    if "_power" in kind:
        return f"{value / 1000:.2f} kW"
    return f"{value:.0f} x"


def render(signal: str, value: float | str, style: str) -> str:
    """Payload of one telemetry value; ``unit`` and ``comma`` break the contract on purpose."""
    if isinstance(value, str):
        return value if style == "normal" else value.replace(":", "," if style == "comma" else " Uhr ")
    if style == "unit":
        return _with_unit(signal, value)
    if style == "comma":
        return f"{value:.1f}".replace(".", ",")
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


@dataclass
class MqttFaults:
    """Active faults; signal names are EHAL IDs or ``all``."""

    signals: tuple[str, ...]
    note: Callable[[str], None]
    silent: set[str] = field(default_factory=set)
    formats: dict[str, str] = field(default_factory=dict)
    retained: set[str] = field(default_factory=set)
    ack_mode: str = "normal"
    ack_delay_s: float = 0.0
    ignore_setpoints: bool = False
    offline_until_s: float = 0.0
    now_s: float = 0.0

    def handlers(self) -> dict[str, Callable[[dict], None]]:
        return {
            "mqtt_silence": self._silence,
            "mqtt_format": self._format,
            "mqtt_retain": self._retain,
            "mqtt_ack": self._ack,
            "mqtt_ignore_setpoints": self._ignore,
            "mqtt_disconnect": self._disconnect,
        }

    def _named(self, event: dict) -> tuple[str, tuple[str, ...]]:
        name = choice(event, "signal", (ALL, *self.signals))
        return ("Alle Signale" if name == ALL else name), (self.signals if name == ALL else (name,))

    def _silence(self, event: dict) -> None:
        text, names = self._named(event)
        active = switch(event, "active")
        self.silent = self.silent | set(names) if active else self.silent - set(names)
        self.note(f"{text}: Ausfall {_ACTIVE_TEXT[active]}")

    def _format(self, event: dict) -> None:
        text, names = self._named(event)
        style = choice(event, "format", FORMATS)
        for name in names:
            self.formats[name] = style
            if style == "normal":
                del self.formats[name]
        self.note(f"{text}: Zahlenformat {_FORMAT_TEXT[style]}")

    def _retain(self, event: dict) -> None:
        text, names = self._named(event)
        active = switch(event, "active")
        self.retained = self.retained | set(names) if active else self.retained - set(names)
        self.note(f"{text}: Senden mit „retain“ {_ACTIVE_TEXT[active]}")

    def _ack(self, event: dict) -> None:
        mode = choice(event, "mode", ACK_MODES)
        self.ack_delay_s = number(event, "seconds", 1, 3600) if mode == "late" else 0.0
        self.ack_mode = mode
        texts = {"normal": "normal", "off": "aus", "late": f"{self.ack_delay_s:g} s verspätet"}
        self.note(f"Rückmeldung der Sollwerte: {texts[mode]}")

    def _ignore(self, event: dict) -> None:
        self.ignore_setpoints = switch(event, "active")
        self.note(f"Smarthome ignoriert die Sollwerte: {_ACTIVE_TEXT[self.ignore_setpoints]}")

    def _disconnect(self, event: dict) -> None:
        seconds = number(event, "seconds", 0, 86400)
        self.offline_until_s = self.now_s + seconds
        self.note(f"Smarthome trennt sich {seconds:g} s vom Broker" if seconds else "Smarthome darf sich wieder verbinden")

    def as_dict(self) -> dict:
        return {
            "silent": sorted(self.silent),
            "formats": dict(sorted(self.formats.items())),
            "retained": sorted(self.retained),
            "ack_mode": self.ack_mode,
            "ack_delay_s": self.ack_delay_s,
            "ignore_setpoints": self.ignore_setpoints,
            "disconnected_for_s": max(0.0, round(self.offline_until_s - self.now_s, 1)),
        }
