"""Normal operation of the heat store over the horizon."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable
from optimizer.thermal_coupled import (
    step_coupled_hour,
)
from optimizer.thermal_house import (
    house_capacity_kwh_per_k,
    step_house_hour,
    vent_house_temp,
)
from optimizer.thermal_model import ThermalBand


def _ww_kw(persons: int) -> float:
    from data.heating_need import warm_water_kwh_week

    return warm_water_kwh_week(int(persons)) / 7.0 / 24.0


@dataclass(frozen=True)
class _HouseLiveParams:
    use_house: bool
    house_c: float
    house_h: float
    house_temp: float
    max_heat: float
    house_target_c: float
    heating_limit_c: float


def _resolve_house_live_params(
    *,
    living_area_m2: float,
    building_mass: str | None,
    target_temp_c: float,
    house_heat_loss_kw_per_k: float | None,
    heating_limit_c: float,
    start_house_temp_c: float | None,
    max_heat: float,
) -> _HouseLiveParams:
    house_temp = float(
        start_house_temp_c if start_house_temp_c is not None else target_temp_c
    )
    target = float(target_temp_c)
    limit = float(heating_limit_c)
    use_house = float(living_area_m2) > 0.0
    if not use_house:
        return _HouseLiveParams(
            False, 0.0, 0.0, house_temp, max_heat, target, limit
        )
    if house_heat_loss_kw_per_k is None or float(house_heat_loss_kw_per_k) <= 0.0:
        raise ValueError(
            "Live-Speicherplan mit Wohnfläche braucht house_heat_loss_kw_per_k "
            "(optimizer.thermal_parameters.house_thermal_parameters)."
        )
    return _HouseLiveParams(
        True,
        house_capacity_kwh_per_k(living_area_m2, building_mass),
        float(house_heat_loss_kw_per_k),
        house_temp,
        max_heat,
        target,
        limit,
    )


_MAX_HOUSE_CLIMB_K_PER_H = 0.1


def _space_heat_demand_kw(
    house: _HouseLiveParams,
    house_temp: float,
    ambient: float,
    gain_kw: float = 0.0,
) -> float:
    if not house.use_house:
        return 0.0
    if float(ambient) >= house.heating_limit_c - 1e-9:
        return 0.0
    held_c = min(float(house_temp), house.house_target_c)
    loss = house.house_h * (held_c - float(ambient))
    delta_k = max(0.0, house.house_target_c - float(house_temp))
    climb = min(delta_k, _MAX_HOUSE_CLIMB_K_PER_H) * house.house_c
    return min(house.max_heat, max(0.0, loss + climb - float(gain_kw)))


def _simulate_store_floor_hours(
    *,
    start_temp_c: float,
    ambient_forecast_c: list[float],
    collector_kw: Callable[[int, float], float],
    band: ThermalBand,
    capacity_kwh_per_k: float,
    heat_loss_kw_per_k: float,
    wp_kw: float,
    jaz_f: float,
    ww: float,
    house: _HouseLiveParams,
    gain_kw_by_hour: list[float] | None = None,
) -> tuple[list[bool], list[float], float, list[float], list[float], list[float]]:
    store_temp = float(start_temp_c)
    gains = list(gain_kw_by_hour or [])
    house_temp = house.house_temp
    forced: list[bool] = []
    electric_by_hour: list[float] = []
    store_temps: list[float] = []
    draw_kw: list[float] = []
    solar: list[float] = []
    floor_electric = 0.0
    for hour, ambient_raw in enumerate(ambient_forecast_c):
        ambient = float(ambient_raw)
        gain = float(gains[hour]) if hour < len(gains) else 0.0
        space_kw = _space_heat_demand_kw(house, house_temp, ambient, gain)
        solar.append(float(collector_kw(hour, store_temp)))
        draw_kw.append(float(space_kw + ww - solar[hour]))
        result = step_coupled_hour(
            store_temp,
            ambient,
            solar_kw=solar[hour],
            demand_kw=space_kw + ww,
            capacity_kwh_per_k=capacity_kwh_per_k,
            heat_loss_kw_per_k=heat_loss_kw_per_k,
            band=band,
            wp_electric_kw=wp_kw,
            jaz=jaz_f,
        )
        forced.append(bool(result.wp_on))
        electric_by_hour.append(float(result.electric_kwh))
        if result.wp_on:
            floor_electric += float(result.electric_kwh)
        store_temp = result.temp_c
        store_temps.append(float(store_temp))
        if house.use_house:
            house_temp = vent_house_temp(
                step_house_hour(
                    house_temp,
                    ambient,
                    heat_in_kw=space_kw,
                    capacity_kwh_per_k=house.house_c,
                    heat_loss_kw_per_k=house.house_h,
                    gain_kw=gain,
                ),
                ambient,
                house.house_target_c,
            )
    return forced, electric_by_hour, floor_electric, store_temps, draw_kw, solar


def _apply_t_low_near_term_force(
    forced: list[bool],
    electric_by_hour: list[float],
    floor_electric: float,
    *,
    temp_low_c: float | None,
    band: ThermalBand,
    wp_kw: float,
) -> tuple[list[bool], list[float], float, bool]:
    if temp_low_c is None or float(temp_low_c) >= band.min_c - 1e-9:
        return forced, electric_by_hour, floor_electric, False
    forced = list(forced)
    electric_by_hour = list(electric_by_hour)
    forced[0] = True
    if electric_by_hour[0] <= 1e-12:
        electric_by_hour[0] = wp_kw
        floor_electric += wp_kw
    return forced, electric_by_hour, floor_electric, True
