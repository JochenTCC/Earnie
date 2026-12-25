"""Thermal flex MILP constraints: day delivery, pulse limits, rods.

Split from ``thermal_flex_context`` (import facade).
"""
from __future__ import annotations

import logging
from datetime import date
from typing import TYPE_CHECKING

import pulp

from optimizer.hp_store import HP_STORE_CONTEXT_KEY
from optimizer.rod_store import STORE_BALANCE_CONTEXT_KEY
from optimizer.thermal_flex_base import (
    LIVE_STORE_PLAN_KEY,
    _force_thermal_on_slots,
    _indices_for_date,
    _max_on_hours,
    _max_on_slots_with_limits,
    _max_pulses_per_day,
    _prorate_thermal_day_target_kwh,
    _rod_energy_expr,
    add_max_on_duration_constraints,
    add_max_pulses_per_day_constraints,
    consumer_thermal_eligible_indices,
    is_heating_rod_consumer,
    is_thermal_flex_consumer,
    keep_heat_pump_in_its_window,
    live_pulse_budget,
)
from optimizer.thermal_flex_store import (
    _add_fuel_parent_rod_caps,
    _add_hp_store_balance,
    _add_live_store_consumer,
    _add_rod_store_balance,
    hp_day_cops,
)

if TYPE_CHECKING:
    from optimizer.milp_horizon import MilpHorizonModel


def add_thermal_flex_constraints(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    thermal_contexts: dict[str, dict],
    *,
    consumer_continue_on: dict[str, bool] | None = None,
) -> None:
    """Tages-Lieferung, max. Pulsdauer und max. Pulse/Tag für thermal_annual."""
    continue_on = consumer_continue_on or {}

    def running_day(consumer_id: str) -> date | None:
        # Already running = ON before the plan's first slot: exempts only that day's first block.
        return matrix[0]["date"] if continue_on.get(consumer_id, False) and matrix else None

    rods = [c for c in model.planned_consumers if is_heating_rod_consumer(c)]
    covered: dict[str, set[int]] = {str(rod["id"]): set() for rod in rods}
    for consumer in model.planned_consumers:
        if not is_thermal_flex_consumer(consumer):
            continue
        _add_heat_source_constraints(
            model,
            matrix,
            schedule_indices,
            consumer,
            _context(thermal_contexts, consumer["id"]),
            running_day=running_day(consumer["id"]),
            rods=[rod for rod in rods if rod["parent_id"] == consumer["id"]],
            rod_covered=covered,
        )
    for rod in rods:
        _add_rod_constraints(
            model,
            matrix,
            schedule_indices,
            rod,
            _context(thermal_contexts, rod["id"]),
            covered[str(rod["id"])],
            running_day=running_day(rod["id"]),
        )


def _context(thermal_contexts: dict[str, dict], consumer_id: str) -> dict:
    return thermal_contexts.get(consumer_id) or {}


