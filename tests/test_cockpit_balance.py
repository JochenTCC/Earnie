"""Late grid readings in „Energie gerade“ (``ui/cockpit_balance.py``)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from ui import cockpit_hexfield as field
from ui.cockpit_balance import MAX_AGE, settle

_START = datetime(2026, 1, 1, 17, 0, tzinfo=timezone.utc)


def _now(grid: float, *devices: float | None, pv: float = 0.0, battery: float = 0.0) -> field.EnergyNow:
    tiles = tuple(field.Consumer(field.KIND_DEVICE, f"G{i}", kw) for i, kw in enumerate(devices))
    return field.EnergyNow(
        pv_kw=(pv,), grid_kw=grid, battery_kw=battery, battery_socs=(), consumers=tiles, dark=True
    )


def _after(first: field.EnergyNow, then: field.EnergyNow, seconds: float = 30) -> field.EnergyNow:
    shown, before = settle(first, None, _START)
    assert shown == first
    return settle(then, before, _START + timedelta(seconds=seconds))[0]


def test_a_car_that_starts_before_the_meter_follows():
    """Readings of the live site: car 1.49 kW, grid still 0.66 kW, then 2.21 kW."""
    before = None
    grids = []
    for i, (grid, car) in enumerate([(0.66, 0.0), (0.66, 0.13), (0.66, 1.49), (2.21, 1.49)]):
        shown, before = settle(_now(grid, car, 0.2), before, _START + timedelta(seconds=30 * i))
        grids.append((round(shown.grid_kw, 2), shown.grid_estimated))
        assert shown.house_known and 0.3 <= shown.rest_kw <= 0.6
    assert grids == [(0.66, False), (0.66, False), (2.02, True), (2.21, False)]


def test_a_car_that_stops_before_the_meter_follows():
    shown = _after(_now(2.16, 1.49, 0.2), _now(2.16, 0.0, 0.2))
    assert shown.grid_estimated and shown.grid_kw == pytest.approx(0.67)


def test_a_start_is_seen_although_the_house_stays_above_zero():
    shown = _after(_now(3.0, 0.0), _now(3.0, 1.5))
    assert shown.grid_estimated and shown.grid_kw == pytest.approx(4.5)


@pytest.mark.parametrize("then", [
    _now(2.2, 1.5),  # the grid followed at once
    _now(0.7, 1.5, battery=1.5),  # the battery supplies the car
    _now(3.0, 0.0),  # the house itself takes more
    _now(0.7, 0.3),  # a small change
])
def test_readings_that_fit_stay_as_measured(then):
    assert _after(_now(0.7, 0.0), then) == then


def test_the_estimate_ends():
    late = MAX_AGE.total_seconds() + 1
    assert _after(_now(0.7, 0.0), _now(0.7, 1.5), MAX_AGE.total_seconds()).grid_estimated
    below_zero = _after(_now(0.7, 0.0), _now(0.7, 1.5), late)
    assert not below_zero.grid_estimated and not below_zero.house_known
    above_zero = _now(3.0, 1.5)
    assert _after(_now(3.0, 0.0), above_zero, late) == above_zero


def test_another_number_of_readings_is_not_compared():
    shown = _after(_now(3.0, 0.0, None), _now(3.0, 0.0, 1.5))
    assert not shown.grid_estimated and shown.house_known


def test_a_small_minus_is_meter_tolerance():
    shown, before = settle(_now(1.4, 1.5), None, _START)
    assert shown.house_known and shown.rest_kw == 0.0 and before.house_kw == 0.0
