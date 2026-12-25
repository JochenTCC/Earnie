"""Per-slot power balance, grid/battery exclusivity and SoC recursion of the horizon MILP.

Split out of ``optimizer.milp_horizon`` (still re-exported there).
"""
from __future__ import annotations

from typing import Any

import pulp

from . import battery as bat_mod
from .battery import effective_p_act
from .milp_consumers import _flex_power_at_t
from .milp_control_slot import _add_control_slot_constraints
from .milp_horizon_types import _ConsumerVarBlock, _GridBatteryVars
from .milp_inverter import (
    add_inverter_slot_constraints,
    coerce_inverter_params_list,
    coerce_pv_systems_list,
    filter_house_balance_batteries,
    house_balance_pv_kw,
)
from .milp_plant import coerce_battery_params_list, primary_battery_with_plant_power
from .milp_soc_recovery import add_soc_recovery_constraints


def _add_slot_power_balance_and_soc(
    prob: pulp.LpProblem,
    matrix_row: dict[str, Any],
    battery_params: dict,
    grid_vars: _GridBatteryVars,
    consumer_vars: _ConsumerVarBlock,
    planned_consumers: list,
    fixed_flex: float,
    *,
    t: int,
    e_init_by_ess: dict[str, float],
    dt_h: float,
    export_cap_kw: float | None = None,
    inverter_params: dict | list[dict] | None = None,
    pv_systems: list[dict] | None = None,
) -> None:
    """Energiebilanz, Exklusivität und SOC-Rekursion für einen Slot."""
    load_params = battery_params
    p_grid_buy = grid_vars.p_grid_buy
    p_grid_sell = grid_vars.p_grid_sell
    p_charge = grid_vars.p_charge
    p_discharge = grid_vars.p_discharge
    delta_import = grid_vars.delta_import
    big_m_grid = grid_vars.big_m_grid
    inverters = coerce_inverter_params_list(inverter_params)
    pv_list = coerce_pv_systems_list(pv_systems)
    p_pv = house_balance_pv_kw(
        matrix_row, inverters=inverters, pv_systems=pv_list
    )
    p_con = effective_p_act(matrix_row, load_params)
    p_flex = fixed_flex + pulp.lpSum(
        _flex_power_at_t(
            consumer,
            consumer_vars.consumer_on,
            consumer_vars.consumer_p,
            consumer_vars.consumer_milp_charge_kw[consumer["id"]],
            t,
        )
        for consumer in planned_consumers
    )
    # Tie aggregates to per-ESS vars
    if len(grid_vars.ess_ids) > 1:
        prob += grid_vars.e_batt[t] == pulp.lpSum(
            grid_vars.e_batt_by_ess[eid][t] for eid in grid_vars.ess_ids
        )
    prob += p_charge[t] == pulp.lpSum(
        grid_vars.p_charge_by_ess[eid][t] for eid in grid_vars.ess_ids
    )
    prob += p_discharge[t] == pulp.lpSum(
        grid_vars.p_discharge_by_ess[eid][t] for eid in grid_vars.ess_ids
    )
    for eid in grid_vars.ess_ids:
        _add_ess_slot_constraints(
            prob,
            grid_vars,
            eid,
            t=t,
            e_init_by_ess=e_init_by_ess,
            dt_h=dt_h,
            p_pv=p_pv,
            p_con=p_con,
            p_flex=p_flex,
            p_curtail=None if export_cap_kw is None else grid_vars.p_pv_curtail[t],
        )
    add_inverter_slot_constraints(
        prob,
        t=t,
        grid_vars=grid_vars,
        inverters=inverters,
        pv_systems=pv_list,
        matrix_row=matrix_row,
    )
    prob += (
        p_pv + p_grid_buy[t] + p_discharge[t]
        == p_con
        + p_flex
        + p_grid_sell[t]
        + p_charge[t]
        + grid_vars.p_pv_curtail[t]
    )
    if delta_import[t] is not None:
        prob += p_grid_buy[t] <= big_m_grid * delta_import[t]
        sell_upper = big_m_grid
        if export_cap_kw is not None:
            sell_upper = min(big_m_grid, max(0.0, float(export_cap_kw)))
        prob += p_grid_sell[t] <= sell_upper * (1 - delta_import[t])
    if export_cap_kw is not None:
        prob += p_grid_sell[t] <= max(0.0, float(export_cap_kw))


