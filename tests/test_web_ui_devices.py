"""Web page „Manuelle Geräte“: recommendations, plans, reserve trigger, star thresholds."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

import config
from runtime_store import appliance_schedules
from runtime_store.powerstation_reserves import load_reserve_states
from ui.web import devices, payload
from ui.web.request import WebRequest, web_request

WASHER = {"id": "wm", "name": "Waschmaschine", "default_power_kw": 2.0, "default_runtime_h": 1.0,
          "recommendation_horizon_h": 4}
NO_POWER = {"id": "dryer", "name": "Trockner", "default_power_kw": 0.0}
RESERVE = {"id": "tool", "name": "Akkuwerkzeug", "mode": "reserve", "powerstation_id": "ps1",
           "default_power_kw": 1.0, "default_runtime_h": 2.0}
RESERVE_NO_PS = {"id": "lamp", "name": "Lampe", "mode": "reserve", "default_power_kw": 0.5}


def _snapshot(offset_h: float = 0) -> dict:
    """Six hours from the current full hour; the third hour is cheap."""
    now = datetime.now(ZoneInfo(config.get_planning_timezone()))
    start = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=offset_h)
    return {
        "completed_at": datetime.now().isoformat(timespec="seconds"),
        "planning_matrix": [
            {"slot_datetime": (start + timedelta(minutes=15 * i)).isoformat(), "k_act": 10.0 if 8 <= i <= 11 else 30.0,
             "k_push_act": 8.0, "expected_p_pv": 0.0, "expected_p_act": 0.5}
            for i in range(24)
        ],
    }


@pytest.fixture
def house(monkeypatch, tmp_path):
    """Sets devices and snapshot; the configuration file is a copy for this test."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"other": 1}), encoding="utf-8")
    monkeypatch.setattr(config.CONFIG, "config_path", str(path))

    full_hour = datetime.now(ZoneInfo(config.get_planning_timezone())).replace(minute=0, second=0, microsecond=0)
    monkeypatch.setattr(devices.shared, "planning_now", lambda: full_hour)

    def use(appliances: list[dict], snapshot: dict | None = None):
        monkeypatch.setattr(config, "get_appliances", lambda: list(appliances))
        monkeypatch.setattr(devices, "load_live_display_snapshot", lambda: snapshot)
        return path

    with web_request(WebRequest()):
        yield use


def _planned(page: dict) -> list[int]:
    return [i for i, start in enumerate(page["advice"][0]["starts"]) if start["planned"]]


def test_recommendation_shows_the_cheapest_start(house):
    house([WASHER, NO_POWER], _snapshot())
    page = devices.page()
    washer, dryer = page["advice"]
    assert [s["stars"] for s in washer["starts"]].index(5) == 4 and len(washer["starts"]) == 8
    assert washer["starts"][4]["time"] in washer["best"]
    assert washer["starts"][4]["delta"] == {"text": "+0,00", "color": None}
    assert washer["now"]["text"] == "+0,40 €" and washer["now"]["color"]
    assert "Keine gültige Leistung" in dryer["warning"] and "starts" not in dryer
    assert page["notice"]["kind"] == "caption" and page["reserve"] == []


def test_without_devices_or_plan_the_page_says_why(house):
    house([])
    page = devices.page()
    assert "Keine manuellen Geräte" in page["notice"]["text"] and page["stars"] is None
    house([WASHER, RESERVE])
    page = devices.page()
    assert "Warte auf ersten" in page["notice"]["text"]
    assert page["advice"] == [] and len(page["reserve"]) == 1


