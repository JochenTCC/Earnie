"""The example house of the Cockpit demo mode, planned by Earnie's own optimizer.

Pure functions, no Streamlit. The inputs of the story (prices, sun, household, heat, car) are
made up and written here; nothing is read from a plant, a house profile or recorded data.
What the house does with them is not written down anywhere: ``plan`` runs the same MILP as
the live service (``optimizer.milp.milp_horizon_schedule``) and books its schedule slot by
slot. A solve takes well under a second, so the demo plans again after every input.

Story: a sunny day between winter and summer followed by a dull one, 7:00 to 7:00. Power is
expensive in the morning and evening and cheap at night. The family car is away until 17:30,
comes home at 35 % and must be ready in the morning. The heat pump has to deliver a fixed
energy per part of the day and may choose when.

Simplifications: perfect forecast, fixed heat energy instead of a thermal house model.

``without_earnie`` is the same house with the same tariff, car, heat and sun: the car charges
as soon as it is plugged in, the heat pump runs evenly, the battery only takes surplus sun
and gives it back at once.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from functools import lru_cache

from optimizer import battery as bat
from optimizer.charging_schedule import BOOK_INDICES_KEY
from optimizer.milp import milp_horizon_schedule
from optimizer.scenario_planning_scope import planning_scenario_scope

SLOT_H = 0.25
SLOTS_PER_HOUR = 4
START_HOUR = 7
SLOT_COUNT = 41 * SLOTS_PER_HOUR  # to the end of the next day, for its sun and prices
LAST_INDEX = 24 * SLOTS_PER_HOUR  # the clock stops 24 hours after the start
ARRIVAL_INDEX = 42  # 17:30

EV_ID = "familienauto"
EV_CAPACITY_KWH = 55.0
EV_EFFICIENCY = 0.9
EV_SOC_ARRIVAL = 35.0
EV_MAX_KW = 7.0
FEED_IN_CT = 7.0
HEAT_KW = 1.6
_THRESHOLD_KW = 0.1  # planned battery power below this is no action
BATTERY_SOC_START = 45.0

# (from hour, value): the value applies up to the next entry.
_PRICES = (
    (0, 15.8), (1, 12.9), (2, 11.6), (3, 11.2), (4, 12.1), (5, 17.5), (6, 26.4), (7, 31.2),
    (8, 30.1), (9, 25.3), (10, 22.0), (11, 20.1), (12, 19.4), (13, 19.8), (14, 21.5),
    (15, 25.6), (16, 29.2), (17, 33.5), (18, 35.8), (19, 34.4), (20, 29.7), (21, 25.1),
    (22, 21.3), (23, 18.2),
)
_LOADS = ((0, 0.35), (6, 0.9), (9, 0.5), (12, 0.7), (14, 0.5), (17, 1.3), (21, 0.6))
_PV_PEAK_KW = (4.6, 1.2)  # story day, next day
CLOUD_PCT = (10.0, 90.0)  # sunny, then dull
# (first slot, end slot, kWh): heat the house needs in this part of the day.
_HEAT_BLOCKS = ((0, 40, 6.4), (40, 92, 6.4), (92, SLOT_COUNT, 6.4))

# Every key the optimizer would otherwise take from the installation is set here.
_BATTERY = {
    "battery_capacity_kwh": 10.0,
    "min_soc": 10.0,
    "max_soc": 100.0,
    "max_power_kw": 5.0,
    "efficiency": 0.95,
    "battery_wear": {
        "enabled": True,
        "replacement_cost_euro": 3000.0,
        "expected_cycles": 6000.0,
        "cycle_cost_fraction": 0.5,
    },
}
_HEAT_CONSUMERS = tuple(
    {
        "id": f"heat_{i}",
        "name": f"Wärmepumpe {i}",
        "type": "generic",
        "nominal_power_kw": HEAT_KW,
        "min_power_kw": HEAT_KW,
        "min_on_quarterhours": 4,
    }
    for i in range(len(_HEAT_BLOCKS))
)
_EV_CONSUMER = {
    "id": EV_ID,
    "name": "Familienauto",
    "type": "ev",
    "nominal_power_kw": EV_MAX_KW,
    "min_power_kw": 1.4,
    "min_on_quarterhours": 1,
    # Tells the optimizer that the wallbox power can be set; the name leads nowhere.
    "ehal_bindings": {"set_evcs_max_current": "example_house"},
    "charging_schedule": {
        "enabled": True,
        "milp": {
            "live_modus_a_min_remaining_kwh": 2.8,
            "tie_break_on_epsilon": 0.001,
            "tie_break_time_epsilon": 0.0001,
        },
    },
}
# Any date works: prices and sun depend on the clock only. No DST in this night.
_BASE = datetime(2027, 2, 4, START_HOUR)


@dataclass(frozen=True)
class CarWish:
    """What the household wants from the car; slots count from the start of the story."""

    ready_index: int | None  # ready before this slot; None: no charging planned
    target_soc: float
    charge_now: bool = False


@dataclass(frozen=True)
class HouseSlot:
    """One quarter hour; SoC values at its start, battery > 0 charges, grid > 0 buys."""

    price_ct: float
    pv_kw: float
    load_kw: float
    heat_kw: float
    ev_kw: float
    battery_kw: float
    battery_command: str
    battery_soc: float
    ev_soc: float

    @property
    def grid_kw(self) -> float:
        used = self.load_kw + self.heat_kw + self.ev_kw + self.battery_kw
        return round(used - self.pv_kw, 2) + 0.0  # no -0.0

    @property
    def cost_euro(self) -> float:
        price = self.price_ct if self.grid_kw > 0 else FEED_IN_CT
        return self.grid_kw * price * SLOT_H / 100.0


DEFAULT_WISH = CarWish(ready_index=LAST_INDEX, target_soc=80.0)


def slot_clock(index: int) -> tuple[int, time]:
    """(day, time of day) of a slot; day 0 is the day the story starts."""
    moment = _moment(index)
    return (moment.date() - _BASE.date()).days, moment.time()


def slot_index(day: int, clock: time) -> int:
    """Slot that starts at (or holds) ``clock`` on the story's ``day``."""
    minutes = day * 24 * 60 + clock.hour * 60 + clock.minute - START_HOUR * 60
    return minutes // 15


