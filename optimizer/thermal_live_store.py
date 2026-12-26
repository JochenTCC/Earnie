"""Live open-loop heat-storage floor + opportunistic headroom (Thermals P2 / 2.7.b).

No MILP store-T SoC: physics stay outside the solver; callers get forced hours and
scalar kWh bounds only.

Import facade: the level model and the observability snapshots live in
``thermal_live_level`` / ``thermal_live_observability`` and are re-exported here. The
observability code looks its inputs up through this module; patch other moved names in the
sibling that uses them (see ``.claude/rules/import-facades.md``).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import datetime

from typing import Any

from ehal.heat_fields import KIND_ROOM_TEMP, KIND_STORE_MAX
from optimizer.thermal_coupled import (
    HEAT_STORAGE_ABS_MAX_C,
    heat_storage_enabled,
    normalize_heat_storage,
)
from optimizer.thermal_live_band import (  # noqa: F401  (re-exported)
    BAND_SOURCE_BACKEND,
    BAND_SOURCE_CONFIG,
    BAND_SOURCE_CONFIG_NO_VALUE,
    resolve_live_store_band,
)
from optimizer.thermal_model import ThermalBand, capacity_kwh_per_k_from_volume, heat_content_kwh
from optimizer.thermal_live_cop import (
    EFFICIENCY_JAZ_NO_SOURCE_VALUE,
    LiveEfficiency,
    resolve_live_efficiency,
)
from optimizer.thermal_live_solar import (  # noqa: F401  (re-exported)
    SOLAR_SOURCE_ARCHIVE_FALLBACK,
    SOLAR_SOURCE_FORECAST,
    SOLAR_SOURCE_NONE,
    _archive_year_collector_solar_kw,
    _profile_with_geo,
    resolve_live_collector_solar_kw,
)
from optimizer.thermal_live_floor import (  # noqa: F401  (re-exported)
    _HouseLiveParams,
    _MAX_HOUSE_CLIMB_K_PER_H,
    _apply_t_low_near_term_force,
    _resolve_house_live_params,
    _simulate_store_floor_hours,
    _space_heat_demand_kw,
    _ww_kw,
)
from optimizer.thermal_live_house import (  # noqa: F401  (re-exported)
    LiveHousePlan,
    _plan_live_legacy_ww,
    _thermal_with_nominal,
    plan_live_house_horizon,
)

from optimizer.thermal_live_carry import (
    SOURCE_CARRIED,
    HouseState,
    HouseStep,
    remember_step,
    start_state,
    step_house,
)
from optimizer.thermal_live_level import (  # noqa: F401  (re-exported)
    COLLECTOR_LOOKAHEAD_H,
    TERMINAL_WINDOW_H,
    _collector_charge_limits,
    _live_store_segments,
    _slot_hours,
    hourly_electric_to_slot_energy_kwh,
    live_store_level_model,
    live_store_terminal_kwh,
    map_forced_hours_to_slot_indices,
)
from optimizer.thermal_live_observability import (  # noqa: F401  (re-exported)
    EQ_SOURCE_MEASURED,
    EQ_SOURCE_SETPOINT_NO_VALUE,
    build_heat_storage_observability,
    collect_heat_storage_observability,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HeatStorageReadings:
    temp_eq_c: float
    temp_low_c: float | None
    used_measured_eq: bool
    used_measured_low: bool


@dataclass(frozen=True)
class LiveStorePlan:
    forced_hour_flags: list[bool]
    floor_electric_kwh: float
    opp_cap_electric_kwh: float
    # Plan temperature at the start: the bottom sensor where it is measured (the controller
    # switches on it), otherwise T_eq. ``store_temp_c`` and the level model use the same space.
    start_temp_c: float
    temp_low_c: float | None
    used_measured_eq: bool
    used_measured_low: bool
    band: ThermalBand
    electric_by_hour: list[float]
    store_temp_c: list[float] = field(default_factory=list)
    q_sim_kwh: list[float] = field(default_factory=list)
    # Collector heat input: SOLAR_SOURCE_* (ThermalHorizon P3); "provided" when passed in.
    solar_source: str = "provided"
    # Where ``band`` comes from: BAND_SOURCE_* (HeatControl P1).
    band_source: str = BAND_SOURCE_CONFIG
    # Mapped level 3 feedback reads of this cycle (kind → value, None = no value).
    feedback: dict[str, float | None] = field(default_factory=dict)
    # Fixed boost (K) above the setpoint that an Earnie charge reaches (HeatControl P2).
    boost_k: float = 0.0
    # Highest store temperature the controller reports (get_temperature_heat_storage_max).
    store_max_c: float | None = None
    # Inputs of the charge target (HeatControl P3): model and net draw per hour [kW].
    capacity_kwh_per_k: float = 0.0
    heat_loss_kw_per_k: float = 0.0
    jaz: float = 0.0
    ambient_c: list[float] = field(default_factory=list)
    draw_kw_by_hour: list[float] = field(default_factory=list)
    # Forecast collector heat into the store per hour [kW] (already part of the net draw).
    collector_kw_by_hour: list[float] = field(default_factory=list)
    # HeatControl P5: JAZ, or the COP curve with its source temperature.
    efficiency: LiveEfficiency = field(default_factory=LiveEfficiency)
    # The store target signal (level 2) is mapped: Earnie doses the charge itself.
    target_mapped: bool = False
    # T_eq − T_low at the start (K, ≥ 0). 0 without a measured T_low or T_eq.
    stratification_k: float = 0.0
    capacity_share: float = 1.0
    # HeatControl P6: the building as a store beside this one (``thermal_live_building``);
    # None keeps the house passive. ``building_source``: why (``BUILDING_SOURCE_*``).
    building: Any = None
    building_source: str = "off"
    # Upper end [°C] of the capped comparison plan (``heat_hot_charge``); None: the full band.
    charge_cap_c: float | None = None
    # Space heat per hour [kW] of the normal-operation simulation (part of ``draw_kw_by_hour``);
    # with a building level the store's drain takes the house's need in its place.
    space_kw_by_hour: list[float] = field(default_factory=list)
    # Start state of the house and how it goes on (``thermal_live_carry``); None without a house.
    house_step: Any = None

    @property
    def temp_eq_c(self) -> float:
        """T_eq at the start (measured, or the setpoint when it has no value)."""
        return float(self.start_temp_c) + float(self.stratification_k)

    @property
    def charge_max_c(self) -> float:
        """Upper end of an Earnie charge: ``band_max_c``, or the lower cap of the comparison plan."""
        upper = self.band_max_c
        if self.charge_cap_c is None:
            return upper
        return max(min(upper, float(self.charge_cap_c)), float(self.band.setpoint_c))

    @property
    def band_max_c(self) -> float:
        """Upper end of the band an Earnie charge may use.

        Levels 0 and 1: setpoint + boost, capped by the reported maximum. With the COP curve
        and the store target mapped (HeatControl P5) the band reaches the reported maximum;
        without a reported maximum it stays at setpoint + boost. COP points whose source
        signal sent no value: the setpoint, the cost above it is unknown in this cycle.
        """
        setpoint = float(self.band.setpoint_c)
        if self.efficiency.source == EFFICIENCY_JAZ_NO_SOURCE_VALUE:
            return setpoint
        if self.band_released:
            return max(float(self.store_max_c), setpoint)
        upper = setpoint + self.boost_k
        if self.store_max_c is not None:
            upper = min(upper, float(self.store_max_c))
        return max(upper, setpoint)

    @property
    def band_released(self) -> bool:
        """The band above the setpoint reaches ``get_temperature_heat_storage_max`` (P5)."""
        # SUSI P7 (D3): only the user's own COP points open the band, never the default curve.
        return self.efficiency.own_curve and self.target_mapped and self.store_max_c is not None

    def hourly_draw_at_min_kw(self) -> list[float]:
        """Net draw per hour [kW] plus the store's loss at the band minimum (store level model)."""
        if len(self.ambient_c) < len(self.draw_kw_by_hour):
            raise ValueError("Speicherplan: Außentemperatur kürzer als die Wärmeentnahme.")
        t_min = float(self.band.min_c)
        return [
            float(draw) + self.heat_loss_kw_per_k * (t_min - float(self.ambient_c[hour]))
            for hour, draw in enumerate(self.draw_kw_by_hour)
        ]

    @property
    def charge_room_heat_kwh(self) -> float:
        """Heat [kWh] the store can take over the horizon: room up to the charge maximum plus
        the net draw and loss at the band minimum (HeatControl P4; gates whether Live plans)."""
        return self.charge_room_heat_kwh_within(float(len(self.draw_kw_by_hour)))

    def charge_room_heat_kwh_within(self, hours: float) -> float:
        """``charge_room_heat_kwh`` over the first ``hours`` of the horizon only.

        A fractional last hour counts with its share. Beside a fuel source this is what a
        heating rod may add on the first day: the room plus the heat the boiler would
        otherwise deliver in that time (the rod displaces it).
        """
        if hours < 0.0:
            raise ValueError(f"Speicherplan: Stunden dürfen nicht negativ sein (ist {hours:g}).")
        room = self.capacity_kwh_per_k * (self.charge_max_c - float(self.start_temp_c))
        draw = 0.0
        for hour, kw in enumerate(self.hourly_draw_at_min_kw()):
            share = min(1.0, hours - hour)
            if share <= 0.0:
                break
            draw += float(kw) * share
        return max(0.0, room + draw)

    @property
    def charge_room_electric_kwh(self) -> float:
        return self.charge_room_heat_kwh / self.jaz if self.jaz > 0 else 0.0


