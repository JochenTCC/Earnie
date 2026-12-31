"""Store levels of the thermal flex MILP."""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import pulp

from optimizer.hp_store import HpStoreBalance
from optimizer.rod_store import RodStoreBalance
from optimizer.thermal_flex_base import (
    LIVE_STORE_PLAN_KEY,
    ROD_HEAT_CAPS_BY_SLOT_KEY,
    _force_thermal_on_slots,
    _indices_for_date,
    _max_pulses_per_day,
    _rod_energy_expr,
    add_max_pulses_per_day_constraints,
    consumer_thermal_eligible_indices,
    live_pulse_budget,
)
from optimizer.thermal_store_model import add_building_level, add_store_level

if TYPE_CHECKING:
    from optimizer.milp_horizon import MilpHorizonModel

logger = logging.getLogger(__name__)


def _add_fuel_parent_rod_caps(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    rod: dict,
    ctx: dict,
    covered: set[int],
) -> None:
    caps: list[float] = list(ctx.get(ROD_HEAT_CAPS_BY_SLOT_KEY) or [])
    if not caps:
        return
    if len(caps) != len(matrix):
        raise ValueError(
            f"Heizstab {rod['id']}: {len(caps)} Wärme-Obergrenzen für {len(matrix)} Slots"
        )
    eligible = sorted(consumer_thermal_eligible_indices(matrix, rod, schedule_indices))
    if not eligible or caps[eligible[-1]] <= 1e-9:
        return
    previous: pulp.LpVariable | None = None
    for index in eligible:
        cum = pulp.LpVariable(f"{rod['id']}_rod_cum_{index}", lowBound=0)
        step = _rod_energy_expr(model, rod, [index])
        model.prob += (
            cum == (step if previous is None else previous + step),
            f"{rod['id']}_rod_cum_def_{index}",
        )
        model.prob += cum <= caps[index], f"{rod['id']}_rod_cap_{index}"
        previous = cum
    covered.update(eligible)


def _add_rod_store_balance(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    rod: dict,
    balance: RodStoreBalance,
    covered: set[int],
) -> None:
    if not schedule_indices:
        return
    eligible = set(consumer_thermal_eligible_indices(matrix, rod, schedule_indices))
    if not rod["parent_heat_electric"]:
        covered.update(slot for slot in eligible if balance.has_demand(slot))
    level = balance.start_kwh
    for slot in range(min(schedule_indices), max(schedule_indices) + 1):
        heat = _rod_energy_expr(model, rod, [slot]) if slot in eligible else 0.0
        next_level = pulp.LpVariable(
            f"{rod['id']}_store_{slot}", lowBound=0.0, upBound=balance.capacity_kwh
        )
        model.prob += (
            next_level >= level + heat - balance.drain_kwh[slot],
            f"{rod['id']}_store_balance_{slot}",
        )
        level = next_level


def _add_hp_store_balance(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    balance: HpStoreBalance,
    rods: list[dict],
    effective_by_day: dict[date, float],
) -> None:
    if not schedule_indices:
        return
    cid = str(consumer["id"])
    first, last = min(schedule_indices), max(schedule_indices)
    book = list(range(first, last + 1))
    scaled = _hp_drain_scaled_to_days(matrix, range(first, last + 1), balance, effective_by_day)
    drain = [scaled.get(slot, 0.0) for slot in range(last + 1)]
    heat_at = _store_heat_expr(
        model, matrix, schedule_indices, consumer, rods, lambda slot: balance.cop[slot]
    )
    house_flows_at = None
    house_level = None
    if balance.house is not None:
        house_level = add_building_level(
            model, f"{cid}_hp_house", balance.house.building_model(drain), book
        )
        house_flows_at = house_level.flows_at
    level = add_store_level(
        model, f"{cid}_hp_store", balance.store_model(drain), book, heat_at,
        house_flows_at=house_flows_at,
    )
    if model.hp_store_slack is None:
        model.hp_store_slack = {}
    model.hp_store_slack[cid] = [level.slack[slot] for slot in book]
    if house_level is not None:
        model.hp_store_slack[f"{cid}::building"] = [
            house_level.level.slack[slot] for slot in book
        ]


def _store_heat_expr(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    rods: list[dict],
    efficiency_at,
):
    generator_at, rod_heat_at = _store_inflow_exprs(model, matrix, schedule_indices, consumer, rods)

    def heat_at(slot: int):
        generator = generator_at(slot)
        heat = generator * efficiency_at(slot) if not isinstance(generator, float) else 0.0
        rod_heat = rod_heat_at(slot)
        return heat if isinstance(rod_heat, float) else heat + rod_heat

    return heat_at


