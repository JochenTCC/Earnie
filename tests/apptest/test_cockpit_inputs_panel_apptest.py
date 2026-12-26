"""AppTest of the Cockpit inputs E1–E4 (Cockpit P3): origin labels and writes in callbacks."""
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
    # The EV here is not in the house profile: the weekly plan (P4) has its own AppTest.
    monkeypatch.setattr("ui.cockpit_week_plan_panel.render_week_plan", lambda _ev: None)
    monkeypatch.setattr("runtime_store.optimize_request.request_optimize", lambda: None)
    return path


@pytest.fixture
def runs(panel, monkeypatch) -> list[object]:
    """Early runs asked for, each with the stored charge-now value the daemon would read."""
    asked: list[object] = []
    qid = store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)
    monkeypatch.setattr(
        "runtime_store.optimize_request.request_optimize",
        lambda: asked.append(store.load_state()["signals"][qid]["cockpit"]),
    )
    return asked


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
    assert datetime.fromisoformat(entry["expires_at"]).hour in (7, 9)  # ready-by of the profile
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
    entry = store.load_state()["signals"][store.ABSENT_QID]["cockpit"]
    assert datetime.fromisoformat(entry["expires_at"]).date() == back
    assert at.toggle(key="cockpit_input::absent").value is True
    at.toggle(key="cockpit_input::absent").set_value(False).run()
    assert store.load_state()["signals"][store.ABSENT_QID]["cockpit"] is None


def test_broken_file_offers_reset(panel):
    panel.write_text("{kaputt", encoding="utf-8")
    at = _run()
    assert any("nicht lesbar" in e.value for e in at.error)
    at.button(key="cockpit_input::reset_file").click().run()
    assert store.load_state() == store.empty_state()
    assert not at.error


def test_return_date_left_over_from_an_ended_absence_is_reset(panel):
    """Review bug: a tab left open past the return date kept „Zurück am“ = today, below the
    minimum of tomorrow, and the page crashed (StreamlitValueBelowMinError)."""
    from ui.cockpit_inputs_panel import inputs_now

    at = AppTest.from_function(_app, default_timeout=30)
    at.session_state["cockpit_input::absent_until"] = inputs_now().date()
    at.run()
    assert not at.exception, at.exception
    assert at.date_input(key="cockpit_input::absent_until").value > inputs_now().date()


def test_day_without_plan_shows_no_ready_time(panel, monkeypatch):
    """Review risk: with no ready-by hour for today (day type switched off) „Fertig um“ showed
    the current time labelled as house profile default."""
    ev = {"id": "e_golf", "name": "Golf", "type": "ev",
          "charging_schedule": {"enabled": True, "target_soc_percent": 80}}
    monkeypatch.setattr(config, "get_flexible_consumers", lambda *a, **k: [ev])
    at = _run()
    assert at.time_input(key="cockpit_input::e_golf::ready").value is None
    assert "Heute kein Ladeplan im Hausprofil" in _captions(at)


def test_unread_smarthome_limit_disables_limit_and_charge_now(panel, monkeypatch):
    """Review risk: an unread smarthome charge limit showed the slider at 20 % while „Jetzt
    laden“ silently charged to 100 %."""
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_limit_soc", lambda _c: "limit_io")
    at = _run()
    # Fix review: a disabled slider still showed its first option (20 %): no slider at all.
    assert not at.select_slider
    assert any("Ladeziel: noch nicht gelesen" in m.value for m in at.markdown)
    assert at.toggle(key="cockpit_input::e_golf::now").disabled
    assert "aus dem Smarthome (noch nicht gelesen)" in _captions(at)


def test_active_charge_now_can_be_switched_off_without_a_limit(panel, monkeypatch):
    """Fix review: with an unread limit and the smarthome reporting „Jetzt laden“ on, the
    toggle was locked on; switching off needs no limit."""
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_limit_soc", lambda _c: "limit_io")
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_soc_min_immediate", lambda _c: "now_io")
    from ui.cockpit_inputs_panel import inputs_now

    read = inputs_now().isoformat()
    store.save_state({"schema_version": store.SCHEMA_VERSION, "signals": {
        store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE): {
            "cockpit": None, "smarthome": {"value": 80, "read_at": read, "changed_at": read}},
    }})
    at = _run()
    toggle = at.toggle(key="cockpit_input::e_golf::now")
    assert toggle.value is True
    assert not toggle.disabled


