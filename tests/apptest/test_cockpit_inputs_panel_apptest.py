"""AppTest of the Cockpit inputs: origin labels and writes in callbacks."""
from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from streamlit.testing.v1 import AppTest

import config
from runtime_store import cockpit_inputs as store
from settings import ehal_marker_resolve

_EV = {
    "id": "e_golf",
    "name": "Golf",
    "type": "ev",
    "charging_schedule": {
        "enabled": True,
        "target_soc_percent": 80,
        "weekday": {"ready_by_hour": 7},
        "weekend": {"ready_by_hour": 9},
    },
}


def _app():
    from ui.cockpit_inputs_panel import render_cockpit_inputs

    render_cockpit_inputs()


@pytest.fixture
def panel(tmp_path, monkeypatch):
    path = tmp_path / store.FILENAME
    monkeypatch.setattr(store, "_path", lambda: str(path))
    monkeypatch.setattr(config, "get_flexible_consumers", lambda *a, **k: [dict(_EV)])
    for name in (
        "marker_get_evcs_ready_by_time",
        "marker_get_evcs_limit_soc",
        "marker_get_evcs_soc_min_immediate",
    ):
        monkeypatch.setattr(ehal_marker_resolve, name, lambda _c: "")
    monkeypatch.setattr(
        "optimizer.absent_mode.read_ehal_absent_mode", lambda _doc=None: (None, False)
    )
    monkeypatch.setattr("ui.cockpit_week_plan_panel.render_week_plan", lambda _ev: None)
    return path


def _run() -> AppTest:
    at = AppTest.from_function(_app, default_timeout=30).run()
    assert not at.exception
    return at


def _captions(at: AppTest) -> list[str]:
    return [c.value for c in at.caption]


def test_unbound_inputs_show_house_profile_origin(panel):
    at = _run()
    assert _captions(at).count("Standard aus dem Hausprofil") == 3
    assert at.select_slider(key="cockpit_input::e_golf::limit").value == 80


def test_limit_change_is_written_with_cycle_deadline_and_shown_as_cockpit(panel):
    at = _run()
    at.select_slider(key="cockpit_input::e_golf::limit").set_value(60).run()
    assert not at.exception
    state = store.load_state()
    entry = state["signals"][store.ev_qid("e_golf", store.KIND_LIMIT_SOC)]["cockpit"]
    assert entry["value"] == 60
    assert datetime.fromisoformat(entry["expires_at"]).hour in (7, 9)
    assert any(c.startswith("im Cockpit geändert") for c in _captions(at))


def test_ready_by_change_expires_at_the_new_deadline(panel):
    at = _run()
    at.time_input(key="cockpit_input::e_golf::ready").set_value(time(6, 30)).run()
    assert not at.exception
    entry = store.load_state()["signals"][store.ev_qid("e_golf", store.KIND_READY_BY)]["cockpit"]
    assert entry["value"] == entry["expires_at"]
    assert datetime.fromisoformat(entry["value"]).time() == time(6, 30)


def test_charge_now_sets_floor_to_limit_and_reset_ends_exceptions(panel):
    at = _run()
    at.toggle(key="cockpit_input::e_golf::now").set_value(True).run()
    qid = store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)
    assert store.load_state()["signals"][qid]["cockpit"]["value"] == 80
    at.button(key="cockpit_input::e_golf::reset").click().run()
    assert not at.exception
    assert store.load_state()["signals"][qid]["cockpit"] is None
    assert at.toggle(key="cockpit_input::e_golf::now").value is False


def test_absence_needs_and_stores_return_date(panel):
    at = _run()
    back = datetime.now().date() + timedelta(days=5)
    at.date_input(key="cockpit_input::absent_until").set_value(back)
    at.toggle(key="cockpit_input::absent").set_value(True).run()
    assert not at.exception
    (trip,) = store.load_state()["trips"]
    assert datetime.fromisoformat(trip["end"]).replace(tzinfo=None) == datetime.combine(back, time(16, 0))
    assert at.toggle(key="cockpit_input::absent").value is True
    at.toggle(key="cockpit_input::absent").set_value(False).run()
    assert store.load_state()["trips"] == []


def test_running_trip_can_return_today(panel):
    """The return day itself is a valid value of „Zurück am“."""
    from ui.cockpit_inputs_panel import inputs_now

    now = inputs_now()
    start = now - timedelta(days=2)
    store.save_state(
        store.add_trip(store.empty_state(), "Skiurlaub", start=start, end=now + timedelta(seconds=90), now=start)
    )
    at = _run()
    assert at.toggle(key="cockpit_input::absent").value is True
    at.date_input(key="cockpit_input::absent_until").set_value(now.date() + timedelta(days=3)).run()
    assert not at.exception
    (trip,) = store.load_state()["trips"]
    assert datetime.fromisoformat(trip["end"]).date() == now.date() + timedelta(days=3)
    assert trip["label"] == "Skiurlaub"


