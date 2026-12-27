"""SE sunrise steps across DST changes: MILP slots and booked slots."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from simulation.backtesting_horizon import (
    naive_backtesting_slot,
    resolve_ready_by_sunrise_step,
    wall_clock_slots_inclusive,
)

_LAT = 47.40
_LON = 9.74
_TZ = "Europe/Vienna"


@pytest.mark.parametrize(
    "ready_by",
    [
        datetime(2026, 3, 29, 7, 0),
        datetime(2026, 3, 30, 7, 0),
        datetime(2025, 10, 26, 12, 0),
        datetime(2025, 10, 27, 7, 0),
    ],
)
def test_book_slots_are_milp_slots_on_dst_days(ready_by):
    step = resolve_ready_by_sunrise_step(ready_by, _LAT, _LON, _TZ)
    milp = [naive_backtesting_slot(slot) for slot in step.milp_slots]
    book = [naive_backtesting_slot(slot) for slot in step.book_slots]

    assert len(milp) == len(set(milp))
    missing = sorted(set(book) - set(milp))
    assert not missing, f"booked slots missing in the MILP grid: {missing[:4]}"
    assert milp[step.sa1_index : step.sa1_index + len(book)] == book
    quarter = timedelta(minutes=15)
    assert all(b - a == quarter for a, b in zip(milp, milp[1:]))


@pytest.mark.parametrize(
    "start, end",
    [
        (
            datetime(2026, 3, 28, 7, 0, tzinfo=timezone(timedelta(hours=1))),
            datetime(2026, 3, 30, 7, 0, tzinfo=timezone(timedelta(hours=2))),
        ),
        (
            datetime(2026, 3, 28, 7, 0, tzinfo=ZoneInfo(_TZ)),
            datetime(2026, 3, 30, 7, 0, tzinfo=ZoneInfo("UTC")),
        ),
    ],
)
def test_wall_clock_grid_rejects_non_zone_bounds(start, end):
    with pytest.raises(ValueError, match="ZoneInfo"):
        wall_clock_slots_inclusive(start, end)


def test_wall_clock_grid_keeps_wall_clock_on_spring_day():
    zone = ZoneInfo(_TZ)
    slots = wall_clock_slots_inclusive(
        datetime(2026, 3, 29, 0, 0, tzinfo=zone), datetime(2026, 3, 30, 0, 0, tzinfo=zone)
    )
    assert len(slots) == 97
