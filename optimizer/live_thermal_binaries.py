"""Binary slots of Live thermal consumers."""
from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any

import pulp

if TYPE_CHECKING:
    from optimizer.milp_horizon import MilpHorizonModel

logger = logging.getLogger(__name__)

LIVE_THERMAL_BINARY_HOURS = 3.0


def live_thermal_binary_slots(dt_h: float) -> int:
    """Number of leading slots with binary thermal on-variables."""
    if dt_h <= 0:
        raise ValueError(f"Slotdauer muss positiv sein (ist {dt_h:g} h).")
    return int(math.ceil(LIVE_THERMAL_BINARY_HOURS / float(dt_h) - 1e-9))


def relax_far_live_thermal_binaries(
    model: MilpHorizonModel,
    matrix: list[dict[str, Any]],
    book_indices: list[int] | None,
) -> list[str]:
    """Relax the far on-variables; returns the ids of the relaxed consumers."""
    from optimizer.live_cycle_scope import is_live_thermal_planning
    from optimizer.thermal_flex_base import is_thermal_flex_consumer
    from optimizer.thermal_flex_context import is_heating_rod_consumer
    from optimizer.thermal_rc_live import is_live_thermal_rc_store

    if book_indices is not None or not is_live_thermal_planning(matrix):
        return []
    first_relaxed = live_thermal_binary_slots(float(model.dt_h))
    relaxed: list[str] = []
    for consumer in model.planned_consumers:
        cid = str(consumer["id"])
        if cid not in model.consumer_on:
            continue
        if not (
            is_thermal_flex_consumer(consumer)
            or is_heating_rod_consumer(consumer)
            or is_live_thermal_rc_store(consumer, matrix, book_indices)
        ):
            continue
        on_vars = model.consumer_on[cid]
        far_vars = list(on_vars[first_relaxed:])
        if cid in model.consumer_pv_follow:
            far_vars += model.consumer_pv_follow[cid][first_relaxed:]
        for var in far_vars:
            var.cat = pulp.LpContinuous
            var.lowBound, var.upBound = 0, 1
        if len(on_vars) > first_relaxed:
            relaxed.append(cid)
    if relaxed:
        logger.debug(
            "Live: Ein/Aus von %s ab Slot %d als Laufzeitanteil geplant.",
            ", ".join(relaxed),
            first_relaxed,
        )
    return relaxed


def is_relaxed_on_var(var: Any) -> bool:
    """True for an on-variable that is a share of the slot."""
    return getattr(var, "cat", pulp.LpInteger) == pulp.LpContinuous
