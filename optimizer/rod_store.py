"""SE: heat store of a heating rod."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from optimizer.slot_duration import DEFAULT_DT_H
from optimizer.thermal_coupled import normalize_heat_storage
from optimizer.thermal_model import capacity_kwh_per_k_from_volume

if TYPE_CHECKING:
    from data.modeled_climate import ModeledClimateContext

ROD_STORE_START_KEY = "_rod_store_start_kwh"
STORE_BALANCE_CONTEXT_KEY = "store_balance"
_NO_HEAT_KWH = 1e-9


def next_level_kwh(level_kwh: float, heat_kwh: float, drain_kwh: float, capacity_kwh: float) -> float:
    """Level [kWh] after one slot."""
    return min(capacity_kwh, max(0.0, level_kwh + heat_kwh - drain_kwh))


@dataclass(frozen=True)
class RodStoreBalance:
    """``drain_kwh``: source heat per slot of the matrix."""

    capacity_kwh: float
    start_kwh: float
    drain_kwh: list[float]

    def has_demand(self, slot: int) -> bool:
        return self.drain_kwh[slot] > _NO_HEAT_KWH


def rod_store_capacity_kwh(parent: dict) -> float:
    """Heat [kWh] the store holds between its lower limit and its setpoint."""
    thermal = parent.get("thermal") or parent
    storage = normalize_heat_storage(thermal.get("heat_storage"))
    if storage is None:
        raise ValueError(
            f"Heizstab an '{parent.get('id')}': kein Wärmespeicher (heat_storage im Heizsystem)."
        )
    return capacity_kwh_per_k_from_volume(storage["volume_liters"]) * storage["tolerance_c"]


def rod_store_balance(
    matrix: list[dict],
    rod_id: str,
    parent: dict,
    house_profile: dict,
    *,
    start_levels_kwh: dict[str, float] | None,
    climate: ModeledClimateContext | None,
) -> RodStoreBalance:
    """Balance of one rod over ``matrix``."""
    from optimizer.thermal_flex_context import thermal_daily_heat_kwh_for_date

    capacity = rod_store_capacity_kwh(parent)
    heat_by_day: dict[date, float] = {}
    drain: list[float] = []
    for row in matrix:
        day = row["date"]
        if day not in heat_by_day:
            heat_by_day[day] = thermal_daily_heat_kwh_for_date(parent, house_profile, day, climate=climate)
        drain.append(heat_by_day[day] * float(DEFAULT_DT_H) / 24.0)
    start = float((start_levels_kwh or {}).get(rod_id, 0.0))
    return RodStoreBalance(capacity_kwh=capacity, start_kwh=min(start, capacity), drain_kwh=drain)
