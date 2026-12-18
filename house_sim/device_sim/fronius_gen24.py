"""Simulated Fronius GEN24 with a battery and a Fronius Smart Meter (Modbus TCP, int+SF).

The register layout is the public SunSpec one in the model order of the device
(1, 103, 120-123, 160, 124): the storage control registers land on the published
addresses 40348, 40355, 40356 and 40358. Not checked against real hardware:

- the reaction to an expired revert timer (here: back to self-consumption),
- the behaviour with ``ChaGriSet`` = PV (here: no charging from the grid),
- the values of state and event registers beyond normal operation.
"""
from __future__ import annotations

import random
import threading

from .sim_config import DeviceConfig
from .modbus_tcp import (
    DEVICE_FAILURE,
    ILLEGAL_DATA_ADDRESS,
    ILLEGAL_DATA_VALUE,
    ModbusError,
)
from .plant import ControlWindow, PlantState
from .sunspec import SunSpecMap, to_signed

_RATE_100_PCT = 10000  # InOutWRte with scale factor -2
_CHARGE_LIMIT_BIT = 1
_DISCHARGE_LIMIT_BIT = 2
_WRITABLE = {
    (124, "StorCtl_Mod"): (0, 3),
    (124, "MinRsvPct"): (0, 10000),
    (124, "OutWRte"): (-_RATE_100_PCT, _RATE_100_PCT),
    (124, "InWRte"): (-_RATE_100_PCT, _RATE_100_PCT),
    (124, "InOutWRte_RvrtTms"): (0, 28800),
    (124, "ChaGriSet"): (0, 1),
    (123, "WMaxLimPct"): (0, 10000),
    (123, "WMaxLim_Ena"): (0, 1),
    # Timers of the power limit are not simulated: only 0 (= not used) is accepted.
    (123, "WMaxLimPct_WinTms"): (0, 0),
    (123, "WMaxLimPct_RvrtTms"): (0, 0),
    (123, "WMaxLimPct_RmpTms"): (0, 0),
}
_SIGNED = {"OutWRte", "InWRte"}
_REVERTING = {"StorCtl_Mod", "OutWRte", "InWRte"}

_ST_MPPT, _ST_STANDBY = 4, 8
_CHA_EMPTY, _CHA_DISCHARGING, _CHA_CHARGING, _CHA_FULL, _CHA_HOLDING = 2, 3, 4, 5, 6


def _common(manufacturer: str, model: str, firmware: str, serial: str) -> dict:
    return {"Mn": manufacturer, "Md": model, "Opt": "", "Vr": firmware, "SN": serial, "DA": 1}


def _charge_state(state: PlantState, min_reserve_pct: float) -> int:
    if state.battery_w > 10:
        return _CHA_DISCHARGING
    if state.battery_w < -10:
        return _CHA_CHARGING
    if state.soc_pct >= 99.5:
        return _CHA_FULL
    return _CHA_EMPTY if state.soc_pct <= min_reserve_pct else _CHA_HOLDING