def _store_inflow_exprs(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    rods: list[dict],
):
    from optimizer.milp_consumers import _delivery_energy_expr

    eligible = set(consumer_thermal_eligible_indices(matrix, consumer, schedule_indices))
    rod_eligible = {
        str(rod["id"]): set(consumer_thermal_eligible_indices(matrix, rod, schedule_indices))
        for rod in rods
    }

    def generator_at(slot: int):
        return _delivery_energy_expr(model, consumer, [slot]) if slot in eligible else 0.0

    def rod_heat_at(slot: int):
        heat = 0.0
        for rod in rods:
            if slot in rod_eligible[str(rod["id"])]:
                heat = heat + _rod_energy_expr(model, rod, [slot])
        return heat

    return generator_at, rod_heat_at


def _hp_drain_scaled_to_days(
    matrix: list,
    book: range,
    balance: HpStoreBalance,
    effective_by_day: dict[date, float],
) -> dict[int, float]:
    slots_by_day = _book_slots_by_day(matrix, book)
    drain: dict[int, float] = {}
    for day, slots in slots_by_day.items():
        model_heat = sum(balance.drain_kwh[slot] for slot in slots)
        want_heat = float(effective_by_day.get(day, 0.0)) * _day_cop(balance, slots)
        factor = want_heat / model_heat if model_heat > 1e-9 else 0.0
        for slot in slots:
            drain[slot] = balance.drain_kwh[slot] * factor
        if model_heat <= 1e-9 and want_heat > 1e-9:
            for slot in slots:
                drain[slot] = want_heat / len(slots)
    return drain


def _book_slots_by_day(matrix: list, book: range) -> dict[date, list[int]]:
    slots_by_day: dict[date, list[int]] = {}
    for slot in book:
        slots_by_day.setdefault(matrix[slot]["date"], []).append(slot)
    return slots_by_day


def hp_day_cops(matrix: list, book: range, balance: HpStoreBalance) -> dict[date, float]:
    """COP per day over its book slots."""
    return {
        day: _day_cop(balance, slots) for day, slots in _book_slots_by_day(matrix, book).items()
    }


def _day_cop(balance: HpStoreBalance, slots: list[int]) -> float:
    model_heat = sum(balance.drain_kwh[slot] for slot in slots)
    model_electric = sum(balance.drain_kwh[slot] / balance.cop[slot] for slot in slots)
    if model_electric > 1e-12:
        return model_heat / model_electric
    return sum(balance.cop[slot] for slot in slots) / len(slots)


def _add_live_store_consumer(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    ctx: dict,
    *,
    running_day: date | None,
    rods: list[dict],
    rod_covered: dict[str, set[int]],
) -> None:
    if not schedule_indices:
        return
    cid = str(consumer["id"])
    plan = ctx[LIVE_STORE_PLAN_KEY]
    on_vars = model.consumer_on[cid]
    eligible_set = set(consumer_thermal_eligible_indices(matrix, consumer, schedule_indices))
    forced = [int(i) for i in ctx.get("forced_indices") or []]
    _force_thermal_on_slots(model, cid, on_vars, forced, eligible_set)
    _add_live_store_pulses(
        model, matrix, consumer, eligible_set, running_day,
        forced=[i for i in forced if i in eligible_set],
    )
    book = list(range(min(schedule_indices), max(schedule_indices) + 1))
    store = _live_store_with_terminal(matrix, plan, book, float(model.dt_h))
    for rod in rods:
        rod_covered.setdefault(str(rod["id"]), set()).update(
            consumer_thermal_eligible_indices(matrix, rod, schedule_indices)
        )
    on_at = (lambda slot: on_vars[slot]) if store.limits_charge else None
    house_flows_at = _add_live_building_level(model, matrix, plan, cid, book)
    level = _add_live_store_level(
        model, matrix, schedule_indices, consumer, rods, store, book, on_at, house_flows_at
    )
    if plan.target_mapped and cid in model.consumer_p:
        _add_live_start_heat(model, plan, cid, store, running_day is not None)
        _add_live_held_run(model, plan, cid, on_vars, store, level, book, eligible_set)
    if model.live_store_levels is None:
        model.live_store_levels = {}
    model.live_store_levels[cid] = (store, level)


def _live_store_with_terminal(matrix: list, plan, book: list[int], dt_h: float):
    from optimizer.thermal_live_store import live_store_level_model, live_store_terminal_kwh

    store = live_store_level_model(matrix, plan, dt_h)
    terminal = live_store_terminal_kwh(matrix, plan, book[-1], dt_h)
    if book[-1] < len(store.charge_limit_kwh):
        terminal = min(terminal, store.charge_limit_kwh[book[-1]])
    return replace(store, terminal_min_kwh=terminal)


