"""MILP-Horizontmodell: Variablen, Energiebilanz, SOC-Randbedingungen, Zielfunktion.

Import facade: plant battery helpers live in ``optimizer.milp_plant`` and the control-slot
constraints in ``optimizer.milp_control_slot``; both are re-exported here. Patch a moved name
in the sibling that uses it (see ``.claude/rules/import-facades.md``).
"""
from __future__ import annotations

import logging
from typing import Any

import pulp

logger = logging.getLogger(__name__)

from data.feed_in_prices import k_push_act_for_matrix_row

from . import battery as bat_mod
from .battery import effective_p_act
from .consumer_power import power_limits_kw
from .milp_control_slot import (  # noqa: F401  (re-exported)
    _add_control_slot_constraints,
    _add_self_consumption_coupling,
)
from .milp_plant import (  # noqa: F401  (re-exported)
    coerce_battery_params_list,
    plant_battery_params,
    plant_energy_params,
    plant_soc_params,
    plant_soc_percent,
    plant_soc_view,
    primary_battery_with_plant_power,
)
from .eauto_milp import milp_binary_charge_kw
from .milp_consumers import _add_consumer_power_variables
from .milp_inverter import (
    coerce_inverter_params_list,
    coerce_pv_systems_list,
    filter_house_balance_batteries,
    house_balance_pv_kw,
)
from .milp_power_balance import (  # noqa: F401  (re-exported)
    _add_power_balance_and_soc_dynamics,
    _initial_energy_by_ess,
)
from .slot_duration import DEFAULT_DT_H, validate_dt_h
from optimizer.milp_horizon_extras import (  # noqa: F401  (re-exported)
    _add_milp_objective,
    _add_pv_only_charge_through_sunrise,
    _add_soc_equality_constraint,
    _add_sunrise_soc_min_constraint,
    _add_terminal_soc_constraint,
    _terminal_soc_energy_kwh,
)
from optimizer.milp_horizon_types import (  # noqa: F401  (re-exported)
    MilpHorizonModel,
    _ConsumerVarBlock,
    _GridBatteryVars,
)

EMPTY_MILP_PLAN = {
    "p_grid_buy": 0.0,
    "p_grid_sell": 0.0,
    "p_charge": 0.0,
    "p_discharge": 0.0,
    "p_pv_curtail": 0.0,
    "ess": {},
}


def _normalize_fixed_flex_by_t(
    fixed_flex_kw_t0_or_by_t: float | dict[int, float] | None,
) -> dict[int, float]:
    """Accept legacy t0 float or hour→kW map for preset flex outside MILP vars."""
    if fixed_flex_kw_t0_or_by_t is None:
        return {}
    if isinstance(fixed_flex_kw_t0_or_by_t, (int, float)):
        value = float(fixed_flex_kw_t0_or_by_t)
        return {0: value} if value > 1e-12 else {}
    return {
        int(slot): float(power)
        for slot, power in fixed_flex_kw_t0_or_by_t.items()
        if float(power) > 1e-12
    }


def _exclusivity_slots(
    matrix: list[dict[str, Any]],
    horizon: int,
    batteries: list[dict],
    fallback_k_push: float | None,
) -> tuple[list[bool], list[bool]]:
    """Slots that need the buy/sell and the charge/discharge binary.

    Splitting a signed power into two non-negative parts is exact in an LP as long as running
    both at once cannot pay: buying and selling at once loses money while the sell price is
    below the buy price, and charging and discharging at once only burns energy through the
    round-trip losses, which pays only when energy is worth nothing or less. So a slot needs
    - ``delta_import`` when the sell price reaches the buy price, or for every slot when a
      battery runs ``limits_only`` / ``read_only`` (their control constraints use it);
    - ``delta_charge`` when the buy or the sell price is zero or below.
    ``fallback_k_push`` ``None`` and a row without ``k_push_act``: every slot keeps both
    binaries (callers without prices); rows that carry their price are analysed as usual.
    Vendor mode keeps them too: its export rules would be dodged by running both at once.
    A plan that still runs both at once is reported after the solve (``simultaneous_flow_slots``).
    """
    from .milp_vendor_mode import plan_vendor_mode_enabled

    if plan_vendor_mode_enabled() or (
        fallback_k_push is None
        and any(row.get("k_push_act") is None for row in matrix[:horizon])
    ):
        return [True] * horizon, [True] * horizon
    from house_config.battery_control import (
        BATTERY_CONTROL_LIMITS_ONLY,
        BATTERY_CONTROL_READ_ONLY,
        control_from_battery_params,
    )

    restricted = any(
        control_from_battery_params(bat)
        in (BATTERY_CONTROL_LIMITS_ONLY, BATTERY_CONTROL_READ_ONLY)
        for bat in batteries
    )
    need_import: list[bool] = []
    need_charge: list[bool] = []
    for row in matrix[:horizon]:
        k_buy = float(row["k_act"])
        k_sell = k_push_act_for_matrix_row(row, fallback_k_push)
        need_import.append(restricted or k_sell >= k_buy)
        need_charge.append(k_buy <= 0.0 or k_sell <= 0.0)
    return need_import, need_charge


