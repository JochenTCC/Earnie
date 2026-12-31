"""Hot charges of a Live heat pump."""
from __future__ import annotations

import logging
import math
from dataclasses import replace
from datetime import timezone
from typing import TYPE_CHECKING, Any, Callable

import pulp

from optimizer.thermal_flex_base import LIVE_STORE_PLAN_KEY

if TYPE_CHECKING:
    from optimizer.import_power_limit import ImportCaps
    from optimizer.milp_horizon_types import MilpHorizonModel
    from optimizer.thermal_live_store import LiveStorePlan

logger = logging.getLogger(__name__)

CHOSEN_FREE = "free"
CHOSEN_CAPPED = "capped"

_CAP_TOLERANCE_K = 0.1
_COP_STEP_K = 0.5
_HEAT_EPS_KWH = 1e-6


def physical_charge_kwh(plan: LiveStorePlan, source_c: float, from_c: float, to_c: float) -> float:
    """Electricity [kWh] that lifts the store from ``from_c`` to ``to_c``."""
    curve = plan.efficiency.curve
    if curve is None:
        raise ValueError("Nachrechnung der Ladung ohne COP-Kennlinie angefordert.")
    span = float(to_c) - float(from_c)
    if span <= 0.0:
        return 0.0
    steps = max(1, math.ceil(span / _COP_STEP_K))
    width = span / steps
    return float(plan.capacity_kwh_per_k) * sum(
        width / curve.cop_at(source_c, from_c + (step + 0.5) * width) for step in range(steps)
    )


def _charges(model: MilpHorizonModel, cid: str) -> list[tuple[int, float, float]]:
    store, level = model.live_store_levels[cid]
    out: list[tuple[int, float, float]] = []
    for slot in sorted(level.segment_charge):
        parts = level.segment_charge_kwh(slot)
        heat = sum(part * segment.cop[slot] for part, segment in zip(parts, store.segments))
        if heat > _HEAT_EPS_KWH:
            out.append((slot, sum(parts), heat))
    return out


def _end_c(model: MilpHorizonModel, cid: str, slot: int) -> float:
    from optimizer.heat_storage_target import store_temp_c

    return store_temp_c(model.live_store_plans[cid], model.live_store_levels[cid][1].level_kwh(slot))


def _normal_max_c(plan: LiveStorePlan, matrix: list[dict[str, Any]], slot: int) -> float:
    if not plan.raises:
        return float(plan.band.setpoint_c) + float(plan.boost_k)
    from optimizer.charging_context import matrix_slot_start
    from optimizer.slot_duration import slot_step

    start = matrix_slot_start(matrix, slot).astimezone(timezone.utc)
    return plan.normal_max_at_c(start, start + slot_step())


def _held_end_c(cid: str, plan: LiveStorePlan) -> float | None:
    from runtime_store import heat_pump_run_store
    from runtime_store.planning_clock import planning_now

    held = heat_pump_run_store.plan_run_inputs(cid, planning_now()).held_target_c
    return None if held is None else float(held) + float(plan.band.tolerance_c)


def _starts_hot_charge(model: MilpHorizonModel, cid: str, matrix: list[dict[str, Any]]) -> bool:
    plan = model.live_store_plans[cid]
    held = _held_end_c(cid, plan)
    if held is not None and held > _normal_max_c(plan, matrix, 0) + _CAP_TOLERANCE_K:
        return False
    return any(
        _end_c(model, cid, slot) > _normal_max_c(plan, matrix, slot) + _CAP_TOLERANCE_K
        for slot, _e, _q in _charges(model, cid)
    )


def hot_charge_caps_c(model: MilpHorizonModel, matrix: list[dict[str, Any]]) -> dict[str, float]:
    """Temperature cap [°C] per heat pump whose plan charges above it."""
    from optimizer.heat_storage_target import forced_charge_ids
    from optimizer.milp_result import _extract_milp_plan

    plans = model.live_store_plans or {}
    levels = model.live_store_levels or {}
    released = [cid for cid, plan in plans.items() if plan.band_released and cid in levels]
    if not released:
        return {}
    curtail_kw = float(_extract_milp_plan(model).get("p_pv_curtail") or 0.0)
    forced = forced_charge_ids(model, matrix, curtail_kw)
    caps: dict[str, float] = {}
    for cid in released:
        plan = plans[cid]
        cap = float(plan.band.setpoint_c) + float(plan.boost_k)
        if cid in forced or cap >= plan.charge_max_c - _CAP_TOLERANCE_K or cap <= plan.band.min_c:
            continue
        if _starts_hot_charge(model, cid, matrix):
            caps[cid] = plan.normal_max_c if plan.raises else cap
    return caps


