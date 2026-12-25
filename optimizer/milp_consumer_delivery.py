"""MILP consumer delivery feasibility, urgent ASAP, diagnostics."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

import pulp

from .charging_context import (
    asap_indices_for_urgent_min,
    charging_schedule_enabled,
    latest_start_datetime,
    schedule_indices_for_consumer,
    split_eligible_by_urgent_deadline,
    summarize_urgent_rule_usage,
)
from .consumer_power import power_limits_kw
from .filter_context import (
    apply_slot_availability_constraints,
    consumer_flex_eligible_indices,
)
from .generic_flex_context import (
    consumer_generic_eligible_indices,
    generic_flex_window,
)
from .milp_consumer_vars import (
    _min_on_hours,
    _planned_consumer_kwh_in_slots,
)
from .thermal_flex_context import is_heating_rod_consumer, is_thermal_flex_consumer
from .thermal_rc_live import is_live_thermal_rc_store
from .slot_duration import DEFAULT_DT_H

if TYPE_CHECKING:
    from .milp_horizon import MilpHorizonModel

logger = logging.getLogger(__name__)

def _max_deliverable_kwh(
    consumer: dict,
    eligible_indices: list[int],
    *,
    dt_h: float,
) -> float:
    _, max_kw = power_limits_kw(consumer)
    return len(eligible_indices) * max_kw * float(dt_h)


def generic_block_slots(eligible_indices: list[int], min_on_slots: int) -> list[int]:
    """Slots of ``eligible_indices`` that lie in a contiguous run of at least ``min_on_slots``.

    A generic flex consumer runs in whole blocks of ``min_on_quarterhours`` slots. Eligible
    slots in a run shorter than one block cannot deliver anything, so they are no capacity:
    a cycle that would start there has to end outside the eligible window (for example the
    one hour of a 2.5 h run that is still inside a book ending at 08:00).
    """
    min_slots = max(1, int(min_on_slots))
    ordered = sorted(set(int(index) for index in eligible_indices))
    blocks: list[int] = []
    run: list[int] = []
    for index in ordered:
        if run and index != run[-1] + 1:
            if len(run) >= min_slots:
                blocks.extend(run)
            run = []
        run.append(index)
    if len(run) >= min_slots:
        blocks.extend(run)
    return blocks


def deliverable_indices(
    consumer: dict,
    eligible_indices: list[int],
    book_indices: list[int] | None = None,
    free_indices: list[int] | None = None,
) -> list[int]:
    """Eligible slots that can really deliver: inside the book, and for a generic flex
    consumer only those in a run of at least one ``min_on`` block (``generic_block_slots``).

    ``free_indices`` (consumer with a native time program): all slots outside that program. A
    run may go on past the eligible ones, for example past midnight, but not into the program.
    """
    indices = list(eligible_indices)
    if book_indices is not None:
        book = set(book_indices)
        indices = [index for index in indices if index in book]
    if generic_flex_window(consumer):
        return generic_block_slots(indices, _min_on_hours(consumer))
    if free_indices is not None:
        blocks = set(generic_block_slots(free_indices, _min_on_hours(consumer)))
        return [index for index in indices if index in blocks]
    return indices


def _slots_outside_native_program(
    horizon: int, filter_ctx: dict | None, book_indices: list[int] | None
) -> list[int] | None:
    """Horizon slots a pool filter may use; ``None`` without a native time program."""
    blocked = set((filter_ctx or {}).get("blocked_indices") or [])
    if not blocked:
        return None
    allowed = range(horizon) if book_indices is None else book_indices
    return [index for index in allowed if index not in blocked]


def _keep_ev_inside_its_window(
    model: MilpHorizonModel, consumer: dict, eligible: list[int]
) -> None:
    """No charging before the car is here and none after its deadline.

    The delivery constraint is a lower bound only: with a negative import price or PV that has
    to go somewhere, the plan otherwise charges a car that is away.
    """
    last = max(eligible) + _min_on_hours(consumer) - 1
    apply_slot_availability_constraints(
        model.prob,
        model.consumer_on,
        consumer,
        list(range(model.horizon)),
        list(range(min(eligible), last + 1)),
        model.consumer_p,
        model.consumer_pv_follow,
    )


POOL_EV_SHORTFALL_CENT_PER_KWH = 1000.0


def _add_delivery_target(
    model: MilpHorizonModel, consumer: dict, eligible: list[int], target_kwh: float
) -> None:
    """At least ``target_kwh`` in the eligible slots.

    Cars without a fixed wallbox share the free ones, so two of them may not fit together. Their
    target can fall short at a price far above every tariff; a hard one would lose the whole plan.
    """
    from house_config.wallboxes import VIEW_POOL_KEY

    delivered = _delivery_energy_expr(model, consumer, eligible)
    if not consumer.get(VIEW_POOL_KEY):
        model.prob += delivered >= target_kwh
        return
    shortfall = pulp.LpVariable(
        f"ev_pool_shortfall_{consumer['id']}", lowBound=0, upBound=target_kwh
    )
    model.prob += delivered + shortfall >= target_kwh
    model.prob.setObjective(model.prob.objective + POOL_EV_SHORTFALL_CENT_PER_KWH * shortfall)


def _eligible_slot_labels(matrix: list, eligible_indices: list[int]) -> list[str]:
    from .charging_context import matrix_slot_start

    labels: list[str] = []
    for index in eligible_indices:
        if 0 <= index < len(matrix):
            labels.append(matrix_slot_start(matrix, index).strftime("%m-%d %H:%M"))
    return labels


def _diagnostics_planned_entry(
    consumer: dict,
    *,
    matrix: list,
    horizon: int,
    schedule_indices: list[int],
    charging_contexts: dict[str, dict],
    filters: dict[str, dict],
    target: float,
    base_entry: dict,
) -> dict:
    """Fill delivery-diagnostics fields for a planned consumer with target > 0."""
    cid = consumer["id"]
    entry = dict(base_entry)
    ctx = charging_contexts.get(cid)
    consumer_indices = schedule_indices_for_consumer(
        matrix, horizon, schedule_indices, consumer, ctx
    )
    eligible = consumer_flex_eligible_indices(
        matrix[:horizon],
        consumer,
        consumer_indices,
        ctx,
        filters.get(cid),
    )
    if generic_flex_window(consumer):
        generic_eligible = set(
            consumer_generic_eligible_indices(
                matrix[:horizon],
                consumer,
                consumer_indices,
            )
        )
        eligible = [index for index in eligible if index in generic_eligible]
    _, max_kw = power_limits_kw(consumer)
    deliverable = deliverable_indices(consumer, eligible)
    max_deliverable = _max_deliverable_kwh(
        consumer, deliverable, dt_h=DEFAULT_DT_H
    )
    effective_target = min(target, max_deliverable)
    entry.update(
        {
            "eligible_count": len(eligible),
            "deliverable_count": len(deliverable),
            "eligible_slots": _eligible_slot_labels(matrix, eligible),
            "max_kw": round(float(max_kw), 3),
            "max_deliverable_kwh": round(max_deliverable, 3),
            "effective_target_kwh": round(effective_target, 3),
            "target_gap_kwh": round(target - effective_target, 3),
        }
    )
    return entry


def delivery_constraint_diagnostics(
    matrix: list,
    remaining: dict[str, float],
    schedule_indices: list[int],
    charging_contexts: dict[str, dict],
    consumers: list,
    filter_contexts: dict[str, dict] | None = None,
    verbose: bool = False,
) -> dict[str, dict]:
    """Liefer-Nebenbedingungen je Verbraucher (ohne MILP-Lösung)."""
    filters = filter_contexts or {}
    horizon = len(matrix)
    planned = filter_feasible_consumers(
        consumers,
        remaining,
        matrix[:horizon],
        schedule_indices,
        verbose,
        charging_contexts,
        filters,
    )
    planned_ids = {consumer["id"] for consumer in planned}
    result: dict[str, dict] = {}

    for consumer in consumers:
        cid = consumer["id"]
        target = float(remaining.get(cid, 0.0) or 0.0)
        entry: dict = {
            "planned": cid in planned_ids,
            "remaining_kwh": round(target, 3),
            "min_on_hours": _min_on_hours(consumer),
            "generic_flex": generic_flex_window(consumer) is not None,
        }
        if target <= 0 or cid not in planned_ids:
            result[cid] = entry
            continue
        result[cid] = _diagnostics_planned_entry(
            consumer,
            matrix=matrix,
            horizon=horizon,
            schedule_indices=schedule_indices,
            charging_contexts=charging_contexts,
            filters=filters,
            target=target,
            base_entry=entry,
        )
    return result


def _delivery_energy_expr(
    model: MilpHorizonModel,
    consumer: dict,
    eligible_indices: list[int],
):
    cid = consumer["id"]
    dt_h = float(model.dt_h)
    if cid in model.consumer_p:
        return pulp.lpSum(model.consumer_p[cid][t] for t in eligible_indices) * dt_h
    charge_kw = model.consumer_milp_charge_kw[cid]
    return (
        pulp.lpSum(
            charge_kw * model.consumer_on[cid][t]
            for t in eligible_indices
        )
        * dt_h
    )


def _log_infeasible_consumer_warning(
    consumer: dict,
    *,
    target: float,
    capacity_indices: list[int],
    eligible: list[int],
    filters: dict[str, dict],
    cid: str,
) -> None:
    sched_hint = ""
    if charging_schedule_enabled(consumer):
        sched_hint = f" ({len(eligible)} h im Ladezeitfenster)"
    elif filters.get(cid, {}).get("blocked_indices"):
        sched_hint = f" ({len(eligible)} h außerhalb nativem Filterfenster)"
    logger.warning(
        "%s: Ziel (%.2f kWh) nicht vollständig erreichbar "
        "mit %s h à %.2f kW%s – lade mit Best-Effort.",
        consumer["name"],
        target,
        len(capacity_indices),
        power_limits_kw(consumer)[1],
        sched_hint,
    )


def filter_feasible_consumers(
    consumers: list,
    remaining_kwh: dict[str, float],
    matrix: list,
    schedule_indices: list[int],
    verbose: bool,
    charging_contexts: dict[str, dict] | None,
    filter_contexts: dict[str, dict] | None = None,
    *,
    dt_h: float = DEFAULT_DT_H,
) -> list:
    """Entfernt Verbraucher, deren Ziel im verbleibenden Horizont nicht erreichbar ist."""
    from .slot_duration import validate_dt_h

    dt_h = validate_dt_h(dt_h)
    feasible = []
    contexts = charging_contexts or {}
    filters = filter_contexts or {}
    horizon = len(matrix)
    for consumer in consumers:
        cid = consumer["id"]
        target = remaining_kwh.get(cid, 0.0)
        if target <= 0:
            continue
        ctx = contexts.get(cid)
        if ctx is not None and not ctx.get("active", True):
            continue
        consumer_indices = schedule_indices_for_consumer(
            matrix, horizon, schedule_indices, consumer, ctx
        )
        eligible = consumer_flex_eligible_indices(
            matrix, consumer, consumer_indices, ctx, filters.get(cid)
        )
        capacity_indices = eligible if eligible else consumer_indices
        max_deliverable = _max_deliverable_kwh(
            consumer, deliverable_indices(consumer, capacity_indices), dt_h=dt_h
        )
        if target > max_deliverable + 1e-6 and verbose:
            _warn_unreachable_target(
                consumer,
                target=target,
                capacity_indices=capacity_indices,
                eligible=eligible,
                filters=filters,
                cid=cid,
            )
        feasible.append(consumer)
    return feasible


def _warn_unreachable_target(
    consumer: dict,
    *,
    target: float,
    capacity_indices: list[int],
    eligible: list[int],
    filters: dict[str, dict],
    cid: str,
) -> None:
    """Best-effort warning for a target the horizon cannot deliver (consumer stays planned)."""
    from .thermal_flex_context import is_thermal_flex_consumer

    # Thermal_annual uses day/forced constraints, not this remaining delivery path.
    if is_thermal_flex_consumer(consumer):
        return
    _log_infeasible_consumer_warning(
        consumer,
        target=target,
        capacity_indices=capacity_indices,
        eligible=eligible,
        filters=filters,
        cid=cid,
    )


def _parse_charging_deadline(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    return datetime.fromisoformat(text)


def _add_urgent_min_asap_constraint(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    consumer: dict,
    ctx: dict | None,
    *,
    max_kw: float,
) -> None:
    """Hard ASAP delivery for SOC-Min-Immediate floor (independent of weekday window)."""
    urgent_min = float((ctx or {}).get("urgent_min_kwh") or 0.0)
    if urgent_min <= 1e-9 or max_kw <= 1e-9:
        return
    deadline = _parse_charging_deadline((ctx or {}).get("deadline"))
    asap = asap_indices_for_urgent_min(
        matrix,
        horizon=model.horizon,
        urgent_min_kwh=urgent_min,
        max_kw=max_kw,
        deadline=deadline,
    )
    if not asap:
        return
    effective_urgent = min(
        urgent_min, _max_deliverable_kwh(consumer, asap, dt_h=model.dt_h)
    )
    if effective_urgent <= 1e-9:
        return
    model.prob += _delivery_energy_expr(model, consumer, asap) >= effective_urgent


def consumer_delivery_eligible_indices(
    matrix: list[dict[str, Any]],
    horizon: int,
    consumer: dict,
    schedule_indices: list[int],
    ctx: dict | None,
    filter_ctx: dict | None,
) -> tuple[list[int], list[int]]:
    """``(candidate, eligible)`` slots of one consumer's delivery in the horizon.

    Charging window minus native filter slots, intersected with the generic flex window.
    Also the window source of the SE reference ladder (same windows as the MILP).
    """
    consumer_indices = schedule_indices_for_consumer(
        matrix, horizon, schedule_indices, consumer, ctx
    )
    eligible = consumer_flex_eligible_indices(
        matrix[:horizon],
        consumer,
        consumer_indices,
        ctx,
        filter_ctx,
    )
    if generic_flex_window(consumer):
        generic_eligible = set(
            consumer_generic_eligible_indices(
                matrix[:horizon],
                consumer,
                consumer_indices,
            )
        )
        eligible = [index for index in eligible if index in generic_eligible]
    return consumer_indices, eligible


def _resolve_delivery_eligible_indices(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    consumer: dict,
    schedule_indices: list[int],
    ctx: dict | None,
    filters: dict[str, dict],
) -> list[int]:
    consumer_indices, eligible = consumer_delivery_eligible_indices(
        matrix, model.horizon, consumer, schedule_indices, ctx, filters.get(consumer["id"])
    )
    return apply_slot_availability_constraints(
        model.prob,
        model.consumer_on,
        consumer,
        consumer_indices,
        eligible,
        model.consumer_p,
        model.consumer_pv_follow,
    )


def _add_one_consumer_delivery_constraints(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    consumer: dict,
    remaining: dict[str, float],
    schedule_indices: list[int],
    charging_contexts: dict[str, dict],
    filters: dict[str, dict],
    verbose: bool,
    book_indices: list[int] | None = None,
) -> None:
    cid = consumer["id"]
    target = remaining.get(cid, 0.0)
    if target <= 0:
        return
    ctx = charging_contexts.get(cid)
    eligible = _resolve_delivery_eligible_indices(
        model, matrix, consumer, schedule_indices, ctx, filters
    )
    if not eligible:
        if verbose:
            logger.warning(
                "%s: Kein zulässiges Ladezeitfenster im Horizont – Flex-Laden übersprungen.",
                consumer["name"],
            )
        return
    _, max_kw = power_limits_kw(consumer)
    # Only slots inside the book count (``block_flex_outside_book`` forces the rest to 0),
    # and a generic flex consumer needs room for a whole block. Otherwise the constraint
    # would be infeasible and the whole step would fall back to the automatic mode; the
    # undelivered energy stays in the remaining target of the next step.
    free = _slots_outside_native_program(model.horizon, filters.get(cid), book_indices)
    deliverable = deliverable_indices(consumer, eligible, book_indices, free)
    max_deliverable = _max_deliverable_kwh(
        consumer, deliverable, dt_h=model.dt_h
    )
    if max_deliverable <= 1e-9:
        if verbose:
            logger.warning(
                "%s: Ziel (%.2f kWh) in diesem Schritt nicht lieferbar (%s zulässige Slots, "
                "kein ganzer Block von %s Slots im Buch) – bleibt im Restziel.",
                consumer["name"],
                target,
                len(eligible),
                _min_on_hours(consumer),
            )
        return
    effective_target = min(target, max_deliverable)
    _add_delivery_target(model, consumer, eligible, effective_target)
    if ctx is not None:
        _keep_ev_inside_its_window(model, consumer, eligible)
    _add_urgent_min_asap_constraint(
        model,
        matrix,
        consumer,
        ctx,
        max_kw=max_kw,
    )


def block_flex_outside_book(
    model: MilpHorizonModel,
    book_indices: list[int] | None,
) -> None:
    """Explicit book slice (SE sunrise [SA₁, SA₂)): no flex consumer runs outside it.

    Delivery constraints only cover eligible slots; without this block the solver
    may park flex energy in unbooked slots (gap tolerance), which is then lost.
    """
    if book_indices is None:
        return
    horizon_indices = list(range(model.horizon))
    for consumer in model.planned_consumers:
        apply_slot_availability_constraints(
            model.prob,
            model.consumer_on,
            consumer,
            horizon_indices,
            list(book_indices),
            model.consumer_p,
            model.consumer_pv_follow,
        )


def _add_consumer_delivery_constraints(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    remaining: dict[str, float],
    schedule_indices: list[int],
    charging_contexts: dict[str, dict],
    verbose: bool,
    *,
    filter_contexts: dict[str, dict] | None = None,
    book_indices: list[int] | None = None,
) -> None:
    filters = filter_contexts or {}
    for consumer in model.planned_consumers:
        # Thermal day targets and the heating rod's caps live in thermal_flex_context.
        if is_thermal_flex_consumer(consumer) or is_heating_rod_consumer(consumer):
            continue
        # Live pool: band over the whole horizon (thermal_rc_live), not a today-only delivery.
        if is_live_thermal_rc_store(consumer, matrix, book_indices):
            continue
        _add_one_consumer_delivery_constraints(
            model,
            matrix,
            consumer,
            remaining,
            schedule_indices,
            charging_contexts,
            filters,
            verbose,
            book_indices,
        )


def _collect_urgent_rule_observability(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    remaining: dict[str, float],
    schedule_indices: list[int],
    charging_contexts: dict[str, dict],
    filter_contexts: dict[str, dict] | None = None,
) -> dict[str, dict]:
    """Ermittelt pro Verbraucher, ob die urgent-Nebenbedingung den Plan beeinflusst."""
    filters = filter_contexts or {}
    observability: dict[str, dict] = {}
    for consumer in model.planned_consumers:
        cid = consumer["id"]
        target = remaining.get(cid, 0.0)
        if target <= 0:
            continue
        ctx = charging_contexts.get(cid) or {}
        deadline = _parse_charging_deadline(ctx.get("deadline"))
        if deadline is None:
            continue
        consumer_indices = schedule_indices_for_consumer(
            matrix, model.horizon, schedule_indices, consumer, ctx
        )
        eligible = consumer_flex_eligible_indices(
            matrix[: model.horizon],
            consumer,
            consumer_indices,
            ctx,
            filters.get(cid),
        )
        if not eligible:
            continue
        _, max_kw = power_limits_kw(consumer)
        max_deliverable = _max_deliverable_kwh(
            consumer, eligible, dt_h=model.dt_h
        )
        effective_target = min(target, max_deliverable)
        pre_urgent, urgent = split_eligible_by_urgent_deadline(
            matrix[: model.horizon],
            eligible,
            deadline,
            effective_target,
            max_kw,
        )
        if not pre_urgent and not urgent:
            continue
        must_start = latest_start_datetime(deadline, effective_target, max_kw)
        observability[cid] = summarize_urgent_rule_usage(
            pre_urgent_indices=pre_urgent,
            urgent_indices=urgent,
            effective_target_kwh=effective_target,
            planned_pre_urgent_kwh=_planned_consumer_kwh_in_slots(
                model, consumer, pre_urgent
            ),
            planned_urgent_kwh=_planned_consumer_kwh_in_slots(model, consumer, urgent),
            deadline=deadline,
            must_start=must_start,
        )
    return observability


def _log_urgent_rule_observability(observability: dict[str, dict]) -> None:
    for cid, summary in observability.items():
        role = summary.get("role")
        if role == "nicht_aktiv":
            continue
        logger.debug(
            "urgent-Regel [%s]: %s — Ziel %.3f kWh, optional geplant %.3f kWh, "
            "urgent geplant %.3f kWh (must_start=%s, deadline=%s)",
            cid,
            role,
            summary.get("target_kwh", 0.0),
            summary.get("planned_pre_urgent_kwh", 0.0),
            summary.get("planned_urgent_kwh", 0.0),
            summary.get("must_start", "?"),
            summary.get("deadline", "?"),
        )
