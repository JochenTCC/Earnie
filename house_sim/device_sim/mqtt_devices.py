"""Devices of the simulated smarthome: EHAL signals out, EHAL setpoints in (internal doc ``house-sim``)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from .fronius_gen24 import FroniusGen24
from .modbus_tcp import ModbusError
from .plant import PlantState

AUTOMATIC, CHARGE_OR_HOLD, DISCHARGE = 0, 1, 2
_RATE_100_PCT = 10000


class DeviceRefusedError(RuntimeError):
    """The device does not take the setpoints now."""


@dataclass(frozen=True)
class SetpointRule:
    """Accepted range and safe value; ``safe=None``: the last value stays in the device."""

    safe: float | None
    low: float
    high: float
    whole: bool = False

    def accepts(self, value: float) -> bool:
        return self.low <= value <= self.high and (not self.whole or value == int(value))


class MqttDevice(Protocol):
    signals: tuple[str, ...]
    rules: dict[str, SetpointRule]

    def telemetry(self, state: PlantState) -> dict[str, float]:
        """EHAL ID → value in EHAL units; empty while the device does not answer."""

    def apply(self, values: dict[str, float | None]) -> dict[str, float]:
        """Write what differs into the device; returns the values it uses."""


class GridMeter:
    """Meter at the house connection: power [W, + import] and counters [kWh]."""

    rules: dict[str, SetpointRule] = {}

    def __init__(self, name: str, device: FroniusGen24, is_online: Callable[[], bool]) -> None:
        self._device = device
        self._is_online = is_online
        self._power = f"grid.{name}.sens_grid_power_active"
        self._imported = f"grid.{name}.sens_grid_energy_import"
        self._exported = f"grid.{name}.sens_grid_energy_export"
        self.signals = (self._power, self._imported, self._exported)

    def telemetry(self, state: PlantState) -> dict[str, float]:
        if not self._is_online():
            return {}
        return {
            self._power: self._device.measured["grid_w"],
            self._imported: state.grid_import_wh / 1000,
            self._exported: state.grid_export_wh / 1000,
        }

    def apply(self, values: dict[str, float | None]) -> dict[str, float]:
        return {}


class HybridInverter:
    """GEN24 with PV and battery: power [W, battery + discharge], SoC [%], counters [kWh]."""

    def __init__(
        self, inverter: str, battery: str, device: FroniusGen24, is_online: Callable[[], bool]
    ) -> None:
        self._device = device
        self._is_online = is_online
        self._battery_w = device.config.battery.rated_power_w
        self._inverter_w = device.config.rated_power_w
        self._pv = f"inv.{inverter}.sens_inv_power_pv"
        self._ac = f"inv.{inverter}.sens_inv_power_ac"
        self._ac_limit = f"inv.{inverter}.set_inv_ac_power_limit"
        ess = f"ess.{battery}."
        self._soc, self._power = ess + "sens_ess_soc", ess + "sens_ess_power"
        self._charged = ess + "sens_ess_energy_charge"
        self._discharged = ess + "sens_ess_energy_discharge"
        self._mode, self._force = ess + "set_ess_mode", ess + "set_ess_active_power"
        self._charge_limit = ess + "set_ess_charge_power_limit"
        self._discharge_limit = ess + "set_ess_discharge_power_limit"
        self._min_soc = ess + "set_ess_min_soc"
        self.signals = (
            self._pv, self._ac, self._soc, self._power, self._charged, self._discharged,
        )
        unlimited = 1e9
        self.rules = {
            self._mode: SetpointRule(AUTOMATIC, AUTOMATIC, DISCHARGE, whole=True),
            self._force: SetpointRule(0.0, -unlimited, unlimited),
            self._charge_limit: SetpointRule(self._battery_w, 0.0, unlimited),
            self._discharge_limit: SetpointRule(self._battery_w, 0.0, unlimited),
            self._ac_limit: SetpointRule(self._inverter_w, 0.0, unlimited),
            self._min_soc: SetpointRule(None, 0.0, 100.0),
        }

    def telemetry(self, state: PlantState) -> dict[str, float]:
        if not self._is_online():
            return {}
        measured = self._device.measured
        return {
            self._pv: measured["pv_w"],
            self._ac: measured["ac_w"],
            self._soc: state.soc_pct,
            self._power: measured["battery_w"],
            self._charged: state.battery_charge_wh / 1000,
            self._discharged: state.battery_discharge_wh / 1000,
        }

    def apply(self, values: dict[str, float | None]) -> dict[str, float]:
        used = self._within_device_limits(values)
        wanted = self._registers(used)
        control = self._device.control()
        changed = {name: value for name, value in wanted.items() if control[name] != value}
        if changed:
            if not self._is_online():
                raise DeviceRefusedError("Gerät nicht erreichbar")
            try:
                self._device.write_points(changed)
            except ModbusError as exc:
                raise DeviceRefusedError("Gerät lehnt Schreibzugriffe ab") from exc
        return used

    def _within_device_limits(self, values: dict[str, float | None]) -> dict[str, float]:
        used = {name: float(value) for name, value in values.items() if value is not None}
        used[self._charge_limit] = min(used[self._charge_limit], self._battery_w)
        used[self._discharge_limit] = min(used[self._discharge_limit], self._battery_w)
        used[self._ac_limit] = min(used[self._ac_limit], self._inverter_w)
        mode, force = used[self._mode], used[self._force]
        used[self._force] = 0.0
        if mode == CHARGE_OR_HOLD and force < 0:
            used[self._force] = max(force, -used[self._charge_limit])
        elif mode == DISCHARGE and force > 0:
            used[self._force] = min(force, used[self._discharge_limit])
        return used

    def _registers(self, used: dict[str, float]) -> dict[str, int]:
        def rate(power_w: float) -> int:
            return round(_RATE_100_PCT * power_w / self._battery_w)

        force = used[self._force]
        charge, discharge = rate(used[self._charge_limit]), rate(used[self._discharge_limit])
        if force:
            charge, discharge = -rate(force), rate(force)
        free = charge == discharge == _RATE_100_PCT
        grid_charging = force < 0 or self._device.config.grid_charging_allowed
        limited = used[self._ac_limit] < self._inverter_w
        registers = {
            "OutWRte": discharge,
            "InWRte": charge,
            "StorCtl_Mod": 0 if free else 3,
            "ChaGriSet": int(grid_charging),
            "WMaxLimPct": round(_RATE_100_PCT * used[self._ac_limit] / self._inverter_w),
            "WMaxLim_Ena": int(limited),
        }
        if self._min_soc in used:
            registers["MinRsvPct"] = round(100 * used[self._min_soc])
        return registers