def resolve_heat_storage_setpoint_band(heat_storage: dict) -> ThermalBand:
    storage = normalize_heat_storage(heat_storage)
    if storage is None:
        raise ValueError("heat_storage ist nicht aktiv (volume_liters <= 0)")
    return ThermalBand(storage["setpoint_c"], storage["tolerance_c"])


def resolve_heat_storage_readings(
    consumer: dict,
    *,
    house_doc: dict | None = None,
    heat_storage: dict | None = None,
) -> HeatStorageReadings:
    """Read T_eq / T_low.

    A missing or impossible T_eq starts the plan at the store setpoint: a documented, visible default
    (warning per cycle, ``used_measured_eq`` False → observability ``eq_source``
    ``"setpoint_no_value"``; decided 2026-11-18 like the band's ``config_no_value``), so one
    missing reading does not stop the whole Live cycle.
    """
    from integrations.ehal_live import fetch_heat_storage_temps

    storage = normalize_heat_storage(
        heat_storage
        if heat_storage is not None
        else (consumer.get("thermal") or {}).get("heat_storage")
        or consumer.get("heat_storage")
    )
    if storage is None:
        raise ValueError("heat_storage ist nicht aktiv")
    band = ThermalBand(storage["setpoint_c"], storage["tolerance_c"])
    measured = fetch_heat_storage_temps(consumer, house_doc=house_doc)
    eq = measured.get("temp_eq_c")
    low = measured.get("temp_low_c")
    if low is not None and not 0.0 <= float(low) <= HEAT_STORAGE_ABS_MAX_C:
        # A broken bottom sensor must not shift the whole plan; visible per cycle.
        logger.warning(
            "Wärmespeicher '%s': T_low (sens_temperature_heat_storage_low) %.1f °C ist "
            "unplausibel (0–%.0f °C) – Speicherplan rechnet ohne unteren Fühler mit T_eq.",
            consumer.get("id") or "?",
            float(low),
            HEAT_STORAGE_ABS_MAX_C,
        )
        low = None
    used_eq = eq is not None and 0.0 <= float(eq) <= HEAT_STORAGE_ABS_MAX_C
    if eq is not None and not used_eq:
        logger.warning(
            "Wärmespeicher '%s': T_eq (sens_temperature_heat_storage) %.1f °C ist unplausibel "
            "(0–%.0f °C) – Speicherplan startet bei der Solltemperatur %.1f °C.",
            consumer.get("id") or "?",
            float(eq),
            HEAT_STORAGE_ABS_MAX_C,
            float(band.setpoint_c),
        )
    elif not used_eq:
        logger.warning(
            "Wärmespeicher '%s': T_eq (sens_temperature_heat_storage) liefert keinen Wert – "
            "Speicherplan startet bei der Solltemperatur %.1f °C.",
            consumer.get("id") or "?",
            float(band.setpoint_c),
        )
    return HeatStorageReadings(
        temp_eq_c=float(eq) if used_eq else float(band.setpoint_c),
        temp_low_c=float(low) if low is not None else None,
        used_measured_eq=used_eq,
        used_measured_low=low is not None,
    )