def _extra_energy_cost_ct(
    model: MilpHorizonModel,
    row: dict[str, Any],
    slot: int,
    extra_kwh: float,
    fallback_k_push: float | None,
) -> float:
    from data.feed_in_prices import k_push_act_for_matrix_row

    def kwh(variables: list | None) -> float:
        if variables is None:
            return 0.0
        return max(0.0, float(pulp.value(variables[slot]) or 0.0)) * float(model.dt_h)

    buy = float(row["k_act"])
    push = float(k_push_act_for_matrix_row(row, fallback_k_push))
    if extra_kwh < 0.0:
        from_grid = min(-extra_kwh, kwh(model.p_grid_buy))
        return -(from_grid * buy + (-extra_kwh - from_grid) * push)
    left = extra_kwh - min(extra_kwh, kwh(model.p_pv_curtail))
    from_feed_in = min(left, kwh(model.p_grid_sell))
    return from_feed_in * push + (left - from_feed_in) * buy


def corrected_cost_ct(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    cids: list[str],
    fallback_k_push: float | None,
) -> float:
    """Cost [ct] of the solved plan with corrected store charges."""
    from optimizer.thermal_live_level import _slot_hours, _source_c_by_slot

    cost = float(pulp.value(model.prob.objective))
    for cid in cids:
        plan = model.live_store_plans[cid]
        source = _source_c_by_slot(plan, _slot_hours(matrix, len(plan.draw_kw_by_hour)))
        for slot, booked_kwh, heat_kwh in _charges(model, cid):
            end_c = _end_c(model, cid, slot)
            start_c = end_c - heat_kwh / float(plan.capacity_kwh_per_k)
            needed_kwh = physical_charge_kwh(plan, source[slot], start_c, end_c)
            cost += _extra_energy_cost_ct(
                model, matrix[slot], slot, needed_kwh - booked_kwh, fallback_k_push
            )
    return cost


def _capped_contexts(model: MilpHorizonModel, caps: dict[str, float]) -> dict[str, dict]:
    contexts = dict(model.thermal_contexts or {})
    for cid, cap in caps.items():
        plan = contexts[cid][LIVE_STORE_PLAN_KEY]
        contexts[cid] = {**contexts[cid], LIVE_STORE_PLAN_KEY: replace(plan, charge_cap_c=cap)}
    return contexts


def solve_weighing_hot_charges(
    solve: Callable[..., tuple | None],
    solve_args: dict[str, Any],
    *,
    import_caps: ImportCaps | None,
) -> tuple[tuple | None, dict[str, Any]]:
    """Solve with the hot charges weighed; returns the result and the arguments that gave it."""
    solved = solve(**solve_args, import_caps=import_caps)
    if solved is None:
        return None, solve_args
    model, matrix = solved[0], solve_args["matrix"]
    caps = hot_charge_caps_c(model, matrix)
    if not caps:
        return solved, solve_args
    capped_args = {**solve_args, "thermal_flex_contexts": _capped_contexts(model, caps)}
    capped = solve(**{**capped_args, "verbose": False}, import_caps=import_caps)
    names = ", ".join(f"{cid} bis {cap:.1f} °C" for cid, cap in sorted(caps.items()))
    if capped is None:
        logger.warning(
            "Wärmepumpe: Vergleichsplan ohne heiße Ladung (%s) nicht gelöst; der Plan mit "
            "heißer Ladung gilt ungeprüft.",
            names,
        )
        return solved, solve_args
    fallback = solve_args["k_push"]
    free_ct = corrected_cost_ct(model, matrix, list(caps), fallback)
    capped_ct = corrected_cost_ct(capped[0], matrix, list(caps), fallback)
    use_capped = capped_ct <= free_ct
    chosen = capped if use_capped else solved
    chosen[0].hot_charge_checks = {
        cid: {
            "chosen": CHOSEN_CAPPED if use_capped else CHOSEN_FREE,
            "cap_c": round(cap, 1),
            "free_cost_ct": round(free_ct, 2),
            "capped_cost_ct": round(capped_ct, 2),
        }
        for cid, cap in caps.items()
    }
    logger.info(
        "Wärmepumpe: heiße Ladung %s (Vergleichsplan %s: %.1f ct, heiß %.1f ct).",
        "lohnt sich nicht" if use_capped else "lohnt sich",
        names,
        capped_ct,
        free_ct,
    )
    return chosen, (capped_args if use_capped else solve_args)
