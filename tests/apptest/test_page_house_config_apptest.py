"""AppTest-Smoketests für den Hauskonfigurator (echtes Rendering, headless).

AppTest.from_function() führt nur den Funktions-Body ohne Modul-Imports aus
(NameError auf importierte Namen) — daher zeigt jedes Test-Skript unter
tests/apptest/scripts/ per from_file() auf die echte render()-Funktion.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
# Battery/PV forms grew (entity-id lock, readiness); default 3s flakes under xdist.
_TIMEOUT_S = 10.0


def test_renders_without_exception():
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception


def test_title_and_default_tab():
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert at.title[0].value == "🏠 Hauskonfigurator"
    [tabs] = at.segmented_control
    assert tabs.options == [
        "Hausprofil",
        "Heizsysteme",
        "Wechselrichter",
        "PV-Felder",
        "Batterien",
        "Wallboxen",
    ]
    assert tabs.value == "Hausprofil"


def test_loxone_import_moved_to_smarthome_backend_page():
    """Loxone-Import now lives on Smarthome-Backend, not Hausprofil (see M4)."""
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not any("Loxone-Import" in h.value for h in at.subheader)


def test_switch_to_pv_tab_renders_without_exception():
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    [tabs] = at.segmented_control
    tabs.set_value("PV-Felder").run(timeout=_TIMEOUT_S)
    assert not at.exception
    [tabs_after] = at.segmented_control
    assert tabs_after.value == "PV-Felder"


def test_switch_to_heizsysteme_tab_shows_variants_editor():
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    [tabs] = at.segmented_control
    tabs.set_value("Heizsysteme").run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert any(h.value == "Heizsystem-Varianten" for h in at.subheader)


def test_switch_to_batterien_tab_renders_without_exception():
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    [tabs] = at.segmented_control
    tabs.set_value("Batterien").run(timeout=_TIMEOUT_S)
    assert not at.exception


def test_switch_to_wechselrichter_tab_renders_without_exception():
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    [tabs] = at.segmented_control
    tabs.set_value("Wechselrichter").run(timeout=_TIMEOUT_S)
    assert not at.exception
    [tabs_after] = at.segmented_control
    assert tabs_after.value == "Wechselrichter"


def test_climate_fetch_over_budget_shows_error_instead_of_hanging(monkeypatch, tmp_path):
    from data import open_meteo_solar_archive as archive
    from optimizer.thermal_year_cache import clear_year_model_caches

    def too_slow(**_kwargs):
        raise archive.ClimateFetchBudgetExceeded("Open-Meteo-Klimadaten: Budget überschritten.")

    monkeypatch.setattr(archive, "_fetch_hourly_archive_chunk", too_slow)
    monkeypatch.setattr(archive, "OPEN_METEO_CACHE_DIR", tmp_path / "cold_cache")
    archive.clear_open_meteo_bundle_mem_cache()
    clear_year_model_caches()
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert any("Budget überschritten" in err.value for err in at.error)


class _BadRequest:
    """Archive answer HTTP 400: ``raise_for_status`` raises a plain ``requests.HTTPError``."""

    status_code = 400
    headers: dict = {}

    def raise_for_status(self):
        import requests

        raise requests.HTTPError("400 Client Error: Bad Request", response=self)

    def json(self):
        return {}


@pytest.mark.parametrize("failure", ["read_timeout", "http_400"])
def test_open_meteo_unreachable_shows_error_instead_of_a_traceback(monkeypatch, tmp_path, failure):
    """rc.2 on Streamlit Cloud: one TLS handshake to the archive timed out (read timeout 10 s)
    and the whole page crashed with ``ApiUnreachableError``. An HTTP error answer (plain
    ``requests.HTTPError``) took the same way. The page now shows a message."""
    import requests

    from data import open_meteo_solar_archive as archive
    from optimizer.thermal_year_cache import clear_year_model_caches

    requested: list[str] = []

    def failing_get(url, params=None, timeout=None, **_kwargs):
        requested.append(url)
        if failure == "http_400":
            return _BadRequest()
        raise requests.exceptions.ReadTimeout(
            f"HTTPSConnectionPool(host='archive-api.open-meteo.com', port=443): "
            f"Read timed out. (read timeout={timeout})"
        )

    def through_real_session(**_kwargs):
        # The apptest conftest mocks the chunk fetch; go through the real HTTP layer instead.
        from data import opendata_session
        from opendata import open_meteo

        return opendata_session.session().get_json(open_meteo.ARCHIVE_URL, {})

    monkeypatch.setattr(requests, "get", failing_get)
    monkeypatch.setattr(archive, "_fetch_hourly_archive_chunk", through_real_session)
    monkeypatch.setattr(archive, "_fetch_archive_payload", through_real_session)
    monkeypatch.setenv("EARNIE_OPEN_METEO_CACHE_PATH", str(tmp_path / "cold_cache"))
    monkeypatch.setattr(archive, "OPEN_METEO_CACHE_DIR", tmp_path / "cold_cache")
    archive.clear_open_meteo_bundle_mem_cache()
    clear_year_model_caches()
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert requested, "the page must reach the archive fetch for this test to mean anything"
    assert not at.exception, [e.value for e in at.exception]
    assert any("Open-Meteo" in err.value and "nicht nutzbar" in err.value for err in at.error)
