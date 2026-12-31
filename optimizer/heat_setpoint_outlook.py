"""Coming raises of the store setpoint for the Live plan. Spec: internal doc ``heat-setpoint-learning``."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

from optimizer.heat_setpoint_profile import (
    RAISED_TOLERANCES,
    SLOTS_PER_DAY,
    STATUS_ACTIVE,
    slot_index,
)
from optimizer.thermal_model import ThermalBand

SLOT = timedelta(minutes=15)
LOOK_BACK = timedelta(hours=1)
JITTER = timedelta(minutes=30)

_EPS = 1e-9


@dataclass(frozen=True)
class SetpointRaise:
    """One stretch [UTC] with a raised setpoint."""

    start: datetime
    end: datetime
    setpoint_c: float
    running: bool = False


@dataclass(frozen=True)
class SetpointOutlook:
    """Band outside the raises, the setpoint of now and the raises ahead."""

    band: ThermalBand
    setpoint_now_c: float
    raises: tuple[SetpointRaise, ...] = ()


def _bridged(raised: list[bool | None]) -> list[bool]:
    out = [bool(flag) for flag in raised]
    last_known: int | None = None
    for slot, flag in enumerate(raised):
        if flag is None:
            continue
        if flag and last_known is not None and raised[last_known]:
            out[last_known:slot] = [True] * (slot - last_known)
        last_known = slot
    return out


def _class_levels(item: dict[str, Any]) -> list[float | None]:
    if item["raised"] is None:
        return [None] * SLOTS_PER_DAY
    flags = _bridged(item["raised"])
    known = [level for level in item["level_c"] if level is not None]
    return [
        (max(known) if level is None else float(level)) if flag else None
        for flag, level in zip(flags, item["level_c"])
    ]


def _with_slot(raises: list[SetpointRaise], moment: datetime, level: float) -> list[SetpointRaise]:
    if raises and raises[-1].end == moment:
        before = raises[-1]
        joined = SetpointRaise(before.start, moment + SLOT, max(before.setpoint_c, level))
        return [*raises[:-1], joined]
    return [*raises, SetpointRaise(moment, moment + SLOT, level)]


def forecast_raises(
    forecast: dict[str, Any], first: datetime, last: datetime, zone: tzinfo
) -> list[SetpointRaise]:
    """Learned raises that touch ``first`` .. ``last`` (aware)."""
    levels = {name: _class_levels(item) for name, item in forecast["profiles"].items()}
    raises: list[SetpointRaise] = []
    moment = first.astimezone(timezone.utc)
    moment -= (moment - datetime.min.replace(tzinfo=timezone.utc)) % SLOT
    end = last.astimezone(timezone.utc)
    while moment < end:
        local = moment.astimezone(zone)
        day_class = forecast["day_classes"].get(local.date().isoformat())
        slot = slot_index(local)
        level = None if day_class is None or slot is None else levels[day_class][slot]
        if level is not None:
            raises = _with_slot(raises, moment, level)
        moment += SLOT
    return raises


def setpoint_outlook(
    reported: ThermalBand,
    forecast: dict[str, Any] | None,
    *,
    reading_known: bool,
    start: datetime,
    hours: float,
    zone: tzinfo,
) -> SetpointOutlook:
    """Band and raises for a plan from ``start``; the reported band is held where nothing is learned."""
    held = SetpointOutlook(reported, reported.setpoint_c)
    if forecast is None or forecast["status"] != STATUS_ACTIVE:
        return held
    now = start.astimezone(timezone.utc)
    end = now + timedelta(hours=hours)
    raises = forecast_raises(forecast, now - LOOK_BACK, end, zone)
    base_c = float(forecast["base_c"])
    if reported.setpoint_c > base_c + RAISED_TOLERANCES * reported.tolerance_c + _EPS:
        near = [r for r in raises if r.start <= now + JITTER and r.end >= now - JITTER]
        if not near:
            return held
        until = max(near[-1].end, now + SLOT)
        running = SetpointRaise(now, until, reported.setpoint_c, running=True)
        later = [r for r in raises if r.start >= until]
        return SetpointOutlook(
            ThermalBand(base_c, reported.tolerance_c), reported.setpoint_c, (running, *later)
        )
    ahead = [
        r for r in raises if r.end > now and not (reading_known and r.start < now - JITTER)
    ]
    return SetpointOutlook(reported, reported.setpoint_c, tuple(ahead))