def test_plan_is_saved_moved_and_removed(house):
    house([WASHER], _snapshot())
    starts = [start["at"] for start in devices.page()["advice"][0]["starts"]]
    body = {"kind": "device_plan", "device": "wm", "on": True}
    assert _planned(payload.change_input({**body, "start": starts[4]})) == [4]
    page = payload.change_input({**body, "start": starts[6]})
    assert _planned(page) == [6] and "Aktiver Optimierungsplan" in page["advice"][0]["plan"]
    stored = appliance_schedules.load_schedules()["wm"]
    assert datetime.fromisoformat(stored["start_at"]) == datetime.fromisoformat(starts[6])
    assert (stored["power_kw"], stored["runtime_h"]) == (2.0, 1.0)
    # A window that still shows the old plan does not remove the new one.
    assert _planned(payload.change_input({**body, "on": False, "start": starts[4]})) == [6]
    assert _planned(payload.change_input({**body, "on": False, "start": starts[6]})) == []
    assert "wm" not in appliance_schedules.load_schedules()


def test_plan_refuses_what_the_page_does_not_offer(house):
    house([WASHER, RESERVE], _snapshot())
    first = devices.page()["advice"][0]["starts"][0]["at"]
    good = {"kind": "device_plan", "device": "wm", "on": True, "start": first}
    for wrong in ({"device": "other"}, {"device": "tool"}, {"start": None}, {"start": "bald"},
                  {"start": first[:19]}, {"on": "ja"}):
        with pytest.raises(ValueError):
            payload.change_input({**good, **wrong})
    house([WASHER], _snapshot(offset_h=1))
    with pytest.raises(ValueError, match="verschoben"):
        payload.change_input(good)
    house([WASHER])
    with pytest.raises(ValueError, match="Warte auf ersten"):
        payload.change_input(good)
    assert appliance_schedules.load_schedules() == {}


def test_reserve_trigger(house):
    house([RESERVE, RESERVE_NO_PS])
    page = devices.page()
    assert page["stars"] is None and "Status: **empty**" in page["reserve"][0]["captions"][0]
    assert "Keine Powerstation" in page["reserve"][1]["error"]
    page = payload.change_input({"kind": "device_trigger", "device": "tool", "on": True})
    assert "Status: **discharging**" in page["reserve"][0]["captions"][0]
    assert load_reserve_states()["ps1"]["trigger_active"] is True
    payload.change_input({"kind": "device_trigger", "device": "tool", "on": False})
    assert load_reserve_states()["ps1"]["state"] == "empty"
    with pytest.raises(ValueError, match="Powerstation"):
        payload.change_input({"kind": "device_trigger", "device": "lamp", "on": True})


def test_star_thresholds_are_saved_without_touching_the_running_configuration(house):
    path = house([WASHER], _snapshot())
    before = config.CONFIG._raw_config
    change = {"kind": "device_stars", "abs_margin_cent": 25, "pct_stars_4": 5.0, "pct_stars_1": 40.0}
    page = payload.change_input(change)
    assert page["message"] == "Sterne-Schwellen gespeichert."
    assert [field["value"] for field in page["stars"]["fields"]] == [25.0, 5.0, 40.0]
    assert {start["stars"] for start in page["advice"][0]["starts"]} == {5}  # used at once
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["other"] == 1 and stored["appliance_recommendation"]["pct_stars_1"] == 40.0
    assert config.CONFIG._raw_config is before
    for wrong in ({"abs_margin_cent": -1}, {"pct_stars_4": None}, {"pct_stars_4": True},
                  {"pct_stars_1": float("nan")}, {"pct_stars_1": 5.0}):
        with pytest.raises(ValueError):
            payload.change_input({**change, **wrong})
    assert json.loads(path.read_text(encoding="utf-8")) == stored


def test_a_read_only_configuration_is_named(house, monkeypatch):
    from runtime_store.shadow.errors import ConfigReadOnlyError

    def refuse(*_args):
        raise ConfigReadOnlyError("schreibgeschützt")

    house([WASHER], _snapshot())
    monkeypatch.setattr(devices.appliance_settings, "update_appliance_recommendation_in_file", refuse)
    with pytest.raises(ValueError, match="schreibgeschützt"):
        payload.change_input({"kind": "device_stars", "abs_margin_cent": 1, "pct_stars_4": 5, "pct_stars_1": 9})
