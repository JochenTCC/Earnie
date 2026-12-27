"""Fixed load inside the SE energy balance."""
from __future__ import annotations

from datetime import datetime
from typing import NamedTuple

from optimizer.filter_context import logged_native_filter_windows, native_filter_kw_at
from optimizer.slot_duration import DEFAULT_DT_H


def is_continuous_load(consumer: dict) -> bool:
    """MILP consumer flagged as continuous load with a positive nominal power."""
    return bool(consumer.get("continuous_load")) and float(
        consumer.get("nominal_power_kw", 0.0) or 0.0
    ) > 0.0


def continuous_load_kw(consumers: list | None) -> dict[str, float]:
    """``{consumer_id: nominal_kw}`` of every continuous load among ``consumers``."""
    return {
        str(consumer["id"]): float(consumer["nominal_power_kw"])
        for consumer in consumers or []
        if is_continuous_load(consumer)
    }


class FixedLoadWindows(NamedTuple):
    """Resolved fixed loads of one consumer list."""

    native_filter: dict[str, tuple[float, float, float]]
    continuous: dict[str, float]

    def __bool__(self) -> bool:
        return bool(self.native_filter or self.continuous)


def resolve_fixed_load_windows(consumers: list | None) -> FixedLoadWindows:
    return FixedLoadWindows(
        native_filter=logged_native_filter_windows(consumers or []),
        continuous=continuous_load_kw(consumers),
    )


def fixed_load_kw_at(windows: FixedLoadWindows, slot_dt: datetime) -> dict[str, float]:
    """Fixed kW per consumer in ``slot_dt`` (empty when nothing is booked)."""
    out = native_filter_kw_at(windows.native_filter, slot_dt)
    out.update(windows.continuous)
    return out


def adjust_targets_for_continuous_load(
    targets: dict[str, float],
    consumers: list | None,
    credit_slots: int,
) -> dict[str, float]:
    """Targets without the fixed continuous energy of ``credit_slots``."""
    continuous = continuous_load_kw(consumers)
    if not continuous:
        return targets
    adjusted = dict(targets)
    for cid, kw in continuous.items():
        if cid not in adjusted:
            continue
        booked_kwh = kw * float(DEFAULT_DT_H) * int(credit_slots)
        adjusted[cid] = max(0.0, float(adjusted[cid]) - booked_kwh)
    return adjusted
