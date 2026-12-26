"""The cockpit warns when the exchange prices are hourly only, incomplete or missing.

Symptom (2026-12-24 to 2026-12-26): both quarter-hour sources were down, Earnie planned a
quarter-hourly tariff with aWATTar's hourly prices, and nothing in the cockpit said so.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from data import tared_live_market as elm
from runtime_store import market_price_status as mps
from tests.test_tared_live_market import (  # noqa: F401 — ``live`` is a fixture
    DAY_START,
    TZ,
    _energy_charts,
    _install_web,
    _Response,
    live,
)
from ui import market_price_notice

AFTERNOON = datetime(2026, 12, 15, 13, 30, tzinfo=TZ)
QUARTER_HOURLY = {"type": "spot_hourly", "settlement_mtu": "15min"}
HOURLY = {"type": "spot_hourly", "settlement_mtu": "60min"}
LEAD = timedelta(days=7)


def _awattar(hours: int) -> _Response:

    first = DAY_START - LEAD
    data = [
        {
            "start_timestamp": int((first + timedelta(hours=i)).timestamp() * 1000),
            "end_timestamp": int((first + timedelta(hours=i + 1)).timestamp() * 1000),
            "marketprice": 90.0 + i,
        }
        for i in range(hours)
    ]
    return _Response(json.dumps({"data": data}))


@pytest.fixture
def notices(monkeypatch):
    """Render the notice at ``now`` for a tariff; returns [(kind, text)]."""

    def _render(now: datetime, spec: dict = QUARTER_HOURLY) -> list[tuple[str, str]]:
        shown: list[tuple[str, str]] = []
        monkeypatch.setattr(market_price_notice, "live_now", lambda: now)
        monkeypatch.setattr(
            market_price_notice.config, "get_resolved_runtime_settings", lambda: {"_import_tariff_spec": spec}
        )
        monkeypatch.setattr(market_price_notice.st, "warning", lambda text: shown.append(("warning", text)))
        monkeypatch.setattr(market_price_notice.st, "error", lambda text: shown.append(("error", text)))
        market_price_notice.render_market_price_notice()
        return shown

    return _render


def _fetch(live, monkeypatch, now, **answers):  # noqa: F811
    live["clock"]["now"] = now
    _install_web(monkeypatch, **answers)
    monkeypatch.setattr(
        elm.config, "get_resolved_runtime_settings", lambda: {"_house_profile": {"land": "AT"}}
    )
    return elm.fetch_live_day_ahead_prices()


def test_hourly_fallback_is_shown_until_quarter_hours_arrive(live, monkeypatch, notices):  # noqa: F811
    _fetch(live, monkeypatch, AFTERNOON, **{"api.awattar.at": _awattar(9 * 24)})
    shown = notices(AFTERNOON)
    assert [kind for kind, _ in shown] == ["warning"]
    assert "Nur Stundenpreise bis 17.12. 00:00 Uhr" in shown[0][1]
    assert notices(AFTERNOON, HOURLY) == []  # settled per hour: nothing is wrong

    later = AFTERNOON + timedelta(hours=1)  # Earnie-TarEd asks again once an hour
    answer = _Response(json.dumps(_energy_charts(DAY_START - LEAD, 9 * 24)))
    rows = _fetch(live, monkeypatch, later, **{"api.energy-charts.info": answer})
    assert len({row["price_buy"] for row in rows[-4:]}) == 4
    assert notices(later) == []


def test_missing_tomorrow_is_shown_from_14_on_only(live, monkeypatch, notices):  # noqa: F811

    today_only = _Response(json.dumps(_energy_charts(DAY_START - LEAD, 8 * 24)))
    _fetch(live, monkeypatch, AFTERNOON, **{"api.energy-charts.info": today_only})
    assert notices(AFTERNOON) == []
    shown = notices(AFTERNOON.replace(hour=14, minute=0))
    assert [kind for kind, _ in shown] == ["warning"]
    assert "Ab 16.12. 00:00 Uhr fehlen die Preise" in shown[0][1]


def test_no_price_at_all_is_an_error_although_the_cycle_aborts(live, monkeypatch, notices):  # noqa: F811
    assert _fetch(live, monkeypatch, AFTERNOON) is None
    assert [kind for kind, _ in notices(AFTERNOON)] == ["error"]


def test_missing_today_is_shown_at_any_hour():
    now = datetime(2026, 12, 15, 9, 0, tzinfo=TZ)
    status = {
        "checked_at": now.isoformat(),
        "available": True,
        "missing_from": "2026-12-15T18:00:00+01:00",
    }
    assert mps.current_problem(status, now) == mps.PROBLEM_MISSING


def test_an_old_or_unreadable_status_shows_nothing(live, tmp_path, notices):  # noqa: F811
    assert notices(AFTERNOON) == []
    mps.save_status(checked_at=AFTERNOON - timedelta(hours=3), available=False)
    assert notices(AFTERNOON) == []
    (tmp_path / mps.STATUS_FILENAME).write_text("{", encoding="utf-8")
    assert notices(AFTERNOON) == []
