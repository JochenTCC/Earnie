"""Credit line for Open-Meteo and Energy-Charts on every page that shows their data (CC BY 4.0)."""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.apptest.credit_pages import all_page_specs
from tests.apptest.states import NAV_SECTIONS
from ui import cockpit_demo, data_credit, navigation

_SCRIPT = Path(__file__).parent / "scripts" / "run_data_credit.py"
_TIMEOUT_S = 60
_LICENCE = "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)"
_WEATHER = "Wetterdaten: [Open-Meteo.com](https://open-meteo.com/)"
_ENERGY_CHARTS = "[Energy-Charts](https://energy-charts.info)"

_WEATHER_AND_MARKET = (
    "cockpit", "monitor", "devices", "consumer-analysis", "price-forecast", "scenario-explorer",
)
_WEATHER_ONLY = ("setup", "house-config")
_NONE = ("scenario-editor", "tariffs", "smarthome-backend", "ehal-com", "optimizer-daemon")


def _credits(url_path: str) -> list[str]:
    at = AppTest.from_file(str(_SCRIPT), default_timeout=_TIMEOUT_S)
    at.session_state["credit_page"] = url_path
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return [c.value for c in at.caption if "creativecommons.org" in c.value]


def test_every_page_states_its_data_sources():
    """A new page without an entry in ``PAGE_CREDITS`` fails here, not in front of the user."""
    pages = set(all_page_specs())
    assert pages == set(data_credit.PAGE_CREDITS) == {*_WEATHER_AND_MARKET, *_WEATHER_ONLY, *_NONE}
    assert set(NAV_SECTIONS) <= pages


@pytest.mark.parametrize("url_path", _WEATHER_AND_MARKET)
def test_page_credits_weather_and_market_data(url_path, monkeypatch):
    from ui.pages import page_price_forecast

    monkeypatch.delenv(cockpit_demo.ENV, raising=False)
    # Without the local training data (CI) this page stops with a hint; its own smoke test covers it.
    monkeypatch.setattr(page_price_forecast, "render_price_forecast_block", lambda: None)
    (line,) = _credits(url_path)
    assert _WEATHER in line and _ENERGY_CHARTS in line
    assert line.count(_LICENCE) == 2
    assert "DWD (ICON)" in line and "SMARD.de" in line
    assert "von Earnie weiterverarbeitet" in line


@pytest.mark.parametrize("url_path", _WEATHER_ONLY)
def test_page_credits_weather_data(url_path):
    (line,) = _credits(url_path)
    assert _WEATHER in line and _LICENCE in line
    assert _ENERGY_CHARTS not in line
    assert ("GeoNames" in line) == (url_path == "setup")


@pytest.mark.parametrize("url_path", _NONE)
def test_page_without_such_data_has_no_credit(url_path):
    assert _credits(url_path) == []


def test_demo_house_has_invented_data_and_no_credit(monkeypatch):
    monkeypatch.setenv(cockpit_demo.ENV, "1")
    assert _credits("cockpit") == []


def test_credit_shows_when_a_page_returns_early(monkeypatch):
    import config

    monkeypatch.setattr(config, "get_appliances", lambda: [])  # „Keine manuellen Geräte konfiguriert“
    (line,) = _credits("devices")
    assert _WEATHER in line


def test_navigation_registers_the_pages_with_their_credit(monkeypatch):
    import streamlit as st

    shown: list[str] = []
    registered: list = []
    spec = navigation.PageSpec(lambda: shown.append("page"), "Monitor", "🔋", "Betrieb", "monitor", default=True)
    monkeypatch.setattr(navigation, "build_page_specs", lambda keys: [spec])
    monkeypatch.setattr(st, "session_state", {})
    monkeypatch.setattr(st, "Page", lambda render, **kwargs: registered.append(render) or render)
    monkeypatch.setattr(st, "navigation", lambda sections: sections)
    monkeypatch.setattr(st, "caption", shown.append)

    navigation.build_navigation(["sunset2sunset"])
    registered[0]()

    assert shown[0] == "page"
    assert _WEATHER in shown[1]
