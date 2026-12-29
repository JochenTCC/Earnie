"""True physics of a house with a DC-coupled hybrid inverter.

Signs: battery power + = discharge, grid power + = import.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from ..core.weather_pv import pv_kw_from_weather
from .consumers import CarCharging, HeatPumpWithStore
from .sim_config import TruePlantConfig


def sun_elevation_deg(moment: datetime, latitude: float, longitude: float) -> float:
    """Solar elevation [°] without refraction; a moment without time zone raises."""
    if moment.tzinfo is None:
        raise ValueError("moment needs a time zone")
    utc = moment.astimezone(timezone.utc)
    day = utc.timetuple().tm_yday
    hours = utc.hour + utc.minute / 60 + utc.second / 3600
    angle = 2 * math.pi * (day - 81) / 364
    equation_min = 9.87 * math.sin(2 * angle) - 7.53 * math.cos(angle) - 1.5 * math.sin(angle)
    declination = math.radians(23.45) * math.sin(angle)
    hour_angle = math.radians(15 * (hours - 12) + longitude + equation_min / 4)
    lat = math.radians(latitude)
    return math.degrees(
        math.asin(
            math.sin(lat) * math.sin(declination)
            + math.cos(lat) * math.cos(declination) * math.cos(hour_angle)
        )
    )


@dataclass(frozen=True)
class ControlWindow:
    """What the inverter currently allows; min == max is a fixed battery power."""

    battery_min_w: float
    battery_max_w: float
    grid_charging: bool
    min_soc_pct: float
    ac_limit_w: float


@dataclass
class PlantState:
    soc_pct: float
    pv_available_w: float = 0.0
    pv_w: float = 0.0
    battery_w: float = 0.0
    ac_w: float = 0.0
    load_w: float = 0.0
    grid_w: float = 0.0
    pv_wh: float = 0.0
    battery_charge_wh: float = 0.0
    battery_discharge_wh: float = 0.0
    ac_wh: float = 0.0
    grid_import_wh: float = 0.0
    grid_export_wh: float = 0.0


class Plant:
    """Steps the house; time comes in from outside (real or accelerated clock)."""

    def __init__(
        self,
        config: TruePlantConfig,
        *,
        car_charging: CarCharging | None = None,
        heat_pump: HeatPumpWithStore | None = None,
    ) -> None:
        self.config = config
        self.car_charging = car_charging
        self.heat_pump = heat_pump
        self.state = PlantState(soc_pct=config.initial_soc_pct)
        self.cloud_coverage_pct = config.cloud_coverage_pct
        self.extra_load_w = 0.0

    def _ac_to_dc(self, ac_w: float) -> float:
        eff = self.config.inverter_efficiency
        return ac_w / eff if ac_w >= 0 else ac_w * eff

    def _dc_to_ac(self, dc_w: float) -> float:
        eff = self.config.inverter_efficiency
        return dc_w * eff if dc_w >= 0 else dc_w / eff

    def _battery_bounds(self, window: ControlWindow, dt_s: float) -> tuple[float, float]:
        cfg, hours = self.config, dt_s / 3600
        stored_wh = cfg.capacity_wh * self.state.soc_pct / 100
        usable_wh = max(0.0, stored_wh - cfg.capacity_wh * window.min_soc_pct / 100)
        free_wh = max(0.0, cfg.capacity_wh - stored_wh)
        discharge = min(cfg.max_discharge_w, usable_wh * cfg.discharge_efficiency / hours)
        charge = min(cfg.max_charge_w, free_wh / cfg.charge_efficiency / hours)
        if not window.grid_charging:
            charge = min(charge, self.state.pv_available_w)
        return -charge, discharge

    def _battery_power(self, window: ControlWindow, dt_s: float) -> float:
        state = self.state
        self_consumption = self._ac_to_dc(state.load_w) - state.pv_available_w
        target = min(max(self_consumption, window.battery_min_w), window.battery_max_w)
        tau = self.config.response_time_s
        share = 1.0 if tau == 0 else 1 - math.exp(-dt_s / tau)
        power = state.battery_w + (target - state.battery_w) * share
        low, high = self._battery_bounds(window, dt_s)
        return min(max(power, low), high)

    def _consumers_w(self, dt_s: float, ac_limit_w: float) -> float:
        load_w = self.heat_pump.step(dt_s) if self.heat_pump else 0.0
        if self.car_charging is None:
            return load_w
        pv_ac_w = min(self._dc_to_ac(self.state.pv_available_w), ac_limit_w)
        return load_w + self.car_charging.step(dt_s, pv_ac_w - self.state.load_w - load_w)

    def _update_soc(self, dt_s: float) -> None:
        cfg, state, hours = self.config, self.state, dt_s / 3600
        if state.battery_w >= 0:
            drawn = state.battery_w / cfg.discharge_efficiency
            state.battery_discharge_wh += state.battery_w * hours
        else:
            drawn = state.battery_w * cfg.charge_efficiency
            state.battery_charge_wh -= state.battery_w * hours
        delta_wh = (drawn + cfg.battery_standby_w) * hours
        state.soc_pct = min(100.0, max(0.0, state.soc_pct - 100 * delta_wh / cfg.capacity_wh))

    def _update_counters(self, dt_s: float) -> None:
        state, hours = self.state, dt_s / 3600
        state.pv_wh += state.pv_w * hours
        state.ac_wh += max(0.0, state.ac_w) * hours
        state.grid_import_wh += max(0.0, state.grid_w) * hours
        state.grid_export_wh += max(0.0, -state.grid_w) * hours

    def step(self, now: datetime, dt_s: float, window: ControlWindow) -> PlantState:
        if dt_s <= 0:
            raise ValueError("dt_s must be > 0")
        if window.battery_min_w > window.battery_max_w:
            raise ValueError("control window: minimum is above maximum")
        cfg, state = self.config, self.state
        elevation = sun_elevation_deg(now, cfg.latitude, cfg.longitude)
        state.pv_available_w = 1000 * pv_kw_from_weather(
            cfg.pv_kwp, self.cloud_coverage_pct, elevation
        )
        state.load_w = cfg.load_w_by_hour[now.hour] + self.extra_load_w
        state.load_w += self._consumers_w(dt_s, window.ac_limit_w)
        state.battery_w = self._battery_power(window, dt_s)
        dc_limit = self._ac_to_dc(window.ac_limit_w)
        state.pv_w = max(0.0, min(state.pv_available_w, dc_limit - state.battery_w))
        state.battery_w = min(state.battery_w, dc_limit - state.pv_w)
        state.ac_w = self._dc_to_ac(state.pv_w + state.battery_w)
        state.grid_w = state.load_w - state.ac_w
        self._update_soc(dt_s)
        self._update_counters(dt_s)
        return state
