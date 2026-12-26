"""Reference flex of the baseline: L1 shaped profile and L2 rule-based timing.

Split out of ``optimizer.sim_baseline`` (still re-exported there). Spec
internal doc ``rule-based-reference``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping, NamedTuple, Sequence
from zoneinfo import ZoneInfo

import numpy as np

import config
from optimizer import battery as bat
from optimizer.consumer_power import power_limits_kw
from optimizer.hp_store import HpStoreBalance, house_flow_bounds_kwh, next_hp_levels_kwh
from optimizer.rod_store import RodStoreBalance, next_level_kwh
from optimizer.slot_duration import DEFAULT_DT_H


_ENERGY_EPSILON_KWH = 1e-3


class ShapedFlex(NamedTuple):
    """Reference flex of one window: kW per slot, and the consumers without a shape."""

    per_slot: list[dict[str, float]]
    no_shape_ids: list[str]


def _spread_with_power_cap(
    desired_kw: dict[int, float],
    eligible: list[int],
    max_kw: float,
) -> tuple[dict[int, float], float]:
    """Cap at ``max_kw``: excess moves to the next eligible slots, then to earlier ones.

    Returns ``(kw_by_slot, undelivered_kw)``; both passes keep the slot's own energy first.
    """
    out: dict[int, float] = {}
    carry = 0.0
    for t in eligible:
        wanted = desired_kw.get(t, 0.0) + carry
        out[t] = min(max_kw, wanted)
        carry = wanted - out[t]
    for t in reversed(eligible):
        if carry <= 0.0:
            break
        added = min(max_kw - out[t], carry)
        out[t] += added
        carry -= added
    return out, carry


def _desired_shape_kw(
    target: float,
    eligible: list[int],
    shape_kw: list[float] | None,
    dt_h: float,
) -> tuple[dict[int, float], bool]:
    """Desired kW per eligible slot from the shape scaled to ``target``; True = no shape energy.

    Without shape energy the target starts at nominal at the first eligible slot.
    """
    shape_sum = sum(max(0.0, float(shape_kw[t])) for t in eligible) if shape_kw else 0.0
    if target <= 0.0:
        return {}, False
    if shape_sum > 1e-6:
        scale = target / (shape_sum * dt_h)
        return {t: max(0.0, float(shape_kw[t])) * scale for t in eligible}, False
    return ({eligible[0]: target / dt_h} if eligible else {}), True


def build_shaped_flex_kw_per_slot(
    slot_count: int,
    consumers: list[dict],
    targets_kwh: dict[str, float],
    shapes_kw: dict[str, list[float]],
    eligible_by_consumer: dict[str, list[int]],
) -> ShapedFlex:
    """Reference timing per consumer: its real shape, scaled to the target, capped at nominal.

    Target > 0 without shape energy in the eligible slots: nominal power from the start of
    the eligible slots ("switch on and run"), reported in ``no_shape_ids``. A target the
    eligible slots cannot deliver raises with the missing kWh. Pure.
    """
    dt_h = float(DEFAULT_DT_H)
    per_slot: list[dict[str, float]] = [{} for _ in range(slot_count)]
    no_shape_ids: list[str] = []
    for consumer in consumers:
        cid = consumer["id"]
        target = float(targets_kwh.get(cid, 0.0) or 0.0)
        eligible = eligible_by_consumer.get(cid, [])
        _, max_kw = power_limits_kw(consumer)
        desired, no_shape = _desired_shape_kw(target, eligible, shapes_kw.get(cid), dt_h)
        if no_shape:
            no_shape_ids.append(str(cid))
        delivered, undelivered_kw = _spread_with_power_cap(desired, eligible, max_kw)
        missing_kwh = undelivered_kw * dt_h if desired else target
        if missing_kwh > _ENERGY_EPSILON_KWH:
            raise ValueError(
                f"Referenz-Fenster: Verbraucher '{cid}' erreicht sein Ziel von {target:.3f} kWh "
                f"nicht, es fehlen {missing_kwh:.3f} kWh ({len(eligible)} zulässige Slots, "
                f"max. {max_kw:g} kW)."
            )
        for t in range(slot_count):
            per_slot[t][cid] = delivered.get(t, 0.0)
    return ShapedFlex(per_slot, no_shape_ids)


SURPLUS_CONSUMER_FIRST = "consumer_first"
SURPLUS_BATTERY_FIRST = "battery_first"
DEFAULT_RULE_PARAMS = {
    "lock_quantile": 0.75,
    "surplus_priority": SURPLUS_CONSUMER_FIRST,
}
_PRICE_EPSILON_CENT = 1e-9
_POWER_EPSILON_KW = 1e-9


class RuleBasedFlex(NamedTuple):
    """L2 flex of one window.

    ``no_shape_ids``: as in ``ShapedFlex``. ``no_published_block_ids``: cheapest-block
    consumers that kept their real timing because no start had all prices published.
    ``truncated_lock_slots``: slots whose price lock ran on a horizon cut by the data's end.
    """

    per_slot: list[dict[str, float]]
    no_shape_ids: list[str]
    no_published_block_ids: list[str]
    truncated_lock_slots: int


def _is_nonexistent_local_slot(slot_dt: datetime) -> bool:
    """True inside the spring DST gap of the planning timezone."""
    tz = ZoneInfo(config.get_planning_timezone())
    round_trip = slot_dt.replace(tzinfo=tz).astimezone(timezone.utc).astimezone(tz)
    return round_trip.replace(tzinfo=None) != slot_dt


def _price_before_spring_gap(slot_dt: datetime, price_series: dict[datetime, float]) -> float | None:
    """Price of the last real slot before the spring DST gap, for a wall-clock slot inside it.

    The SE grid keeps the four 02:xx slots of the spring day (wall-clock approximation) and the
    market data fill them with the previous price (``data.market_prices``); a cycle placed over
    them is priced the same way. None when no slot within the hour before has a price.
    """
    step = timedelta(hours=float(DEFAULT_DT_H))
    current = slot_dt - step
    for _ in range(int(round(timedelta(hours=1) / step))):
        if current in price_series:
            return float(price_series[current])
        current -= step
    return None


def _last_published_stop(slot_dt: datetime) -> datetime:
    """End (exclusive) of the last day-ahead day published at ``slot_dt``."""
    from data.backtesting_prices import last_day_ahead_calendar_date

    return datetime.combine(
        last_day_ahead_calendar_date(slot_dt) + timedelta(days=1), datetime.min.time()
    )


def _lock_horizon_truncated(slot_dt: datetime, price_series: dict[datetime, float]) -> bool:
    step = timedelta(hours=float(DEFAULT_DT_H))
    return max(price_series) + step < _last_published_stop(slot_dt)


def available_slot_prices(
    slot_dt: datetime,
    price_series: dict[datetime, float],
) -> list[float]:
    """End-customer prices known at ``slot_dt``: the slot up to its last published day-ahead day.

    The range ends early only at the end of the series (spec § 4.2); a gap inside it raises.
    """
    stop = _last_published_stop(slot_dt)
    last_known = max(price_series)
    step = timedelta(hours=float(DEFAULT_DT_H))
    prices: list[float] = []
    current = slot_dt
    if current > last_known:
        raise ValueError(
            f"Referenz-Regeln: Kein Endkundenpreis für {current:%Y-%m-%d %H:%M}, "
            f"die Preisdaten enden {last_known:%Y-%m-%d %H:%M}."
        )
    while current < stop and current <= last_known:
        price = price_series.get(current)
        if price is not None:
            prices.append(float(price))
        elif not _is_nonexistent_local_slot(current):
            raise ValueError(
                f"Referenz-Regeln: Kein Endkundenpreis für {current:%Y-%m-%d %H:%M} "
                f"(nötig für die Preissperre um {slot_dt:%Y-%m-%d %H:%M})."
            )
        current += step
    return prices


def _price_locked(
    slot_dt: datetime,
    price_series: dict[datetime, float],
    quantile: float,
) -> bool:
    """Strictly above the quantile of the available prices: a flat tariff never locks."""
    prices = available_slot_prices(slot_dt, price_series)
    return prices[0] > float(np.quantile(prices, quantile)) + _PRICE_EPSILON_CENT


def _validated_rule_params(rule_params: dict) -> tuple[float, str]:
    quantile = float(rule_params["lock_quantile"])
    priority = rule_params["surplus_priority"]
    if not 0.0 <= quantile <= 1.0:
        raise ValueError(f"lock_quantile muss in [0, 1] liegen, nicht {quantile}.")
    if priority not in (SURPLUS_CONSUMER_FIRST, SURPLUS_BATTERY_FIRST):
        raise ValueError(f"Unbekannte surplus_priority {priority!r}.")
    return quantile, priority


def _is_ev_consumer(consumer: dict) -> bool:
    """House-profile EVs carry the type, config consumers only the charging schedule."""
    schedule = consumer.get("charging_schedule") or {}
    return consumer.get("type") == "ev" or bool(schedule.get("enabled"))


def _surplus_threshold_kw(consumer: dict, max_kw: float) -> float:
    """Start threshold: the configured minimum, else an EV modulates and others run on/off."""
    min_kw = float(consumer.get("min_power_kw") or 0.0)
    if min_kw > 0.0:
        return min_kw
    return 0.0 if _is_ev_consumer(consumer) else max_kw


@dataclass
class RuleHpStore:
    """A heat pump's store in L2: the MILP's own balance (``optimizer.hp_store``, spec § 4.8).

    The pump's heat (electricity × the slot's COP) fills the level, the year model's heat and the
    leak empty it, between 0 and the capacity. ``power_bounds_kw`` says what the pump may draw in
    a slot so the level stays inside; ``book`` moves the level by what it drew. Call ``book`` for
    every slot of the book, the store also empties while the pump is off.

    Like L3: ``balance`` is the window's bound, its heat per day scaled to the day's target
    (``thermal_flex_store._hp_drain_scaled_to_days``); ``carry_balance`` is the unscaled balance
    the SE carries the level with (``anchor_step.hp_store_levels_after_window``).
    ``next_window_level_kwh`` is what the next window starts from.

    With the building beside the store (HeatControl P6, ``balance.house``) the house is a
    second level: ``house_kwh`` / ``carry_house_kwh``, split by ``next_hp_levels_kwh``.
    """

    balance: HpStoreBalance
    level_kwh: float
    carry_balance: HpStoreBalance | None = None
    carry_level_kwh: float = 0.0
    house_kwh: float = 0.0
    carry_house_kwh: float = 0.0

    @property
    def next_window_level_kwh(self) -> float:
        return self.level_kwh if self.carry_balance is None else self.carry_level_kwh

    @property
    def next_window_house_kwh(self) -> float | None:
        """The building's level for the next window; None without a building level."""
        if self.balance.house is None:
            return None
        return self.house_kwh if self.carry_balance is None else self.carry_house_kwh

    def _level_without_heat_kwh(self, t: int) -> float:
        return self.balance.after_leak_kwh(self.level_kwh) - self.balance.drain_kwh[t]

    def power_bounds_kw(self, t: int) -> tuple[float, float]:
        """(least power that keeps the level ≥ 0, most power that keeps it ≤ the capacity)."""
        heat_per_kw = self.balance.cop[t] * float(DEFAULT_DT_H)
        if heat_per_kw <= 0.0:
            return 0.0, 0.0
        rest = self._level_without_heat_kwh(t)
        # The building can take heat or give it back (HeatControl P6); 0 without one.
        _free, least, most = house_flow_bounds_kwh(self.balance, self.house_kwh, t)
        low = max(0.0, (least - rest) / heat_per_kw)
        high = max(0.0, (self.balance.capacity_kwh - rest + most) / heat_per_kw)
        return low, high

    def book(self, t: int, power_kw: float) -> None:
        heat_kwh = power_kw * float(DEFAULT_DT_H) * self.balance.cop[t]
        self.level_kwh, self.house_kwh = next_hp_levels_kwh(
            self.balance, self.level_kwh, self.house_kwh, heat_kwh, t
        )
        if self.carry_balance is not None:
            carry_heat_kwh = power_kw * float(DEFAULT_DT_H) * self.carry_balance.cop[t]
            self.carry_level_kwh, self.carry_house_kwh = next_hp_levels_kwh(
                self.carry_balance, self.carry_level_kwh, self.carry_house_kwh, carry_heat_kwh, t
            )


