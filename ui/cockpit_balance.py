"""Readings of „Energie gerade“ that arrive at different times (pure, no Streamlit, no I/O).

The house has no meter: its power is what remains of PV, grid and battery after the devices.
A smart home sends each reading on its own, and the grid meter can follow a device by most of a
minute. In between the remainder is wrong: below 0 when a car starts to charge, far too high
when it stops.

``settle`` compares each picture with the last one that fitted together. When the devices moved
and the supply did not follow, the house keeps its last value and the grid is estimated from it.
The estimate is marked (``EnergyNow.grid_estimated``) and ends ``MAX_AGE`` after that picture;
then the readings count again, and a house still below 0 has no figure (``house_known``).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from ui.cockpit_hexfield import EnergyNow

MAX_AGE = timedelta(minutes=2)  # seen on a live site: the grid meter about 50 s behind the car
_STEP_KW = 0.5  # a smaller change of the devices is not told from the house's own
_TOLERANCE_KW = 0.15  # meters that agree still differ by this much


@dataclass(frozen=True)
class Fitting:
    """The last picture whose readings fitted together."""

    at: datetime
    house_kw: float
    devices_kw: float
    supply_kw: float
    measured: int  # devices with a reading; another number makes the sums not comparable


def _late(before: Fitting, devices_kw: float, supply_kw: float) -> bool:
    """The devices moved, and less than half of it arrived at the supply."""
    moved = devices_kw - before.devices_kw
    return abs(moved) >= _STEP_KW and (supply_kw - before.supply_kw) / moved < 0.5


def settle(now: EnergyNow, before: Fitting | None, at: datetime) -> tuple[EnergyNow, Fitting | None]:
    """The picture to show, and the fitting one to pass in next time."""
    readings = [c.kw for c in now.consumers if c.kw is not None]
    devices_kw = sum(readings)
    supply_kw = sum(now.pv_kw) + now.grid_kw + now.battery_kw
    house_kw = supply_kw - devices_kw
    below_zero = house_kw < -_TOLERANCE_KW

    if before is not None and before.measured == len(readings) and timedelta(0) <= at - before.at <= MAX_AGE:
        if below_zero or _late(before, devices_kw, supply_kw):
            grid_kw = devices_kw + before.house_kw - sum(now.pv_kw) - now.battery_kw
            return replace(now, grid_kw=grid_kw, grid_estimated=True), before
    if below_zero:
        return replace(now, house_known=False), before
    return now, Fitting(at, max(0.0, house_kw), devices_kw, supply_kw, len(readings))