def _moment(index: int) -> datetime:
    return _BASE + timedelta(hours=index * SLOT_H)


def _table(table: tuple[tuple[int, float], ...], hour: float) -> float:
    return [value for start, value in table if start <= hour][-1]


def _pv_kw(day: int, hour: float) -> float:
    if not 7.5 <= hour <= 17.5:
        return 0.0
    return round(_PV_PEAK_KW[day] * math.sin(math.pi * (hour - 7.5) / 10.0), 2) + 0.0


def _matrix(first: int) -> list[dict]:
    rows = []
    for index in range(first, SLOT_COUNT):
        day, clock = slot_clock(index)
        hour = clock.hour + clock.minute / 60.0
        rows.append(
            {
                "hour": clock.hour,
                "slot_datetime": _moment(index),
                "expected_p_pv": _pv_kw(day, hour),
                "expected_p_act": _table(_LOADS, hour),
                "k_act": _table(_PRICES, hour),
                "k_push_act": FEED_IN_CT,
            }
        )
    return rows


def _ev_kwh(target_soc: float, soc: float) -> float:
    """Energy from the wall for the missing charge."""
    return max(0.0, target_soc - soc) / 100.0 * EV_CAPACITY_KWH / EV_EFFICIENCY


def _ev_soc_after(soc: float, ev_kw: float) -> float:
    return soc + ev_kw * SLOT_H * EV_EFFICIENCY / EV_CAPACITY_KWH * 100.0


def _window(start: int, end: int, first: int) -> dict:
    """Charging context that allows exactly the story slots ``start`` .. ``end`` (exclusive).

    The allowed slots are named one by one: the optimizer reads a window given as clock times
    in full hours only.
    """
    return {
        "active": True,
        "deadline": _moment(SLOT_COUNT),
        BOOK_INDICES_KEY: list(range(max(start, first) - first, max(end, first) - first)),
    }


def _needs(past: tuple[HouseSlot, ...], ev_soc: float, wish: CarWish) -> tuple[dict, dict]:
    """Open energy (kWh) and allowed slots of every flexible device from here on."""
    first = len(past)
    remaining: dict[str, float] = {}
    contexts: dict[str, dict] = {}
    for consumer, (start, end, kwh) in zip(_HEAT_CONSUMERS, _HEAT_BLOCKS):
        done = sum(slot.heat_kw for slot in past[start:end]) * SLOT_H
        remaining[consumer["id"]] = max(0.0, kwh - done) if first < end else 0.0
        contexts[consumer["id"]] = _window(start, end, first)
    start = max(first, ARRIVAL_INDEX)
    end = start if wish.ready_index is None else min(wish.ready_index, SLOT_COUNT)
    kwh = _ev_kwh(wish.target_soc, ev_soc)
    if wish.charge_now:  # no room to wait: the window is as short as full power allows
        end = min(end, start + math.ceil(kwh / (EV_MAX_KW * SLOT_H)))
    remaining[EV_ID] = kwh if end > start else 0.0
    contexts[EV_ID] = _window(start, end, first)
    return remaining, contexts


def _solve(first: int, matrix: list[dict], soc: float, remaining: dict, contexts: dict) -> list[dict]:
    with planning_scenario_scope({}):  # nothing from the live house profile
        schedule = milp_horizon_schedule(
            matrix,
            soc,
            battery_params=dict(_BATTERY),
            k_push=FEED_IN_CT,
            consumers=[dict(c) for c in (*_HEAT_CONSUMERS, _EV_CONSUMER)],
            consumer_remaining_kwh=remaining,
            charging_contexts=contexts,
            filter_contexts={},
            thermal_flex_contexts={},
        )
    if len(schedule) != len(matrix):  # the optimizer answers a failed solve with one slot
        raise ValueError(f"Das Beispielhaus ließ sich ab Viertelstunde {first} nicht planen.")
    return schedule