@dataclass
class _RuleConsumer:
    """Deferral queue of one consumer: delivered + backlog + later planned = target.

    ``store``: a heat pump's store bound (spec § 4.8); None for every other consumer.
    """

    cid: str
    planned_kw: list[float]
    eligible: list[int]
    max_kw: float
    price_lock: bool
    surplus: bool
    threshold_kw: float
    min_on_slots: int
    backlog_kwh: float = 0.0
    hold_slots: int = 0
    waits_for_surplus: bool = False
    store: RuleHpStore | None = None

    def later_kwh(self, t: int) -> float:
        return sum(self.planned_kw[s] for s in self.eligible if s > t) * float(DEFAULT_DT_H)

    def draw(self, kwh: float, t: int) -> None:
        """Take delivered energy from the backlog, then from the back of the later profile."""
        from_backlog = min(kwh, self.backlog_kwh)
        self.backlog_kwh -= from_backlog
        missing = kwh - from_backlog
        dt_h = float(DEFAULT_DT_H)
        for s in reversed(self.eligible):
            if missing <= 0.0 or s <= t:
                break
            taken = min(missing, self.planned_kw[s] * dt_h)
            self.planned_kw[s] -= taken / dt_h
            missing -= taken

    def base_power_kw(self, t: int, locked: bool) -> float:
        """Planned energy and backlog unless locked, and never below the deadline's need.

        With a store: an empty store runs the pump through a lock, a full one holds back the
        backlog; the deadline's need still wins over a full store (same energy, spec § 3.1).
        """
        dt_h = float(DEFAULT_DT_H)
        self.backlog_kwh += self.planned_kw[t] * dt_h
        self.planned_kw[t] = 0.0
        slots_after = sum(1 for s in self.eligible if s > t)
        later_kwh = self.later_kwh(t)
        needed_kw = max(
            0.0, (self.backlog_kwh + later_kwh - slots_after * self.max_kw * dt_h) / dt_h
        )
        wanted_kw = 0.0 if locked else self.backlog_kwh / dt_h
        power_kw = max(wanted_kw, needed_kw)
        if self.store is not None:
            low_kw, high_kw = self.store.power_bounds_kw(t)
            open_kw = (self.backlog_kwh + later_kwh) / dt_h
            power_kw = max(power_kw, min(low_kw, open_kw))
            power_kw = min(power_kw, max(high_kw, needed_kw))
        power_kw = min(self.max_kw, power_kw)
        self.draw(power_kw * dt_h, t)
        return power_kw

    def surplus_extra_kw(self, t: int, power_kw: float, available_kw: float) -> float:
        """Extra power from the surplus; ``min_on_slots`` holds a started run."""
        if available_kw > _POWER_EPSILON_KW and available_kw >= self.threshold_kw:
            wanted_kw = min(self.max_kw, available_kw)
            self.hold_slots = self.min_on_slots - 1
        elif self.hold_slots > 0:
            wanted_kw = min(self.max_kw, max(self.threshold_kw, available_kw))
            self.hold_slots -= 1
        else:
            return 0.0
        dt_h = float(DEFAULT_DT_H)
        open_kwh = self.backlog_kwh + self.later_kwh(t)
        extra_kw = min(max(0.0, wanted_kw - power_kw), open_kwh / dt_h)
        if self.store is not None:
            extra_kw = min(extra_kw, max(0.0, self.store.power_bounds_kw(t)[1] - power_kw))
        self.draw(extra_kw * dt_h, t)
        return extra_kw