def test_trip_from_a_template_is_planned_and_deleted(panel):
    at = _run()
    first = datetime.now().date() + timedelta(days=30)
    at.selectbox(key="cockpit_input::trip_template").set_value("Skiurlaub").run()
    at.date_input(key="cockpit_input::trip_from").set_value(first).run()
    assert at.date_input(key="cockpit_input::trip_until").value == first + timedelta(days=7)
    at.time_input(key="cockpit_input::trip_from_time").set_value(time(8, 30)).run()
    at.button(key="cockpit_input::trip_save").click().run()
    assert not at.exception and not at.error
    (trip,) = store.load_state()["trips"]
    start, end = store.trip_period(trip)
    assert (trip["label"], start.date(), start.time()) == ("Skiurlaub", first, time(8, 30))
    assert (end.date(), end.time()) == (first + timedelta(days=7), time(16, 0))
    assert at.toggle(key="cockpit_input::absent").value is False
    assert any(m.value.startswith("Skiurlaub: ") for m in at.markdown)
    at.button(key=f"cockpit_input::trip_delete::{trip['id']}").click().run()
    assert not at.exception
    assert store.load_state()["trips"] == []


def _plan(start, end, label="Skiurlaub") -> str:
    from ui.cockpit_inputs_panel import inputs_now

    store.save_state(
        store.add_trip(store.load_state(), label, start=start, end=end, now=min(start, inputs_now()))
    )
    return store.load_state()["trips"][0]["id"]


@pytest.fixture
def clock(monkeypatch):
    """Moves the panel's clock while the page stays open."""
    from ui import cockpit_inputs_panel as module

    real, shift = module._now, [timedelta(0)]
    monkeypatch.setattr(module, "_now", lambda: real() + shift[0])
    return shift


def test_open_page_does_not_change_a_trip_that_started_meanwhile(panel, clock):
    from ui.cockpit_inputs_panel import inputs_now

    now = inputs_now()
    _plan(now + timedelta(hours=1), now + timedelta(days=14))
    before = store.load_state()["trips"]
    at = _run()
    clock[0] = timedelta(hours=2)
    at.toggle(key="cockpit_input::absent").set_value(True).run()
    assert not at.exception
    assert store.load_state()["trips"] == before
    assert any("inzwischen geändert" in e.value for e in at.error)
    assert at.toggle(key="cockpit_input::absent").value is True


def test_open_page_does_not_start_a_new_trip_after_the_shown_one_ended(panel, clock):
    from ui.cockpit_inputs_panel import inputs_now

    now = inputs_now()
    _plan(now, now + timedelta(hours=1))
    at = _run()
    clock[0] = timedelta(hours=2)
    at.date_input(key="cockpit_input::absent_until").set_value(now.date() + timedelta(days=5)).run()
    assert not at.exception
    assert store.active_trip(store.load_state(), inputs_now()) is None
    assert any("inzwischen geändert" in e.value for e in at.error)


def test_open_page_does_not_overwrite_a_return_moved_elsewhere(panel):
    from ui.cockpit_inputs_panel import inputs_now

    now = inputs_now()
    trip_id = _plan(now, now + timedelta(days=3))
    at = _run()
    end = now + timedelta(days=10)
    store.save_state(store.move_trip_end(store.load_state(), trip_id, end, now=now))
    at.time_input(key="cockpit_input::absent_until_time").set_value(time(18, 15)).run()
    assert not at.exception
    assert store.absence_until(store.load_state(), inputs_now()) == end
    assert any("inzwischen geändert" in e.value for e in at.error)
    at.time_input(key="cockpit_input::absent_until_time").set_value(time(18, 15)).run()
    until = store.absence_until(store.load_state(), inputs_now())
    assert (until.date(), until.time()) == (end.date(), time(18, 15))


def test_return_fields_go_back_to_the_defaults_after_a_trip(panel):
    from ui.cockpit_inputs_panel import inputs_now

    at = _run()
    default = at.date_input(key="cockpit_input::absent_until").value
    at.toggle(key="cockpit_input::absent").set_value(True).run()
    moved = inputs_now().date() + timedelta(days=20)
    at.date_input(key="cockpit_input::absent_until").set_value(moved).run()
    at.time_input(key="cockpit_input::absent_until_time").set_value(time(9, 0)).run()
    at.toggle(key="cockpit_input::absent").set_value(False).run()
    assert not at.exception
    assert at.date_input(key="cockpit_input::absent_until").value == default
    assert at.time_input(key="cockpit_input::absent_until_time").value == time(16, 0)