def _add_live_building_level(model: MilpHorizonModel, matrix: list, plan, cid: str, book: list[int]):
    building = getattr(plan, "building", None)
    if building is None:
        return None
    from optimizer.thermal_live_level import _slot_hours

    hours = _slot_hours(matrix, len(building.need_kw_by_hour))
    level = add_building_level(
        model, f"{cid}_house", building.level_model(hours, float(model.dt_h)), book
    )
    if model.live_building_levels is None:
        model.live_building_levels = {}
    model.live_building_levels[cid] = (building, level, book)
    return level.flows_at


def _add_live_store_level(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    rods: list[dict],
    store,
    book: list[int],
    on_at,
    house_flows_at=None,
):
    cid = str(consumer["id"])
    if store.segments:
        generator_at, rod_heat_at = _store_inflow_exprs(
            model, matrix, schedule_indices, consumer, rods
        )
        return add_store_level(
            model, f"{cid}_store", store, book, rod_heat_at,
            generator_kwh_at=generator_at, generator_on_at=on_at, house_flows_at=house_flows_at,
        )
    heat_at = _store_heat_expr(
        model, matrix, schedule_indices, consumer, rods, lambda _slot: store.efficiency
    )
    return add_store_level(
        model, f"{cid}_store", store, book, heat_at, generator_on_at=on_at,
        house_flows_at=house_flows_at,
    )


def _add_live_store_pulses(
    model: MilpHorizonModel,
    matrix: list,
    consumer: dict,
    eligible_set: set[int],
    running_day: date | None,
    *,
    forced: list[int] | None = None,
) -> None:
    cid = str(consumer["id"])
    on_vars = model.consumer_on[cid]
    max_pulses = _max_pulses_per_day(consumer)
    first_day = matrix[0]["date"] if matrix else None
    days = sorted({matrix[index]["date"] for index in eligible_set})
    for day in days:
        day_indices = [i for i in _indices_for_date(matrix, day) if i in eligible_set]
        budget = max_pulses
        if day == first_day:
            budget = live_pulse_budget(
                cid,
                max_pulses,
                continuing=running_day is not None and day == running_day,
                must_start=any(i in day_indices for i in forced or []),
            )
        add_max_pulses_per_day_constraints(
            model.prob,
            on_vars,
            day_indices,
            max_pulses=budget,
            prefix=f"{cid}_{day.isoformat()}",
            continuing=running_day is not None and day == running_day,
        )


def _add_live_start_heat(model: MilpHorizonModel, plan, cid: str, store, continuing: bool) -> None:
    from optimizer.heat_pump_run_control import add_minimum_start_heat, start_heat_electric_kwh

    add_minimum_start_heat(
        model.prob,
        cid,
        model.consumer_on[cid],
        model.consumer_p[cid],
        float(model.consumer_milp_charge_kw[cid]),
        float(model.dt_h),
        start_heat_electric_kwh(store, plan.band.tolerance_c, plan.capacity_kwh_per_k),
        continuing=continuing,
    )


def _add_live_held_run(
    model: MilpHorizonModel,
    plan,
    cid: str,
    on_vars: list,
    store,
    level,
    book: list[int],
    eligible_set: set[int],
) -> None:
    from optimizer.heat_pump_run_control import add_held_run, hold_slots
    from optimizer.heat_pump_runs import HOLD_MAX_MINUTES
    from runtime_store import heat_pump_run_store
    from runtime_store.planning_clock import planning_now

    inputs = heat_pump_run_store.plan_run_inputs(cid, planning_now())
    if inputs.held_target_c is None:
        return
    slots = hold_slots(inputs.held_minutes, float(model.dt_h), HOLD_MAX_MINUTES)
    if slots <= 0:
        logger.warning(
            "Wärmepumpe %s: Lauf seit %.0f min, Ladeziel %.1f °C nicht erreicht; der Plan hält "
            "ihn nicht länger (Grenze %.0f min).",
            cid,
            inputs.held_minutes,
            inputs.held_target_c,
            HOLD_MAX_MINUTES,
        )
        return
    window: list[int] = []
    for slot in book[:slots]:
        if slot not in eligible_set:
            break
        window.append(slot)
    held_end_c = min(inputs.held_target_c + float(plan.band.tolerance_c), plan.charge_max_at_c(0))
    held_level = (held_end_c - plan.band.min_c) * plan.capacity_kwh_per_k
    add_held_run(
        model, cid, on_vars, level, store.start_kwh, held_level, store.capacity_kwh, window
    )
