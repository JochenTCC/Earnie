"""AppTest: an open Cockpit page follows the house by itself.

Bug (2.9.0-dev.6): the live values were read once per page run and no part of the page had a
timer, so „Energie gerade“ kept the figures of the last load or click. ``_tick`` does what the
browser does when a timer fires: it reruns only the fragments that announced one.
"""
from __future__ import annotations

from functools import partial

import pytest
from streamlit.testing.v1 import AppTest, local_script_runner
from streamlit.testing.v1.local_script_runner import LocalScriptRunner

from tests.apptest.test_cockpit_cards_apptest import _SCRIPT, _picture, _texts, page  # noqa: F401
from ui.fragment_refresh import STATUS_FRAGMENT_RUN_EVERY


@pytest.fixture
def timers(monkeypatch):
    """Fragment id → interval (s) of every timer the page sent to the browser."""
    found: dict[str, float] = {}
    original = LocalScriptRunner.forward_msgs

    def _forward_msgs(self):
        messages = original(self)
        for msg in messages:
            if msg.WhichOneof("type") == "auto_rerun":
                found[msg.auto_rerun.fragment_id] = msg.auto_rerun.interval
        return messages

    monkeypatch.setattr(LocalScriptRunner, "forward_msgs", _forward_msgs)
    return found


def _tick(at: AppTest, timers: dict[str, float], monkeypatch) -> None:
    due = [fid for fid, interval in timers.items() if interval <= STATUS_FRAGMENT_RUN_EVERY]
    assert due, "the page has no timer for the live values"
    with monkeypatch.context() as patch:
        patch.setattr(
            local_script_runner, "RerunData",
            partial(local_script_runner.RerunData, fragment_id_queue=due),
        )
        at.run(timeout=30)
    assert not at.exception, at.exception


def test_an_open_page_follows_the_house_without_a_click(page, timers, monkeypatch):  # noqa: F811
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    assert "2,0 kW" in _picture(at) and "Golf 50%" in _picture(at)

    page["power"] = {"pv": 0.0, "grid": 3.7, "battery": 0.0, "house": 3.7}
    page["ev"] = (False, 50.0, 40.0)
    _tick(at, timers, monkeypatch)

    picture = _picture(at)
    assert "3,7 kW" in picture and "2,0 kW" not in picture
    # The car's own card tells the same as the picture.
    assert "frei" in picture and "Golf" not in picture
    assert "nicht angeschlossen · 50 %" in _texts(at)


def test_a_lost_connection_shows_without_a_click(page, timers, monkeypatch):  # noqa: F811
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    page["power"] = None
    _tick(at, timers, monkeypatch)
    text = _texts(at)
    assert not at.get("bidi_component")
    assert "Live-Werte gerade nicht lesbar." in text and "keine Verbindung zur Anlage" in text


def test_the_refresh_leaves_the_inputs_alone(page, timers, monkeypatch):  # noqa: F811
    from ui import cockpit_inputs_panel as inputs

    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    at.select_slider(key="cockpit_input::e_golf::limit").set_value(60).run(timeout=30)
    drawn = []
    monkeypatch.setattr(inputs, "render_ev_inputs", lambda *_a, **_k: drawn.append("ev"))
    monkeypatch.setattr(inputs, "render_absence_input", lambda *_a, **_k: drawn.append("absence"))
    _tick(at, timers, monkeypatch)
    assert drawn == []
    assert at.session_state["cockpit_input::e_golf::limit"] == 60


def test_the_figures_of_one_picture_are_read_together(page, monkeypatch):  # noqa: F811
    """The plan snapshot was loaded between the power balance and the consumers of one picture."""
    from ui import cockpit_energy_now as energy
    from ui.pages import page_home

    reads = []

    def _logged(name, read):
        def _read(*args, **kwargs):
            reads.append(name)
            return read(*args, **kwargs)
        return _read

    monkeypatch.setattr(page_home, "_read_live_power", _logged("live", page_home._read_live_power))
    monkeypatch.setattr(page_home, "_ev_live", _logged("live", page_home._ev_live))
    monkeypatch.setattr(energy, "_measured_kw", _logged("live", energy._measured_kw))
    monkeypatch.setattr(energy, "_battery_socs", _logged("live", energy._battery_socs))
    monkeypatch.setattr(page_home, "_plan_facts", _logged("plan", page_home._plan_facts))
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    first = reads.index("live")
    assert reads[first:first + 4] == ["live"] * 4
