"""Constraints and objective of the horizon MILP."""
from __future__ import annotations

import logging
import os
from typing import Any
import pulp
from data.feed_in_prices import k_push_act_for_matrix_row
from .milp_horizon_types import MilpHorizonModel
from .slot_duration import validate_dt_h

logger = logging.getLogger(__name__)

LOOKAHEAD_ENV = "EARNIE_SE_LOOKAHEAD_H"
# h; 0 = off
DEFAULT_LOOKAHEAD_H = 8.0
BASE_LEVEL_ENV = "EARNIE_BASE_LEVEL"
BASE_LEVEL_DAY_PER_LOOKAHEAD = 1.5
BASE_LEVEL_RESERVE_SHARE = 0.1
BASE_LEVEL_MAX_SHARE = 0.5
BASE_LEVEL_VALUE_SHARE = 0.9


def base_level_enabled() -> bool:
    """Whether the SoC base level prototype is on (``EARNIE_BASE_LEVEL`` set, off by default)."""
    return bool(os.environ.get(BASE_LEVEL_ENV, "").strip())


def lookahead_hours() -> float:
    """SE look-ahead (h); ``EARNIE_SE_LOOKAHEAD_H`` overrides it."""
    raw = os.environ.get(LOOKAHEAD_ENV, "").strip()
    if not raw:
        return DEFAULT_LOOKAHEAD_H
    hours = float(raw)
    if hours < 0.0:
        raise ValueError(f"{LOOKAHEAD_ENV} muss >= 0 sein, gefunden {raw!r}.")
    return hours


def _plant_energy_series(model: MilpHorizonModel) -> list[list]:
    if not model.ess_ids or not model.e_batt_by_ess:
        raise ValueError("MILP-Modell ohne Speicher-Variablen je ESS (e_batt_by_ess fehlt).")
    return [model.e_batt_by_ess[eid] for eid in model.ess_ids]


def plant_capacity_kwh(model: MilpHorizonModel) -> float:
    """Summed capacity [kWh] of the house batteries in the model."""
    if not model.ess_ids or not model.battery_params_by_id:
        raise ValueError("MILP-Modell ohne Speicher-Parameter je ESS (battery_params_by_id fehlt).")
    return sum(
        float(model.battery_params_by_id[eid].get("battery_capacity_kwh") or 0.0)
        for eid in model.ess_ids
    )


def _plant_energy_at(model: MilpHorizonModel, slot_index: int):
    return pulp.lpSum(series[slot_index] for series in _plant_energy_series(model))


def _add_terminal_soc_constraint(model: MilpHorizonModel, e_terminal: float) -> None:
    if model.horizon < 1:
        return
    model.prob += _plant_energy_at(model, model.horizon - 1) == e_terminal


def _add_soc_equality_constraint(
    model: MilpHorizonModel,
    slot_index: int,
    e_kwh: float,
) -> None:
    if model.horizon < 1:
        return
    if slot_index < 0 or slot_index >= model.horizon:
        raise ValueError(
            f"soc equality index {slot_index} liegt außerhalb des Horizonts "
            f"(0..{model.horizon - 1})."
        )
    model.prob += _plant_energy_at(model, slot_index) == e_kwh


def _add_sunrise_soc_min_constraint(
    model: MilpHorizonModel,
    sunrise_index: int,
    e_min_kwh: float,
) -> None:
    del model, sunrise_index, e_min_kwh


def _add_pv_only_charge_through_sunrise(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    sunrise_index: int,
) -> None:
    if model.horizon < 1:
        return
    last = min(sunrise_index, model.horizon - 1)
    if last < 0:
        return
    for t in range(last + 1):
        pv_cap = max(0.0, float(matrix[t].get("expected_p_pv", 0.0) or 0.0))
        model.prob += model.p_charge[t] <= pv_cap


def _terminal_soc_energy_kwh(
    model: MilpHorizonModel,
    terminal_soc_percent: float | None,
) -> float | None:
    if terminal_soc_percent is None:
        return None
    return (terminal_soc_percent / 100.0) * plant_capacity_kwh(model)


def _add_milp_objective(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    fallback_k_push: float | None,
    ev_milp_params_by_id: dict[str, dict[str, float]],
    *,
    wear_cent_per_kwh: float,
    wear_cent_per_kwh_by_ess: dict[str, float] | None = None,
    base_level_start: tuple[int, float] | None = None,
) -> None:
    dt_h = validate_dt_h(model.dt_h)
    energy_cost = pulp.lpSum([
        (
            model.p_grid_buy[t] * matrix[t]["k_act"]
            - model.p_grid_sell[t]
            * k_push_act_for_matrix_row(matrix[t], fallback_k_push)
        )
        * dt_h
        for t in range(model.horizon)
    ])
    wear_cost = _wear_cost(model, dt_h, wear_cent_per_kwh, wear_cent_per_kwh_by_ess)
    curtail_cost = 0.0
    if model.p_pv_curtail:
        curtail_cost = 1e-4 * dt_h * pulp.lpSum(
            model.p_pv_curtail[t] for t in range(model.horizon)
        )
    tie_break = 0.0
    for cid, ev_params in (ev_milp_params_by_id or {}).items():
        if cid not in model.consumer_on:
            continue
        on_vars = model.consumer_on[cid]
        eps_on = ev_params["tie_break_on_epsilon"]
        eps_time = ev_params["tie_break_time_epsilon"]
        tie_break += eps_on * pulp.lpSum(on_vars) + eps_time * pulp.lpSum(
            t * on_vars[t] for t in range(len(on_vars))
        )
    model.prob += (
        energy_cost
        + wear_cost
        + curtail_cost
        + tie_break
        - _heating_rod_fuel_credit(model)
        - _base_level_credit(model, matrix, base_level_start)
    )


