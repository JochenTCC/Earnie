"""Carried house state of the Live heat plan: indoor temperature and hot water that is owed.

Every Live cycle plans the house from its start temperature. Without a room sensor that was the
target temperature in each cycle, so heat put off to a cheaper hour was forgotten and heat
already delivered was planned again. The simulated temperature is now carried from cycle to cycle
(``house_states`` in ``flexible_consumers_state.json``): the plan leaves its step model in the
cycle scope, ``register_consumer_delivery`` steps it with the electricity of the slot.

Order of the start temperature: mapped room sensor, carried state, target temperature.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ehal.heat_fields import KIND_ROOM_TEMP
from optimizer.thermal_house import step_house_hour, vent_house_temp

logger = logging.getLogger(__name__)

STATE_KEY = "house_states"
MAX_GAP = timedelta(hours=2)
"""A state older than this is dropped: nothing is known about the heat of that time."""
ROOM_TEMP_MIN_C = 5.0
ROOM_TEMP_MAX_C = 40.0

SOURCE_ROOM = "room_sensor"
SOURCE_CARRIED = "carried"
SOURCE_TARGET = "target"

_SCOPE_KEY = "live_house_step"


@dataclass(frozen=True)
class HouseState:
    """``hot_water_owed_kwh``: heat for hot water the heat pump did not deliver yet (below 0:
    delivered ahead). Only used without a heat store; the store holds the hot water otherwise."""

    temp_c: float
    hot_water_owed_kwh: float = 0.0
    source: str = SOURCE_TARGET


@dataclass(frozen=True)
class HouseStep:
    """Start state of a cycle's plan and how the house goes on from it: ``advance(state,
    electric_kw, hours)`` with the weather of the plan's first hour."""

    start_at: datetime
    start: HouseState
    advance: Callable[[HouseState, float, float], HouseState]


def _plausible_room_temp(consumer: dict, room_temp_c: float | None) -> float | None:
    if room_temp_c is None:
        return None
    if ROOM_TEMP_MIN_C <= float(room_temp_c) <= ROOM_TEMP_MAX_C:
        return float(room_temp_c)
    logger.warning(
        "Heizung '%s': Raumtemperatur (%s) %.1f °C ist unplausibel (%.0f–%.0f °C) – der Plan "
        "startet mit der berechneten Haustemperatur.",
        consumer.get("id") or "?",
        KIND_ROOM_TEMP,
        float(room_temp_c),
        ROOM_TEMP_MIN_C,
        ROOM_TEMP_MAX_C,
    )
    return None


def _carried_state(cid: str, slot_start: datetime) -> HouseState | None:
    from optimizer.charging_resolve import _load_consumer_state_json

    entry = (_load_consumer_state_json().get(STATE_KEY) or {}).get(cid)
    if not entry:
        return None
    start_at = datetime.fromisoformat(entry["start_at"])
    end_at = datetime.fromisoformat(entry["end_at"])
    at = slot_start.replace(tzinfo=None)
    if at == start_at:
        # A second run in the same quarter hour plans from the same start again.
        return HouseState(entry["start_temp_c"], entry["start_owed_kwh"], SOURCE_CARRIED)
    if end_at <= at <= end_at + MAX_GAP:
        return HouseState(entry["end_temp_c"], entry["end_owed_kwh"], SOURCE_CARRIED)
    logger.info(
        "Heizung '%s': berechnete Haustemperatur von %s passt nicht zum Slot %s – der Plan "
        "startet bei der Solltemperatur.",
        cid,
        entry["end_at"],
        at.isoformat(timespec="minutes"),
    )
    return None


def start_state(
    consumer: dict, *, slot_start: datetime, target_temp_c: float, room_temp_c: float | None
) -> HouseState:
    """State the plan starts with: room sensor, carried state, else the target temperature."""
    carried = _carried_state(str(consumer.get("id") or ""), slot_start)
    room = _plausible_room_temp(consumer, room_temp_c)
    if room is not None:
        owed = carried.hot_water_owed_kwh if carried else 0.0
        return HouseState(room, owed, SOURCE_ROOM)
    return carried or HouseState(float(target_temp_c))


def remember_step(consumer: dict, step: HouseStep) -> None:
    """Keep the plan's step model for the booking at the end of this Live cycle."""
    from optimizer.live_cycle_scope import cycle_memo

    cycle_memo((_SCOPE_KEY, str(consumer.get("id") or "")), lambda: step)


