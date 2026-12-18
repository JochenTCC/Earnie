"""Simulator configuration: installed devices and the true plant.

Independent of the Earnie configuration on purpose: Earnie plans with what the user
entered, the simulator runs with the values given here. Every field is required;
unknown and missing fields are errors.
"""
from __future__ import annotations

import json
import typing
from dataclasses import dataclass, fields, is_dataclass
from pathlib import Path
from typing import Any


# Extra load an event may add.
MAX_EXTRA_LOAD_W = 15_000
# Power registers are signed 16 bit with a resolution of 1 W; some room for measuring noise.
_MAX_POWER_W = 32_000


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class ListenConfig:
    modbus_host: str
    modbus_port: int
    web_host: str
    web_port: int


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
    """Physical values of the house; Earnie has to live with them."""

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

    def __post_init__(self) -> None:
        _check(0 < self.tick_s <= 60, "tick_s must be in (0, 60]")
        plant = self.true_plant
        peak_import = max(plant.load_w_by_hour) + self.device.rated_power_w + MAX_EXTRA_LOAD_W
        _check(
            max(peak_import, 1000 * plant.pv_kwp, plant.max_charge_w, plant.max_discharge_w)
            <= _MAX_POWER_W,
            f"powers do not fit into the registers: peak load + rated_power_w may reach "
            f"{_MAX_POWER_W - MAX_EXTRA_LOAD_W} W, PV and battery {_MAX_POWER_W} W",
        )


def _convert(value: Any, kind: Any, where: str) -> Any:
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
    missing, unknown = sorted(names - set(raw)), sorted(set(raw) - names)
    _check(not missing, f"{where}: missing {', '.join(missing)}")
    _check(not unknown, f"{where}: unknown {', '.join(unknown)}")
    hints = typing.get_type_hints(cls)
    return cls(
        **{name: _convert(raw[name], hints[name], f"{where}.{name}") for name in names}
    )


def parse_config(raw: Any) -> SimulatorConfig:
    return _build(SimulatorConfig, raw, "config")


def load_config(path: Path) -> SimulatorConfig:
    return parse_config(json.loads(path.read_text(encoding="utf-8")))
