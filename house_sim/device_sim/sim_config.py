"""Simulator configuration: installed devices and the true plant.

Every field except ``mqtt`` is required; unknown and missing fields are errors.
"""
from __future__ import annotations

import json
import re
import types
import typing
from dataclasses import MISSING, dataclass, fields, is_dataclass
from pathlib import Path
from typing import Any


# [W], extra load an event may add
MAX_EXTRA_LOAD_W = 15_000
# [W]
_MAX_POWER_W = 32_000
_NAME = re.compile(r"^[a-z0-9_]+$")
_BASE_TOPIC = re.compile(r"^[^\s+#$/][^\s+#/]*(/[^\s+#/]+)*$")


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class ListenConfig:
    """``modbus_port=None``: no Modbus TCP."""

    modbus_host: str
    modbus_port: int | None
    web_host: str
    web_port: int


@dataclass(frozen=True)
class MqttConfig:
    """Broker and names of the simulated smarthome; empty ``username`` = no login."""

    host: str
    port: int
    username: str
    client_id: str
    base_topic: str
    grid_id: str
    inverter_id: str
    battery_id: str
    interval_s: float
    acknowledge: bool

    def __post_init__(self) -> None:
        _check(1 <= self.port <= 65535, "mqtt: port must be 1..65535")
        _check(bool(self.host and self.client_id), "mqtt: host and client_id must not be empty")
        _check(bool(_BASE_TOPIC.match(self.base_topic)), "mqtt: base_topic is not usable")
        _check(1 <= self.interval_s <= 300, "mqtt: interval_s must be 1..300")
        for name in ("grid_id", "inverter_id", "battery_id"):
            _check(
                bool(_NAME.match(getattr(self, name))),
                f"mqtt: {name} may contain a-z, 0-9 and _ only",
            )


@dataclass(frozen=True)
class BatteryNameplate:
    """What the device reports about its battery (not necessarily true)."""

    model: str
    rated_capacity_wh: float
    rated_power_w: float
    voltage_v: float


@dataclass(frozen=True)
class DeviceConfig:
    profile: str
    manufacturer: str
    model: str
    firmware: str
    serial: str
    unit_id: int
    meter_unit_id: int
    rated_power_w: float
    grid_charging_allowed: bool
    min_reserve_pct: float
    revert_timeout_s: int
    battery: BatteryNameplate

    def __post_init__(self) -> None:
        _check(self.unit_id != self.meter_unit_id, "device: unit IDs must differ")
        _check(self.rated_power_w > 0, "device: rated_power_w must be > 0")
        _check(0 <= self.min_reserve_pct < 100, "device: min_reserve_pct must be 0..100")
        _check(
            0 <= self.revert_timeout_s <= 28800,
            "device: revert_timeout_s must be 0..28800 (0 = never)",
        )


@dataclass(frozen=True)
class TruePlantConfig:
    """Physical values of the simulated house."""

    latitude: float
    longitude: float
    pv_kwp: float
    cloud_coverage_pct: float
    load_w_by_hour: tuple[float, ...]
    capacity_wh: float
    initial_soc_pct: float
    charge_efficiency: float
    discharge_efficiency: float
    inverter_efficiency: float
    max_charge_w: float
    max_discharge_w: float
    battery_standby_w: float
    response_time_s: float

    def __post_init__(self) -> None:
        _check(len(self.load_w_by_hour) == 24, "true_plant: load_w_by_hour needs 24 values")
        _check(self.capacity_wh > 0, "true_plant: capacity_wh must be > 0")
        _check(0 <= self.initial_soc_pct <= 100, "true_plant: initial_soc_pct must be 0..100")
        _check(self.response_time_s >= 0, "true_plant: response_time_s must be >= 0")
        for name in ("charge_efficiency", "discharge_efficiency", "inverter_efficiency"):
            _check(0 < getattr(self, name) <= 1, f"true_plant: {name} must be in (0, 1]")


@dataclass(frozen=True)
class MeasurementConfig:
    power_noise_w: float
    random_seed: int


@dataclass(frozen=True)
class SimulatorConfig:
    name: str
    tick_s: float
    listen: ListenConfig
    device: DeviceConfig
    true_plant: TruePlantConfig
    measurement: MeasurementConfig
    mqtt: MqttConfig | None = None

    def __post_init__(self) -> None:
        _check(0 < self.tick_s <= 60, "tick_s must be in (0, 60]")
        _check(
            self.listen.modbus_port is not None or self.mqtt is not None,
            "no interface: set listen.modbus_port or mqtt",
        )
        plant = self.true_plant
        peak_import = max(plant.load_w_by_hour) + self.device.rated_power_w + MAX_EXTRA_LOAD_W
        _check(
            max(peak_import, 1000 * plant.pv_kwp, plant.max_charge_w, plant.max_discharge_w)
            <= _MAX_POWER_W,
            f"powers do not fit into the registers: peak load + rated_power_w may reach "
            f"{_MAX_POWER_W - MAX_EXTRA_LOAD_W} W, PV and battery {_MAX_POWER_W} W",
        )


def _convert(value: Any, kind: Any, where: str) -> Any:
    if isinstance(kind, types.UnionType):
        if value is None:
            return None
        kind = next(option for option in typing.get_args(kind) if option is not type(None))
    if is_dataclass(kind):
        return _build(kind, value, where)
    if typing.get_origin(kind) is tuple:
        _check(isinstance(value, list), f"{where}: list expected")
        return tuple(_convert(item, float, f"{where}[{i}]") for i, item in enumerate(value))
    if kind is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    _check(type(value) is kind, f"{where}: {kind.__name__} expected, got {value!r}")
    return value


def _build(cls: Any, raw: Any, where: str) -> Any:
    _check(isinstance(raw, dict), f"{where}: object expected")
    names = {field.name for field in fields(cls)}
    required = {field.name for field in fields(cls) if field.default is MISSING}
    missing, unknown = sorted(required - set(raw)), sorted(set(raw) - names)
    _check(not missing, f"{where}: missing {', '.join(missing)}")
    _check(not unknown, f"{where}: unknown {', '.join(unknown)}")
    hints = typing.get_type_hints(cls)
    return cls(
        **{name: _convert(raw[name], hints[name], f"{where}.{name}") for name in names & set(raw)}
    )


def parse_config(raw: Any) -> SimulatorConfig:
    return _build(SimulatorConfig, raw, "config")


def load_config(path: Path) -> SimulatorConfig:
    return parse_config(json.loads(path.read_text(encoding="utf-8")))