def remembered_step(cid: str) -> HouseStep | None:
    from optimizer.live_cycle_scope import cycle_memo, in_live_cycle

    return cycle_memo((_SCOPE_KEY, cid), lambda: None) if in_live_cycle() else None


def step_house(
    temp_c: float,
    *,
    heat_kw: float,
    hours: float,
    ambient_c: float,
    gain_kw: float,
    house_c: float,
    house_h: float,
    target_temp_c: float,
) -> float:
    """The house after ``hours``; it is aired only when it would get warmer than the limit."""
    next_hour = step_house_hour(
        temp_c,
        ambient_c,
        heat_in_kw=heat_kw,
        capacity_kwh_per_k=house_c,
        heat_loss_kw_per_k=house_h,
        gain_kw=gain_kw,
    )
    after = float(temp_c) + (next_hour - float(temp_c)) * float(hours)
    return min(after, max(float(temp_c), vent_house_temp(after, ambient_c, target_temp_c)))


@dataclass(frozen=True)
class DirectHeatPump:
    """Heat pump without a store: its electricity makes hot water and heats the house."""

    hot_water_kw: float
    hot_water_cop: float
    space_cop: float
    house_c: float
    house_h: float
    target_temp_c: float
    ambient_c: float
    gain_kw: float

    def advance(self, state: HouseState, electric_kw: float, hours: float) -> HouseState:
        """Hot water that is owed first; a warm house leaves room for a day's hot water ahead."""
        electric = float(electric_kw) * float(hours)
        owed = state.hot_water_owed_kwh + self.hot_water_kw * float(hours)
        day_kwh = 24.0 * self.hot_water_kw
        ahead = day_kwh if state.temp_c >= self.target_temp_c else 0.0
        hot_water = min(electric * self.hot_water_cop, max(0.0, owed + ahead))
        owed = min(owed - hot_water, day_kwh)
        house_kwh = (electric - hot_water / self.hot_water_cop) * self.space_cop
        temp = step_house(
            state.temp_c,
            heat_kw=house_kwh / float(hours),
            hours=hours,
            ambient_c=self.ambient_c,
            gain_kw=self.gain_kw,
            house_c=self.house_c,
            house_h=self.house_h,
            target_temp_c=self.target_temp_c,
        )
        return HouseState(temp, owed, SOURCE_CARRIED)


def hot_water_by_hour_kwh(owed_kwh: float, hourly_kwh: float, hours: int, max_kwh: float) -> list[float]:
    """Hot water heat per hour: what is owed as early as possible, what is ahead left out."""
    out: list[float] = []
    open_kwh = float(owed_kwh)
    for _hour in range(hours):
        open_kwh += float(hourly_kwh)
        due = min(max(0.0, open_kwh), max(float(max_kwh), float(hourly_kwh)))
        out.append(due)
        open_kwh -= due
    return out


def _slot_power_kw(planned_kw: float, live_kw: float | None, last_planned_on: bool) -> float:
    """Electricity of the slot: measured, except in the slot in which the release changes."""
    planned_on = planned_kw > 0.0
    if live_kw is None or planned_on != last_planned_on:
        return max(0.0, planned_kw)
    return max(0.0, live_kw)


def next_house_states(
    states: dict[str, Any] | None,
    *,
    planned_kw: dict[str, float],
    live_kw: dict[str, float | None],
    interval_h: float,
) -> dict[str, Any]:
    """States for the next cycle from this cycle's plans; ids without a plan keep their entry."""
    out = dict(states or {})
    for cid, planned in planned_kw.items():
        step = remembered_step(cid)
        if step is None:
            continue
        previous = out.get(cid) or {}
        start_at = step.start_at.replace(tzinfo=None)
        same_slot = previous.get("start_at") == start_at.isoformat()
        last_on = bool(previous.get("last_planned_on" if same_slot else "planned_on"))
        power = _slot_power_kw(float(planned or 0.0), live_kw.get(cid), last_on)
        end = step.advance(step.start, power, interval_h)
        out[cid] = {
            "start_at": start_at.isoformat(),
            "end_at": (start_at + timedelta(hours=interval_h)).isoformat(),
            "start_temp_c": round(step.start.temp_c, 4),
            "start_owed_kwh": round(step.start.hot_water_owed_kwh, 4),
            "end_temp_c": round(end.temp_c, 4),
            "end_owed_kwh": round(end.hot_water_owed_kwh, 4),
            "planned_on": float(planned or 0.0) > 0.0,
            "last_planned_on": last_on,
            "source": step.start.source,
        }
    return out
