"""AppTest of the Cockpit demo mode (P7, P7b): both pages without a backend, inputs only in the session.

Every backend read the pages use outside demo mode raises here, so a page that still reached
one would fail. The inputs file and the house profile must stay untouched.
"""
from __future__ import annotations

import json
from datetime import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store import cockpit_inputs as store
from runtime_store.persist_paths import resolve_house_profiles_json_path
from ui import cockpit_demo as demo

_SCRIPTS = Path(__file__).parent / "scripts"
_EV = "familienauto"
_NIGHT = "cockpit_demo::scene::72"


def _no_backend(*_args, **_kwargs):
    raise AssertionError("Demo-Modus darf kein Backend lesen")


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv(demo.ENV, "1")
    inputs_file = tmp_path / store.FILENAME
    monkeypatch.setattr(store, "_path", lambda: str(inputs_file))
    for target in (
        "integrations.ehal_live.read_live_power_kw",
        "integrations.ehal_live.read_ess_soc",
        "integrations.ehal_live.read_ess_soc_by_id",
        "integrations.ehal_live.read_generic_value",
        "runtime_store.live_display_loader.load_live_display_snapshot",
        "ui.ledger_kpi.load_ledger_kpi",
        "optimizer.absent_mode.resolve_absent_status",
        "house_config.ev_week_plan.save_day_plan",
        "runtime_store.cockpit_inputs.save_state",
    ):
        monkeypatch.setattr(target, _no_backend)
    house = Path(resolve_house_profiles_json_path())
    return {"inputs": inputs_file, "house": house, "house_bytes": house.read_bytes()}


def _untouched(files) -> None:
    assert not files["inputs"].exists()
    assert files["house"].read_bytes() == files["house_bytes"]


def _texts(at: AppTest) -> str:
    return "\n".join(
        [m.value for m in at.markdown] + [c.value for c in at.caption] + [i.value for i in at.info]
    )


def _cockpit() -> AppTest:
    return AppTest.from_file(str(_SCRIPTS / "run_page_home.py")).run(timeout=30)


def test_cockpit_shows_the_example_house(files):
    at = _cockpit()
    assert not at.exception, at.exception
    text = _texts(at)
    assert "Beispielhaus" in text and "17:30" in text
    assert "Die Batterie versorgt gerade das Haus" in text
    assert "**🚗 Familienauto** · angeschlossen · 35 % · ca. 110 km" in text
    assert "**🔋 Batterie** · 96 % ▼ versorgt das Haus" in text
    assert [m.value for m in at.metric] == ["312,00 €"]
    assert not at.get("page_link"), "keine Links zu Monitor oder Startseite im Demo-Modus"
    _untouched(files)


def test_cockpit_inputs_stay_in_the_session(files):
    at = _cockpit()
    at.time_input(key=f"cockpit_input::{_EV}::ready").set_value(time(6, 0)).run(timeout=30)
    assert not at.exception, at.exception
    assert "im Cockpit geändert" in _texts(at)
    assert at.time_input(key=f"cockpit_input::{_EV}::ready").value == time(6, 0)

    at.toggle(key="cockpit_input::absent").set_value(True).run(timeout=30)
    assert not at.exception, at.exception
    assert "Du bist abwesend" in _texts(at)
    _untouched(files)


def test_week_plan_stays_in_the_session(files):
    at = _cockpit()
    key = f"cockpit_week::{_EV}::weekday::ready"
    at.selectbox(key=key).set_value(5).run(timeout=30)
    assert not at.exception, at.exception
    assert at.selectbox(key=key).value == 5
    assert at.session_state["cockpit_demo::evs"][0]["charging_schedule"]["weekday"]["ready_by_hour"] == 5
    _untouched(files)


def test_mein_tag_moves_the_ready_marker(files):
    at = AppTest.from_file(str(_SCRIPTS / "run_page_home_day.py")).run(timeout=30)
    assert not at.exception, at.exception
    assert "Beispielhaus" in _texts(at)
    assert len(at.get("plotly_chart")) == 1
    at.time_input(key=f"cockpit_input::{_EV}::ready").set_value(time(6, 0)).run(timeout=30)
    assert not at.exception, at.exception
    spec = json.loads(at.get("plotly_chart")[0].proto.spec)
    labels = [a.get("text", "") for a in spec["layout"].get("annotations", [])]
    assert any(label.startswith("⏰ 6:00") for label in labels), labels
    _untouched(files)


def _click(at: AppTest, key: str) -> AppTest:
    at.button(key=key).click().run(timeout=30)
    assert not at.exception, at.exception
    return at


def _ready_at(at: AppTest, clock: time) -> AppTest:
    at.time_input(key=f"cockpit_input::{_EV}::ready").set_value(clock).run(timeout=30)
    assert not at.exception, at.exception
    return at


def test_a_scene_shows_the_house_at_its_time(files):
    at = _click(_cockpit(), _NIGHT)
    text = _texts(at)
    assert "es ist 1:00 Uhr" in text
    assert "Das Auto lädt gerade" in text
    _untouched(files)


def test_the_time_lapse_plays_to_the_next_scene(files, monkeypatch):
    seconds = [1000.0]
    monkeypatch.setattr(demo.clock_time, "monotonic", lambda: seconds[0])
    at = _click(_cockpit(), "cockpit_demo::play")
    assert at.button(key="cockpit_demo::pause")
    seconds[0] += 3 * demo.SECONDS_PER_SLOT
    at.run(timeout=30)
    assert "es ist 18:15 Uhr" in _texts(at)
    seconds[0] += 1000.0
    at.run(timeout=30)
    assert not at.exception, at.exception
    assert "es ist 1:00 Uhr" in _texts(at)
    assert at.button(key="cockpit_demo::play"), "am Halt steht wieder Abspielen"
    _untouched(files)


