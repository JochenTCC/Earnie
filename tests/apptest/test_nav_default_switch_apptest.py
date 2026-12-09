"""AppTest: the open start page stays open when setup readiness changes the default page.

Bug (found 2026-12-08 by the browser journey test, seen again on 2.8.0-rc.3): while setup is
incomplete the house configurator is the start page ``/``. Once planning is ready the
Szenario-Explorer becomes the default. Streamlit identifies the default page by its empty URL
path, so the next rerun of a user still on ``/`` rendered the explorer instead of the house
configurator they were editing. Browser variant:
``tests/apptest/e2e/test_journey_new_house.py::test_house_config_stays_open_when_planning_becomes_ready``.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from ui import navigation

_SCRIPT = Path(__file__).parent / "scripts" / "run_nav_default_switch.py"
_READY_KEY = "nav_test_planning_ready"


def _ready() -> bool:
    return bool(st.session_state.get(_READY_KEY, False))


@pytest.fixture
def stub_pages(monkeypatch):
    """Readiness from session state (Cloud demo, explorer only); each page writes its title."""
    import runtime_store.cloud_demo as cloud_demo
    import ui.setup_readiness as setup_readiness
    from ui.pages import page_backtesting, page_house_config, page_scenario_editor, page_tariffs

    monkeypatch.setattr(navigation, "is_setup_navigation_restricted", lambda: not _ready())
    monkeypatch.setattr(navigation, "is_planning_ready", _ready)
    monkeypatch.setattr(navigation, "is_scenario_editor_unlocked", _ready)
    monkeypatch.setattr(navigation, "is_betrieb_unlocked", lambda: False)
    monkeypatch.setattr(cloud_demo, "is_cloud_demo", lambda: True)
    monkeypatch.setattr(setup_readiness, "needs_sb_setup", lambda: True)
    for module, title in (
        (page_house_config, "Hauskonfigurator"),
        (page_scenario_editor, "Szenarienkonfigurator"),
        (page_tariffs, "Tarife"),
        (page_backtesting, "Szenario-Explorer"),
    ):
        monkeypatch.setattr(module, "render", lambda title=title: st.markdown(f"page: {title}"))


def _page(at: AppTest) -> str:
    (shown,) = [m.value for m in at.markdown if m.value.startswith("page: ")]
    return shown


def test_start_page_stays_open_when_planning_becomes_ready(stub_pages) -> None:
    at = AppTest.from_file(str(_SCRIPT), default_timeout=30).run()
    assert not at.exception
    assert _page(at) == "page: Hauskonfigurator"

    at.session_state[_READY_KEY] = True  # e.g. „Haus Wärme“ created: planning is ready now
    at.run()

    assert not at.exception
    assert _page(at) == "page: Hauskonfigurator"


def _spec(url_path: str, *, default: bool = False) -> navigation.PageSpec:
    return navigation.PageSpec(lambda: None, url_path, "", "", url_path, default=default)


def test_session_start_page_is_kept_while_registered() -> None:
    specs = [_spec("house-config"), _spec("scenario-explorer", default=True)]

    kept = navigation.keep_session_default(specs, "house-config")

    assert [s.url_path for s in kept if s.default] == ["house-config"]


@pytest.mark.parametrize("session_default", [None, "smarthome-backend"])
def test_new_or_unregistered_start_page_takes_the_computed_one(session_default) -> None:
    specs = [_spec("house-config"), _spec("scenario-explorer", default=True)]

    assert navigation.keep_session_default(specs, session_default) == specs


def test_new_session_starts_on_the_explorer_once_planning_is_ready(stub_pages) -> None:
    at = AppTest.from_file(str(_SCRIPT), default_timeout=30)
    at.session_state[_READY_KEY] = True
    at.run()

    assert not at.exception
    assert _page(at) == "page: Szenario-Explorer"