def _store_house_step(
    house: _HouseLiveParams, ambient_c: float, gains: list[float] | None
) -> HouseStep | None:
    """The house beside a store: heated by the drain of the floor simulation, not by the pump."""
    if not house.use_house:
        return None
    gain = float(gains[0]) if gains else 0.0

    def _advance(state: HouseState, _electric_kw: float, hours: float) -> HouseState:
        temp = step_house(
            state.temp_c,
            heat_kw=_space_heat_demand_kw(house, state.temp_c, float(ambient_c), gain),
            hours=hours,
            ambient_c=float(ambient_c),
            gain_kw=gain,
            house_c=house.house_c,
            house_h=house.house_h,
            target_temp_c=house.house_target_c,
        )
        return HouseState(temp, 0.0, SOURCE_CARRIED)

    from runtime_store.planning_clock import planning_now

    return HouseStep(planning_now(), HouseState(house.house_temp), _advance)


def plan_live_store_horizon(
    *,
    start_temp_c: float,
    ambient_forecast_c: list[float],
    band: ThermalBand,
    capacity_kwh_per_k: float,
    heat_loss_kw_per_k: float,
    wp_electric_kw: float,
    jaz: float,
    temp_low_c: float | None = None,
    solar_forecast_kw: list[float] | None = None,
    living_area_m2: float = 0.0,
    building_mass: str | None = None,
    target_temp_c: float = 21.5,
    house_heat_loss_kw_per_k: float | None = None,
    heating_limit_c: float = 15.0,
    persons: int = 2,
    start_house_temp_c: float | None = None,
    used_measured_eq: bool = False,
    used_measured_low: bool = False,
    gain_kw_by_hour: list[float] | None = None,
    boost_k: float = 0.0,
    store_max_c: float | None = None,
    low_sensor_share: float = 1.0,
) -> LiveStorePlan:
    """Bang-bang floor on the bottom sensor plus T_low near-term force; opp headroom.

    ``start_temp_c`` is the measured T_eq. The controller switches on the bottom sensor, so
    with T_eq and T_low measured the whole plan (floor, headroom, level model, charge target)
    runs on T_low. Without a measured T_low (or
    T_eq) the plan runs on T_eq. ``low_sensor_share``: K at T_eq per K at T_low, in (0, 1]
    (internal doc heat-control-sg-ready § 8.9). The floor simulates normal operation (charge ends at the
    setpoint). The opportunistic headroom reaches setpoint + ``boost_k``: an Earnie charge
    (enable 1 / SG-Ready state 3) ends there on levels 0 and 1 (HeatControl P2).
    """
    horizon = len(ambient_forecast_c)
    if horizon < 1:
        raise ValueError("ambient_forecast_c darf nicht leer sein")
    wp_kw = max(0.1, float(wp_electric_kw))
    jaz_f = max(1e-9, float(jaz))
    solar = list(solar_forecast_kw or [0.0] * horizon)
    if len(solar) < horizon:
        solar = solar + [0.0] * (horizon - len(solar))
    house = _resolve_house_live_params(
        living_area_m2=living_area_m2,
        building_mass=building_mass,
        target_temp_c=target_temp_c,
        house_heat_loss_kw_per_k=house_heat_loss_kw_per_k,
        heating_limit_c=heating_limit_c,
        start_house_temp_c=start_house_temp_c,
        max_heat=wp_kw * jaz_f,
    )
    if not 0.0 < float(low_sensor_share) <= 1.0:
        raise ValueError(f"low_sensor_share muss in (0, 1] liegen (ist {low_sensor_share:g}).")
    stratification_k = 0.0
    capacity_share = 1.0
    if used_measured_eq and temp_low_c is not None:
        stratification_k = max(0.0, float(start_temp_c) - float(temp_low_c))
        capacity_share = float(low_sensor_share)
    plan_start_c = float(start_temp_c) - stratification_k
    plan_capacity = float(capacity_kwh_per_k) * capacity_share
    hot_water_kw = _ww_kw(persons)
    forced, electric_by_hour, floor_electric, store_temps, draw_kw = _simulate_store_floor_hours(
        start_temp_c=plan_start_c,
        ambient_forecast_c=ambient_forecast_c,
        solar=solar,
        band=band,
        capacity_kwh_per_k=plan_capacity,
        heat_loss_kw_per_k=heat_loss_kw_per_k,
        wp_kw=wp_kw,
        jaz_f=jaz_f,
        ww=hot_water_kw,
        house=house,
        gain_kw_by_hour=gain_kw_by_hour,
    )
    forced, electric_by_hour, floor_electric, low_forced = _apply_t_low_near_term_force(
        forced,
        electric_by_hour,
        floor_electric,
        temp_low_c=temp_low_c,
        band=band,
        wp_kw=wp_kw,
    )
    if boost_k < 0.0:
        raise ValueError(f"boost_k darf nicht negativ sein (ist {boost_k:g} K).")
    charge_max = band.setpoint_c + float(boost_k)
    if store_max_c is not None:
        charge_max = max(band.setpoint_c, min(charge_max, float(store_max_c)))
    fill_thermal = max(0.0, (charge_max - plan_start_c) * plan_capacity)
    opp_cap = max(0.0, fill_thermal / jaz_f - floor_electric)
    q_sim = [
        heat_content_kwh(
            float(start_temp_c) + capacity_share * (temp_c - plan_start_c), capacity_kwh_per_k
        )
        for temp_c in store_temps
    ]
    return LiveStorePlan(
        forced_hour_flags=forced,
        floor_electric_kwh=round(floor_electric, 3),
        opp_cap_electric_kwh=round(opp_cap, 3),
        house_step=_store_house_step(house, ambient_forecast_c[0], gain_kw_by_hour),
        start_temp_c=round(plan_start_c, 3),
        temp_low_c=None if temp_low_c is None else round(float(temp_low_c), 3),
        used_measured_eq=bool(used_measured_eq),
        used_measured_low=bool(used_measured_low) or low_forced,
        band=band,
        electric_by_hour=electric_by_hour,
        store_temp_c=store_temps,
        q_sim_kwh=q_sim,
        boost_k=float(boost_k),
        store_max_c=None if store_max_c is None else float(store_max_c),
        capacity_kwh_per_k=plan_capacity,
        capacity_share=capacity_share,
        heat_loss_kw_per_k=float(heat_loss_kw_per_k),
        jaz=jaz_f,
        ambient_c=[float(v) for v in ambient_forecast_c],
        draw_kw_by_hour=draw_kw,
        collector_kw_by_hour=[float(v) for v in solar[:horizon]],
        stratification_k=round(stratification_k, 3),
        # draw = space heat + hot water − collector heat, per hour.
        space_kw_by_hour=[
            float(draw) - hot_water_kw + float(solar[hour]) for hour, draw in enumerate(draw_kw)
        ],
    )


