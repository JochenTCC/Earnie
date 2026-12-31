"""Live store plan as a MILP store level."""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import TYPE_CHECKING

from optimizer.thermal_live_cop import segment_cops, segment_edges_c
from optimizer.thermal_store_model import (
    STORE_SLACK_PENALTY_CENT_PER_KWH,
    StoreLevelModel,
    StoreSegment,
)

if TYPE_CHECKING:
    from optimizer.thermal_live_store import LiveStorePlan
    from optimizer.thermal_model import ThermalBand

# h
TERMINAL_WINDOW_H = 24.0

START_MARGIN_MAX_K = 2.0
START_MARGIN_CENT_PER_K_AND_HOUR = 2.0
RAISE_CENT_PER_K_AND_HOUR = 10.0

# h
COLLECTOR_LOOKAHEAD_H = 24.0


def hourly_electric_to_slot_energy_kwh(
    matrix: list, electric_by_hour: list[float]
) -> list[float]:
    """WP electric kWh per matrix slot from hourly electric (wall-clock hour from horizon start)."""
    from optimizer.charging_context import matrix_slot_datetime
    from optimizer.slot_duration import energy_kwh_from_kw

    if not matrix:
        return []
    start = matrix_slot_datetime(matrix, 0)
    energies: list[float] = []
    for index in range(len(matrix)):
        hour_offset = int((matrix_slot_datetime(matrix, index) - start).total_seconds() // 3600)
        if 0 <= hour_offset < len(electric_by_hour):
            # electric_by_hour is kWh per hour == mean kW over that hour.
            energies.append(float(energy_kwh_from_kw([electric_by_hour[hour_offset]])))
        else:
            energies.append(0.0)
    return energies


def _slot_hours(matrix: list, n_hours: int) -> list[int]:
    from optimizer.charging_context import matrix_slot_datetime

    if n_hours < 1:
        raise ValueError("Speicherplan ohne Stunden.")
    start = matrix_slot_datetime(matrix, 0)
    hours: list[int] = []
    for index in range(len(matrix)):
        hour = int((matrix_slot_datetime(matrix, index) - start).total_seconds() // 3600)
        if n_hours <= hour <= n_hours + 1:
            hour = n_hours - 1
        if not 0 <= hour < n_hours:
            raise ValueError(
                f"Speicherplan reicht nur {n_hours} h, Matrix-Slot {index} liegt in Stunde {hour}."
            )
        hours.append(hour)
    return hours


def live_store_level_model(matrix: list, plan: LiveStorePlan, dt_h: float) -> StoreLevelModel:
    """Store level of the Live MILP [kWh above the band minimum]."""
    if plan.capacity_kwh_per_k <= 0 or plan.jaz <= 0:
        raise ValueError("Speicherplan ohne Kapazität oder Wirkungsgrad: kein Speicherstand möglich.")
    if dt_h <= 0:
        raise ValueError("dt_h must be > 0")
    c = float(plan.capacity_kwh_per_k)
    t_min = float(plan.band.min_c)
    draw = _draw_with_building_need(plan, plan.hourly_draw_at_min_kw())
    need_kwh, need_cent = _raise_needs(matrix, plan, dt_h)
    hours = _slot_hours(matrix, len(draw))
    capacity = c * (plan.band_max_c - t_min)
    drain = [draw[hour] * dt_h for hour in hours]
    return StoreLevelModel(
        capacity_kwh=capacity,
        start_kwh=c * (float(plan.start_temp_c) - t_min),
        efficiency=float(plan.jaz),
        drain_kwh=drain,
        leak_per_slot=dt_h * float(plan.heat_loss_kw_per_k) * float(plan.capacity_share) / c,
        leak_ref_kwh=0.0,
        spill_max_kwh=[max(0.0, -float(plan.draw_kw_by_hour[hour])) * dt_h for hour in hours],
        segments=_live_store_segments(plan, hours, capacity),
        charge_limit_kwh=_collector_charge_limits(plan, drain, dt_h, capacity),
        charge_cap_kwh=_charge_cap_kwh(plan),
        charge_caps_kwh=_charge_caps_kwh(matrix, plan, dt_h),
        reserve_kwh=c * start_margin_k(plan.band) if plan.target_mapped else 0.0,
        reserve_cent_per_kwh=START_MARGIN_CENT_PER_K_AND_HOUR * dt_h / c,
        need_kwh=need_kwh,
        need_cent_per_kwh=need_cent,
    )


def _raise_needs(
    matrix: list, plan: LiveStorePlan, dt_h: float
) -> tuple[list[float], list[float]]:
    if not plan.raises:
        return [], []
    from optimizer.charging_context import matrix_slot_start

    step = timedelta(hours=dt_h)
    c = float(plan.capacity_kwh_per_k)
    ahead_cent = RAISE_CENT_PER_K_AND_HOUR * dt_h / c
    needs: list[float] = []
    cents: list[float] = []
    for index in range(len(matrix)):
        start = matrix_slot_start(matrix, index).astimezone(timezone.utc)
        active = [r for r in plan.raises if r.start <= start + step and r.end > start]
        top = max((r.setpoint_c for r in active), default=float(plan.band.setpoint_c))
        needs.append(c * max(0.0, top - float(plan.band.setpoint_c)))
        running = any(r.running for r in active)
        cents.append(STORE_SLACK_PENALTY_CENT_PER_KWH if running else ahead_cent)
    return needs, cents


def start_margin_k(band: ThermalBand) -> float:
    """Margin [K] of the plan above the band minimum (internal doc heat-control-sg-ready § 8.9)."""
    return min(START_MARGIN_MAX_K, 0.5 * float(band.tolerance_c))


def _draw_with_building_need(plan: LiveStorePlan, draw_kw: list[float]) -> list[float]:
    building = getattr(plan, "building", None)
    if building is None:
        return draw_kw
    space = plan.space_kw_by_hour
    need = building.need_kw_by_hour
    if len(space) < len(draw_kw) or len(need) < len(draw_kw):
        raise ValueError("Speicherplan: Raumwärme oder Gebäudebedarf kürzer als die Wärmeentnahme.")
    share = float(building.band.area_share)
    return [
        float(kw) - share * float(space[hour]) + float(need[hour])
        for hour, kw in enumerate(draw_kw)
    ]


def _source_c_by_slot(plan: LiveStorePlan, hours: list[int]) -> list[float]:
    held = plan.efficiency.source_temp_c
    return [float(plan.ambient_c[hour]) if held is None else float(held) for hour in hours]


def _live_store_segments(
    plan: LiveStorePlan, hours: list[int], capacity_kwh: float
) -> tuple[StoreSegment, ...]:
    if not plan.efficiency.by_temperature or capacity_kwh <= 0:
        return ()
    c = float(plan.capacity_kwh_per_k)
    edges = segment_edges_c(float(plan.band.min_c), float(plan.band.setpoint_c), plan.band_max_c)
    cops = segment_cops(plan.efficiency, edges, _source_c_by_slot(plan, hours))
    return tuple(
        StoreSegment(capacity_kwh=c * (edges[index + 1] - edges[index]), cop=cops[index])
        for index in range(len(edges) - 1)
    )


def _charge_cap_kwh(plan: LiveStorePlan) -> float | None:
    if plan.charge_cap_c is None:
        return None
    return float(plan.capacity_kwh_per_k) * (plan.charge_max_c - float(plan.band.min_c))


def _charge_caps_kwh(matrix: list, plan: LiveStorePlan, dt_h: float) -> list[float]:
    if not plan.raises or (plan.charge_cap_c is None and plan.band_released):
        return []
    from optimizer.charging_context import matrix_slot_start

    step = timedelta(hours=dt_h)
    c, t_min = float(plan.capacity_kwh_per_k), float(plan.band.min_c)
    starts = [matrix_slot_start(matrix, i).astimezone(timezone.utc) for i in range(len(matrix))]
    return [c * (plan.normal_max_at_c(start, start + step) - t_min) for start in starts]


def _collector_charge_limits(
    plan: LiveStorePlan, drain_kwh: list[float], dt_h: float, capacity_kwh: float
) -> list[float]:
    normal = float(plan.capacity_kwh_per_k) * (plan.setpoint_max_c - float(plan.band.min_c))
    collector = plan.collector_kw_by_hour
    if capacity_kwh <= normal + 1e-9 or not any(kw > 1e-9 for kw in collector):
        return []
    if len(collector) < len(plan.draw_kw_by_hour):
        raise ValueError("Speicherplan: Kollektorprognose kürzer als die Wärmeentnahme.")
    window = int(round(COLLECTOR_LOOKAHEAD_H / dt_h))
    limits: list[float] = []
    for slot in range(len(drain_kwh)):
        surplus = room = 0.0
        for drain in drain_kwh[slot + 1 : slot + 1 + window]:
            surplus -= drain
            room = max(room, surplus)
        limits.append(max(normal, capacity_kwh - room))
    if not any(limit < capacity_kwh - 1e-9 for limit in limits):
        return []
    return limits


def live_store_terminal_kwh(matrix: list, plan: LiveStorePlan, last_slot: int, dt_h: float) -> float:
    """Terminal level [kWh above the band minimum] of the Live store."""
    if not plan.store_temp_c:
        raise ValueError("Speicherplan ohne Temperaturverlauf: kein Endstand möglich.")
    c = float(plan.capacity_kwh_per_k)
    t_min = float(plan.band.min_c)
    cap = c * (plan.band_max_c - t_min)
    hours = _slot_hours(matrix, len(plan.store_temp_c))
    first = max(0, last_slot + 1 - int(round(TERMINAL_WINDOW_H / dt_h)))
    levels = [
        min(cap, max(0.0, c * (float(plan.store_temp_c[hours[slot]]) - t_min)))
        for slot in range(first, last_slot + 1)
    ]
    return sum(levels) / len(levels)


def map_forced_hours_to_slot_indices(
    matrix: list,
    forced_hour_flags: list[bool],
    *,
    eligible_indices: list[int] | None = None,
) -> list[int]:
    """Map hour flags onto matrix QH indices (wall-clock hour match from horizon start)."""
    from optimizer.charging_context import matrix_slot_datetime

    if not matrix or not forced_hour_flags:
        return []
    eligible = set(eligible_indices) if eligible_indices is not None else None
    start = matrix_slot_datetime(matrix, 0)
    forced_slots: list[int] = []
    for index, _row in enumerate(matrix):
        if eligible is not None and index not in eligible:
            continue
        slot_dt = matrix_slot_datetime(matrix, index)
        hour_offset = int((slot_dt - start).total_seconds() // 3600)
        if hour_offset < 0 or hour_offset >= len(forced_hour_flags):
            continue
        if forced_hour_flags[hour_offset]:
            forced_slots.append(index)
    return forced_slots
