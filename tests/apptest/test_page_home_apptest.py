"""AppTest for the Cockpit page frame and the start page choice."""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_home.py"


@pytest.fixture
def start_page(monkeypatch):
    """Start page held in memory; ``set_ui_start_page`` never touches a real config.json."""
    state = {"page": "monitor", "saved": []}

    def _set(page: str) -> None:
        state["saved"].append(page)
        state["page"] = page

    monkeypatch.setattr(config, "get_ui_start_page", lambda: state["page"])
    monkeypatch.setattr(config, "set_ui_start_page", _set)
    return state


def _start_page_buttons(at: AppTest) -> list[str]:
    return [b.label for b in at.button if str(b.key).startswith("start_page_")]


def _captions(at: AppTest) -> list[str]:
    return [item.value for item in at.caption]


def test_renders_title_and_monitor_link(start_page):
    at = AppTest.from_file(str(_SCRIPT)).run()
    assert not at.exception
    assert at.title[0].value == "🏡 Cockpit"
    assert "Zum Monitor" in at.get("page_link")[0].proto.label


def test_offers_button_when_monitor_is_start_page(start_page):
    at = AppTest.from_file(str(_SCRIPT)).run()
    assert _start_page_buttons(at) == ["Als Startseite verwenden"]


def test_button_saves_cockpit_and_says_it_applies_next_time(start_page):
    at = AppTest.from_file(str(_SCRIPT)).run()
    at.button(key="start_page_choose_cockpit").click().run()
    assert not at.exception
    assert start_page["saved"] == ["cockpit"]
    assert not _start_page_buttons(at)
    assert "Das Cockpit ist ab dem nächsten Öffnen von Earnie deine Startseite." in _captions(at)


def test_names_itself_when_cockpit_is_start_page(start_page):
    start_page["page"] = "cockpit"
    at = AppTest.from_file(str(_SCRIPT)).run()
    assert not _start_page_buttons(at)
    assert "Das Cockpit ist deine Startseite." in _captions(at)


def test_start_page_write_refused_in_shadow_mode_is_shown(start_page, monkeypatch):
    """In Shadow Mode a refused start page write shows an error and stores nothing."""
    from runtime_store.shadow.errors import ConfigReadOnlyError

    def _refuse(page: str) -> None:
        raise ConfigReadOnlyError("Shadow Mode: Konfiguration ist schreibgeschützt.")

    monkeypatch.setattr(config, "set_ui_start_page", _refuse)
    at = AppTest.from_file(str(_SCRIPT)).run()
    at.button(key="start_page_choose_cockpit").click().run()
    assert not at.exception, at.exception
    assert any("schreibgeschützt" in e.value for e in at.error)
    assert start_page["page"] == "monitor"


def _control_app():
    import streamlit as st

    from ui.start_page_control import render_start_page_control

    render_start_page_control(st.session_state.get("page", "cockpit"))


def test_start_page_error_stays_on_its_page(start_page, monkeypatch):
    """The refusal error does not show on the other page."""
    from runtime_store.shadow.errors import ConfigReadOnlyError

    def _refuse(page: str) -> None:
        raise ConfigReadOnlyError("Shadow Mode: Konfiguration ist schreibgeschützt.")

    monkeypatch.setattr(config, "set_ui_start_page", _refuse)
    start_page["page"] = "cockpit"
    at = AppTest.from_function(_control_app).run()
    at.session_state["page"] = "monitor"
    at.run()
    at.button(key="start_page_choose_monitor").click().run()
    assert any("schreibgeschützt" in e.value for e in at.error)
    at.session_state["page"] = "cockpit"
    at.run()
    assert not at.error