def _create_grid_battery_vars(
    matrix: list[dict[str, Any]],
    horizon: int,
    battery_params: dict | list[dict],
    planned_consumers: list,
    fixed_flex_by_t: dict[int, float],
    *,
    inverter_params: dict | list[dict] | None = None,
    pv_systems: list[dict] | None = None,
    fallback_k_push: float | None = None,
) -> _GridBatteryVars:
    """LpVariables für Netzbezug/-einspeisung, Lade-/Entladeleistung und SOC-Energie.

    ``delta_charge`` / ``delta_import`` hold ``None`` in slots that need no binary
    (``_exclusivity_slots``).
    """
    inverters = coerce_inverter_params_list(inverter_params)
    pv_list = coerce_pv_systems_list(pv_systems)
    batteries = filter_house_balance_batteries(
        coerce_battery_params_list(battery_params), inverters
    )
    if not batteries:
        batteries = [
            {
                "id": "primary",
                "battery_capacity_kwh": 0.0,
                "min_soc": 0.0,
                "max_soc": 100.0,
                "max_charge_power_kw": 0.0,
                "max_discharge_power_kw": 0.0,
                "max_power_kw": 0.0,
                "efficiency": 1.0,
                "standby_power_kw": 0.0,
                "control": "full",
            }
        ]
    load_params = primary_battery_with_plant_power(batteries)
    need_import, need_charge = _exclusivity_slots(matrix, horizon, batteries, fallback_k_push)
    ess_ids: list[str] = []
    params_by_id: dict[str, dict] = {}
    p_charge_by_ess: dict[str, list] = {}
    p_discharge_by_ess: dict[str, list] = {}
    e_batt_by_ess: dict[str, list] = {}
    delta_charge_by_ess: dict[str, list] = {}

    for index, bat in enumerate(batteries):
        ess_id = str(bat.get("id") or f"ess_{index}").strip() or f"ess_{index}"
        ess_ids.append(ess_id)
        params_by_id[ess_id] = bat
        max_charge = float(bat.get("max_charge_power_kw", bat.get("max_power_kw") or 0.0) or 0.0)
        max_discharge = float(
            bat.get("max_discharge_power_kw", bat.get("max_power_kw") or 0.0) or 0.0
        )
        capacity = float(bat.get("battery_capacity_kwh") or 0.0)
        min_soc = float(bat.get("min_soc") or 0.0)
        max_soc = float(bat.get("max_soc") or 100.0)
        e_min = (min_soc / 100.0) * capacity
        e_max = (max_soc / 100.0) * capacity
        slug = ess_id.replace("-", "_")
        p_charge_by_ess[ess_id] = [
            pulp.LpVariable(f"p_charge_{slug}_{t}", lowBound=0, upBound=max_charge)
            for t in range(horizon)
        ]
        p_discharge_by_ess[ess_id] = [
            pulp.LpVariable(f"p_discharge_{slug}_{t}", lowBound=0, upBound=max_discharge)
            for t in range(horizon)
        ]
        e_batt_by_ess[ess_id] = [
            pulp.LpVariable(f"e_batt_{slug}_{t}", lowBound=e_min, upBound=e_max)
            for t in range(horizon)
        ]
        delta_charge_by_ess[ess_id] = [
            pulp.LpVariable(f"delta_charge_{slug}_{t}", cat=pulp.LpBinary)
            if need_charge[t]
            else None
            for t in range(horizon)
        ]

    max_charge_sum = float(load_params["max_charge_power_kw"])
    max_discharge_sum = float(load_params["max_discharge_power_kw"])
    max_power = float(load_params["max_power_kw"])
    # Aggregate vars = sum of ESS (compat for objective / terminal / extract)
    p_grid_buy = [pulp.LpVariable(f"p_grid_buy_{t}", lowBound=0) for t in range(horizon)]
    p_grid_sell = [pulp.LpVariable(f"p_grid_sell_{t}", lowBound=0) for t in range(horizon)]
    p_charge = [
        pulp.LpVariable(f"p_charge_{t}", lowBound=0, upBound=max_charge_sum)
        for t in range(horizon)
    ]
    p_discharge = [
        pulp.LpVariable(f"p_discharge_{t}", lowBound=0, upBound=max_discharge_sum)
        for t in range(horizon)
    ]
    # Feasible sink when export is hard-capped (pay-to-export / plant limit) but PV
    # exceeds load + charge — without this the power balance is Infeasible.
    def _slot_house_pv(row: dict[str, Any]) -> float:
        return house_balance_pv_kw(
            row, inverters=inverters, pv_systems=pv_list
        )

    p_pv_curtail = [
        pulp.LpVariable(
            f"p_pv_curtail_{t}",
            lowBound=0,
            upBound=_slot_house_pv(matrix[t]),
        )
        for t in range(horizon)
    ]
    primary_id = ess_ids[0]
    # model.e_batt is the plan's SoC: the battery itself, or with several the energy of all
    # (tied to the sum in ``_add_slot_power_balance_and_soc``; bounds come from the batteries).
    e_batt = (
        e_batt_by_ess[primary_id]
        if len(ess_ids) == 1
        else [pulp.LpVariable(f"e_batt_plant_{t}") for t in range(horizon)]
    )
    delta_charge = delta_charge_by_ess[primary_id]
    max_flex_power = sum(power_limits_kw(c)[1] for c in planned_consumers)
    # Preset flex (e.g. fixed EV charging) is load outside the MILP vars: the Big-M must
    # cover it, or p_grid_buy is cut below the slot's real demand (wrong plan / Infeasible).
    max_load = max(
        (
            effective_p_act(row, load_params) + float(fixed_flex_by_t.get(t, 0.0))
            for t, row in enumerate(matrix[:horizon])
        ),
        default=0.0,
    )
    max_pv = max((_slot_house_pv(row) for row in matrix[:horizon]), default=0.0)
    big_m_grid = max(max_load + max_flex_power + max_power, max_pv + max_power, 50.0)
    delta_import = [
        pulp.LpVariable(f"delta_import_{t}", cat=pulp.LpBinary) if need_import[t] else None
        for t in range(horizon)
    ]
    return _GridBatteryVars(
        p_grid_buy=p_grid_buy,
        p_grid_sell=p_grid_sell,
        p_charge=p_charge,
        p_discharge=p_discharge,
        p_pv_curtail=p_pv_curtail,
        e_batt=e_batt,
        delta_charge=delta_charge,
        delta_import=delta_import,
        big_m_grid=big_m_grid,
        ess_ids=ess_ids,
        p_charge_by_ess=p_charge_by_ess,
        p_discharge_by_ess=p_discharge_by_ess,
        e_batt_by_ess=e_batt_by_ess,
        delta_charge_by_ess=delta_charge_by_ess,
        battery_params_by_id=params_by_id,
    )


