"""Tests für die Seiten-Registry der Menüstruktur (Env-/Config-Gating)."""
from __future__ import annotations

from unittest.mock import MagicMock

from ui.navigation import build_page_specs, wrap_offline_stub

_FULL_MODES = ["sunset2sunset", "scenario_explorer", "live_environment"]


def _titles(keys: list[str]) -> list[str]:
    return [spec.title for spec in build_page_specs(keys)]


def test_default_pages_include_core_and_scenario_explorer(monkeypatch):
    monkeypatch.setenv("LOXONE_IP", "192.168.178.20")
    monkeypatch.setenv("LOXONE_USER", "earnie")
    monkeypatch.setenv("LOXONE_PASS", "secret")
    titles = _titles(_FULL_MODES)
    assert "Monitor" in titles
    assert "Manuelle Geräte" in titles
    assert "Szenario-Explorer" in titles
    assert "Analyse Verbrauch & Kosten" in titles
    assert "Live-Konfiguration" not in titles
    assert "EHAL-Com" in titles
    assert "Preis-Prognose (Dev)" not in titles


def test_price_forecast_page_only_when_enabled():
    with_pf = _titles([*_FULL_MODES, "price_forecast"])
    assert "Preis-Prognose (Dev)" in with_pf


def test_only_sunset_hides_dev_and_scenario_explorer(monkeypatch):
    monkeypatch.setenv("LOXONE_IP", "192.168.178.20")
    monkeypatch.setenv("LOXONE_USER", "earnie")
    monkeypatch.setenv("LOXONE_PASS", "secret")
    titles = _titles(["sunset2sunset", "live_environment"])
    assert "Monitor" in titles
    assert "Optimierer-Dienst" in titles
    assert "Analyse Verbrauch & Kosten" in titles
    assert "Live-Konfiguration" not in titles
    assert "Szenario-Explorer" not in titles
    assert "Preis-Prognose (Dev)" not in titles


def test_scenario_explorer_only_hides_betrieb_and_echtzeit():
    titles = _titles(["scenario_explorer"])
    assert "Monitor" not in titles
    assert "Manuelle Geräte" not in titles
    assert "Analyse Verbrauch & Kosten" not in titles
    assert "Live-Konfiguration" not in titles
    assert "Optimierer-Dienst" not in titles
    assert "EHAL-Com" not in titles
    assert "Szenario-Explorer" in titles
    assert "Hauskonfigurator" in titles
    defaults = [spec for spec in build_page_specs(["scenario_explorer"]) if spec.default]
    assert len(defaults) == 1
    assert defaults[0].title == "Szenario-Explorer"


def test_verbraucheranalyse_hidden_without_live_environment():
    titles = _titles(["sunset2sunset", "scenario_explorer"])
    assert "Monitor" in titles
    assert "Analyse Verbrauch & Kosten" not in titles
    assert "Live-Konfiguration" not in titles
    assert "Optimierer-Dienst" not in titles


def _start_page(monkeypatch, page: str) -> None:
    import config

    monkeypatch.setattr(config, "get_ui_start_page", lambda: page)


def test_monitor_is_single_default_for_start_page_monitor(monkeypatch):
    _start_page(monkeypatch, "monitor")
    specs = build_page_specs(_FULL_MODES)
    defaults = [spec for spec in specs if spec.default]
    assert len(defaults) == 1
    assert defaults[0].title == "Monitor"


def test_cockpit_is_single_default_for_start_page_cockpit(monkeypatch):
    _start_page(monkeypatch, "cockpit")
    specs = build_page_specs(_FULL_MODES)
    defaults = [spec for spec in specs if spec.default]
    assert len(defaults) == 1
    assert defaults[0].title == "Cockpit"


def test_betrieb_url_paths_cockpit_and_monitor(monkeypatch):
    """Cockpit P1: the Monitor moved from ``cockpit`` to ``monitor``; the Cockpit took ``cockpit``."""
    _start_page(monkeypatch, "monitor")
    by_title = {s.title: s.url_path for s in build_page_specs(_FULL_MODES)}
    assert by_title["Cockpit"] == "cockpit"
    assert by_title["Monitor"] == "monitor"
    betrieb = [s.title for s in build_page_specs(_FULL_MODES) if s.section == "Betrieb"]
    assert betrieb[:3] == ["Cockpit", "Mein Tag", "Monitor"]  # Mein Tag: Cockpit P6
    assert by_title["Mein Tag"] == "mein-tag"


def test_mein_tag_is_never_the_default(monkeypatch):
    """Cockpit P6: prototype B is no start page choice; the default stays Cockpit or Monitor."""
    for start in ("cockpit", "monitor"):
        _start_page(monkeypatch, start)
        spec = next(s for s in build_page_specs(_FULL_MODES) if s.title == "Mein Tag")
        assert not spec.default