@dataclass
class SurplusRod:
    """Heating rod beside a fuel source in L2: on / off on the export left at the meter (spec § 4.3).

    It has no target and no deadline. ``balance``: the same store as the MILP's (η = 1), and like
    there it never runs part of a slot. Call ``run_kw`` for every slot of the book, the store also
    empties while the rod is off. ``level_kwh`` is what the next window starts from.
    """

    cid: str
    nominal_kw: float
    eligible: list[int]
    balance: RodStoreBalance
    level_kwh: float

    def run_kw(self, t: int, export_kw: float) -> float:
        heat_kwh = self.nominal_kw * float(DEFAULT_DT_H)
        drain_kwh = self.balance.drain_kwh[t]
        runs = (
            t in self.eligible
            and self.balance.has_demand(t)
            and export_kw >= self.nominal_kw - _POWER_EPSILON_KW
            and self.level_kwh + heat_kwh - drain_kwh <= self.balance.capacity_kwh + _ENERGY_EPSILON_KWH
        )
        self.level_kwh = next_level_kwh(
            self.level_kwh, heat_kwh if runs else 0.0, drain_kwh, self.balance.capacity_kwh
        )
        return self.nominal_kw if runs else 0.0


def _contiguous_runs(indices: list[int]) -> list[list[int]]:
    runs: list[list[int]] = []
    for index in indices:
        if runs and runs[-1][-1] == index - 1:
            runs[-1].append(index)
        else:
            runs.append([index])
    return runs