def _add_consumer_var_block(
    prob: pulp.LpProblem,
    matrix: list[dict[str, Any]],
    horizon: int,
    planned_consumers: list,
    remaining_by_consumer: dict[str, float],
    ev_milp_params_by_id: dict[str, dict[str, float]],
    consumer_continue_on: dict[str, bool] | None,
) -> _ConsumerVarBlock:
    """On/Leistung/PV-Follow je geplantem Verbraucher plus Binär-Ladeleistung."""
    block = _ConsumerVarBlock(
        consumer_on={},
        consumer_p={},
        consumer_p_fixed={},
        consumer_pv_follow={},
        consumer_milp_charge_kw={},
    )
    continue_on = consumer_continue_on or {}
    for consumer in planned_consumers:
        cid = consumer["id"]
        rem = remaining_by_consumer.get(cid, 0.0)
        ev_params = ev_milp_params_by_id.get(cid)
        block.consumer_milp_charge_kw[cid] = milp_binary_charge_kw(
            consumer, matrix, rem, ev_params
        )
        _add_consumer_power_variables(
            prob,
            consumer,
            horizon,
            matrix,
            block.consumer_on,
            block.consumer_p,
            block.consumer_p_fixed,
            block.consumer_pv_follow,
            rem,
            ev_params,
            continue_on=bool(continue_on.get(cid, False)),
            charge_kw=block.consumer_milp_charge_kw[cid],
        )
    return block


