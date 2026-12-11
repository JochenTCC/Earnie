"""Run control of a Live heat pump with a store (HeatControl, design § 8.7, decided 2026-12-11).

- **Partial last slot** (store target mapped, level 2): the heat pump gets a power variable
  ``p[t]`` with ``p[t] ≤ P · on[t]`` and ``p[t] ≥ P · (on[t] + on[t+1] − 1)``: every slot of a
  run is full except its last. The controller ends the charge at the target, which is what a
  partial slot models; it also takes the knapsack of a fixed heat per slot out of the band.
- **Minimum run with full slots:** with the partial slot, the first ``min_on_quarterhours``
  slots of a run are full (``p[t + N − 1] ≥ P · start[t]``), so a run lasts at least N slots.
- **Held run** (target mapped, a started run): the plan keeps the heat pump on until the store
  level reaches the level of the target the previous cycle sent, at most until the hold limit.
- **Pulse limit counts today's starts:** ``pulse_budget_today``.

Levels 0 and 1 (no target signal) get neither the partial slot nor the hold (design § 8.6 D3).
"""
from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any

import pulp

if TYPE_CHECKING:
    from optimizer.milp_horizon import MilpHorizonModel

logger = logging.getLogger(__name__)


def partial_last_slot_applies(consumer: dict, matrix: list) -> bool:
    """Live heat pump (house heat, electric) whose store target signal is mapped."""
    from optimizer.live_cycle_scope import is_live_thermal_planning
    from optimizer.thermal_flex_base import is_thermal_flex_consumer
    from settings.ehal_marker_resolve import marker_set_store_target

    return (
        is_thermal_flex_consumer(consumer)
        and is_live_thermal_planning(matrix)
        and bool(marker_set_store_target(consumer))
    )


def add_partial_slot_power(
    prob: pulp.LpProblem,
    cid: str,
    on_vars: list,
    charge_kw: float,
    *,
    min_on_slots: int,
    continuing: bool,
) -> list[pulp.LpVariable]:
    """Power variables of a heat pump whose last slot of a run may be partial; see module."""
    if charge_kw <= 0:
        raise ValueError(f"Wärmepumpe {cid}: Leistung muss positiv sein ({charge_kw:g} kW).")
    horizon = len(on_vars)
    power = [
        pulp.LpVariable(f"{cid}_p_{t}", lowBound=0, upBound=charge_kw) for t in range(horizon)
    ]
    for t in range(horizon):
        prob += power[t] <= charge_kw * on_vars[t], f"{cid}_p_cap_{t}"
        if t + 1 < horizon:
            # A slot followed by another run slot is full: only the last slot is partial.
            prob += (
                power[t] >= charge_kw * (on_vars[t] + on_vars[t + 1] - 1),
                f"{cid}_p_full_{t}",
            )
    _add_full_minimum_run(prob, cid, on_vars, power, charge_kw, max(1, min_on_slots), continuing)
    return power


def _add_full_minimum_run(
    prob: pulp.LpProblem,
    cid: str,
    on_vars: list,
    power: list,
    charge_kw: float,
    min_on_slots: int,
    continuing: bool,
) -> None:
    """The N-th slot of a run started at ``t`` is full; with the chain rule above all N are."""
    horizon = len(on_vars)
    for t in range(horizon - min_on_slots + 1):
        if t == 0 and continuing:
            continue  # the run started before the plan; its minimum is the controller's
        prev: Any = 0 if t == 0 else on_vars[t - 1]
        prob += (
            power[t + min_on_slots - 1] >= charge_kw * (on_vars[t] - prev),
            f"{cid}_p_min_run_{t}",
        )


def start_heat_electric_kwh(store: Any, tolerance_k: float, capacity_kwh_per_k: float) -> float:
    """Electricity [kWh] of the smallest charge the controller makes once it starts.

    The controller requests heat below setpoint − tolerance and ends at setpoint + tolerance,
    so a charge it starts is at least ``2 · tolerance · C`` of heat. Taken at the lowest COP of
    the store (with segments, of the top segment at slot 0), so the plan never books less.
    """
    heat = 2.0 * float(tolerance_k) * float(capacity_kwh_per_k)
    if heat <= 0:
        return 0.0
    if store.segments:
        efficiency = min(float(segment.cop[0]) for segment in store.segments)
    else:
        efficiency = float(store.efficiency)
    return heat / efficiency