def _block_slot_price(slot_dt: datetime, price_series: dict[datetime, float]) -> float:
    """Price of one slot of a candidate block; inside the spring DST gap the price before it."""
    price = price_series.get(slot_dt)
    if price is None and _is_nonexistent_local_slot(slot_dt):
        price = _price_before_spring_gap(slot_dt, price_series)
    if price is None:
        raise ValueError(
            f"Referenz-Regeln: Kein Endkundenpreis für {slot_dt:%Y-%m-%d %H:%M} "
            "(nötig für den günstigsten Block)."
        )
    return price


def _block_cost(
    cycle: list[float],
    first: int,
    matrix: list[dict],
    price_series: dict[datetime, float],
) -> float:
    total = 0.0
    for offset, power_kw in enumerate(cycle):
        slot_dt = matrix[first + offset]["slot_datetime"]
        price = _block_slot_price(slot_dt, price_series)
        total += power_kw * float(price)
    return total


def _published_block_costs(
    cycle: list[float],
    eligible: list[int],
    matrix: list[dict],
    price_series: dict[datetime, float],
) -> dict[int, float]:
    """Cost per block start whose prices were all published when its window opened."""
    from data.backtesting_prices import last_day_ahead_calendar_date

    costs: dict[int, float] = {}
    for run in _contiguous_runs(eligible):
        published_until = last_day_ahead_calendar_date(matrix[run[0]]["slot_datetime"])
        for first in run[: max(0, len(run) - len(cycle) + 1)]:
            if matrix[first + len(cycle) - 1]["slot_datetime"].date() <= published_until:
                costs[first] = _block_cost(cycle, first, matrix, price_series)
    return costs