def _battery_step(soc: float, power_kw: float) -> tuple[float, float]:
    """(SoC after the slot, power that fits into the battery's limits)."""
    return bat.apply_soc_change(
        soc, power_kw, _BATTERY["battery_capacity_kwh"], _BATTERY["efficiency"],
        _BATTERY["min_soc"], _BATTERY["max_soc"], dt_h=SLOT_H,
    )


def _battery_control(planned: dict, surplus_kw: float, soc: float) -> tuple[float, str]:
    """(battery power, command) the live service would derive from the plan for one slot.

    Same cases as ``optimizer.battery.derive_control_from_milp_plan`` (which takes its
    threshold from the installation): forced charging from the grid, the discharge block, or
    the battery's own automatic mode, which takes surplus sun at once and covers the house.
    Forced discharge into the grid is left out: it never pays at this feed-in price.
    """
    milp = planned["milp_plan"]
    charge = float(milp["p_charge"])
    if charge > _THRESHOLD_KW and float(milp["p_grid_buy"]) > _THRESHOLD_KW:
        return charge, bat.steuerbefehl_for_mode(bat.MODE_ZWANGS_LADEN, round(charge, 1))
    if (
        surplus_kw < -_THRESHOLD_KW
        and float(milp["p_discharge"]) < _THRESHOLD_KW
        and soc > _BATTERY["min_soc"] + 2.0
    ):
        return 0.0, bat.steuerbefehl_for_mode(bat.MODE_ENTLADESPERRE)
    limit = _BATTERY["max_power_kw"]
    return bat.clamp_power(surplus_kw, limit), bat.steuerbefehl_for_mode(bat.MODE_AUTOMATIK)


@lru_cache(maxsize=256)
def plan(past: tuple[HouseSlot, ...], wish: CarWish) -> tuple[HouseSlot, ...]:
    """The whole story: ``past`` as it happened, then a new plan for the rest.

    ValueError when the optimizer finds no plan.
    """
    first = len(past)
    soc, ev_soc = BATTERY_SOC_START, EV_SOC_ARRIVAL
    if past:
        soc, _ = _battery_step(past[-1].battery_soc, past[-1].battery_kw)
        ev_soc = _ev_soc_after(past[-1].ev_soc, past[-1].ev_kw)
    matrix = _matrix(first)
    remaining, contexts = _needs(past, ev_soc, wish)
    slots = list(past)
    for row, planned in zip(matrix, _solve(first, matrix, soc, remaining, contexts)):
        powers = planned.get("consumer_powers") or {}
        surplus = row["expected_p_pv"] - row["expected_p_act"] - sum(powers.values())
        battery_kw, command = _battery_control(planned, surplus, soc)
        next_soc, battery_kw = _battery_step(soc, battery_kw)
        slot = HouseSlot(
            price_ct=row["k_act"],
            pv_kw=row["expected_p_pv"],
            load_kw=row["expected_p_act"],
            heat_kw=round(sum(powers.get(c["id"], 0.0) for c in _HEAT_CONSUMERS), 2),
            ev_kw=round(powers.get(EV_ID, 0.0), 2),
            battery_kw=round(battery_kw, 2) + 0.0,  # no -0.0
            battery_command=command,
            battery_soc=soc,
            ev_soc=ev_soc,
        )
        slots.append(slot)
        soc, ev_soc = next_soc, _ev_soc_after(ev_soc, slot.ev_kw)
    return tuple(slots)


def without_earnie(slots: tuple[HouseSlot, ...], target_soc: float) -> tuple[HouseSlot, ...]:
    """The same house without Earnie (see the module docstring)."""
    soc, ev_soc = BATTERY_SOC_START, EV_SOC_ARRIVAL
    result = []
    for index, slot in enumerate(slots):
        start, end, kwh = next(b for b in _HEAT_BLOCKS if b[0] <= index < b[1])
        heat = kwh / ((end - start) * SLOT_H)
        ev = min(EV_MAX_KW, _ev_kwh(target_soc, ev_soc) / SLOT_H) if index >= ARRIVAL_INDEX else 0.0
        surplus = slot.pv_kw - slot.load_kw - heat - ev
        limit = _BATTERY["max_power_kw"]
        next_soc, battery = _battery_step(soc, bat.clamp_power(surplus, limit))
        result.append(
            HouseSlot(
                price_ct=slot.price_ct, pv_kw=slot.pv_kw, load_kw=slot.load_kw, heat_kw=heat,
                ev_kw=ev, battery_kw=battery, battery_command="", battery_soc=soc, ev_soc=ev_soc,
            )
        )
        soc, ev_soc = next_soc, _ev_soc_after(ev_soc, ev)
    return tuple(result)


def cost_euro(slots: tuple[HouseSlot, ...], end: int) -> float:
    """Power bought minus power sold from the start up to slot ``end`` (exclusive)."""
    return sum(slot.cost_euro for slot in slots[:end])
