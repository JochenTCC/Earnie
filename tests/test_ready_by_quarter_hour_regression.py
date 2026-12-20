"""Regression: ready-by and arrival times inside an hour bind to the quarter-hour slot.

``matrix_slot_datetime`` gives the full hour of a slot. The charging window compared that hour
with ``deadline`` / ``available_from``, so with a ready-by time of 06:30 the slots 06:30 and
06:45 counted as 06:00 and stayed allowed, and an arrival at 17:30 opened the window at 18:00
(found 2026-12-20 with the example house of the Cockpit demo).
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from optimizer import charging_context as cc
from optimizer.charging_schedule import matrix_slot_start
from optimizer.eauto_milp import _preset_must_charge_now
from optimizer.milp import milp_horizon_schedule
from optimizer.milp_consumer_delivery import _eligible_slot_labels

_DAY = datetime(2026, 12, 21)
_MAX_KW = 3.5


def _at(hour: int, minute: int = 0) -> datetime:
    return _DAY.replace(hour=hour, minute=minute)


def _matrix(start: datetime, slots: int, cheap_from: datetime | None = None) -> list[dict]:
    """Quarter-hour rows at 30 ct, two slots at 10 ct from ``cheap_from``."""
    rows = []
    for index in range(slots):
        slot = start + timedelta(minutes=15 * index)
        cheap = cheap_from is not None and cheap_from <= slot < cheap_from + timedelta(minutes=30)
        rows.append(
            {
                "hour": slot.hour,
                "date": slot.date(),
                "slot_datetime": slot,
                "k_act": 10.0 if cheap else 30.0,
                "expected_p_act": 0.5,
                "expected_p_pv": 0.0,
            }
        )
    return rows


def _ev(**schedule) -> dict:
    return {
        "id": "ev",
        "name": "EV",
        "nominal_power_kw": _MAX_KW,
        "min_on_quarterhours": 1,
        "charging_schedule": {"enabled": True, "target_soc_percent": 80.0, **schedule},
    }


def _battery() -> dict:
    return {
        "battery_capacity_kwh": 10.0,
        "max_charge_power_kw": 5.0,
        "max_discharge_power_kw": 5.0,
        "efficiency": 0.95,
        "min_soc": 10.0,
        "max_soc": 100.0,
    }


def _charging_slots(matrix: list[dict], context: dict, kwh: float) -> list[datetime]:
    schedule = milp_horizon_schedule(
        matrix,
        current_soc=10.0,
        battery_params=_battery(),
        k_push=3.5,
        consumers=[_ev()],
        consumer_remaining_kwh={"ev": kwh},
        charging_contexts={"ev": context},
    )
    assert len(schedule) == len(matrix)
    return [
        row["slot_datetime"]
        for row, plan in zip(matrix, schedule)
        if float(plan["consumer_powers"].get("ev", 0.0)) > 0.01
    ]


@pytest.mark.parametrize("minute", [0, 15, 30, 45])
def test_plan_never_charges_after_the_ready_by_time(minute):
    """The cheapest half hour starts at the deadline: it is too late for the car."""
    deadline = _at(6, minute)
    charging = _charging_slots(
        _matrix(_DAY, 40, cheap_from=deadline), {"active": True, "deadline": deadline}, 3.5
    )
    assert charging
    assert max(charging) + timedelta(minutes=15) <= deadline


def test_plan_uses_the_cheap_slots_right_before_the_ready_by_time():
    charging = _charging_slots(
        _matrix(_DAY, 40, cheap_from=_at(6)), {"active": True, "deadline": _at(6, 30)}, 1.75
    )
    assert charging == [_at(6), _at(6, 15)]


def test_plan_uses_the_cheap_slots_right_after_an_arrival_at_half_past():
    context = {"active": True, "available_from": _at(17, 30), "deadline": _at(22)}
    charging = _charging_slots(_matrix(_at(16), 32, cheap_from=_at(17, 30)), context, 1.75)
    assert charging == [_at(17, 30), _at(17, 45)]


@pytest.mark.parametrize("minute", [0, 15, 30, 45])
def test_window_opens_at_arrival_and_closes_at_ready_by(minute):
    matrix = _matrix(_at(16), 48)
    context = {
        "active": True,
        "available_from": _at(17, minute),
        "deadline": _at(22, minute),
    }
    eligible = cc.consumer_charging_eligible_indices(
        matrix, _ev(), list(range(len(matrix))), context
    )
    slots = [matrix[index]["slot_datetime"] for index in eligible]
    assert slots[0] == _at(17, minute)
    assert slots[-1] == _at(22, minute) - timedelta(minutes=15)
    assert len(slots) == 20


@pytest.mark.parametrize("minute", [15, 30, 45])
def test_urgent_slots_run_from_latest_start_to_ready_by(minute):
    """3.2 kWh at 3.5 kW need 57.6 min with the 5 % margin: the last three whole slots."""
    deadline = _at(6, minute)
    matrix = _matrix(_at(4), 16)
    pre, urgent = cc.split_eligible_by_urgent_deadline(
        matrix, list(range(16)), deadline, 3.2, _MAX_KW
    )
    urgent_slots = [matrix[index]["slot_datetime"] for index in urgent]
    assert urgent_slots == [deadline - timedelta(minutes=15 * n) for n in (3, 2, 1)]
    assert max(pre) + 1 == min(urgent)


def test_immediate_charging_window_counts_from_the_running_quarter_hour():
    """1.6 kWh at 3.5 kW (28.8 min with margin) from 06:45: not only the one slot left in the hour."""
    matrix = _matrix(_at(6, 45), 8)
    kwargs = {"horizon": 8, "urgent_min_kwh": 1.6, "max_kw": _MAX_KW}
    assert cc.asap_indices_for_urgent_min(matrix, **kwargs) == [0, 1]
    assert cc.asap_indices_for_urgent_min(matrix, deadline=_at(7), **kwargs) == [0]
    assert cc.asap_indices_for_urgent_min(matrix, deadline=_at(6, 30), **kwargs) == []


def test_preset_starts_when_the_latest_start_is_reached_inside_the_hour():
    """1.5 kWh need 27 min with the margin: ready by 07:30 means the latest start is 07:03."""
    context = {"active": True, "deadline": _at(7, 30)}

    def must_charge(start: datetime) -> bool:
        return _preset_must_charge_now(
            _matrix(start, 12), _ev(), 1.5, list(range(12)), context
        )

    assert must_charge(_at(6, 30)) is False
    assert must_charge(_at(7, 15)) is True


@pytest.mark.parametrize(
    ("start", "deadline"),
    [(_at(6, 30), _at(6, 30)), (_at(6, 45), _at(6, 30)), (_at(6, 15), _at(6))],
)
def test_preset_stops_at_the_ready_by_time(start, deadline):
    """A small rest must not go on charging once the ready-by time has passed."""
    context = {"active": True, "plugged_in": True, "deadline": deadline}
    matrix = _matrix(start, 12)
    assert _preset_must_charge_now(matrix, _ev(), 0.5, list(range(12)), context) is False


def test_passed_clock_time_means_the_next_day(monkeypatch):
    """Live at 06:45: a ready-by clock time of 06:30 is tomorrow's, not 15 minutes ago."""
    monkeypatch.setattr(cc, "_loxone_ready_raw", lambda _consumer: "Heute, 06:30")
    consumer = {
        **_ev(weekday={"ready_by_hour": 8, "daily_rest_soc": 40.0}),
        "battery_capacity_kwh": 50.0,
        "daily_target_source": "config",
    }
    context = cc.resolve_charging_context(consumer, _matrix(_at(6, 45), 8), None, False)
    assert context["deadline"] == _at(6, 30) + timedelta(days=1)


def test_diagnostic_labels_name_the_quarter_hour():
    assert _eligible_slot_labels(_matrix(_at(6), 4), [1, 3]) == ["12-21 06:15", "12-21 06:45"]


def test_slot_start_keeps_the_minute_and_the_plan_hour_stays_full():
    """Thermal plans count from the full hour of slot 0: ``matrix_slot_datetime`` must keep it."""
    matrix = _matrix(_at(6, 45), 1)
    assert matrix_slot_start(matrix, 0) == _at(6, 45)
    assert cc.matrix_slot_datetime(matrix, 0) == _at(6)
    hourly = [{"date": _DAY.date(), "hour": 5}]
    assert matrix_slot_start(hourly, 0) == _at(5)