class FroniusGen24:
    """Control registers, control window and telemetry of inverter and meter."""

    def __init__(self, config: DeviceConfig, *, noise_w: float, seed: int) -> None:
        self._config = config
        self._noise_w = noise_w
        self._random = random.Random(seed)
        self._lock = threading.Lock()
        self._inverter = SunSpecMap((1, 103, 120, 121, 122, 123, 160, 124))
        self._meter = SunSpecMap((1, 203))
        self.reject_writes = False
        self.writes: list[tuple[str, int]] = []
        self._control: dict[str, int] = {}
        self._seconds_since_write = 0.0
        self._set_nameplate()
        self.restart()

    # --- Modbus side -----------------------------------------------------------------

    def units(self) -> dict[int, "_Unit"]:
        return {
            self._config.unit_id: _Unit(self, self._inverter, writable=True),
            self._config.meter_unit_id: _Unit(self, self._meter, writable=False),
        }

    def _checked_writes(self, address: int, values: list[int]) -> dict[str, int]:
        accepted: dict[str, int] = {}
        for offset, register in enumerate(values):
            ref = self._inverter.point_at(address + offset)
            limits = _WRITABLE.get((ref.model, ref.name)) if ref else None
            if ref is None or limits is None:
                raise ModbusError(ILLEGAL_DATA_ADDRESS, f"{address + offset} is not writable")
            value = to_signed(register) if ref.name in _SIGNED else register
            if not limits[0] <= value <= limits[1]:
                raise ModbusError(ILLEGAL_DATA_VALUE, f"{ref.name} = {value} is out of range")
            accepted[ref.name] = value
        return accepted

    def write(self, address: int, values: list[int]) -> None:
        with self._lock:
            if self.reject_writes:
                raise ModbusError(DEVICE_FAILURE, "writes are rejected")
            accepted = self._checked_writes(address, values)
            # Backends repeat unchanged values every cycle; only changes are of interest.
            self.writes.extend(
                (name, value) for name, value in accepted.items() if self._control[name] != value
            )
            self._control.update(accepted)
            if _REVERTING & set(accepted):
                self._seconds_since_write = 0.0
            self._publish_control()

    def read(self, registers: SunSpecMap, address: int, count: int) -> list[int]:
        with self._lock:
            return registers.read(address, count)

    def take_writes(self) -> list[tuple[str, int]]:
        """Control values the backend changed since the last call."""
        with self._lock:
            taken, self.writes = self.writes, []
        return taken

    # --- control ---------------------------------------------------------------------

    def restart(self) -> None:
        """Power cycle: volatile control registers return to their start values."""
        with self._lock:
            self._control = {
                "StorCtl_Mod": 0,
                "MinRsvPct": round(100 * self._config.min_reserve_pct),
                "OutWRte": _RATE_100_PCT,
                "InWRte": _RATE_100_PCT,
                "InOutWRte_RvrtTms": self._config.revert_timeout_s,
                "ChaGriSet": int(self._config.grid_charging_allowed),
                "WMaxLimPct": 10000,
                "WMaxLim_Ena": 0,
                "WMaxLimPct_WinTms": 0,
                "WMaxLimPct_RvrtTms": 0,
                "WMaxLimPct_RmpTms": 0,
            }
            self._seconds_since_write = 0.0
            self._publish_control()

    def advance(self, dt_s: float) -> bool:
        """Run the revert timer; True if it expired in this step."""
        with self._lock:
            timeout = self._control["InOutWRte_RvrtTms"]
            if self._control["StorCtl_Mod"] == 0 or timeout == 0:
                return False
            self._seconds_since_write += dt_s
            if self._seconds_since_write < timeout:
                return False
            self._control.update(StorCtl_Mod=0, OutWRte=_RATE_100_PCT, InWRte=_RATE_100_PCT)
            self._publish_control()
            return True

    def control(self) -> dict[str, int]:
        with self._lock:
            return dict(self._control)

    def control_window(self) -> ControlWindow:
        """Limits from the registers; a negative limit forces the opposite direction."""
        control = self.control()
        rated = self._config.battery.rated_power_w
        low, high = -rated, rated
        if control["StorCtl_Mod"] & _CHARGE_LIMIT_BIT:
            low = -rated * control["InWRte"] / _RATE_100_PCT
        if control["StorCtl_Mod"] & _DISCHARGE_LIMIT_BIT:
            high = rated * control["OutWRte"] / _RATE_100_PCT
        share = control["WMaxLimPct"] / 10000 if control["WMaxLim_Ena"] else 1.0
        return ControlWindow(
            battery_min_w=min(low, high),
            battery_max_w=high,
            grid_charging=control["ChaGriSet"] == 1,
            min_soc_pct=control["MinRsvPct"] / 100,
            ac_limit_w=self._config.rated_power_w * share,
        )

    # --- registers -------------------------------------------------------------------

    def _set_nameplate(self) -> None:
        cfg, battery = self._config, self._config.battery
        power = cfg.rated_power_w
        self._inverter.set(1, _common(cfg.manufacturer, cfg.model, cfg.firmware, cfg.serial))
        self._meter.set(1, _common(cfg.manufacturer, "Smart Meter TS 65A-3", cfg.firmware, cfg.serial))
        self._inverter.set(
            120,
            {"DERTyp": 82, "WRtg": power, "WRtg_SF": 0, "VARtg": power, "VARtg_SF": 0,
             "WHRtg": battery.rated_capacity_wh, "WHRtg_SF": 0,
             "MaxChaRte": battery.rated_power_w, "MaxChaRte_SF": 0,
             "MaxDisChaRte": battery.rated_power_w, "MaxDisChaRte_SF": 0},
        )
        self._inverter.set(
            121,
            {"WMax": power, "WMax_SF": 0, "VAMax": power, "VAMax_SF": 0, "VRef": 230, "VRef_SF": 0},
        )
        self._inverter.set(122, {"PVConn": 7, "StorConn": 7, "ECPConn": 1})
        self._inverter.set(123, {"Conn": 1, "WMaxLimPct_SF": -2, "OutPFSet_SF": -3, "VArPct_SF": -2})
        self._inverter.set(
            124,
            {"WChaMax": battery.rated_power_w, "WChaGra": 100, "WDisChaGra": 100,
             "WChaMax_SF": 0, "WChaDisChaGra_SF": 0, "MinRsvPct_SF": -2, "ChaState_SF": -2,
             "InBatV_SF": -1, "InOutWRte_SF": -2},
        )

    def _publish_control(self) -> None:
        for model, name in _WRITABLE:
            self._inverter.set(model, {name: self._control[name]})

    def _measured(self, power_w: float) -> float:
        if abs(power_w) < 1:
            return 0.0
        return power_w + self._random.gauss(0, self._noise_w)

    def publish(self, state: PlantState) -> None:
        """Write the measured values of one step into the registers."""
        with self._lock:
            self._publish_inverter(state)
            self._publish_storage(state)
            self._publish_meter(state)

    def _publish_inverter(self, state: PlantState) -> None:
        ac_w = self._measured(state.ac_w)
        current = abs(ac_w) / (3 * 230)
        self._inverter.set(
            103,
            {"A": 100 * 3 * current, "AphA": 100 * current, "AphB": 100 * current,
             "AphC": 100 * current, "A_SF": -2, "PPVphAB": 4000, "PPVphBC": 4000,
             "PPVphCA": 4000, "PhVphA": 2300, "PhVphB": 2300, "PhVphC": 2300, "V_SF": -1,
             "W": ac_w, "W_SF": 0, "Hz": 5000, "Hz_SF": -2, "VA": abs(ac_w), "VA_SF": 0,
             "VAr": 0, "VAr_SF": 0, "PF": 100, "PF_SF": -2, "WH": state.ac_wh, "WH_SF": 0,
             "DCW": state.pv_w + state.battery_w, "DCW_SF": 0, "TmpCab": 35, "Tmp_SF": 0,
             "St": _ST_MPPT if abs(ac_w) > 0 else _ST_STANDBY, "Evt1": 0, "Evt2": 0},
        )

    def _publish_storage(self, state: PlantState) -> None:
        battery_w = self._measured(state.battery_w)
        voltage = self._config.battery.voltage_v
        modules = (
            ("MPPT1", self._measured(state.pv_w), 600.0, state.pv_wh),
            ("MPPT2", 0.0, 0.0, 0.0),
            ("StCha", max(0.0, -battery_w), voltage, state.battery_charge_wh),
            ("StDisCha", max(0.0, battery_w), voltage, state.battery_discharge_wh),
        )
        values: dict = {"DCA_SF": -2, "DCV_SF": -1, "DCW_SF": 0, "DCWH_SF": 0, "Evt": 0, "N": 4}
        for number, (label, power, volts, energy) in enumerate(modules, start=1):
            power = max(0.0, power)
            values.update({
                f"{number}_ID": number, f"{number}_IDStr": label, f"{number}_DCW": power,
                f"{number}_DCV": 10 * volts, f"{number}_DCA": 100 * power / volts if volts else 0,
                f"{number}_DCWH": energy, f"{number}_DCSt": _ST_MPPT if power else _ST_STANDBY,
            })
        self._inverter.set(160, values)
        reserve = self._control["MinRsvPct"] / 100
        self._inverter.set(
            124,
            {"ChaState": 100 * state.soc_pct, "InBatV": 10 * voltage,
             "ChaSt": _charge_state(state, reserve)},
        )

    def _publish_meter(self, state: PlantState) -> None:
        grid_w = self._measured(state.grid_w)
        phase_w = grid_w / 3
        current = 100 * phase_w / 230
        values: dict = {
            "A": 3 * current, "A_SF": -2, "PhV": 2300, "PPV": 4000, "V_SF": -1, "Hz": 5000,
            "Hz_SF": -2, "W": grid_w, "W_SF": 0, "VA": abs(grid_w), "VA_SF": 0, "VAR": 0,
            "VAR_SF": 0, "PF": 100, "PF_SF": -2, "TotWhExp": state.grid_export_wh,
            "TotWhImp": state.grid_import_wh, "TotWh_SF": 0, "Evt": 0,
        }
        for phase in ("phA", "phB", "phC"):
            values.update({f"W{phase}": phase_w, f"A{phase}": current, f"PhV{phase}": 2300})
        self._meter.set(203, values)


class _Unit:
    """Modbus view of one register map of the device."""

    def __init__(self, device: FroniusGen24, registers: SunSpecMap, *, writable: bool) -> None:
        self._device = device
        self._registers = registers
        self._writable = writable

    def read(self, address: int, count: int) -> list[int]:
        return self._device.read(self._registers, address, count)

    def write(self, address: int, values: list[int]) -> None:
        if not self._writable:
            raise ModbusError(ILLEGAL_DATA_ADDRESS, "the meter has no writable registers")
        self._device.write(address, values)