def _add_heat_source_constraints(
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
    """One thermal_annual consumer: Live store level, or day delivery plus the SE store balance."""
    keep_heat_pump_in_its_window(
        model, matrix, consumer, schedule_indices, continuing=running_day is not None
    )
    if ctx.get(LIVE_STORE_PLAN_KEY) is not None:
        _add_live_store_consumer(
            model,
            matrix,
            schedule_indices,
            consumer,
            ctx,
            running_day=running_day,
            rods=rods,
            rod_covered=rod_covered,
        )
        return
    if _house_is_too_cold(ctx, running=running_day is not None):
        _heat_a_cold_house_now(model, consumer)
    effective_by_day = _add_one_thermal_flex_consumer(
        model,
        matrix,
        schedule_indices,
        consumer,
        ctx,
        running_day=running_day,
        rods=rods,
        rod_covered=rod_covered,
    )
    hp_balance = ctx.get(HP_STORE_CONTEXT_KEY)
    if hp_balance is not None:
        _add_hp_store_balance(
            model, matrix, schedule_indices, consumer, hp_balance, rods, effective_by_day
        )


logger = logging.getLogger(__name__)

TOO_COLD_K = 1.0
"""Below the comfort band by more than this, the heat pump runs now. The plan otherwise only has to
deliver the day's heat by midnight; with prices falling day after day the house cooled to 18 °C."""
TOO_COLD_END_K = 0.5
"""A heat pump that runs goes on until the house is this close to the band. With one limit for both
it switched on and off every quarter hour (20 starts a day in the simulation)."""
COLD_HOUSE_CENT = 1000.0


def _house_is_too_cold(ctx: dict, *, running: bool) -> bool:
    limit_k = TOO_COLD_END_K if running else TOO_COLD_K
    return float(ctx.get("live_house_below_band_k") or 0.0) > limit_k


def _heat_a_cold_house_now(model: MilpHorizonModel, consumer: dict) -> None:
    """The house is far below its comfort band: run in this slot, whatever the price.

    A price above every saving instead of a fixed on: the limits of the heat pump (longest run,
    pause, time window) go first, and a hard rule against them would lose the whole plan.
    """
    logger.warning(
        "Wärmepumpe %s: Das Haus liegt weit unter dem Komfortband; sie heizt jetzt, "
        "unabhängig vom Strompreis.",
        consumer["id"],
    )
    model.prob.setObjective(
        model.prob.objective + COLD_HOUSE_CENT * (1 - model.consumer_on[consumer["id"]][0])
    )


def _add_rod_constraints(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    rod: dict,
    ctx: dict,
    covered: set[int],
    *,
    running_day: date | None,
) -> None:
    """One heating rod: fuel-parent cap, store balance, off outside its slots, Live pulse limit."""
    if not rod["parent_heat_electric"]:
        _add_fuel_parent_rod_caps(model, matrix, schedule_indices, rod, ctx, covered)
    balance = ctx.get(STORE_BALANCE_CONTEXT_KEY)
    if balance is not None:
        _add_rod_store_balance(model, matrix, schedule_indices, rod, balance, covered)
    _force_rod_off_outside(model, rod, covered)
    if ctx.get("live_pulse_limit"):
        _add_live_rod_pulse_limit(model, matrix, rod, covered, running_day=running_day)


def _force_rod_off_outside(model: MilpHorizonModel, rod: dict, covered: set[int]) -> None:
    """No heat demand (or outside the window / book) on a slot → the rod stays off."""
    on_vars = model.consumer_on[rod["id"]]
    for index in range(len(on_vars)):
        if index not in covered:
            model.prob += (on_vars[index] == 0, f"{rod['id']}_rod_off_{index}")


def _add_live_rod_pulse_limit(
    model: MilpHorizonModel,
    matrix: list,
    rod: dict,
    covered: set[int],
    *,
    running_day: date | None,
) -> None:
    """A real rod hangs on a relay: no 15-minute flicker (SE keeps its goldens unchanged)."""
    max_pulses = _max_pulses_per_day(rod)
    for day in sorted({matrix[index].get("date") for index in covered}):
        continuing = running_day is not None and day == running_day
        budget = max_pulses
        if day == matrix[0]["date"]:
            budget = live_pulse_budget(
                str(rod["id"]), max_pulses, continuing=continuing, must_start=False
            )
        add_max_pulses_per_day_constraints(
            model.prob,
            model.consumer_on[rod["id"]],
            [index for index in _indices_for_date(matrix, day) if index in covered],
            max_pulses=budget,
            prefix=f"{rod['id']}_{day.isoformat()}",
            continuing=continuing,
        )


def _thermal_day_want_kwh(
    ctx: dict,
    day: date,
    day_indices: list[int],
    daily_targets: dict[date, float],
) -> float:
    """Energy [kWh] the thermal consumer should deliver on ``day`` (before caps)."""
    slot_energy = list(ctx.get("slot_energy_kwh") or [])
    slot_aligned = bool(ctx.get("targets_slot_aligned")) and bool(slot_energy)
    if slot_aligned:
        return round(
            sum(
                float(slot_energy[index])
                for index in day_indices
                if index < len(slot_energy)
            ),
            3,
        )
    return _prorate_thermal_day_target_kwh(
        float(daily_targets.get(day, 0.0) or 0.0), len(day_indices)
    )


def _add_one_thermal_flex_consumer(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    ctx: dict,
    *,
    running_day: date | None,
    rods: list[dict] | None = None,
    rod_covered: dict[str, set[int]] | None = None,
) -> dict[date, float]:
    """Constraints of one thermal_annual consumer; returns the energy [kWh] it must deliver per day."""
    daily_targets: dict[date, float] = dict(ctx.get("daily_targets") or {})
    forced_indices = [int(i) for i in (ctx.get("forced_indices") or [])]
    if not daily_targets and not forced_indices:
        return {}
    eligible_set = _thermal_on_setup(model, matrix, schedule_indices, consumer, forced_indices)
    hp_balance = ctx.get(HP_STORE_CONTEXT_KEY)
    day_run = {
        # SE heat pump (SUSI P7): the day's floor is heat (electricity × the slot's COP), so a
        # warm slot delivers the day's heat with less electricity.
        "hp_balance": hp_balance,
        "day_cops": (
            hp_day_cops(matrix, range(min(schedule_indices), max(schedule_indices) + 1), hp_balance)
            if hp_balance is not None and schedule_indices
            else {}
        ),
        "ctx": ctx,
        "daily_targets": daily_targets,
        "forced": bool(forced_indices),
        "running_day": running_day,
        "rods": rods or [],
        "rod_covered": rod_covered if rod_covered is not None else {},
        "max_pulses": _max_pulses_per_day(consumer),
    }
    effective_by_day: dict[date, float] = {}
    for day in sorted(daily_targets):
        effective = _add_thermal_day(model, matrix, consumer, day, eligible_set, day_run)
        if effective > 1e-9:
            effective_by_day[day] = effective
    return effective_by_day


def _thermal_on_setup(
    model: MilpHorizonModel,
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    forced_indices: list[int],
) -> set[int]:
    """Max-on duration (without forced hours) and forced slots; returns the eligible slots."""
    cid = consumer["id"]
    on_vars = model.consumer_on[cid]
    if not forced_indices:
        add_max_on_duration_constraints(
            model.prob, on_vars, max_hours=_max_on_hours(consumer), prefix=cid
        )
    # Sunrise: schedule_indices are book (SA1→SA2). Spec/plausibility WP is
    # book-window energy — require delivery only on those slots, using the
    # exact slot-aligned kWh (not calendar HDD × day_slots/96).
    eligible_set = set(
        consumer_thermal_eligible_indices(matrix, consumer, schedule_indices)
    )
    _force_thermal_on_slots(model, cid, on_vars, forced_indices, eligible_set)
    return eligible_set


def _day_pulse_limit(cid: str, run: dict, day: date, first_day: date, continuing: bool) -> int:
    """Starts the plan may use on ``day``; Live counts the ones of today (no store)."""
    if not run["ctx"].get("live_pulse_limit") or day != first_day:
        return run["max_pulses"]
    return live_pulse_budget(
        cid,
        run["max_pulses"],
        continuing=continuing,
        must_start=bool(run["ctx"].get("live_house_cold")),
    )


def _add_thermal_day(
    model: MilpHorizonModel,
    matrix: list,
    consumer: dict,
    day: date,
    eligible_set: set[int],
    run: dict,
) -> float:
    """Delivery (and pulse limit) of one day; returns the day's energy [kWh] (≤ 1e-9: none)."""
    from optimizer.milp_consumers import _delivery_energy_expr

    cid = consumer["id"]
    day_indices = [index for index in _indices_for_date(matrix, day) if index in eligible_set]
    if not day_indices:
        return 0.0
    continuing = run["running_day"] is not None and day == run["running_day"]
    max_pulses = _day_pulse_limit(cid, run, day, matrix[0]["date"], continuing)
    effective = _thermal_day_effective_kwh(
        consumer, run["ctx"], day, day_indices, run["daily_targets"],
        forced=run["forced"], dt_h=model.dt_h, runs=max_pulses + int(continuing),
    )
    if effective <= 1e-9 and max_pulses >= run["max_pulses"]:
        return effective
    if not run["forced"]:
        add_max_pulses_per_day_constraints(
            model.prob,
            model.consumer_on[cid],
            day_indices,
            max_pulses=max_pulses,
            prefix=f"{cid}_{day.isoformat()}",
            continuing=continuing,
        )
    if effective <= 1e-9:
        return effective
    balance = run["hp_balance"]
    if balance is None:
        delivered = _add_rod_day_heat(
            model,
            matrix,
            run["rods"],
            day,
            day_indices,
            effective,
            _delivery_energy_expr(model, consumer, day_indices),
            run["rod_covered"],
        )
        floor = effective
    else:
        # Heat: the pump's electricity × the slot's COP; the day's target × the day's COP.
        floor = effective * run["day_cops"][day]
        pump_heat = pulp.lpSum(
            _delivery_energy_expr(model, consumer, [index]) * balance.cop[index]
            for index in day_indices
        )
        delivered = _add_rod_day_heat(
            model, matrix, run["rods"], day, day_indices, effective, pump_heat,
            run["rod_covered"], day_heat_kwh=floor,
        )
    model.prob += (
        delivered >= floor,
        f"{cid}_thermal_day_{day.isoformat()}",
    )
    return effective


def thermal_effective_kwh_by_day(
    matrix: list,
    schedule_indices: list[int],
    consumer: dict,
    ctx: dict,
    *,
    dt_h: float,
) -> dict[date, float]:
    """Energy [kWh] per day a thermal consumer must deliver on ``schedule_indices`` (the book).

    The same numbers ``_add_one_thermal_flex_consumer`` returns to L3's store balance, without a
    model: the day's want on its eligible book slots, capped by what the consumer can run. L2's
    store (``reference_ladder._rule_hp_stores``) scales its heat with them.
    """
    daily_targets: dict[date, float] = dict(ctx.get("daily_targets") or {})
    forced = bool(ctx.get("forced_indices"))
    eligible = set(consumer_thermal_eligible_indices(matrix, consumer, schedule_indices))
    effective_by_day: dict[date, float] = {}
    for day in sorted(daily_targets):
        day_indices = [index for index in _indices_for_date(matrix, day) if index in eligible]
        if not day_indices:
            continue
        effective = _thermal_day_effective_kwh(
            consumer, ctx, day, day_indices, daily_targets, forced=forced, dt_h=dt_h
        )
        if effective > 1e-9:
            effective_by_day[day] = effective
    return effective_by_day


def _thermal_day_effective_kwh(
    consumer: dict,
    ctx: dict,
    day: date,
    day_indices: list[int],
    daily_targets: dict[date, float],
    *,
    forced: bool,
    dt_h: float,
    runs: int | None = None,
) -> float:
    """Energy [kWh] the consumer must deliver on ``day``: the want, capped by what it can run.

    ``runs``: runs it may have that day (Live: starts left plus the run going on), else the limit.
    """
    from optimizer.consumer_power import power_limits_kw
    from optimizer.milp_consumers import _max_deliverable_kwh

    _, max_kw = power_limits_kw(consumer)
    max_deliverable = _max_deliverable_kwh(consumer, day_indices, dt_h=dt_h)
    want = _thermal_day_want_kwh(ctx, day, day_indices, daily_targets)
    if forced:
        op_max_kwh = max_deliverable
    else:
        op_slots = _max_on_slots_with_limits(
            len(day_indices),
            max_hours=_max_on_hours(consumer),
            max_pulses=_max_pulses_per_day(consumer) if runs is None else runs,
            follows_a_day=day > min(daily_targets),
        )
        op_max_kwh = op_slots * float(max_kw) * float(dt_h)
    return min(want, max_deliverable, op_max_kwh)


def _add_rod_day_heat(
    model: MilpHorizonModel,
    matrix: list,
    rods: list[dict],
    day: date,
    day_indices: list[int],
    effective: float,
    delivered,
    rod_covered: dict[str, set[int]],
    *,
    day_heat_kwh: float | None = None,
):
    """Add the rods' heat to the day's delivery; each rod capped at the day's heat.

    ``delivered`` is the source's electricity (``day_heat_kwh`` None: rod heat enters as
    electricity at the parent's efficiency) or its heat (``day_heat_kwh``: the day's heat,
    SE heat pump with a COP per slot; rod heat enters as heat).
    """
    for rod in rods:
        # Rod heat (η = 1) replaces heat-pump electricity × JAZ; capped at the day's heat.
        eff = float(rod["parent_heat_efficiency"])
        rod_indices = [
            index
            for index in day_indices
            if index in set(consumer_thermal_eligible_indices(matrix, rod, day_indices))
        ]
        if not rod_indices:
            continue
        rod_kwh = _rod_energy_expr(model, rod, rod_indices)
        if day_heat_kwh is None:
            delivered = delivered + rod_kwh * (1.0 / eff)
            cap = effective * eff
        else:
            delivered = delivered + rod_kwh
            cap = day_heat_kwh
        model.prob += (
            rod_kwh <= cap,
            f"{rod['id']}_rod_cap_{day.isoformat()}",
        )
        rod_covered.setdefault(str(rod["id"]), set()).update(rod_indices)
    return delivered