def _move_to_cheapest_block(
    planned_kw: list[float],
    eligible: list[int],
    matrix: list[dict],
    price_series: dict[datetime, float],
) -> bool:
    """Move the cycle to its cheapest start, judged on the prices published at window opening.

    Keeps the real start on a tie. Returns False when no start had all prices published.
    """
    active = [t for t in eligible if planned_kw[t] > 0.0]
    if not active:
        return True
    start, end = active[0], active[-1]
    cycle = planned_kw[start : end + 1]
    costs = _published_block_costs(cycle, eligible, matrix, price_series)
    if not costs:
        return False
    best = min(costs, key=lambda first: (costs[first], first))
    if start in costs and costs[start] <= costs[best] + _PRICE_EPSILON_CENT:
        return True
    for t in range(start, end + 1):
        planned_kw[t] = 0.0
    for offset, power_kw in enumerate(cycle):
        planned_kw[best + offset] = power_kw
    return True


def _rule_consumer(
    consumer: dict,
    planned_kw: list[float],
    eligible: list[int],
) -> _RuleConsumer:
    """Rules per consumer type (spec § 4.1). Cheapest block and fixed load run as planned."""
    _, max_kw = power_limits_kw(consumer)
    fixed_timing = bool(consumer.get("continuous_load") or consumer.get("generic_flex_window"))
    thermal = consumer.get("type") in ("thermal_annual", "thermal_rc")
    is_ev = _is_ev_consumer(consumer)
    return _RuleConsumer(
        cid=consumer["id"],
        planned_kw=planned_kw,
        eligible=eligible,
        max_kw=max_kw,
        price_lock=not fixed_timing and not is_ev,
        surplus=not fixed_timing and (is_ev or thermal),
        threshold_kw=_surplus_threshold_kw(consumer, max_kw),
        min_on_slots=max(1, int(consumer.get("min_on_quarterhours", 1) or 1)),
        waits_for_surplus=is_ev and not fixed_timing,
    )