def plan_live_store_for_thermal_consumer(
    consumer: dict,
    *,
    house_profile: dict,
    ambient_forecast_c: list[float],
    solar_forecast_kw: list[float] | None = None,
    house_doc: dict | None = None,
    baseload_kw_by_hour: list[float] | None = None,
    start: datetime | None = None,
    slot_start: datetime | None = None,
) -> LiveStorePlan | None:
    """Build Live store plan from a thermal_annual house consumer; None if no store.

    House gains (SUSI P2): Grundlast from ``baseload_kw_by_hour`` (matrix forecast) or, without
    it, the flat Grundlast of the year model; windows from the forecast.

    ``start``: first hour of the horizon (the matrix's slot 0). Without it the planning clock at
    read time, which can be an hour later than the matrix when the plan is built after an hour
    boundary (and then the replay asks for hours the cycle did not record).
    ``slot_start``: first slot, for the carried house temperature (``thermal_live_carry``).
    """
    from runtime_store.planning_clock import planning_now

    start_dt = start or planning_now()
    from house_config.heat_source import consumer_heat_source, heat_source_efficiency

    thermal = consumer.get("thermal") or consumer
    storage_raw = thermal.get("heat_storage")
    if not heat_storage_enabled(storage_raw):
        return None
    storage = normalize_heat_storage(storage_raw)
    if storage is None:
        return None
    resolved_solar = solar_forecast_kw
    solar_source = "provided"
    if resolved_solar is None:
        resolved_solar, solar_source = resolve_live_collector_solar_kw(
            thermal, house_profile, len(ambient_forecast_c), start=start_dt
        )
    from integrations.ehal_live import fetch_heat_feedback

    # The backend owns the band where it reports it; read every cycle, held over the horizon.
    live_band = resolve_live_store_band(
        consumer, ThermalBand(storage["setpoint_c"], storage["tolerance_c"])
    )
    band = live_band.band
    readings = resolve_heat_storage_readings(
        consumer,
        house_doc=house_doc,
        heat_storage={**storage, "setpoint_c": band.setpoint_c, "tolerance_c": band.tolerance_c},
    )
    # Read in the planning path so the cycle recorder stores them like the store temperatures.
    feedback = fetch_heat_feedback(consumer)
    capacity = capacity_kwh_per_k_from_volume(storage["volume_liters"])
    # Derived input power of the heating system; missing fails loud (no 3 kW default).
    wp_kw = float(_thermal_with_nominal(thermal, consumer)["nominal_power_kw"])
    living = float(thermal.get("living_area_m2", 0.0) or 0.0)
    house_h = None
    gains: list[float] | None = None
    if living > 0.0:
        from optimizer.thermal_live_gains import live_gain_kw_by_hour
        from optimizer.thermal_parameters import house_thermal_parameters

        house_h = house_thermal_parameters(
            _thermal_with_nominal(thermal, consumer), house_profile=house_profile
        ).house_heat_loss_kw_per_k
        gains, _gain_source = live_gain_kw_by_hour(
            consumer,
            house_profile,
            start=start_dt,
            horizon=len(ambient_forecast_c),
            baseload_kw_by_hour=baseload_kw_by_hour,
        )
    target = float(thermal.get("target_temp_c", 21.5) or 21.5)
    house = start_state(
        consumer,
        slot_start=slot_start or start_dt,
        target_temp_c=target,
        room_temp_c=feedback.get(KIND_ROOM_TEMP),
    )
    plan = plan_live_store_horizon(
        start_temp_c=readings.temp_eq_c,
        ambient_forecast_c=ambient_forecast_c,
        band=band,
        capacity_kwh_per_k=capacity,
        heat_loss_kw_per_k=float(storage["heat_loss_kw_per_k"]),
        wp_electric_kw=wp_kw,
        jaz=heat_source_efficiency(consumer_heat_source(consumer)),
        temp_low_c=readings.temp_low_c,
        solar_forecast_kw=resolved_solar,
        living_area_m2=living,
        building_mass=thermal.get("building_mass"),
        target_temp_c=target,
        start_house_temp_c=house.temp_c,
        house_heat_loss_kw_per_k=house_h,
        heating_limit_c=float(thermal.get("heating_limit_c", 15.0) or 15.0),
        persons=int(thermal.get("persons", 2) or 2),
        used_measured_eq=readings.used_measured_eq,
        used_measured_low=readings.used_measured_low,
        gain_kw_by_hour=gains,
        boost_k=float(storage["boost_k"]),
        store_max_c=feedback.get(KIND_STORE_MAX),
        low_sensor_share=float(storage["low_sensor_share"]),
    )
    from settings.ehal_marker_resolve import marker_set_store_target

    jaz = heat_source_efficiency(consumer_heat_source(consumer))
    building, building_source = _live_building(
        consumer, thermal, feedback, house_h, ambient_forecast_c, gains, wp_kw * jaz
    )
    return replace(
        plan,
        house_step=HouseStep(slot_start or start_dt, house, plan.house_step.advance)
        if plan.house_step is not None
        else None,
        solar_source=solar_source,
        band_source=live_band.source,
        feedback=feedback,
        efficiency=resolve_live_efficiency(consumer, feedback, house_profile=house_profile),
        target_mapped=bool(marker_set_store_target(consumer)),
        building=building,
        building_source=building_source,
    )