def _apply_reserve_price_floor(
    matrix: list[dict[str, Any]],
    horizon: int,
    grid_vars: _GridBatteryVars,
    current_soc: float,
    current_soc_by_id: dict[str, float] | None,
    *,
    dt_h: float,
) -> tuple[list[float], float, list[bool], list[bool]] | None:
    """Raise the primary battery's energy bound in the slots where the reserve pays (Reserve P2).

    Returns the lower bound per slot (kWh, end of slot), the primary battery's start energy, the
    slots where the reserve itself raises the bound above the base ``min_soc`` (the device
    minimum SoC does not count) and the slots whose reserve floor the device does not cover
    (``reserve_above_device_floor``), or ``None`` without a virtual reserve.
    A start inside the tolerance band at the floor is held (Reserve P3, ``banded_floor_kwh``);
    a floor the battery cannot reach from its start energy is lowered to what it can reach
    (``reachable_floor_kwh``). A start below the base ``min_soc`` is led back by
    ``add_soc_recovery_constraints`` with these per-slot bounds.
    """
    from .ess_min_soc import base_min_soc, device_bound_kwh, reserve_above_device_floor
    from .reserve_price_floor import effective_floor_kwh

    primary_id = grid_vars.ess_ids[0]
    bat = grid_vars.battery_params_by_id[primary_id]
    e_init = _initial_energy_by_ess(grid_vars, current_soc, current_soc_by_id)[primary_id]
    effective = effective_floor_kwh(bat, matrix, horizon=horizon, e_init=e_init, dt_h=dt_h)
    # The device's own minimum SoC (set_ess_min_soc): it does not discharge below it, so the
    # plan must not either; ``min(…, e_init)`` never forces a charge (design ess-min-soc).
    device_bound = device_bound_kwh(bat, e_init)
    if effective is None and device_bound is None:
        return None
    e_vars = grid_vars.e_batt_by_ess[primary_id]
    floors = effective[1] if effective is not None else [float(v.lowBound) for v in e_vars]
    for e_var, floor in zip(e_vars, floors):
        if device_bound is not None:
            floor = max(floor, device_bound)
        if floor > float(e_var.lowBound) + 1e-9:
            e_var.lowBound = min(floor, float(e_var.upBound))
    if effective is None:
        # No virtual reserve: the device bound never lies above the start energy, so nothing
        # has to be built (``reserve_floor_kwh`` stays the reserve's own).
        return None
    base_kwh = base_min_soc(bat) / 100.0 * float(bat["battery_capacity_kwh"])
    raised = [floor > base_kwh + 1e-9 for floor in effective[1]]
    above_device = reserve_above_device_floor(bat, effective[0].floor_kwh, effective[0].base_kwh)
    return [float(v.lowBound) for v in e_vars], e_init, raised, above_device


def _sink_held_bounds(
    grid_vars: _GridBatteryVars, e_init_by_ess: dict[str, float], *, dt_h: float
) -> None:
    """Let held lower bounds above the drain floor follow the idle drain (Reserve P4).

    The inverter holds the charge only at its minimum SoC; above it the battery drains unless
    the plan charges. A held bound that did not sink would make the plan top up the drain.
    """
    for eid in grid_vars.ess_ids:
        e_vars = grid_vars.e_batt_by_ess[eid]
        lows = [float(v.lowBound) for v in e_vars]
        sunk = bat_mod.sink_bounds_with_idle_drain(
            grid_vars.battery_params_by_id[eid], lows, start_kwh=e_init_by_ess[eid], dt_h=dt_h
        )
        for e_var, low in zip(e_vars, sunk):
            e_var.lowBound = low


