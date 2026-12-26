"""Dataclasses of the horizon MILP model."""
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
    import_cap_limits: list[float | None] | None = None  # kW per slot
    hp_store_slack: dict[str, list] | None = None  # SE heat pump band: (below, above) per book slot
    # Batteries that start outside their SoC limits: (lowest, highest) SoC in % of their plan.
    relaxed_soc_bounds_percent: dict[str, tuple[float, float]] | None = None
    # kWh
    plant_start_energy_kwh: float | None = None
    reserve_floor_kwh: list[float] | None = None
    reserve_raised_slots: list[bool] | None = None
    reserve_above_device_slots: list[bool] | None = None
    reserve_start_kwh: float | None = None
    live_store_plans: dict[str, Any] | None = None
    thermal_contexts: dict[str, dict] | None = None
    hot_charge_checks: dict[str, dict[str, Any]] | None = None
    live_whole_window_ids: tuple[str, ...] = ()
    live_store_levels: dict[str, tuple[Any, Any]] | None = None
    live_building_levels: dict[str, tuple[Any, Any, list[int]]] | None = None
    thermal_rc_levels: dict[str, tuple[Any, Any, list]] | None = None


@dataclass
class _GridBatteryVars:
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
    consumer_on: dict[str, list]
    consumer_p: dict[str, list]
    consumer_p_fixed: dict[str, list]
    consumer_pv_follow: dict[str, list]
    consumer_milp_charge_kw: dict[str, float]