def _live_building(
    consumer: dict,
    thermal: dict,
    feedback: dict,
    house_h: float | None,
    ambient_forecast_c: list[float],
    gains: list[float] | None,
    heat_power_kw: float,
):
    """The building beside the store (HeatControl P6) from the room temperature of this cycle."""
    from optimizer.thermal_live_building import resolve_live_building

    return resolve_live_building(
        consumer,
        thermal,
        has_store=True,
        room_temp_c=feedback.get(KIND_ROOM_TEMP),
        heat_loss_kw_per_k=house_h,
        ambient_c=[float(value) for value in ambient_forecast_c],
        gain_kw_by_hour=gains,
        heat_power_kw=heat_power_kw,
    )


def live_store_plan_for_matrix(
    source: dict,
    house_profile: dict,
    matrix: list,
) -> LiveStorePlan | None:
    """Live store plan over the matrix horizon; built once per Live cycle.

    Flex contexts, horizon targets and both MILP runs of a cycle share one plan
    (one set of readings + forecast) via ``optimizer.live_cycle_scope``.
    """
    thermal = source.get("thermal") or source
    if not heat_storage_enabled(thermal.get("heat_storage")) or not matrix:
        return None
    from optimizer.charging_context import matrix_slot_datetime, matrix_slot_start
    from optimizer.live_cycle_scope import cycle_memo
    from optimizer.thermal_targets import thermal_horizon_hours_from_slots
    from optimizer.thermal_year_cache import fingerprint_json

    horizon_h = thermal_horizon_hours_from_slots(len(matrix))
    key = (
        "live_store_plan",
        fingerprint_json(source),
        horizon_h,
        matrix_slot_datetime(matrix, 0).isoformat(),
    )
    from optimizer.thermal_live_gains import matrix_hourly_kw

    baseload = matrix_hourly_kw(matrix, "expected_p_act", horizon_h)
    start = matrix_slot_datetime(matrix, 0)
    return cycle_memo(
        key,
        lambda: _build_live_store_plan(
            source, house_profile, horizon_h, baseload, start, matrix_slot_start(matrix, 0)
        ),
    )


