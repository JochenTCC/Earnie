"""Simulator configuration: installed devices and the true plant.

Every field except ``mqtt``, ``wallbox`` and ``heat_pump`` is required; unknown and missing fields are errors.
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
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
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


def is_clock(text: str) -> bool:
    """True for a ready-by time ``HH:MM`` or an empty text."""
    return not text or bool(_CLOCK.match(text))


@dataclass(frozen=True)
class CarConfig:
    """Car at the wallbox; empty ``ready_by`` = no alarm."""

    id: str
    connected: bool
    capacity_kwh: float
    initial_soc_pct: float
    limit_soc_pct: float
    ready_by: str
    min_current_a: float
    max_current_a: float
    phases: int

    def __post_init__(self) -> None:
        _check(bool(_NAME.match(self.id)), "wallbox.car: id may contain a-z, 0-9 and _ only")
        _check(self.capacity_kwh > 0, "wallbox.car: capacity_kwh must be > 0")
        for name in ("initial_soc_pct", "limit_soc_pct"):
            _check(0 <= getattr(self, name) <= 100, f"wallbox.car: {name} must be 0..100")
        _check(is_clock(self.ready_by), "wallbox.car: ready_by must be HH:MM or empty")
        _check(0 < self.min_current_a <= self.max_current_a, "wallbox.car: need 0 < min_current_a <= max_current_a")
        _check(self.phases in (1, 2, 3), "wallbox.car: phases must be 1, 2 or 3")


@dataclass(frozen=True)
class WallboxConfig:
    """Wallbox with its values for the fallback: ``fallback_mode`` 0 off, 1 PV surplus, 2 now."""

    id: str
    voltage_v: float
    phases: int
    min_current_a: float
    max_current_a: float
    fallback_mode: int
    fallback_current_a: float
    car: CarConfig

    def __post_init__(self) -> None:
        _check(bool(_NAME.match(self.id)), "wallbox: id may contain a-z, 0-9 and _ only")
        _check(self.voltage_v > 0, "wallbox: voltage_v must be > 0")
        _check(self.phases in (1, 2, 3), "wallbox: phases must be 1, 2 or 3")
        _check(0 < self.min_current_a <= self.max_current_a, "wallbox: need 0 < min_current_a <= max_current_a")
        _check(self.fallback_mode in (0, 1, 2), "wallbox: fallback_mode must be 0, 1 or 2")
        _check(
            self.min_current_a <= self.fallback_current_a <= self.max_current_a,
            "wallbox: fallback_current_a must be within min_current_a..max_current_a",
        )
        _check(
            max(self.min_current_a, self.car.min_current_a) <= min(self.max_current_a, self.car.max_current_a),
            "wallbox: wallbox and car have no common charge current",
        )

    @property
    def max_power_w(self) -> float:
        current = min(self.max_current_a, self.car.max_current_a)
        return current * self.voltage_v * min(self.phases, self.car.phases)


@dataclass(frozen=True)
class HeatPumpConfig:
    """Heat pump, store and its value for the fallback: ``fallback_enable`` 0 locked, 1 released."""

    id: str
    heat_power_kw: float
    cop: float
    capacity_kwh_per_k: float
    heat_loss_kw_per_k: float
    heat_demand_kw: float
    ambient_c: float
    initial_store_c: float
    setpoint_c: float
    tolerance_c: float
    boost_k: float
    max_c: float
    fallback_enable: int

    def __post_init__(self) -> None:
        _check(bool(_NAME.match(self.id)), "heat_pump: id may contain a-z, 0-9 and _ only")
        for name in ("heat_power_kw", "cop", "capacity_kwh_per_k", "tolerance_c"):
            _check(getattr(self, name) > 0, f"heat_pump: {name} must be > 0")
        for name in ("heat_loss_kw_per_k", "heat_demand_kw", "boost_k"):
            _check(getattr(self, name) >= 0, f"heat_pump: {name} must be >= 0")
        _check(self.setpoint_c + self.boost_k <= self.max_c <= 95, "heat_pump: need setpoint_c + boost_k <= max_c <= 95")
        _check(self.ambient_c <= self.initial_store_c <= self.max_c, "heat_pump: initial_store_c must be ambient_c..max_c")
        _check(self.fallback_enable in (0, 1), "heat_pump: fallback_enable must be 0 or 1")

    @property
    def max_power_w(self) -> float:
        return 1000 * self.heat_power_kw / self.cop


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
    wallbox: WallboxConfig | None = None
    heat_pump: HeatPumpConfig | None = None

    def __post_init__(self) -> None:
        _check(0 < self.tick_s <= 60, "tick_s must be in (0, 60]")
        _check(
            self.listen.modbus_port is not None or self.mqtt is not None,
            "no interface: set listen.modbus_port or mqtt",
        )
        consumers = [device for device in (self.wallbox, self.heat_pump) if device is not None]
        _check(not consumers or self.mqtt is not None, "wallbox and heat_pump need mqtt")
        plant = self.true_plant
        peak_load = max(plant.load_w_by_hour) + sum(device.max_power_w for device in consumers)
        peak_import = peak_load + self.device.rated_power_w + MAX_EXTRA_LOAD_W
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