def add_minimum_start_heat(
    prob: pulp.LpProblem,
    cid: str,
    on_vars: list,
    power: list,
    charge_kw: float,
    dt_h: float,
    min_electric_kwh: float,
    *,
    continuing: bool,
) -> None:
    """A run started at ``t`` takes at least ``min_electric_kwh`` (§ 8.7, start condition).

    Full slots for the whole slots of it, the rest in the next slot: with the chain rule of
    ``add_partial_slot_power`` the run then lasts at least that long.
    """
    slot_kwh = float(charge_kw) * float(dt_h)
    if min_electric_kwh <= 1e-9 or slot_kwh <= 0:
        return
    full = int(math.floor(min_electric_kwh / slot_kwh + 1e-9))
    rest_kw = (min_electric_kwh - full * slot_kwh) / float(dt_h)
    span = full + (1 if rest_kw > 1e-6 else 0)
    horizon = len(on_vars)
    for t in range(horizon - span + 1):
        if t == 0 and continuing:
            continue
        start = on_vars[t] - (0 if t == 0 else on_vars[t - 1])
        for j in range(full):
            prob += power[t + j] >= charge_kw * start, f"{cid}_start_heat_{t}_{j}"
        if rest_kw > 1e-6:
            prob += power[t + full] >= rest_kw * start, f"{cid}_start_heat_{t}_rest"


def pulse_budget_today(max_pulses: int, starts_today: int) -> int:
    """Pulses the plan may still start today: the limit minus the measured starts so far."""
    return max(0, int(max_pulses) - max(0, int(starts_today)))


def hold_slots(held_minutes: float, dt_h: float, max_minutes: float) -> int:
    """Slots the held run still binds the plan (0 when the hold limit is reached)."""
    left = float(max_minutes) - float(held_minutes)
    if left <= 0:
        return 0
    return int(math.ceil(left / (float(dt_h) * 60.0) - 1e-9))


def add_held_run(
    model: MilpHorizonModel,
    cid: str,
    on_vars: list,
    level_vars: Any,
    start_kwh: float,
    held_level_kwh: float,
    capacity_kwh: float,
    window: list[int],
) -> None:
    """Keep the heat pump on until the level reaches ``held_level_kwh`` (§ 8.7, item 1).

    ``window``: leading book slots in which the hold binds (contiguous from slot 0, eligible
    for the heat pump). With ``f[t] = f[t−1] ∧ on[t]`` (``f[−1] = 1``; continuous, exact on
    binaries) the first slot off the run needs the level at the target:
    ``level_before(t) ≥ L − M · (on[t] + 1 − f[t−1])``. The row has slack at the store's slack
    price, so a slot the plan cannot run (collector room, a forced stop) never makes it
    infeasible. A plan that uses it stops the run below the held target; the next cycle holds
    it again as long as the heat pump runs.
    """
    from optimizer.thermal_store_model import STORE_SLACK_PENALTY_CENT_PER_KWH

    if not window or held_level_kwh <= start_kwh + 1e-9:
        return
    big_m = float(held_level_kwh) + float(capacity_kwh)
    penalty = pulp.LpAffineExpression()
    prev_f: Any = 1
    for position, slot in enumerate(window):
        level_before = start_kwh if position == 0 else level_vars.levels[window[position - 1]]
        slack = pulp.LpVariable(f"{cid}_hold_slack_{slot}", lowBound=0.0)
        model.prob += (
            level_before + slack >= held_level_kwh - big_m * (on_vars[slot] + 1 - prev_f),
            f"{cid}_hold_{slot}",
        )
        penalty += STORE_SLACK_PENALTY_CENT_PER_KWH * slack
        f = pulp.LpVariable(f"{cid}_hold_run_{slot}", lowBound=0.0, upBound=1.0)
        model.prob += f <= on_vars[slot], f"{cid}_hold_run_on_{slot}"
        model.prob += f >= on_vars[slot] + prev_f - 1, f"{cid}_hold_run_and_{slot}"
        if not isinstance(prev_f, int):
            model.prob += f <= prev_f, f"{cid}_hold_run_prev_{slot}"
        prev_f = f
    model.prob.objective += penalty
