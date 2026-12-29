"""Wallbox with a car and heat pump with a store, stepped by the plant (internal doc ``house-sim``)."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any

from ..core.evcs import (
    EvcsEvent,
    EvParams,
    WallboxParams,
    WallboxSetpoints,
    apply_events,
    initial_evcs_state,
    step_evcs,
    wallbox_status,
)
from ..core.heat_pump import (
    SG_READY_CHARGE,
    SG_READY_LOCK,
    SG_READY_NORMAL,
    HeatPumpStoreParams,
    HeatPumpStoreState,
    controller_target_c,
    step_heat_pump_store,
)
from .sim_config import HeatPumpConfig, WallboxConfig

MODE_OFF, MODE_PV, MODE_NOW = 0, 1, 2
OPERATING_OFF, OPERATING_HEATING, OPERATING_LOCKED = 0, 1, 4


class CarCharging:
    """Wallbox and car; ``mode`` and ``limit_a`` are what the wallbox uses."""

    def __init__(self, config: WallboxConfig) -> None:
        car = config.car
        self.config = config
        self._wallbox = WallboxParams(
            config.id, config.voltage_v, config.phases, config.min_current_a, config.max_current_a,
            initial_ev_id=car.id if car.connected else None,
        )
        self._car = EvParams(
            car.id, car.capacity_kwh, car.initial_soc_pct, car.min_current_a, car.max_current_a, car.phases
        )
        self._state = initial_evcs_state((self._wallbox,), (self._car,))
        self._phases = min(config.phases, car.phases)
        self.limit_soc_pct = car.limit_soc_pct
        self.ready_by = car.ready_by
        self.mode = config.fallback_mode
        self.limit_a = config.fallback_current_a

    @property
    def power_w(self) -> float:
        return self._state.wallbox_power_w[self.config.id]

    @property
    def is_connected(self) -> bool:
        return self.config.id in self._state.ev_at_wallbox

    @property
    def soc_pct(self) -> float:
        return self._state.ev_soc_pct[self._car.id]

    def connect(self, connected: bool) -> None:
        event = EvcsEvent(self.config.id, self._car.id if connected else None)
        self._state = apply_events(self._state, [event], wallboxes=(self._wallbox,), evs=(self._car,))

    def set_soc(self, soc_pct: float) -> None:
        self._state = replace(self._state, ev_soc_pct={self._car.id: soc_pct})

    def usable_current_a(self, current_a: float) -> float:
        """Current [A] the wallbox offers for a setpoint; 0 below its minimum."""
        return 0.0 if current_a < self.config.min_current_a else min(current_a, self.config.max_current_a)

    def ready_by_text(self, now: datetime) -> str:
        """Next ready-by time in the notation of the topic contract, ``-`` without one."""
        if not self.ready_by:
            return "-"
        clock = datetime.strptime(self.ready_by, "%H:%M").time()
        is_today = clock > now.time()
        return f"{'Heute' if is_today else 'Morgen'}, {self.ready_by}"

    def _current_a(self, surplus_w: float) -> float:
        if self.mode == MODE_OFF or self.soc_pct >= self.limit_soc_pct:
            return 0.0
        if self.mode == MODE_NOW:
            return self.limit_a
        return min(self.limit_a, max(0.0, surplus_w) / (self.config.voltage_v * self._phases))

    def step(self, dt_s: float, surplus_w: float) -> float:
        """Charge for one step; returns the power [W]."""
        setpoints = {self.config.id: WallboxSetpoints(self._current_a(surplus_w))}
        self._state = step_evcs(
            self._state, wallboxes=(self._wallbox,), evs=(self._car,), setpoints=setpoints, dt_h=dt_s / 3600
        )
        return self.power_w

    def as_dict(self, now: datetime) -> dict[str, Any]:
        return {
            "id": self.config.id,
            "car_id": self._car.id,
            "status": wallbox_status(self._state, self.config.id, (self._car,)),
            "connected": self.is_connected,
            "power_w": self.power_w,
            "energy_kwh": self._state.wallbox_energy_kwh[self.config.id],
            "mode": self.mode,
            "limit_a": self.limit_a,
            "soc_pct": self.soc_pct,
            "limit_soc_pct": self.limit_soc_pct,
            "ready_by": self.ready_by_text(now),
        }


class HeatPumpWithStore:
    """Heat pump with its own controller; ``enable``, ``state`` and ``target_c`` are what it uses."""

    def __init__(self, config: HeatPumpConfig) -> None:
        self.config = config
        self._params = HeatPumpStoreParams(
            capacity_kwh_per_k=config.capacity_kwh_per_k,
            heat_loss_kw_per_k=config.heat_loss_kw_per_k,
            heat_power_kw=config.heat_power_kw,
            cop=config.cop,
            setpoint_c=config.setpoint_c,
            tolerance_c=config.tolerance_c,
            boost_k=config.boost_k,
            max_c=config.max_c,
        )
        self._store = HeatPumpStoreState(config.initial_store_c)
        self.enable = config.fallback_enable
        self.state = SG_READY_NORMAL
        self.target_c = 0.0
        self.power_w = 0.0

    @property
    def store_c(self) -> float:
        return self._store.temp_c

    @property
    def heat_power_w(self) -> float:
        return self.power_w * self.config.cop

    @property
    def request(self) -> int:
        """SG-Ready state the controller applies."""
        if not self.enable:
            return SG_READY_LOCK
        if self.state == SG_READY_NORMAL and self.target_c > 0:
            return SG_READY_CHARGE
        return self.state

    @property
    def operating_mode(self) -> int:
        if self.request == SG_READY_LOCK:
            return OPERATING_LOCKED
        return OPERATING_HEATING if self.power_w > 0 else OPERATING_OFF

    def set_store(self, temp_c: float) -> None:
        self._store = HeatPumpStoreState(temp_c)

    def _charge_end_c(self) -> float | None:
        return self.target_c + self.config.tolerance_c if self.target_c > 0 else None

    def step(self, dt_s: float) -> float:
        """Heat for one step; returns the electric power [W]."""
        end_c, params = self._charge_end_c(), self._params
        if end_c is not None and self.request == SG_READY_CHARGE:
            params = replace(params, tolerance_c=2 * params.tolerance_c)
        is_warm = self.store_c > self.config.ambient_c
        self._store, energy_kwh = step_heat_pump_store(
            params, self._store,
            demand_kw=self.config.heat_demand_kw if is_warm else 0.0,
            ambient_c=self.config.ambient_c,
            dt_h=dt_s / 3600,
            sg_ready_state=self.request,
            store_target_c=end_c,
        )
        self.power_w = 3.6e6 * energy_kwh / dt_s
        return self.power_w

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.config.id,
            "power_w": self.power_w,
            "heat_power_w": self.heat_power_w,
            "store_c": self.store_c,
            "enable": self.enable,
            "sg_ready_state": self.request,
            "target_c": self.target_c,
            "charge_end_c": controller_target_c(self._params, self.request, self._charge_end_c()),
            "operating_mode": self.operating_mode,
        }
