"""Cockpit P4: weekly charging plan (two rows) written to the house profile.

The Cockpit edits ``charging_schedule.weekday`` / ``weekend`` of the active house profile;
the next plan (config reload) and the house configurator see the same values.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.conftest import _reinit_config_offline

_TIMEOUT_S = 30.0
_HOUSE_CONFIG_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_EV_ID = "e_golf"


def _pages_app():
    """The Cockpit inputs, or another page (``page`` = "anderswo"): its widgets are not rendered,
    so Streamlit drops their state as on a page switch."""
    import streamlit as st

    from ui.cockpit_inputs_panel import render_cockpit_inputs

    if st.session_state.get("page") == "anderswo":
        st.write("anderswo")
    else:
        render_cockpit_inputs()


@pytest.fixture
def ev_pack(monkeypatch):
    """The apptest pack plus one wallbox and one EV in the house profile ``test_home``."""
    comp_path = Path(os.environ["EARNIE_COMPONENTS_PATH"])
    comp = json.loads(comp_path.read_text(encoding="utf-8"))
    comp.setdefault("wallboxes", []).append({
        "id": "wb_garage", "label": "Wallbox Garage", "voltage_v": 230.0, "phases": 1,
        "min_current_a": 6.0, "max_current_a": 16.0, "ehal_bindings": {},
    })
    comp_path.write_text(json.dumps(comp), encoding="utf-8")
    house_path = Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])
    house = json.loads(house_path.read_text(encoding="utf-8"))
    house["profiles"][0]["consumers"].append({
        "id": _EV_ID, "label": "Golf", "type": "ev", "phases": 1,
        "min_current_a": 6.0, "max_current_a": 16.0, "battery_capacity_kwh": 40.0,
        "wallbox_assignment": {"mode": "fixed", "wallbox_id": "wb_garage"},
        "charging_schedule": {
            "target_soc_percent": 80.0,
            "weekday": {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0},
        },
    })
    house_path.write_text(json.dumps(house), encoding="utf-8")
    from runtime_store import cockpit_inputs as store

    monkeypatch.setattr(
        "optimizer.absent_mode.read_ehal_absent_mode", lambda _doc=None: (None, False)
    )
    monkeypatch.setattr(store, "_path", lambda: str(house_path.parent / store.FILENAME))
    _reinit_config_offline()
    return house_path


def _stored_schedule(house_path: Path) -> dict:
    house = json.loads(house_path.read_text(encoding="utf-8"))
    ev = next(c for c in house["profiles"][0]["consumers"] if c["id"] == _EV_ID)
    return ev["charging_schedule"]


def _key(day: str, field: str) -> str:
    return f"cockpit_week::{_EV_ID}::{day}::{field}"


def _run() -> AppTest:
    at = AppTest.from_function(_pages_app, default_timeout=_TIMEOUT_S).run()
    assert not at.exception, at.exception
    return at


def test_rows_show_the_house_profile(ev_pack):
    at = _run()
    assert at.toggle(key=_key("weekday", "on")).value is True
    assert at.selectbox(key=_key("weekday", "ready")).value == 7
    assert at.toggle(key=_key("weekend", "on")).value is False


def test_the_charge_on_arrival_is_not_offered_as_a_target(ev_pack):
    """Bug: ``daily_rest_soc`` (charge left on arrival) was shown as „Tagesziel (%)“, the charge
    at the ready-by time, so a higher „target“ planned less energy. It is set in the house
    configurator only; the Cockpit names it where switching a day type on resets it."""
    at = _run()
    assert not [w.label for w in at.number_input if str(w.key).startswith("cockpit_week::")]
    texts = [w.value for w in at.caption] + [w.label for w in at.toggle]
    assert not any("Tagesziel" in text for text in texts)
    assert "Rest-SOC" in at.toggle(key=_key("weekday", "on")).help


def test_change_reaches_house_profile_and_next_plan(ev_pack):
    at = _run()
    at.selectbox(key=_key("weekday", "ready")).set_value(6).run()
    assert not at.exception and not at.error
    weekday = _stored_schedule(ev_pack)["weekday"]
    assert weekday == {"car_available_from_hour": 18, "ready_by_hour": 6, "daily_rest_soc": 40.0}

    import config
    from optimizer.charging_schedule import config_day_schedule

    config.reload_config()  # what the daemon does at the start of each cycle
    ev = next(c for c in config.get_flexible_consumers() if c["id"] == _EV_ID)
    monday = datetime(2026, 12, 14, 12, 0).astimezone()
    assert config_day_schedule(ev, monday)["ready_by_hour"] == 6
    assert config_day_schedule(ev, monday)["daily_rest_soc"] == 40.0


def test_add_weekend_then_remove_it_again(ev_pack):
    at = _run()
    at.toggle(key=_key("weekend", "on")).set_value(True).run()
    assert _stored_schedule(ev_pack)["weekend"] == {
        "car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 30.0,
    }
    assert at.selectbox(key=_key("weekend", "ready")).value == 9
    at.toggle(key=_key("weekend", "on")).set_value(False).run()
    assert not at.error, [e.value for e in at.error]
    assert not _stored_schedule(ev_pack)["weekend"]  # {} = no plan, as the configurator stores it


def _with_own_weekday(house_path: Path) -> dict:
    """Own weekday values (not the defaults) and a weekend plan, so weekday can go off."""
    house = json.loads(house_path.read_text(encoding="utf-8"))
    ev = next(c for c in house["profiles"][0]["consumers"] if c["id"] == _EV_ID)
    own = {"car_available_from_hour": 16, "ready_by_hour": 6, "daily_rest_soc": 62.5}
    ev["charging_schedule"]["weekday"] = dict(own)
    ev["charging_schedule"]["weekend"] = {
        "car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 30.0,
    }
    house_path.write_text(json.dumps(house), encoding="utf-8")
    _reinit_config_offline()
    return own


def test_switching_off_and_on_again_keeps_the_own_values(ev_pack):
    """Review bug: off and on again replaced the household's arrival hour and Rest-SOC with the
    defaults, and the Cockpit showed neither."""
    own = _with_own_weekday(ev_pack)
    at = _run()
    at.toggle(key=_key("weekday", "on")).set_value(False).run()
    assert not _stored_schedule(ev_pack)["weekday"]
    assert at.selectbox(key=_key("weekday", "ready")).value == 6
    at.session_state["page"] = "anderswo"
    at.run()
    at.session_state["page"] = "cockpit"
    at.run()
    at.toggle(key=_key("weekday", "on")).set_value(True).run()
    assert not at.exception and not at.error
    assert _stored_schedule(ev_pack)["weekday"] == own


def test_arrival_and_rest_soc_in_force_are_visible(ev_pack):
    """A new session starts a switched-off day type from the defaults; the row shows them."""
    _with_own_weekday(ev_pack)
    at = _run()
    assert any("16:00" in c.value and "62,5 %" in c.value for c in at.caption)
    at.toggle(key=_key("weekday", "on")).set_value(False).run()
    other = _run()
    other.toggle(key=_key("weekday", "on")).set_value(True).run()
    assert any("18:00" in c.value and "40 %" in c.value for c in other.caption)


def test_last_day_plan_cannot_be_switched_off(ev_pack):
    at = _run()
    at.toggle(key=_key("weekday", "on")).set_value(False).run()
    assert any("Ladeplan fehlt" in e.value for e in at.error)
    assert "weekday" in _stored_schedule(ev_pack)
    assert at.toggle(key=_key("weekday", "on")).value is True  # file is the truth


def test_navigate_away_and_back_shows_the_saved_values(ev_pack):
    at = _run()
    at.selectbox(key=_key("weekday", "ready")).set_value(5).run()
    at.session_state["page"] = "anderswo"
    at.run()
    assert not at.exception
    assert not at.selectbox  # the Cockpit widgets are gone
    at.session_state["page"] = "cockpit"
    at.run()
    assert not at.exception
    assert at.selectbox(key=_key("weekday", "ready")).value == 5


def test_house_configurator_shows_the_cockpit_change(ev_pack):
    at = _run()
    at.selectbox(key=_key("weekday", "ready")).set_value(6).run()
    configurator = AppTest.from_file(str(_HOUSE_CONFIG_SCRIPT))
    for index in range(10):  # open the consumer expanders (lazy bodies)
        configurator.session_state[f"test_home__hc_g0_consumer_exp_open_{index}"] = True
    configurator.run(timeout=_TIMEOUT_S)
    assert not configurator.exception
    ready = [w for w in configurator.selectbox if "ev_Werktag_ready_" in str(w.key)]
    assert ready, "EV day plan widget not rendered"
    assert ready[0].value == 6


def test_shadow_mode_refuses_the_write(ev_pack, monkeypatch):
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_config_readonly", lambda: True)
    at = _run()
    at.selectbox(key=_key("weekday", "ready")).set_value(6).run()
    assert any("schreibgeschützt" in e.value for e in at.error)
    assert _stored_schedule(ev_pack)["weekday"]["ready_by_hour"] == 7


def test_hour_change_without_daily_target_adds_none(ev_pack):
    """Review bug: changing only „Fertig um“ of a day type without daily target stored the
    shown default target and switched on daily charging."""
    house = json.loads(ev_pack.read_text(encoding="utf-8"))
    ev = next(c for c in house["profiles"][0]["consumers"] if c["id"] == _EV_ID)
    del ev["charging_schedule"]["weekday"]["daily_rest_soc"]
    ev_pack.write_text(json.dumps(house), encoding="utf-8")
    _reinit_config_offline()

    at = _run()
    assert any("Kein tägliches Laden" in c.value and "Rest-SOC" in c.value for c in at.caption)
    at.selectbox(key=_key("weekday", "ready")).set_value(6).run()
    assert not at.exception, at.exception
    weekday = _stored_schedule(ev_pack)["weekday"]
    assert weekday["ready_by_hour"] == 6
    assert "daily_rest_soc" not in weekday