def test_an_input_plans_the_day_again(files):
    """Test task 1: ready by 6:30 at 90 %; the car must have it when the time comes."""
    at = _ready_at(_cockpit(), time(6, 30))
    at.select_slider(key=f"cockpit_input::{_EV}::limit").set_value(90).run(timeout=30)
    assert not at.exception, at.exception
    _click(at, "cockpit_demo::scene::96")
    assert "**🚗 Familienauto** · angeschlossen · 90 %" in _texts(at)
    _untouched(files)


def test_charge_now_starts_charging_and_can_be_withdrawn(files):
    at = _cockpit()
    key = f"cockpit_input::{_EV}::now"
    at.toggle(key=key).set_value(True).run(timeout=30)
    assert not at.exception, at.exception
    assert "Das Auto lädt gerade" in _texts(at)
    at.toggle(key=key).set_value(False).run(timeout=30)
    assert "Die Batterie versorgt gerade das Haus" in _texts(at)
    _untouched(files)


def test_the_weekly_plan_plans_the_day_again(files):
    at = _cockpit()
    at.selectbox(key=f"cockpit_week::{_EV}::weekday::ready").set_value(3).run(timeout=30)
    assert not at.exception, at.exception
    slots = at.session_state["cockpit_demo::run"].slots
    assert max(i for i, slot in enumerate(slots) if slot.ev_kw > 0) < 80  # before 3:00


def test_the_end_compares_with_the_house_without_earnie(files):
    at = _click(_cockpit(), "cockpit_demo::scene::96")
    assert len(at.success) == 1
    assert "ohne Earnie" in at.success[0].value and "kein Durchschnitt" in at.success[0].value
    # Review: without the battery levels a day with „Jetzt laden“ looked like a loss.
    assert "Batterie ist dabei noch zu 9" in at.success[0].value
    assert "ohne Earnie zu 10 %" in at.success[0].value


def test_a_jump_ends_like_the_played_day(files, monkeypatch):
    """Review: an exception that ended on the way kept ruling the hours a jump skipped."""
    seconds = [0.0]
    monkeypatch.setattr(demo.clock_time, "monotonic", lambda: seconds[0])

    def _with_exception() -> AppTest:
        at = _ready_at(_cockpit(), time(20, 0))
        at.select_slider(key=f"cockpit_input::{_EV}::limit").set_value(50).run(timeout=30)
        assert not at.exception, at.exception
        return at

    jumped = _click(_with_exception(), "cockpit_demo::scene::96")
    assert "**🚗 Familienauto** · angeschlossen · 80 %" in _texts(jumped)

    played = _with_exception()
    played.toggle(key=demo._STOPS_WIDGET_KEY).set_value(False).run(timeout=30)
    _click(played, "cockpit_demo::play")
    for _step in range(9):
        seconds[0] += 6 * demo.SECONDS_PER_SLOT
        played.run(timeout=30)
    run = "cockpit_demo::run"
    assert played.session_state[run].slots == jumped.session_state[run].slots


def _controls_or_another_page():
    import streamlit as st

    from ui import cockpit_demo

    if st.session_state.get("other_page"):
        st.write("andere Seite")
    else:
        cockpit_demo.render_playing(lambda: None)


def test_the_halt_setting_survives_a_page_change(files):
    """Review: Streamlit drops the toggle's value with the widget, so halting came back on."""
    at = AppTest.from_function(_controls_or_another_page).run(timeout=30)
    at.toggle(key=demo._STOPS_WIDGET_KEY).set_value(False).run(timeout=30)
    at.session_state["other_page"] = True
    at.run(timeout=30)
    assert not at.toggle, "der Schalter ist auf der anderen Seite nicht da"
    at.session_state["other_page"] = False
    at.run(timeout=30)
    assert not at.exception, at.exception
    assert at.toggle(key=demo._STOPS_WIDGET_KEY).value is False


def test_the_weekly_target_does_not_change_the_plan(files):
    """As on a real install: a plugged-in car is planned from its measured charge."""
    at = _cockpit()
    before = at.session_state["cockpit_demo::run"].slots
    at.number_input(key=f"cockpit_week::{_EV}::weekday::soc").set_value(20.0).run(timeout=30)
    assert not at.exception, at.exception
    assert at.session_state["cockpit_demo::run"].slots == before


@pytest.mark.parametrize("key", ["cockpit_demo::scene::0", "cockpit_demo::start_over"])
def test_going_back_or_a_new_person_forgets_the_inputs(files, key):
    at = _ready_at(_cockpit(), time(6, 0))
    _click(at, key)
    assert at.time_input(key=f"cockpit_input::{_EV}::ready").value == time(7, 0)
    assert "im Cockpit geändert" not in _texts(at)


def test_a_failed_plan_is_shown_and_keeps_the_old_one(files, monkeypatch):
    at = _cockpit()

    def _fail(*_args):
        raise ValueError("Das Beispielhaus ließ sich nicht planen.")

    monkeypatch.setattr(demo.house, "plan", _fail)
    _ready_at(at, time(6, 0))
    assert any("nicht planen" in e.value for e in at.error)
    assert "Die Batterie versorgt gerade das Haus" in _texts(at)