def _smarthome_floor(monkeypatch, floor: int, limit: int = 99) -> str:
    """Smarthome reports charge limit and immediate minimum; returns the floor's qualified ID."""
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_limit_soc", lambda _c: "limit_io")
    monkeypatch.setattr(ehal_marker_resolve, "marker_get_evcs_soc_min_immediate", lambda _c: "now_io")
    from ui.cockpit_inputs_panel import inputs_now

    read = inputs_now().isoformat()
    qid = store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)
    store.save_state({"schema_version": store.SCHEMA_VERSION, "signals": {
        key: {"cockpit": None, "smarthome": {"value": value, "read_at": read, "changed_at": None}}
        for key, value in ((store.ev_qid("e_golf", store.KIND_LIMIT_SOC), limit), (qid, floor))
    }})
    return qid


def test_smarthome_minimum_below_the_limit_is_not_charge_now(panel, monkeypatch):
    """Bug 2026-12-20: a permanent immediate minimum of 15 % showed „Jetzt laden“ switched on."""
    _smarthome_floor(monkeypatch, 15)
    at = _run()
    assert at.toggle(key="cockpit_input::e_golf::now").value is False
    assert "Bis mindestens 15 % lädt Earnie immer sofort · aus dem Smarthome" in _captions(at)


def test_switching_charge_now_off_restores_the_smarthome_minimum(panel, monkeypatch):
    """Bug 2026-12-20: switching off wrote 0 % and suspended the smarthome's minimum."""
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
    """Bug 2026-12-22: a smarthome limit of 99 % was shown as 100 %."""
    _smarthome_floor(monkeypatch, 15, limit=99)
    slider = _run().select_slider(key="cockpit_input::e_golf::limit")
    assert slider.value == 99
    assert slider.options == [str(s) for s in (*range(20, 100, 5), 99, 100)]


def test_smarthome_limit_off_the_step_grid_can_be_chosen_again(panel, monkeypatch):
    """Moving the slider away and back wrote 100 % instead of the smarthome's 99 %."""
    _smarthome_floor(monkeypatch, 15, limit=99)
    qid = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)
    at = _run()
    for value in (60, 99):
        at.select_slider(key="cockpit_input::e_golf::limit").set_value(value).run()
        assert not at.exception
        assert store.load_state()["signals"][qid]["cockpit"]["value"] == value
        assert at.select_slider(key="cockpit_input::e_golf::limit").value == value


def test_switching_charge_now_off_asks_for_a_run_at_once(runs):
    """Without it the car charges on until the next quarter hour. The change is saved first."""
    at = _run()
    at.toggle(key="cockpit_input::e_golf::now").set_value(True).run()
    assert runs == []
    at.toggle(key="cockpit_input::e_golf::now").set_value(False).run()
    assert not at.exception
    assert runs == [None]
    assert not at.warning


def test_ending_exceptions_asks_for_a_run_only_if_charge_now_was_on(runs):
    at = _run()
    at.select_slider(key="cockpit_input::e_golf::limit").set_value(60).run()
    at.button(key="cockpit_input::e_golf::reset").click().run()
    assert runs == []
    at.toggle(key="cockpit_input::e_golf::now").set_value(True).run()
    at.button(key="cockpit_input::e_golf::reset").click().run()
    assert not at.exception
    assert runs == [None]


def test_switching_off_without_the_daemon_is_saved_and_says_when_it_applies(panel, monkeypatch):
    from runtime_store.optimize_request import OptimizeRequestError

    def unreachable():
        raise OptimizeRequestError("nicht erreichbar")

    monkeypatch.setattr("runtime_store.optimize_request.request_optimize", unreachable)
    at = _run()
    at.toggle(key="cockpit_input::e_golf::now").set_value(True).run()
    at.toggle(key="cockpit_input::e_golf::now").set_value(False).run()
    assert not at.exception
    assert store.load_state()["signals"][store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)]["cockpit"] is None
    assert any("nächsten Lauf" in w.value for w in at.warning)
    at.run()
    assert not at.warning


def test_failed_write_asks_for_no_run(runs, monkeypatch):
    at = _run()
    at.toggle(key="cockpit_input::e_golf::now").set_value(True).run()

    def full_disk(_state):
        raise OSError("disk full")

    monkeypatch.setattr(store, "save_state", full_disk)
    at.toggle(key="cockpit_input::e_golf::now").set_value(False).run()
    assert runs == []
