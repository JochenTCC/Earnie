"""Regression: the house profile's ready-by time changed at midnight (found 2026-12-21).

With 07:00 on working days and 10:00 at the weekend the planner took the time of the current
day, so on Sunday evening the car was to be ready on Monday at 10:00 and from midnight on at
07:00. The ready-by time belongs to the day of the departure.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from optimizer import charging_context as cc
from optimizer.charging_schedule import consumer_charging_eligible_indices

WEEKDAY = {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0}
WEEKEND = {"car_available_from_hour": 20, "ready_by_hour": 10, "daily_rest_soc": 40.0}
MONDAY_7 = datetime(2026, 12, 21, 7, 0)
SATURDAY_10 = datetime(2026, 12, 19, 10, 0)


def _ev(**days) -> dict:
    return {
        "id": "ev",
        "type": "ev",
        "name": "EV",
        "daily_target_source": "config",
        "nominal_power_kw": 11.0,
        "battery_capacity_kwh": 60.0,
        "charging_schedule": {"enabled": True, "target_soc_percent": 80, **days},
    }


def _matrix(start: datetime, hours: int = 36) -> list[dict]:
    slots = [start + timedelta(minutes=15 * i) for i in range(hours * 4)]
    return [{"slot_datetime": s, "date": s.date(), "hour": s.hour} for s in slots]


@pytest.mark.parametrize(
    ("now", "ready"),
    [
        (datetime(2026, 12, 20, 22, 0), MONDAY_7),
        (datetime(2026, 12, 21, 0, 15), MONDAY_7),
        (datetime(2026, 12, 18, 22, 0), SATURDAY_10),
        (datetime(2026, 12, 19, 0, 15), SATURDAY_10),
        (datetime(2026, 12, 19, 22, 0), datetime(2026, 12, 20, 10, 0)),
        (datetime(2026, 12, 17, 22, 0), datetime(2026, 12, 18, 7, 0)),
    ],
)
def test_ready_by_is_the_time_of_the_departure_day(now, ready):
    ev = _ev(weekday=WEEKDAY, weekend=WEEKEND)
    assert cc.charging_deadline_after(now, ev) == ready
    assert cc.resolve_ready_at(now, ev)[0] == ready
    assert cc.resolve_charging_context(ev, _matrix(now), None, False)["deadline"] == ready


@pytest.mark.parametrize(
    ("now", "ready"),
    [(datetime(2026, 12, 20, 22, 0), MONDAY_7), (datetime(2026, 12, 18, 22, 0), SATURDAY_10)],
)
def test_slots_are_open_up_to_the_ready_by_time_and_not_after(now, ready):
    ev = _ev(weekday=WEEKDAY, weekend=WEEKEND)
    matrix = _matrix(now)
    ctx = cc.resolve_charging_context(ev, matrix, None, False)
    eligible = consumer_charging_eligible_indices(matrix, ev, list(range(len(matrix))), ctx)
    assert [matrix[t]["slot_datetime"] for t in eligible] == [
        row["slot_datetime"] for row in matrix if row["slot_datetime"] < ready
    ]


def test_departure_day_without_a_plan_keeps_the_time_of_the_current_day():
    ev = _ev(weekday=WEEKDAY)
    assert cc.charging_deadline_after(datetime(2026, 12, 18, 22, 0), ev) == datetime(2026, 12, 19, 7, 0)
    assert cc.charging_deadline_after(datetime(2026, 12, 19, 12, 0), ev) is None  # no plan today


def test_departure_day_with_arrival_but_no_ready_by_keeps_the_night_open():
    """The window of that day closes at the deadline taken from the current day (review)."""
    ev = _ev(weekday=WEEKDAY, weekend={"car_available_from_hour": 20})
    matrix = _matrix(datetime(2026, 12, 18, 22, 0))
    ctx = cc.resolve_charging_context(ev, matrix, None, False)
    ready = datetime(2026, 12, 19, 7, 0)
    assert ctx["deadline"] == ready
    eligible = consumer_charging_eligible_indices(matrix, ev, list(range(len(matrix))), ctx)
    assert [matrix[t]["slot_datetime"] for t in eligible] == [
        row["slot_datetime"] for row in matrix if row["slot_datetime"] < ready
    ]