def _add_ess_slot_constraints(
    prob: pulp.LpProblem,
    grid_vars: _GridBatteryVars,
    eid: str,
    *,
    t: int,
    e_init_by_ess: dict[str, float],
    dt_h: float,
    p_pv: Any,
    p_con: Any,
    p_flex: Any,
    p_curtail: Any = None,
) -> None:
    """Exclusivity, SOC recursion and control constraints of one ESS in slot ``t``."""
    bat = grid_vars.battery_params_by_id[eid]
    max_c = float(bat.get("max_charge_power_kw", bat.get("max_power_kw") or 0.0) or 0.0)
    max_d = float(
        bat.get("max_discharge_power_kw", bat.get("max_power_kw") or 0.0) or 0.0
    )
    max_ess = max(max_c, max_d)
    delta = grid_vars.delta_charge_by_ess[eid][t]
    if delta is not None:
        prob += grid_vars.p_charge_by_ess[eid][t] <= max_ess * delta
        prob += grid_vars.p_discharge_by_ess[eid][t] <= max_ess * (1 - delta)
    efficiency = float(bat.get("efficiency") or 1.0)
    e_batt = grid_vars.e_batt_by_ess[eid]
    prev_e = e_init_by_ess[eid] if t == 0 else e_batt[t - 1]
    # Idle drain (Reserve P4) only where the slot's bounds hold the battery above the drain
    # floor (reserve floor, device min SoC): there it is certain and a constant. Elsewhere
    # the plan leaves it out (no binary per slot, decision 2026-11-24); the simulation keeps
    # it (``apply_soc_change``).
    start_low = e_init_by_ess[eid] if t == 0 else e_batt[t - 1].lowBound
    drain_kwh = bat_mod.certain_idle_drain_kwh(
        bat, start_low, e_batt[t].lowBound, dt_h=dt_h
    )
    prob += e_batt[t] == prev_e + (
        grid_vars.p_charge_by_ess[eid][t] * efficiency
        - grid_vars.p_discharge_by_ess[eid][t] / efficiency
    ) * dt_h - drain_kwh
    _add_control_slot_constraints(
        prob,
        bat,
        t=t,
        p_pv=p_pv,
        p_con=p_con,
        p_flex=p_flex,
        p_grid_buy=grid_vars.p_grid_buy[t],
        p_grid_sell=grid_vars.p_grid_sell[t],
        p_charge=grid_vars.p_charge_by_ess[eid][t],
        p_discharge=grid_vars.p_discharge_by_ess[eid][t],
        delta_import=grid_vars.delta_import[t],
        max_power=max_ess,
        big_m_grid=grid_vars.big_m_grid,
        suffix=str(eid).replace("-", "_"),
        # Self-consumption pin is single-ESS only (multi would fight over grid).
        apply_self_consumption=len(grid_vars.ess_ids) == 1,
        p_curtail=p_curtail,
    )


def _initial_energy_by_ess(
    grid_vars: _GridBatteryVars,
    current_soc: float,
    current_soc_by_id: dict[str, float] | None,
) -> dict[str, float]:
    """Stored energy [kWh] of each house battery at the plan start.

    One battery takes its SoC from ``current_soc_by_id`` when present, else ``current_soc``.
    Several batteries need each one's own SoC in ``current_soc_by_id``: one battery's SoC does
    not stand for another. A battery without capacity stores nothing and needs no SoC (as in
    ``plant_soc_percent``).

    Raises ``ValueError`` naming the batteries without SoC and the ids that are present.
    """
    by_id = current_soc_by_id or {}
    ess_ids = list(grid_vars.ess_ids)
    capacity_by_ess = {
        eid: float(grid_vars.battery_params_by_id[eid].get("battery_capacity_kwh") or 0.0)
        for eid in ess_ids
    }
    if len(ess_ids) == 1:
        eid = ess_ids[0]
        soc = float(by_id[eid]) if eid in by_id else float(current_soc)
        return {eid: (soc / 100.0) * capacity_by_ess[eid]}
    missing = [eid for eid in ess_ids if eid not in by_id and capacity_by_ess[eid] > 0.0]
    if missing:
        raise ValueError(
            f"MILP: Start-SoC fehlt für Hausbatterie(n) {missing} (vorhanden: {sorted(by_id)}); "
            "mit mehreren Hausbatterien braucht jede ihren eigenen SoC."
        )
    return {
        eid: (float(by_id[eid]) / 100.0) * capacity_by_ess[eid] if eid in by_id else 0.0
        for eid in ess_ids
    }


def _add_power_balance_and_soc_dynamics(
    prob: pulp.LpProblem,
    matrix: list[dict[str, Any]],
    battery_params: dict | list[dict],
    current_soc: float,
    grid_vars: _GridBatteryVars,
    consumer_vars: _ConsumerVarBlock,
    planned_consumers: list,
    fixed_flex_by_t: dict[int, float],
    *,
    horizon: int,
    dt_h: float,
    export_caps_kw: list[float | None] | None = None,
    current_soc_by_id: dict[str, float] | None = None,
    inverter_params: dict | list[dict] | None = None,
    pv_systems: list[dict] | None = None,
) -> dict[str, tuple[float, float]]:
    """Energiebilanz, Netz-/Batterie-Exklusivität und SOC-Rekursion je Slot.

    Returns the widened SoC range of batteries that start outside their limits
    (``add_soc_recovery_constraints``).
    """
    inverters = coerce_inverter_params_list(inverter_params)
    batteries = filter_house_balance_batteries(
        coerce_battery_params_list(battery_params), inverters
    )
    load_params = primary_battery_with_plant_power(batteries)
    e_init_by_ess = _initial_energy_by_ess(grid_vars, current_soc, current_soc_by_id)
    relaxed_soc_bounds = add_soc_recovery_constraints(prob, grid_vars, e_init_by_ess)
    for t in range(horizon):
        cap = None
        if export_caps_kw is not None and t < len(export_caps_kw):
            cap = export_caps_kw[t]
        _add_slot_power_balance_and_soc(
            prob,
            matrix[t],
            load_params,
            grid_vars,
            consumer_vars,
            planned_consumers,
            float(fixed_flex_by_t.get(t, 0.0)),
            t=t,
            e_init_by_ess=e_init_by_ess,
            dt_h=dt_h,
            export_cap_kw=cap,
            inverter_params=inverter_params,
            pv_systems=pv_systems,
        )
    return relaxed_soc_bounds