def _wear_cost(
    model: MilpHorizonModel,
    dt_h: float,
    wear_cent_per_kwh: float,
    wear_cent_per_kwh_by_ess: dict[str, float] | None,
):
    if wear_cent_per_kwh_by_ess is None:
        if wear_cent_per_kwh <= 0.0:
            return 0.0
        return wear_cent_per_kwh * dt_h * pulp.lpSum(
            model.p_charge[t] + model.p_discharge[t] for t in range(model.horizon)
        )
    if wear_cent_per_kwh > 0.0:
        raise ValueError("Verschleiß entweder für alle Speicher oder je Speicher angeben, nicht beides.")
    ess_ids = list(model.ess_ids or [])
    missing = [eid for eid in ess_ids if eid not in wear_cent_per_kwh_by_ess]
    if missing:
        raise ValueError(f"Verschleiß fehlt für Speicher {missing}.")
    if len(ess_ids) == 1:
        return _wear_cost(model, dt_h, float(wear_cent_per_kwh_by_ess[ess_ids[0]]), None)
    wear_cost = 0.0
    for eid in ess_ids:
        cent = float(wear_cent_per_kwh_by_ess[eid])
        if cent <= 0.0:
            continue
        wear_cost += cent * dt_h * pulp.lpSum(
            model.p_charge_by_ess[eid][t] + model.p_discharge_by_ess[eid][t]
            for t in range(model.horizon)
        )
    return wear_cost


def _base_level_target_kwh(surplus_lookahead_kwh: float, e_min: float, e_max: float) -> float:
    surplus = surplus_lookahead_kwh * BASE_LEVEL_DAY_PER_LOOKAHEAD
    room = e_max - surplus - BASE_LEVEL_RESERVE_SHARE * e_max
    return max(e_min, min(room, BASE_LEVEL_MAX_SHARE * e_max))


def _base_level_pv_energy(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    last_slot: int,
    start: tuple[int, float],
):
    first_slot, energy = start
    ess_ids = list(model.ess_ids)
    single = len(ess_ids) == 1
    efficiency_by_ess = {
        eid: float(model.battery_params_by_id[eid].get("efficiency") or 1.0) for eid in ess_ids
    }
    dt_h = float(model.dt_h)
    for t in range(first_slot, last_slot + 1):
        spare_kw = max(
            0.0, float(matrix[t].get("expected_p_pv") or 0.0) - float(matrix[t]["expected_p_act"])
        )
        pv_gain = 0.0
        pv_charges = []
        for eid in ess_ids:
            tag = f"{t}" if single else f"{eid.replace('-', '_')}_{t}"
            pv_charge = pulp.LpVariable(f"base_level_pv_charge_{tag}", lowBound=0.0, upBound=spare_kw)
            model.prob += (
                pv_charge <= model.p_charge_by_ess[eid][t],
                f"base_level_pv_charge_link_{tag}",
            )
            pv_charges.append(pv_charge)
            pv_gain += pv_charge * efficiency_by_ess[eid]
        if not single:
            model.prob += pulp.lpSum(pv_charges) <= spare_kw, f"base_level_pv_spare_{t}"
        kept = pulp.LpVariable(f"base_level_pv_kwh_{t}", lowBound=0.0)
        model.prob += kept <= energy + pv_gain * dt_h, f"base_level_pv_gain_{t}"
        model.prob += kept <= _plant_energy_at(model, t), f"base_level_pv_soc_{t}"
        energy = kept
    return energy


def _base_level_credit(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    start: tuple[int, float] | None,
):
    if not base_level_enabled():
        return 0.0
    if start is None:
        raise ValueError(f"{BASE_LEVEL_ENV} braucht den Start-SoC des Plans (base_level_start).")
    lookahead_h = lookahead_hours()
    lookahead_slots = round(lookahead_h / float(model.dt_h))
    if not 1 <= lookahead_slots < model.horizon:
        raise ValueError(
            f"{BASE_LEVEL_ENV} braucht {LOOKAHEAD_ENV} innerhalb des Horizonts "
            f"({lookahead_slots} Slots, Horizont {model.horizon})."
        )
    sunrise = model.horizon - 1 - lookahead_slots
    surplus_kwh = sum(
        max(0.0, float(matrix[t].get("expected_p_pv") or 0.0) - float(matrix[t]["expected_p_act"]))
        * float(model.dt_h)
        for t in range(sunrise + 1, model.horizon)
    )
    vars_by_ess = model.e_batt_by_ess or {}
    e_min = sum(float(values[sunrise].lowBound) for values in vars_by_ess.values())
    e_max = sum(float(values[sunrise].upBound) for values in vars_by_ess.values())
    target = _base_level_target_kwh(surplus_kwh, e_min, e_max)
    if target <= e_min:
        return 0.0
    value = max(0.0, BASE_LEVEL_VALUE_SHARE * min(float(row["k_act"]) for row in matrix[: model.horizon]))
    held = pulp.LpVariable("base_level_held_kwh", lowBound=0.0, upBound=target)
    model.prob += held <= _plant_energy_at(model, sunrise), "base_level_held"
    model.prob += held <= _base_level_pv_energy(model, matrix, sunrise, start), "base_level_from_pv"
    return value * held


def _heating_rod_fuel_credit(model: MilpHorizonModel):
    credit = 0.0
    dt_h = float(model.dt_h)
    for consumer in model.planned_consumers:
        cent = consumer.get("fuel_credit_cent_per_kwh")
        if cent is None:
            continue
        cid = consumer["id"]
        charge_kw = float(model.consumer_milp_charge_kw[cid])
        credit += float(cent) * charge_kw * dt_h * pulp.lpSum(model.consumer_on[cid])
    return credit
