"""AppTest: the Cockpit page warns about exchange prices, not only the Monitor.

Bug (2.9.0-dev.14, found in a lab test during an Energy-Charts outage): only the Monitor showed
the warning about hourly, incomplete or missing prices, the documentation promised it for the
Cockpit.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

import config
from runtime_store import market_price_status as mps
from tests.apptest.test_cockpit_cards_apptest import _SCRIPT, _now, page  # noqa: F401
from tests.apptest.test_cockpit_demo_apptest import files  # noqa: F401
from tests.apptest.test_cockpit_live_refresh_apptest import _tick, timers  # noqa: F401


@pytest.fixture
def prices(tmp_path, monkeypatch):
    """Write the price status the daemon leaves behind; the live scenario has a tariff per ``mtu``."""
    monkeypatch.setattr(mps, "status_path", lambda: str(tmp_path / mps.STATUS_FILENAME))
    settings = dict(config.get_resolved_runtime_settings() or {})

    def _save(mtu: str = "15min", **status) -> None:
        settings["_import_tariff_spec"] = {"type": "spot_hourly", "settlement_mtu": mtu}
        settings["_export_tariff_spec"] = None
        monkeypatch.setattr(config, "get_resolved_runtime_settings", lambda: settings)
        mps.save_status(checked_at=_now(), **{"available": True, **status})

    return _save


def _run() -> AppTest:
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=30)
    assert not at.exception, at.exception
    return at


def _hourly() -> str:
    return (_now() + timedelta(hours=5)).isoformat()


def test_hourly_prices_are_named_and_the_warning_goes_without_a_click(
    page, prices, timers, monkeypatch  # noqa: F811
):
    prices(hourly_last=_hourly())
    at = _run()
    assert [w.value.startswith("**Nur Stundenpreise bis ") for w in at.warning] == [True]

    prices()  # the quarter-hour prices are back
    _tick(at, timers, monkeypatch)
    assert not at.warning


def test_hourly_prices_are_fine_for_a_tariff_settled_per_hour(page, prices):  # noqa: F811
    prices("60min", hourly_last=_hourly())
    assert not _run().warning


def test_missing_prices_are_named(page, prices):  # noqa: F811
    prices(missing_from=_now().isoformat())
    assert [w.value.startswith("**Börsenstrompreise unvollständig:**") for w in _run().warning] == [True]


def test_no_prices_at_all_is_an_error(page, prices):  # noqa: F811
    prices(available=False)
    assert [e.value.startswith("**Keine Börsenstrompreise:**") for e in _run().error] == [True]


def test_the_example_house_shows_no_warning_of_the_real_plant(files, prices):  # noqa: F811
    prices(available=False)
    assert not _run().error
