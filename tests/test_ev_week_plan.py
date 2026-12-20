"""Weekly EV charging plan edits for the Cockpit (P4): ``house_config.ev_week_plan``."""
from __future__ import annotations

import pytest

from house_config import ev_week_plan as plan


def _raw(**sched) -> dict:
    schedule = {"target_soc_percent": 80.0, **sched}
    return {
        "profiles": [
            {
                "id": "haus",
                "consumers": [
                    {"id": "pool", "type": "generic"},
                    {"id": "e_golf", "type": "ev", "charging_schedule": schedule},
                ],
            }
        ]
    }


_WEEKDAY = {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0}


def _sched(doc: dict) -> dict:
    return doc["profiles"][0]["consumers"][1]["charging_schedule"]


def test_change_keeps_arrival_and_rest_soc_and_leaves_input_untouched():
    raw = _raw(weekday=dict(_WEEKDAY))
    out = plan.with_day_plan(raw, "haus", "e_golf", "weekday", ready_by_hour=6)
    assert _sched(out)["weekday"] == {
        "car_available_from_hour": 18, "ready_by_hour": 6, "daily_rest_soc": 40.0,
    }
    assert _sched(raw)["weekday"] == _WEEKDAY


def test_hour_change_adds_no_daily_target():
    """Review bug: changing only „Fertig um“ of a day type without daily target stored the
    default target (40 % / 30 %) and so switched on daily charging."""
    block = {"car_available_from_hour": 18, "ready_by_hour": 7}
    out = plan.with_day_plan(_raw(weekday=dict(block)), "haus", "e_golf", "weekday", ready_by_hour=6)
    assert plan.day_plan(out, "haus", "e_golf", "weekday") == {"car_available_from_hour": 18, "ready_by_hour": 6}


def test_switch_on_starts_from_defaults():
    out = plan.with_day_plan(_raw(weekday=dict(_WEEKDAY)), "haus", "e_golf", "weekend")
    assert _sched(out)["weekend"] == plan.DEFAULT_DAY_PLANS["weekend"]


def test_switch_on_empty_block_starts_from_defaults():
    out = plan.with_day_plan(_raw(weekday=dict(_WEEKDAY), weekend={}), "haus", "e_golf", "weekend")
    assert _sched(out)["weekend"] == plan.DEFAULT_DAY_PLANS["weekend"]


def test_switch_on_restores_the_given_plan_but_never_replaces_a_stored_one():
    own = {"car_available_from_hour": 16, "ready_by_hour": 8, "daily_rest_soc": 62.5}
    raw = _raw(weekday=dict(_WEEKDAY), weekend={})
    out = plan.with_day_plan(raw, "haus", "e_golf", "weekend", restore=own)
    assert _sched(out)["weekend"] == own
    out = plan.with_day_plan(raw, "haus", "e_golf", "weekday", restore=own)
    assert _sched(out)["weekday"] == _WEEKDAY


def test_switch_off_removes_block_unless_it_is_the_last():
    raw = _raw(weekday=dict(_WEEKDAY), weekend=dict(plan.DEFAULT_DAY_PLANS["weekend"]))
    out = plan.with_day_plan(raw, "haus", "e_golf", "weekend", enabled=False)
    assert "weekend" not in _sched(out)
    with pytest.raises(ValueError, match="Ladeplan fehlt"):
        plan.with_day_plan(out, "haus", "e_golf", "weekday", enabled=False)


@pytest.mark.parametrize("hour", [24, -1, 6.5])
def test_values_outside_the_configurator_ranges_are_refused(hour):
    with pytest.raises(ValueError, match="Fertig um"):
        plan.with_day_plan(
            _raw(weekday=dict(_WEEKDAY)), "haus", "e_golf", "weekday", ready_by_hour=hour
        )


def test_range_edges_are_accepted():
    out = plan.with_day_plan(
        _raw(weekday=dict(_WEEKDAY)), "haus", "e_golf", "weekday", ready_by_hour=23
    )
    assert _sched(out)["weekday"]["ready_by_hour"] == 23


@pytest.mark.parametrize(
    ("profile", "ev", "day", "error"),
    [
        ("anderes", "e_golf", "weekday", KeyError),
        ("haus", "fehlt", "weekday", KeyError),
        ("haus", "pool", "weekday", ValueError),
        ("haus", "e_golf", "monday", ValueError),
    ],
)
def test_unknown_targets_fail_loud(profile, ev, day, error):
    with pytest.raises(error):
        plan.with_day_plan(_raw(weekday=dict(_WEEKDAY)), profile, ev, day, ready_by_hour=6)


def test_day_plan_reads_none_for_missing_or_empty():
    raw = _raw(weekday=dict(_WEEKDAY), weekend={})
    assert plan.day_plan(raw, "haus", "e_golf", "weekday") == _WEEKDAY
    assert plan.day_plan(raw, "haus", "e_golf", "weekend") is None