def _read_live_outdoor_temp_c(house_doc: dict | None) -> float | None:
    """Live outdoor temperature (plant ``sens_temperature_outside``); None when unmapped/empty.

    Without ``house_doc`` the configured house profile provides the binding: the plant
    binding lives there, and an empty document would never resolve an address.
    """
    from integrations.ehal_live import read_optional_temp_c
    from settings.ehal_marker_resolve import marker_sens_temperature_outside

    if house_doc is None:
        from house_config.profiles_store import load_default_house_profiles_doc

        house_doc = load_default_house_profiles_doc()
    return read_optional_temp_c(marker_sens_temperature_outside(house_doc=house_doc))


def _live_ambient_forecast(horizon_h: int, *, house_doc: dict | None = None) -> list[float]:
    """Outdoor forecast for the Live horizon; constant live reading if Open-Meteo fails.

    Without both there is no outdoor temperature and the plan fails loud (no invented value).
    """
    from data.outdoor_forecast import get_outdoor_forecast_or_live_reading

    ambient_forecast, _src = get_outdoor_forecast_or_live_reading(
        horizon=horizon_h,
        read_live_ambient_c=lambda: _read_live_outdoor_temp_c(house_doc),
    )
    return ambient_forecast


def _build_live_store_plan(
    source: dict,
    house_profile: dict,
    horizon_h: int,
    baseload_kw_by_hour: list[float],
    start: datetime,
    slot_start: datetime,
) -> LiveStorePlan | None:
    plan = plan_live_store_for_thermal_consumer(
        source,
        house_profile=house_profile,
        ambient_forecast_c=_live_ambient_forecast(horizon_h),
        house_doc=None,
        baseload_kw_by_hour=baseload_kw_by_hour,
        start=start,
        slot_start=slot_start,
    )
    if plan is not None and plan.house_step is not None:
        remember_step(source, plan.house_step)
    return plan


