"""Live house plan without heat storage (split from thermal_live_store)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from optimizer.thermal_house import (
    DEFAULT_HOUSE_TOLERANCE_C,
    house_capacity_kwh_per_k,
)
from optimizer.thermal_live_carry import (
    DirectHeatPump,
    HouseState,
    HouseStep,
    hot_water_by_hour_kwh,
)
from runtime_store.planning_clock import planning_now
from optimizer.thermal_live_solar import (
    SOLAR_SOURCE_NONE,
)
from optimizer.thermal_live_ref import live


def _below_accepted_band_k(thermal: dict, temp_c: float, target_c: float, tolerance_c: float) -> float:
    """How far the house lies below its band [K]. A comfort band the user allowed Earnie
    (``comfort_below_k``) counts as band."""
    allowed = max(tolerance_c, float(thermal.get("comfort_below_k") or 0.0))
    return max(0.0, target_c - allowed - temp_c)


def _thermal_with_nominal(thermal: dict, consumer: dict) -> dict:
    """Same parameter key as baseload (``consumer_annual_kwh``): WP kW on thermal."""
    from house_config.heating_systems import consumer_input_power_kw

    if "nominal_power_kw" in thermal:
        return thermal
    return {**thermal, "nominal_power_kw": consumer_input_power_kw(consumer)}


@dataclass(frozen=True)
class LiveHousePlan:
    """Live horizon plan of a ``thermal_annual`` consumer without heat storage (P4)."""

    electric_by_hour: list[float]
    # Simulated indoor temperature; empty on the legacy path without Wohnfläche.
    house_temp_c: list[float]
    # Irradiance source: window gains (SUSI P2) on the RC path, collector credit on the legacy
    # path; SOLAR_SOURCE_NONE when neither applies.
    solar_source: str
    # Start state and step model (``thermal_live_carry``); None on the legacy path.
    step: Any = None
    # The house started below its comfort band (THERM: one more start than the daily limit).
    starts_cold: bool = False
    # K below the band the user accepts (0 = inside), see ``_below_accepted_band_k``.
    starts_below_band_k: float = 0.0


def plan_live_house_horizon(
    consumer: dict,
    *,
    house_profile: dict,
    ambient_forecast_c: list[float],
    start: datetime | None = None,
    gain_kw_by_hour: list[float] | None = None,
    gain_source: str = SOLAR_SOURCE_NONE,
    start_state: HouseState | None = None,
) -> LiveHousePlan:
    """House RC + WP over the horizon, same hourly rules as the year sim without store.

    A heat pump's heating power and hot water follow the hour's COP (SUSI P7,
    ``thermal_live_cop.live_hourly_cop``); every other source keeps its efficiency.

    Start = ``start_state`` (room sensor or the state carried from the last cycle, see
    ``thermal_live_carry``), without it the target temperature. Envelope H
    from ``ThermalParameters`` (calibrated with gains). ``gain_kw_by_hour``: solar + internal
    gains per hour (``optimizer.thermal_live_gains``, SUSI P2); None only for callers without a
    house profile context (no gains). Without Wohnfläche: legacy warm-water need minus a per-day
    collector credit (forecast irradiance, P3).
    """
    from data.heating_need import warm_water_kwh_week
    from house_config.heat_source import consumer_heat_source, heat_source_efficiency
    from optimizer.thermal_house import _step_hour_direct_wp

    if not ambient_forecast_c:
        raise ValueError("ambient_forecast_c darf nicht leer sein")
    thermal = consumer.get("thermal") or consumer
    jaz = heat_source_efficiency(consumer_heat_source(consumer))
    ww_kw = warm_water_kwh_week(int(thermal.get("persons", 2) or 2)) / 7.0 / 24.0
    living = float(thermal.get("living_area_m2", 0.0) or 0.0)
    if living <= 0.0:
        return _plan_live_legacy_ww(
            thermal, house_profile, ambient_forecast_c, ww_kw=ww_kw, jaz=jaz, start=start
        )
    from optimizer.thermal_parameters import house_thermal_parameters

    house_h = house_thermal_parameters(
        _thermal_with_nominal(thermal, consumer), house_profile=house_profile
    ).house_heat_loss_kw_per_k
    wp_kw = max(0.1, float(_thermal_with_nominal(thermal, consumer)["nominal_power_kw"]))
    target = float(thermal.get("target_temp_c", 21.5) or 21.5)
    tol_raw = thermal.get("house_tolerance_c")
    tol = DEFAULT_HOUSE_TOLERANCE_C if tol_raw in (None, "") else max(0.05, float(tol_raw))
    house_c = house_capacity_kwh_per_k(living, thermal.get("building_mass"))
    from optimizer.thermal_live_cop import live_hourly_cop

    # SUSI P7: a heat pump's heat output and hot water follow the hour's COP.
    cop = live_hourly_cop(consumer, house_profile)
    state = start_state or HouseState(target)
    house_temp = state.temp_c
    hot_water = hot_water_by_hour_kwh(
        state.hot_water_owed_kwh,
        ww_kw,
        len(ambient_forecast_c),
        wp_kw * _hour_cops(cop, jaz, float(ambient_forecast_c[0]))[1],
    )
    electric_by_hour: list[float] = []
    house_temps: list[float] = []
    gains = _padded(gain_kw_by_hour, len(ambient_forecast_c))
    for hour, ambient in enumerate(ambient_forecast_c):
        space_cop, hot_water_cop = _hour_cops(cop, jaz, float(ambient))
        house_temp, electric = _step_hour_direct_wp(
            house_temp=house_temp,
            ambient_c=float(ambient),
            house_c=house_c,
            house_h=float(house_h),
            house_band_min=target - tol,
            max_heat_kw=wp_kw * space_cop,
            wp_kw=wp_kw,
            ww_electric_kw=hot_water[hour] / hot_water_cop if hot_water_cop > 0 else 0.0,
            gain_kw=gains[hour],
            target_temp_c=target,
        )
        electric_by_hour.append(float(electric))
        house_temps.append(float(house_temp))
    space_cop, hot_water_cop = _hour_cops(cop, jaz, float(ambient_forecast_c[0]))
    step = DirectHeatPump(
        hot_water_kw=ww_kw,
        hot_water_cop=hot_water_cop,
        space_cop=space_cop,
        house_c=house_c,
        house_h=float(house_h),
        target_temp_c=target,
        ambient_c=float(ambient_forecast_c[0]),
        gain_kw=gains[0],
    )
    return LiveHousePlan(
        electric_by_hour,
        house_temps,
        gain_source,
        step=HouseStep(start or planning_now(), state, step.advance),
        starts_cold=state.temp_c < target - tol - 1e-9,
        starts_below_band_k=_below_accepted_band_k(thermal, state.temp_c, target, tol),
    )


def _padded(gain_kw_by_hour: list[float] | None, hours: int) -> list[float]:
    """Gains per hour of the horizon; hours without a value have none."""
    gains = [float(value) for value in gain_kw_by_hour or []][:hours]
    return gains + [0.0] * (hours - len(gains))


def _hour_cops(cop, jaz: float, ambient_c: float) -> tuple[float, float]:
    """(space heat, hot water) efficiency of the hour: the heat pump's COP, else the JAZ."""
    if cop is None:
        return jaz, jaz
    return cop.space(ambient_c), cop.hot_water(ambient_c)


def _plan_live_legacy_ww(
    thermal: dict,
    house_profile: dict,
    ambient_forecast_c: list[float],
    *,
    ww_kw: float,
    jaz: float,
    start: datetime | None,
) -> LiveHousePlan:
    """Legacy open-loop path (no Wohnfläche): warm water minus collector, netted per day."""
    horizon = len(ambient_forecast_c)
    start_dt = (start or planning_now()).replace(minute=0, second=0, microsecond=0)
    solar, solar_source = live.resolve_live_collector_solar_kw(
        thermal, house_profile, horizon, start=start_dt
    )
    offsets_by_day: dict[Any, list[int]] = {}
    for offset in range(horizon):
        day = (start_dt + timedelta(hours=offset)).date()
        offsets_by_day.setdefault(day, []).append(offset)
    electric_by_hour = [0.0] * horizon
    for offsets in offsets_by_day.values():
        heat = ww_kw * len(offsets)
        credit = sum(solar[offset] for offset in offsets)
        net_electric = max(0.0, heat - credit) / jaz if jaz > 0 else 0.0
        for offset in offsets:
            electric_by_hour[offset] = net_electric / len(offsets)
    return LiveHousePlan(electric_by_hour, [], solar_source)