def test_deleting_a_trip_that_started_meanwhile_asks_for_a_run(panel, clock, monkeypatch):
    from ui.cockpit_inputs_panel import inputs_now

    asked: list = []
    monkeypatch.setattr("ui.cockpit_run_request.request_run", asked.append)
    now = inputs_now()
    trip_id = _plan(now + timedelta(hours=1), now + timedelta(days=14))
    at = _run()
    clock[0] = timedelta(hours=2)
    at.button(key=f"cockpit_input::trip_delete::{trip_id}").click().run()
    assert not at.exception
    assert store.load_state()["trips"] == []
    assert asked == ["absence"]


def test_planned_trip_can_start_early(panel):
    from ui.cockpit_inputs_panel import inputs_now

    now = inputs_now()
    end = now + timedelta(days=14)
    trip_id = _plan(now + timedelta(hours=1), end)
    at = _run()
    at.button(key=f"cockpit_input::trip_start::{trip_id}").click().run()
    assert not at.exception and not at.error
    assert at.toggle(key="cockpit_input::absent").value is True
    assert store.absence_until(store.load_state(), inputs_now()) == end


def test_early_start_is_only_offered_shortly_before_the_departure(panel):
    from ui.cockpit_inputs_panel import inputs_now

    now = inputs_now()
    trip_id = _plan(now + timedelta(days=5), now + timedelta(days=14))
    keys = [b.key for b in _run().button]
    assert f"cockpit_input::trip_delete::{trip_id}" in keys
    assert f"cockpit_input::trip_start::{trip_id}" not in keys


def test_overlapping_trip_is_refused_with_its_name(panel):
    at = _run()
    at.button(key="cockpit_input::trip_save").click().run()
    at.button(key="cockpit_input::trip_save").click().run()
    assert not at.exception
    assert any("überschneiden sich" in e.value for e in at.error)
    assert len(store.load_state()["trips"]) == 1


def test_empty_time_is_refused(panel, monkeypatch):
    """Called directly: AppTest does not send a cleared time input."""
    from types import SimpleNamespace

    from ui import cockpit_inputs_panel as module

    first = module.inputs_now().date() + timedelta(days=30)
    session = {
        "cockpit_input::trip_template": "Skiurlaub",
        "cockpit_input::trip_from": first,
        "cockpit_input::trip_from_time": None,
        "cockpit_input::trip_until": first + timedelta(days=7),
        "cockpit_input::trip_until_time": time(16, 0),
    }
    monkeypatch.setattr(module, "st", SimpleNamespace(session_state=session))
    module._on_trip_save()
    assert session["cockpit_absence_error"] == "Die Abreise braucht Datum und Uhrzeit."
    assert store.load_state()["trips"] == []


def test_broken_file_offers_reset(panel):
    panel.write_text("{kaputt", encoding="utf-8")
    at = _run()
    assert any("nicht lesbar" in e.value for e in at.error)
    at.button(key="cockpit_input::reset_file").click().run()
    assert store.load_state() == store.empty_state()
    assert not at.error


def test_return_date_left_over_from_an_ended_absence_is_reset(panel):
    """A past „Zurück am“ date in the session is reset to a later one without an error."""
    from ui.cockpit_inputs_panel import inputs_now

    at = AppTest.from_function(_app, default_timeout=30)
    at.session_state["cockpit_input::absent_until"] = inputs_now().date()
    at.run()
    assert not at.exception, at.exception
    assert at.date_input(key="cockpit_input::absent_until").value > inputs_now().date()


def test_day_without_plan_shows_no_ready_time(panel, monkeypatch):
    """A day without charging plan leaves „Fertig um“ empty and says so."""
    ev = {"id": "e_golf", "name": "Golf", "type": "ev",
          "charging_schedule": {"enabled": True, "target_soc_percent": 80}}
    monkeypatch.setattr(config, "get_flexible_consumers", lambda *a, **k: [ev])
    at = _run()
    assert at.time_input(key="cockpit_input::e_golf::ready").value is None
    assert "Heute kein Ladeplan im Hausprofil" in _captions(at)


def test_unread_smarthome_limit_disables_limit_and_charge_now(panel, monkeypatch):
    """An unread smarthome charge limit hides the slider and disables „Jetzt laden“."""
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_limit_soc", lambda _c: "limit_io")
    at = _run()
    assert not at.select_slider
    assert any("Ladeziel: noch nicht gelesen" in m.value for m in at.markdown)
    assert at.toggle(key="cockpit_input::e_golf::now").disabled
    assert "aus dem Smarthome (noch nicht gelesen)" in _captions(at)


