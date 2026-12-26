"""Dataclasses of the horizon MILP model (split from milp_horizon)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pulp


@dataclass
class MilpHorizonModel:
    prob: pulp.LpProblem
    horizon: int
    p_grid_buy: list
    p_grid_sell: list
    p_charge: list
    p_discharge: list
    e_batt: list
    consumer_on: dict[str, list]
    consumer_p: dict[str, list]
    consumer_p_fixed: dict[str, list]
    consumer_pv_follow: dict[str, list]
    planned_consumers: list
    consumer_milp_charge_kw: dict[str, float]
    dt_h: float
    ess_ids: list[str] | None = None
    p_charge_by_ess: dict[str, list] | None = None
    p_discharge_by_ess: dict[str, list] | None = None
    e_batt_by_ess: dict[str, list] | None = None
    battery_params_by_id: dict[str, dict] | None = None
    p_pv_curtail: list | None = None
    import_cap_slack: list | None = None  # per slot; None without a limit there
    import_cap_limits: list[float | None] | None = None  # kW per slot, same slots as the slack
    hp_store_slack: dict[str, list] | None = None  # SE heat pump band: (below, above) per book slot
    # Batteries that start outside their SoC limits: (lowest, highest) SoC in % of their plan.
    relaxed_soc_bounds_percent: dict[str, tuple[float, float]] | None = None
    # Energy [kWh] stored in all house batteries at the plan start (``plant_soc_view``).
    plant_start_energy_kwh: float | None = None
    # Primary battery: energy lower bound per slot with the virtual reserve (Reserve P2).
    reserve_floor_kwh: list[float] | None = None
    # Slots where the reserve itself raises that bound (not the device minimum SoC); for the chart.
    reserve_raised_slots: list[bool] | None = None
    # Slots whose reserve floor (before the tolerance band) the device minimum SoC does not cover.
    reserve_above_device_slots: list[bool] | None = None
    reserve_start_kwh: float | None = None
    # Live: store plan per heat pump with a store (HeatControl P3 charge target).
    live_store_plans: dict[str, Any] | None = None
    # The thermal contexts the model was built with (``heat_hot_charge`` solves again from them).
    thermal_contexts: dict[str, dict] | None = None
    # Result of the comparison with a capped plan per heat pump (``heat_hot_charge``).
    hot_charge_checks: dict[str, dict[str, Any]] | None = None
    # Live: heat pumps and heating rods, planned over the whole horizon (no today-only delivery)
    live_whole_window_ids: tuple[str, ...] = ()
    # Live: (StoreLevelModel, StoreLevelVars) per heat pump with a store (HeatControl P4).
    live_store_levels: dict[str, tuple[Any, Any]] | None = None
    # HeatControl P6: (LiveBuilding, BuildingLevelVars, book) per heat pump with a house level.
    live_building_levels: dict[str, tuple[Any, Any, list[int]]] | None = None
    # Live: (StoreLevelModel, StoreLevelVars, recovery slack vars) per thermal_rc consumer
    # (pool water band; recovery slack only when the water starts below the band).
    thermal_rc_levels: dict[str, tuple[Any, Any, list]] | None = None


@dataclass
class _GridBatteryVars:
    """Netz- und Batterievariablen eines Solve-Fensters inkl. Big-M-Schranke."""

    p_grid_buy: list
    p_grid_sell: list
    p_charge: list
    p_discharge: list
    p_pv_curtail: list
    e_batt: list
    delta_charge: list
    delta_import: list
    big_m_grid: float
    ess_ids: list[str]
    p_charge_by_ess: dict[str, list]
    p_discharge_by_ess: dict[str, list]
    e_batt_by_ess: dict[str, list]
    delta_charge_by_ess: dict[str, list]
    battery_params_by_id: dict[str, dict]


@dataclass
class _ConsumerVarBlock:
    """Verbrauchervariablen-Maps, wie sie MilpHorizonModel erwartet."""

    consumer_on: dict[str, list]
    consumer_p: dict[str, list]
    consumer_p_fixed: dict[str, list]
    consumer_pv_follow: dict[str, list]
    consumer_milp_charge_kw: dict[str, float]