def live_house_plan_for_matrix(
    source: dict,
    house_profile: dict,
    matrix: list,
) -> LiveHousePlan | None:
    """Horizon plan without heat storage; None when a store is configured. Once per cycle."""
    thermal = source.get("thermal") or source
    if heat_storage_enabled(thermal.get("heat_storage")) or not matrix:
        return None
    from optimizer.charging_context import matrix_slot_datetime
    from optimizer.live_cycle_scope import cycle_memo
    from optimizer.thermal_targets import thermal_horizon_hours_from_slots
    from optimizer.thermal_year_cache import fingerprint_json

    horizon_h = thermal_horizon_hours_from_slots(len(matrix))
    key = (
        "live_house_plan",
        fingerprint_json(source),
        horizon_h,
        matrix_slot_datetime(matrix, 0).isoformat(),
    )
    return cycle_memo(
        key,
        lambda: _build_live_house_plan(source, house_profile, matrix, horizon_h),
    )


def _build_live_house_plan(
    source: dict, house_profile: dict, matrix: list, horizon_h: int
) -> LiveHousePlan:
    from integrations.ehal_live import fetch_heat_feedback
    from optimizer.charging_context import matrix_slot_datetime, matrix_slot_start
    from optimizer.thermal_live_gains import live_gain_kw_by_hour, matrix_hourly_kw

    start = matrix_slot_datetime(matrix, 0)
    slot_start = matrix_slot_start(matrix, 0)
    thermal = source.get("thermal") or source
    gains: list[float] | None = None
    source_label = SOLAR_SOURCE_NONE
    if float(thermal.get("living_area_m2", 0.0) or 0.0) > 0.0:
        gains, source_label = live_gain_kw_by_hour(
            source,
            house_profile,
            start=start,
            horizon=horizon_h,
            baseload_kw_by_hour=matrix_hourly_kw(matrix, "expected_p_act", horizon_h),
        )
    state = None
    if gains is not None:
        feedback = fetch_heat_feedback(source, kinds=(KIND_ROOM_TEMP,))
        state = start_state(
            source,
            slot_start=slot_start,
            target_temp_c=float(thermal.get("target_temp_c", 21.5) or 21.5),
            room_temp_c=feedback.get(KIND_ROOM_TEMP),
        )
    plan = plan_live_house_horizon(
        source,
        house_profile=house_profile,
        ambient_forecast_c=_live_ambient_forecast(horizon_h),
        start=start,
        gain_kw_by_hour=gains,
        gain_source=source_label,
        start_state=state,
    )
    if plan.step is not None:
        remember_step(source, replace(plan.step, start_at=slot_start))
    return plan
