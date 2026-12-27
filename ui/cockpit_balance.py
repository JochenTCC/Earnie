"""Readings of „Energie gerade“ that arrive at different times (pure, no Streamlit, no I/O)."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from ui.cockpit_hexfield import EnergyNow

MAX_AGE = timedelta(minutes=2)
_STEP_KW = 0.5
_TOLERANCE_KW = 0.15


@dataclass(frozen=True)
class Fitting:
    """The last picture whose readings fitted together."""

    at: datetime
    house_kw: float
    devices_kw: float
    supply_kw: float
    measured: int


def _late(before: Fitting, devices_kw: float, supply_kw: float) -> bool:
    moved = devices_kw - before.devices_kw
    return abs(moved) >= _STEP_KW and (supply_kw - before.supply_kw) / moved < 0.5


def settle(now: EnergyNow, before: Fitting | None, at: datetime) -> tuple[EnergyNow, Fitting | None]:
    """(``EnergyNow`` to show, ``Fitting`` to pass in next time); grid may be estimated or house unknown."""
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