def _export_left_kw(net_kw: float, soc: float, battery_params: dict) -> float:
    """What goes to the grid after the battery took its part of ``net_kw``."""
    _, batt_kw = bat.vendor_mode_step(soc, net_kw, battery_params, dt_h=DEFAULT_DT_H)
    return max(0.0, net_kw - max(0.0, batt_kw))


def _available_surplus_kw(
    consumer_id: str,
    net_before_flex_kw: float,
    slot_kw: dict[str, float],
    priority: str,
    soc: float,
    battery_params: dict,
) -> float:
    """Surplus the consumer sees, its own power included: before or after the battery."""
    if priority == SURPLUS_CONSUMER_FIRST:
        others_kw = sum(kw for cid, kw in slot_kw.items() if cid != consumer_id)
        return net_before_flex_kw - others_kw
    net_kw = net_before_flex_kw - sum(slot_kw.values())
    return slot_kw[consumer_id] + _export_left_kw(net_kw, soc, battery_params)


def _rule_states(
    matrix: list[dict],
    eligible_by_consumer: dict[str, list[int]],
    consumers: list[dict],
    shaped: ShapedFlex,
    price_series: dict[datetime, float],
    hp_stores: Mapping[str, RuleHpStore],
) -> tuple[list[_RuleConsumer], list[str]]:
    """Deferral queue per consumer (cheapest block moved first) and the ids without a block."""
    no_published_block_ids: list[str] = []
    states: list[_RuleConsumer] = []
    for consumer in consumers:
        cid = consumer["id"]
        eligible = eligible_by_consumer.get(cid, [])
        planned_kw = [slot[cid] for slot in shaped.per_slot]
        if (
            consumer.get("generic_flex_window")
            and not consumer.get("continuous_load")
            and not _move_to_cheapest_block(planned_kw, eligible, matrix, price_series)
        ):
            no_published_block_ids.append(str(cid))
        state = _rule_consumer(consumer, planned_kw, eligible)
        state.store = hp_stores.get(str(cid))
        states.append(state)
    return states, no_published_block_ids


def _base_powers_for_slot(
    states: list[_RuleConsumer],
    t: int,
    slot_dt: datetime,
    slot_kw: dict[str, float],
    price_series: dict[datetime, float],
    quantile: float,
) -> tuple[list[_RuleConsumer], int]:
    """Base power of every consumer eligible in slot ``t``; (running, truncated lock slots)."""
    locked: bool | None = None
    truncated_lock_slots = 0
    running: list[_RuleConsumer] = []
    for state in states:
        if t not in state.eligible:
            state.hold_slots = 0
            continue
        running.append(state)
        if state.price_lock and locked is None:
            locked = _price_locked(slot_dt, price_series, quantile)
            truncated_lock_slots += _lock_horizon_truncated(slot_dt, price_series)
        holds = state.waits_for_surplus or bool(state.price_lock and locked)
        slot_kw[state.cid] = state.base_power_kw(t, holds)
    return running, truncated_lock_slots


