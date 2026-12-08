"""Hauskonfigurator, E-Auto: the day plan of a day type is shown and saved as stored.

A missing ``weekday`` / ``weekend`` block (the loader needs only one of them) and a block
without ``daily_rest_soc`` mean no daily charging target on that day type. The form shows
that as "kein Laden an diesem Tagtyp" and opening it writes no invented plan.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from streamlit.testing.v1 import AppTest

from house_config.components_store import clear_components_doc_cache
from house_config.profiles_store import clear_house_profiles_doc_cache

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_EV_INDEX = 1
_EV_PREFIX = "test_home__hc_g0_"
_WEEKDAY_ON = f"{_EV_PREFIX}ev_Werktag_on_{_EV_INDEX}"
_WEEKEND_ON = f"{_EV_PREFIX}ev_Wochenende_on_{_EV_INDEX}"


def _house_path() -> Path:
    return Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])


def _components_path() -> Path:
    return Path(os.environ["EARNIE_COMPONENTS_PATH"])


def _house_with_ev(schedule: dict) -> None:
    from tests.conftest import _reinit_config_offline
    from tests.fixtures.ev_wallbox import ev_fields, merge_wallboxes, wallbox_entry

    house = json.loads(_house_path().read_text(encoding="utf-8"))
    house["profiles"][0]["annual_kwh"] = 200000.0
    ev = {
        "id": "ev1",
        "label": "Auto",
        "type": "ev",
        "battery_capacity_kwh": 50.0,
        **ev_fields("ev1", phases=3, max_current_a=16.0),
        "charging_schedule": schedule,
    }
    ev["wallbox_assignment"] = {"mode": "fixed", "wallbox_id": "wb_a"}
    house["profiles"][0]["consumers"].append(ev)
    _house_path().write_text(json.dumps(house, ensure_ascii=False), encoding="utf-8")
    clear_house_profiles_doc_cache()
    components = json.loads(_components_path().read_text(encoding="utf-8"))
    boxes = [{**wallbox_entry("wb_a"), "unknown_vehicle": "off"}]
    _components_path().write_text(
        json.dumps(merge_wallboxes(components, boxes), ensure_ascii=False), encoding="utf-8"
    )
    clear_components_doc_cache()
    _reinit_config_offline()


def _stored_schedule() -> dict:
    house = json.loads(_house_path().read_text(encoding="utf-8"))
    ev = next(c for c in house["profiles"][0]["consumers"] if c["id"] == "ev1")
    return ev["charging_schedule"]


def _open() -> AppTest:
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    return at


def _run(at: AppTest) -> AppTest:
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    return at


_WEEKDAY = {"car_available_from_hour": 15, "ready_by_hour": 7, "daily_rest_soc": 20.0}


def test_opening_the_form_writes_no_invented_day_plan() -> None:
    """Only the file: no weekend block appears, no rest SOC is added to a block without one."""
    weekday = {"car_available_from_hour": 15, "ready_by_hour": 7}
    _house_with_ev({"weekday": dict(weekday)})
    _open()
    _open()
    sched = _stored_schedule()
    assert not sched.get("weekend"), sched
    assert sched["weekday"] == weekday


def test_missing_weekend_block_shows_no_charging_and_is_not_written() -> None:
    _house_with_ev({"weekday": dict(_WEEKDAY)})
    at = _open()
    assert at.checkbox(key=_WEEKDAY_ON).value is True
    assert at.checkbox(key=_WEEKEND_ON).value is False
    assert any("Wochenende: kein Laden an diesem Tagtyp" in c.value for c in at.caption)
    assert not at.error, [e.value for e in at.error]
    _open()
    sched = _stored_schedule()
    assert not sched.get("weekend"), sched
    assert sched["weekday"] == _WEEKDAY


def test_block_without_rest_soc_keeps_no_charging_target() -> None:
    _house_with_ev(
        {
            "weekday": {"car_available_from_hour": 15, "ready_by_hour": 7},
            "weekend": {"car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 30.0},
        }
    )
    at = _open()
    assert at.checkbox(key=_WEEKDAY_ON).value is True
    assert at.number_input(key=f"{_EV_PREFIX}ev_Werktag_soc_{_EV_INDEX}").value is None
    assert any("Werktag: ohne Rest-SOC" in c.value for c in at.caption)
    _open()
    sched = _stored_schedule()
    assert sched["weekday"] == {"car_available_from_hour": 15, "ready_by_hour": 7}


def test_switching_a_day_type_on_seeds_its_default_plan() -> None:
    _house_with_ev({"weekday": dict(_WEEKDAY)})
    at = _open()
    at.checkbox(key=_WEEKEND_ON).check()
    at = _run(at)
    assert at.number_input(key=f"{_EV_PREFIX}ev_Wochenende_from_{_EV_INDEX}").value == 20
    assert _stored_schedule()["weekend"] == {
        "car_available_from_hour": 20,
        "ready_by_hour": 9,
        "daily_rest_soc": 30.0,
    }


def test_switching_a_day_type_off_removes_its_plan() -> None:
    _house_with_ev(
        {
            "weekday": dict(_WEEKDAY),
            "weekend": {"car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 30.0},
        }
    )
    at = _open()
    at.checkbox(key=_WEEKEND_ON).uncheck()
    at = _run(at)
    assert any("Wochenende: kein Laden an diesem Tagtyp" in c.value for c in at.caption)
    sched = _stored_schedule()
    assert not sched.get("weekend"), sched
    assert sched["weekday"] == _WEEKDAY


def test_no_plan_on_either_day_type_is_an_error_and_not_saved() -> None:
    _house_with_ev({"weekday": dict(_WEEKDAY)})
    at = _open()
    before = _house_path().read_bytes()
    at.checkbox(key=_WEEKDAY_ON).uncheck()
    at = _run(at)
    assert any("Ladeplan fehlt" in e.value for e in at.error), [e.value for e in at.error]
    assert _house_path().read_bytes() == before