def test_start_page_ignored_without_betrieb(monkeypatch):
    """Without the Betrieb section the start page setting has no page to point to."""
    _start_page(monkeypatch, "cockpit")
    titles = _titles(["scenario_explorer"])
    assert "Cockpit" not in titles


def test_url_paths_are_unique():
    specs = build_page_specs([*_FULL_MODES, "price_forecast"])
    url_paths = [spec.url_path for spec in specs]
    assert len(url_paths) == len(set(url_paths))


def test_sections_are_assigned(monkeypatch):
    monkeypatch.setenv("LOXONE_IP", "192.168.178.20")
    monkeypatch.setenv("LOXONE_USER", "earnie")
    monkeypatch.setenv("LOXONE_PASS", "secret")
    specs = build_page_specs([*_FULL_MODES, "price_forecast"])
    sections = {spec.title: spec.section for spec in specs}
    assert sections["Cockpit"] == "Betrieb"
    assert sections["Monitor"] == "Betrieb"
    assert sections["Manuelle Geräte"] == "Betrieb"
    assert sections["Analyse Verbrauch & Kosten"] == "Betrieb"
    assert sections["Preis-Prognose (Dev)"] == "Betrieb"
    assert sections["Szenario-Explorer"] == "Konfiguration"
    assert sections["Hauskonfigurator"] == "Konfiguration"
    assert "Live-Konfiguration" not in sections
    assert sections["EHAL-Com"] == "Daemon Control"
    assert "Analyse" not in {s.section for s in specs}
    assert "Planung" not in {s.section for s in specs}
    assert "Live-Cockpit" not in {s.section for s in specs}


def test_betrieb_order_price_forecast_after_verbraucheranalyse():
    specs = build_page_specs([*_FULL_MODES, "price_forecast"])
    betrieb = [s.title for s in specs if s.section == "Betrieb"]
    assert betrieb.index("Analyse Verbrauch & Kosten") < betrieb.index("Preis-Prognose (Dev)")


def test_konfiguration_order_explorer_last_when_unlocked():
    specs = build_page_specs(_FULL_MODES)
    konfig = [s.title for s in specs if s.section == "Konfiguration"]
    assert "Live-Konfiguration" not in konfig
    assert konfig[-1] == "Szenario-Explorer"
    assert konfig.index("Hauskonfigurator") < konfig.index("Szenario-Explorer")


def test_wrap_offline_stub_shows_notice(monkeypatch):
    calls: list[str] = []

    def _render() -> None:
        calls.append("render")

    fake_st = MagicMock()
    monkeypatch.setitem(__import__("sys").modules, "streamlit", fake_st)
    wrapped = wrap_offline_stub(
        _render,
        "offline-notice",
        is_offline=lambda: True,
    )
    wrapped()
    fake_st.warning.assert_called_once_with("offline-notice")
    assert calls == []


def test_wrap_offline_stub_calls_render_when_online():
    calls: list[str] = []

    def _render() -> None:
        calls.append("render")

    wrapped = wrap_offline_stub(
        _render,
        "offline-notice",
        is_offline=lambda: False,
    )
    wrapped()
    assert calls == ["render"]


def test_build_navigation_adds_hidden_alias_for_start_page(monkeypatch):
    """``/monitor`` must open the Monitor while it is the start page (Streamlit serves it at ``/``)."""
    import streamlit as st

    from ui import navigation
    from ui.navigation import PageSpec

    created: list[dict] = []
    switched: list[object] = []

    class _FakePage:
        def __init__(self, render, **kwargs):
            self.render = render
            self.kwargs = kwargs
            created.append({"page": self, **kwargs})

    def _render() -> None:
        pass

    specs = [
        PageSpec(_render, "Cockpit", "🏡", "Betrieb", "cockpit"),
        PageSpec(_render, "Monitor", "🔋", "Betrieb", "monitor", default=True),
    ]
    monkeypatch.setattr(navigation, "build_page_specs", lambda keys: specs)
    monkeypatch.setattr(st, "session_state", {})
    monkeypatch.setattr(st, "Page", _FakePage)
    monkeypatch.setattr(st, "navigation", lambda sections: sections)
    monkeypatch.setattr(st, "switch_page", switched.append)

    sections = navigation.build_navigation(["sunset2sunset"])

    monitor = next(c["page"] for c in created if c.get("default"))
    aliases = [c for c in created if c.get("visibility") == "hidden"]
    assert monitor.kwargs["url_path"] == ""
    assert [a["url_path"] for a in aliases] == ["monitor"]
    assert aliases[0]["page"] in sections["Betrieb"]
    assert st.session_state[navigation._NAV_PAGES_SESSION_KEY]["monitor"] is monitor
    aliases[0]["page"].render()
    assert switched == [monitor]