def _add_surplus_powers(
    running: list[_RuleConsumer],
    t: int,
    net_before_flex_kw: float,
    slot_kw: dict[str, float],
    priority: str,
    soc: float,
    battery_params: dict,
) -> None:
    for state in running:
        if state.surplus:
            available_kw = _available_surplus_kw(
                state.cid, net_before_flex_kw, slot_kw, priority, soc, battery_params
            )
            slot_kw[state.cid] += state.surplus_extra_kw(t, slot_kw[state.cid], available_kw)


def _check_rule_targets(
    states: list[_RuleConsumer],
    targets_kwh: dict[str, float],
    per_slot: list[dict[str, float]],
    dt_h: float,
) -> None:
    for state in states:
        target = float(targets_kwh.get(state.cid, 0.0) or 0.0)
        delivered = sum(slot[state.cid] for slot in per_slot) * dt_h
        if abs(target - delivered) > _ENERGY_EPSILON_KWH:
            raise ValueError(
                f"Referenz-Regeln: Verbraucher '{state.cid}' erreicht sein Ziel von "
                f"{target:.3f} kWh nicht, es fehlen {target - delivered:.3f} kWh."
            )


def build_rule_based_flex_kw_per_hour(
    matrix: list[dict],
    targets_kwh: dict[str, float],
    eligible_by_consumer: dict[str, list[int]],
    consumers: list[dict],
    shapes_kw: dict[str, list[float]],
    price_series: dict[datetime, float],
    rule_params: dict,
    *,
    book_indices: list[int],
    battery_params: dict,
    initial_soc: float,
    surplus_rods: Sequence[SurplusRod] = (),
    hp_stores: Mapping[str, RuleHpStore] | None = None,
) -> RuleBasedFlex:
    """L2: standard rules move the energy of the L1 profile, the total per consumer stays exact.

    Spec internal doc ``rule-based-reference`` § 4. ``price_series``: end-customer price per
    slot, up to the last published day-ahead day of the book's last slot or the end of the
    data. An EV waits for the surplus or its deadline; other consumers equal
    ``build_shaped_flex_kw_per_slot`` when no rule fires. ``surplus_rods`` come last in a slot
    and only take what would be exported, so they change neither the others nor the battery.
    ``hp_stores``: consumer id → the heat pump's store, which bounds what its rules move
    (§ 4.8); its level follows every slot of the book. A missing price inside the series or an
    undeliverable target raises.
    """
    quantile, priority = _validated_rule_params(rule_params)
    hp_stores = hp_stores or {}
    shaped = build_shaped_flex_kw_per_slot(
        len(matrix), consumers, targets_kwh, shapes_kw, eligible_by_consumer
    )
    states, no_published_block_ids = _rule_states(
        matrix, eligible_by_consumer, consumers, shaped, price_series, hp_stores
    )

    dt_h = float(DEFAULT_DT_H)
    per_slot: list[dict[str, float]] = [
        {state.cid: 0.0 for state in states} | {rod.cid: 0.0 for rod in surplus_rods}
        for _ in range(len(matrix))
    ]
    soc = float(initial_soc)
    truncated_lock_slots = 0
    for t in book_indices:
        row = matrix[t]
        slot_kw = per_slot[t]
        running, truncated = _base_powers_for_slot(
            states, t, row["slot_datetime"], slot_kw, price_series, quantile
        )
        truncated_lock_slots += truncated
        net_before_flex_kw = float(row["expected_p_pv"]) - bat.effective_p_act(row, battery_params)
        _add_surplus_powers(
            running, t, net_before_flex_kw, slot_kw, priority, soc, battery_params
        )
        for rod in surplus_rods:
            net_kw = net_before_flex_kw - sum(slot_kw.values())
            slot_kw[rod.cid] = rod.run_kw(t, _export_left_kw(net_kw, soc, battery_params))
        for state in states:
            if state.store is not None:
                state.store.book(t, slot_kw[state.cid])
        soc, _ = bat.vendor_mode_step(
            soc, net_before_flex_kw - sum(slot_kw.values()), battery_params, dt_h=DEFAULT_DT_H
        )

    _check_rule_targets(states, targets_kwh, per_slot, dt_h)
    return RuleBasedFlex(
        per_slot, shaped.no_shape_ids, no_published_block_ids, truncated_lock_slots
    )
