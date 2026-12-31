"""Every Cockpit change asks for a run after it is saved; the card names an unreachable service."""
from __future__ import annotations

from datetime import date, time, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store import cockpit_inputs as store
from runtime_store.optimize_request import OptimizeRequestError
from tests.apptest.test_cockpit_inputs_panel_apptest import _app, panel  # noqa: F401
from tests.apptest.test_cockpit_week_plan_apptest import _key as week_key
from tests.apptest.test_cockpit_week_plan_apptest import _pages_app, _stored_schedule, ev_pack  # noqa: F401

_REQUEST = "runtime_store.optimize_request.request_run_after_cockpit_change"
_NOTICE = "nächsten Lauf"
_NOW = "cockpit_input::e_golf::now"
_LIMIT = "cockpit_input::e_golf::limit"


def _cockpit_values() -> dict:
    return {
        qid.rsplit(".", 1)[-1]: entry["cockpit"]["value"]
        for qid, entry in store.load_state()["signals"].items()
        if entry["cockpit"] is not None
    }


@pytest.fixture
def runs(panel, monkeypatch) -> list[dict]:  # noqa: F811
    """The stored Cockpit values at each request."""
    asked: list[dict] = []
    monkeypatch.setattr(_REQUEST, lambda: asked.append(_cockpit_values()))
    return asked


@pytest.fixture
def unreachable(monkeypatch) -> None:
    def fail():
        raise OptimizeRequestError("nicht erreichbar")

    monkeypatch.setattr(_REQUEST, fail)


def _run() -> AppTest:
    at = AppTest.from_function(_app, default_timeout=30).run()
    assert not at.exception, at.exception
    return at


def test_opening_the_page_asks_for_no_run(runs):
    _run().run()
    assert runs == []


def test_every_input_is_saved_before_the_request(runs):
    at = _run()
    at.time_input(key="cockpit_input::e_golf::ready").set_value(time(6, 30)).run()
    assert list(runs[-1]) == [store.KIND_READY_BY]
    at.select_slider(key=_LIMIT).set_value(60).run()
    assert runs[-1][store.KIND_LIMIT_SOC] == 60
    at.toggle(key=_NOW).set_value(True).run()
    assert runs[-1][store.KIND_SOC_MIN_IMMEDIATE] == 60
    at.toggle(key=_NOW).set_value(False).run()
    assert store.KIND_SOC_MIN_IMMEDIATE not in runs[-1]
    at.button(key="cockpit_input::e_golf::reset").click().run()
    assert runs[-1] == {}
    assert len(runs) == 5
    assert not at.exception
    assert not at.warning


def test_absence_on_moved_and_off_ask_for_a_run(panel, monkeypatch):  # noqa: F811
    from ui.cockpit_inputs_panel import inputs_now

    back: list = []
    monkeypatch.setattr(
        _REQUEST, lambda: back.append(store.absence_until(store.load_state(), inputs_now()))
    )
    at = _run()
    at.toggle(key="cockpit_input::absent").set_value(True).run()
    moved = date.today() + timedelta(days=20)
    at.date_input(key="cockpit_input::absent_until").set_value(moved).run()
    at.toggle(key="cockpit_input::absent").set_value(False).run()
    assert not at.exception
    assert len(back) == 3
    assert back[0] is not None and back[1].date() == moved and back[2] is None


def test_planning_and_deleting_a_future_trip_ask_for_no_run(runs):
    at = _run()
    at.button(key="cockpit_input::trip_save").click().run()
    (trip,) = store.load_state()["trips"]
    at.button(key=f"cockpit_input::trip_delete::{trip['id']}").click().run()
    assert not at.exception
    assert store.load_state()["trips"] == []
    assert runs == []


def test_a_failed_write_asks_for_no_run(runs, monkeypatch):
    at = _run()

    def full_disk(_state):
        raise OSError("disk full")

    monkeypatch.setattr(store, "save_state", full_disk)
    at.toggle(key=_NOW).set_value(True).run()
    assert runs == []
    assert any("disk full" in e.value for e in at.error)


def test_an_unreachable_service_is_named_once_and_the_change_is_kept(panel, unreachable):  # noqa: F811
    at = _run()
    at.select_slider(key=_LIMIT).set_value(60).run()
    assert not at.exception
    assert _cockpit_values() == {store.KIND_LIMIT_SOC: 60}
    assert [_NOTICE in w.value for w in at.warning] == [True]
    at.run()
    assert not at.warning


def test_the_notice_stands_on_the_absence_card(panel, unreachable, monkeypatch):  # noqa: F811
    shown: list[str] = []
    from ui import cockpit_run_request

    original = cockpit_run_request.render_notice

    def spy(card):
        import streamlit as st

        if st.session_state.get(cockpit_run_request._NOTICE_KEY) == card:
            shown.append(card)
        original(card)

    monkeypatch.setattr(cockpit_run_request, "render_notice", spy)
    at = _run()
    at.toggle(key="cockpit_input::absent").set_value(True).run()
    assert shown == [cockpit_run_request.ABSENCE_CARD]
    assert len(at.warning) == 1


def test_the_weekly_plan_asks_for_a_run_after_saving(ev_pack, monkeypatch):  # noqa: F811
    hours: list[int] = []
    monkeypatch.setattr(
        _REQUEST, lambda: hours.append(_stored_schedule(ev_pack)["weekday"]["ready_by_hour"])
    )
    at = AppTest.from_function(_pages_app, default_timeout=30).run()
    at.selectbox(key=week_key("weekday", "ready")).set_value(5).run()
    assert not at.exception, at.exception
    assert hours == [5]


def test_the_weekly_plan_names_an_unreachable_service(ev_pack, unreachable):  # noqa: F811
    at = AppTest.from_function(_pages_app, default_timeout=30).run()
    at.selectbox(key=week_key("weekday", "ready")).set_value(5).run()
    assert _stored_schedule(ev_pack)["weekday"]["ready_by_hour"] == 5
    assert sum(_NOTICE in w.value for w in at.warning) == 1