def test_active_charge_now_can_be_switched_off_without_a_limit(panel, monkeypatch):
    """Active „Jetzt laden“ can be switched off although the limit is unread."""
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_limit_soc", lambda _c: "limit_io")
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_soc_min_immediate", lambda _c: "now_io")
    from ui.cockpit_inputs_panel import inputs_now

    read = inputs_now().isoformat()
    store.save_state({**store.empty_state(), "signals": {
        store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE): {
            "cockpit": None, "smarthome": {"value": 80, "read_at": read, "changed_at": read}},
    }})
    at = _run()
    toggle = at.toggle(key="cockpit_input::e_golf::now")
    assert toggle.value is True
    assert not toggle.disabled


def _smarthome_floor(monkeypatch, floor: int, limit: int = 99) -> str:
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_limit_soc", lambda _c: "limit_io")
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_soc_min_immediate", lambda _c: "now_io")
    from ui.cockpit_inputs_panel import inputs_now

    read = inputs_now().isoformat()
    qid = store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)
    store.save_state({**store.empty_state(), "signals": {
        key: {"cockpit": None, "smarthome": {"value": value, "read_at": read, "changed_at": None}}
        for key, value in ((store.ev_qid("e_golf", store.KIND_LIMIT_SOC), limit), (qid, floor))
    }})
    return qid


def test_smarthome_minimum_below_the_limit_is_not_charge_now(panel, monkeypatch):
    """A smarthome minimum below the limit does not show „Jetzt laden“ as on."""
    _smarthome_floor(monkeypatch, 15)
    at = _run()
    assert at.toggle(key="cockpit_input::e_golf::now").value is False
    assert "Bis mindestens 15 % lädt Earnie immer sofort · aus dem Smarthome" in _captions(at)


def test_switching_charge_now_off_restores_the_smarthome_minimum(panel, monkeypatch):
    """Switching „Jetzt laden“ off removes the Cockpit value and keeps the smarthome minimum."""
    qid = _smarthome_floor(monkeypatch, 15)
    at = _run()
    at.toggle(key="cockpit_input::e_golf::now").set_value(True).run()
    assert store.load_state()["signals"][qid]["cockpit"]["value"] == 99
    assert at.toggle(key="cockpit_input::e_golf::now").value is True
    at.toggle(key="cockpit_input::e_golf::now").set_value(False).run()
    assert not at.exception
    assert store.load_state()["signals"][qid]["cockpit"] is None
    assert at.toggle(key="cockpit_input::e_golf::now").value is False


def test_charge_now_from_the_smarthome_shows_on_and_can_be_switched_off(panel, monkeypatch):
    """A smarthome floor that reaches the limit is „Jetzt laden“; only an exception ends it."""
    qid = _smarthome_floor(monkeypatch, 100)
    at = _run()
    assert at.toggle(key="cockpit_input::e_golf::now").value is True
    at.toggle(key="cockpit_input::e_golf::now").set_value(False).run()
    assert not at.exception
    assert store.load_state()["signals"][qid]["cockpit"]["value"] == 0
    assert at.toggle(key="cockpit_input::e_golf::now").value is False


def test_limit_and_charge_now_end_with_a_ready_by_time_changed_afterwards(panel):
    at = _run()
    at.select_slider(key="cockpit_input::e_golf::limit").set_value(60).run()
    at.toggle(key="cockpit_input::e_golf::now").set_value(True).run()
    at.time_input(key="cockpit_input::e_golf::ready").set_value(time(12, 0)).run()
    assert not at.exception
    signals = store.load_state()["signals"]
    ends = {signals[store.ev_qid("e_golf", k)]["cockpit"]["expires_at"] for k in store.EV_INPUT_KINDS}
    assert len(ends) == 1 and datetime.fromisoformat(ends.pop()).time() == time(12, 0)


def test_smarthome_limit_off_the_step_grid_is_shown_as_it_is(panel, monkeypatch):
    """A smarthome limit of 99 % is shown and offered as 99 %."""
    _smarthome_floor(monkeypatch, 15, limit=99)
    slider = _run().select_slider(key="cockpit_input::e_golf::limit")
    assert slider.value == 99
    assert slider.options == [str(s) for s in (*range(20, 100, 5), 99, 100)]


def test_smarthome_limit_off_the_step_grid_can_be_chosen_again(panel, monkeypatch):
    """Moving the slider away and back writes the chosen value, including 99 %."""
    _smarthome_floor(monkeypatch, 15, limit=99)
    qid = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)
    at = _run()
    for value in (60, 99):
        at.select_slider(key="cockpit_input::e_golf::limit").set_value(value).run()
        assert not at.exception
        assert store.load_state()["signals"][qid]["cockpit"]["value"] == value
        assert at.select_slider(key="cockpit_input::e_golf::limit").value == value