def _build_milp_model(
    matrix: list[dict[str, Any]],
    horizon: int,
    battery_params: dict | list[dict],
    current_soc: float,
    planned_consumers: list,
    fixed_flex_kw_t0_or_by_t: float | dict[int, float],
    remaining_by_consumer: dict[str, float],
    ev_milp_params_by_id: dict[str, dict[str, float]],
    consumer_continue_on: dict[str, bool] | None = None,
    *,
    dt_h: float = DEFAULT_DT_H,
    export_caps_kw: list[float | None] | None = None,
    current_soc_by_id: dict[str, float] | None = None,
    inverter_params: dict | list[dict] | None = None,
    pv_systems: list[dict] | None = None,
    fallback_k_push: float | None = None,
) -> MilpHorizonModel:
    dt_h = validate_dt_h(dt_h)
    prob = pulp.LpProblem("Energy_Cost_Minimization", pulp.LpMinimize)
    fixed_flex_by_t = _normalize_fixed_flex_by_t(fixed_flex_kw_t0_or_by_t)
    grid_vars = _create_grid_battery_vars(
        matrix,
        horizon,
        battery_params,
        planned_consumers,
        fixed_flex_by_t,
        inverter_params=inverter_params,
        pv_systems=pv_systems,
        fallback_k_push=fallback_k_push,
    )
    consumer_vars = _add_consumer_var_block(
        prob,
        matrix,
        horizon,
        planned_consumers,
        remaining_by_consumer,
        ev_milp_params_by_id,
        consumer_continue_on,
    )
    reserve_floor = _apply_reserve_price_floor(
        matrix, horizon, grid_vars, current_soc, current_soc_by_id, dt_h=dt_h
    )
    _sink_held_bounds(
        grid_vars,
        _initial_energy_by_ess(grid_vars, current_soc, current_soc_by_id),
        dt_h=dt_h,
    )
    if reserve_floor is not None:
        primary = grid_vars.e_batt_by_ess[grid_vars.ess_ids[0]]
        reserve_floor = ([float(v.lowBound) for v in primary], *reserve_floor[1:])
    relaxed_soc_bounds = _add_power_balance_and_soc_dynamics(
        prob,
        matrix,
        battery_params,
        current_soc,
        grid_vars,
        consumer_vars,
        planned_consumers,
        fixed_flex_by_t,
        horizon=horizon,
        dt_h=dt_h,
        export_caps_kw=export_caps_kw,
        current_soc_by_id=current_soc_by_id,
        inverter_params=inverter_params,
        pv_systems=pv_systems,
    )
    return MilpHorizonModel(
        prob=prob,
        horizon=horizon,
        p_grid_buy=grid_vars.p_grid_buy,
        p_grid_sell=grid_vars.p_grid_sell,
        p_charge=grid_vars.p_charge,
        p_discharge=grid_vars.p_discharge,
        e_batt=grid_vars.e_batt,
        consumer_on=consumer_vars.consumer_on,
        consumer_p=consumer_vars.consumer_p,
        consumer_p_fixed=consumer_vars.consumer_p_fixed,
        consumer_pv_follow=consumer_vars.consumer_pv_follow,
        planned_consumers=planned_consumers,
        consumer_milp_charge_kw=consumer_vars.consumer_milp_charge_kw,
        dt_h=dt_h,
        ess_ids=list(grid_vars.ess_ids),
        p_charge_by_ess=dict(grid_vars.p_charge_by_ess),
        p_discharge_by_ess=dict(grid_vars.p_discharge_by_ess),
        e_batt_by_ess=dict(grid_vars.e_batt_by_ess),
        battery_params_by_id=dict(grid_vars.battery_params_by_id),
        p_pv_curtail=list(grid_vars.p_pv_curtail),
        relaxed_soc_bounds_percent=relaxed_soc_bounds or None,
        reserve_floor_kwh=reserve_floor[0] if reserve_floor else None,
        reserve_start_kwh=reserve_floor[1] if reserve_floor else None,
        reserve_raised_slots=reserve_floor[2] if reserve_floor else None,
        reserve_above_device_slots=reserve_floor[3] if reserve_floor else None,
        plant_start_energy_kwh=sum(
            _initial_energy_by_ess(grid_vars, current_soc, current_soc_by_id).values()
        ),
    )


SIMULTANEOUS_FLOW_TOL_KW = 1e-4


def simultaneous_flow_slots(model: MilpHorizonModel) -> dict[str, list[int]]:
    """Slots of a solved plan that buy and sell, or charge and discharge one battery, at once.

    Only possible in slots without the binary (``_exclusivity_slots``); empty lists when the
    price rule held.
    """
    tol = SIMULTANEOUS_FLOW_TOL_KW

    def both(a: pulp.LpVariable, b: pulp.LpVariable) -> bool:
        return (a.varValue or 0.0) > tol and (b.varValue or 0.0) > tol

    grid = [t for t in range(model.horizon) if both(model.p_grid_buy[t], model.p_grid_sell[t])]
    battery = sorted(
        {
            t
            for eid in (model.p_charge_by_ess or {})
            for t in range(model.horizon)
            if both(model.p_charge_by_ess[eid][t], model.p_discharge_by_ess[eid][t])
        }
    )
    return {"grid": grid, "battery": battery}
