"""Regression tests for the review findings the maintainer decided on 2026-12-26."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

_TZ = ZoneInfo("Europe/Vienna")


# --- Analyse: past appliance energy does not depend on today's start plans --------------------


def _finished_hour(monkeypatch, schedules: dict, flex_kw: dict | None = None):
    import config
    from optimizer.appliance_schedule import appliance_as_chart_consumer
    from runtime_store import appliance_schedules, optimization_history
    from ui import consumer_cost_analysis_data as data

    slot = datetime(2026, 11, 24, 10, 0, tzinfo=_TZ)
    snapshot = {"pv_kw": 0.0, "grid_kw": 3.0, "house_kw": 3.0, "flex_kw": flex_kw or {}}
    snapshot["baseload_kw"] = 3.0 - sum(snapshot["flex_kw"].values())
    entry = {
        "completed_at": "2026-11-24T10:00:05+01:00",
        "consumption_snapshot": snapshot,
        "import_price_cent": 30.0,
    }
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(optimization_history, "earliest_replay_completed_at", lambda: slot)
    monkeypatch.setattr(
        optimization_history, "load_replay_entries_between", lambda start, end: [dict(entry)]
    )
    monkeypatch.setattr(appliance_schedules, "load_schedules", lambda: schedules)
    washer = appliance_as_chart_consumer({"id": "wm", "name": "Waschmaschine"})
    series = data.build_cost_analysis_series(now=slot + timedelta(minutes=30), consumers=[washer])
    return {s.consumer_id: s.pv_kwh + s.battery_kwh + s.grid_kwh for s in series.slots[0].shares}


_PLAN = {"wm": {"start_at": "2026-11-24T10:00:00+01:00", "power_kw": 2.0, "runtime_h": 1.0}}


def test_past_shares_are_the_same_with_and_without_a_start_plan(monkeypatch):
    with_plan = _finished_hour(monkeypatch, _PLAN)
    assert with_plan == _finished_hour(monkeypatch, {})
    assert with_plan == {"baseload": pytest.approx(0.75)}


def test_metered_appliance_stays_visible(monkeypatch):
    shares = _finished_hour(monkeypatch, _PLAN, {"wm": 2.0})
    assert shares == {"wm": pytest.approx(0.5), "baseload": pytest.approx(0.25)}
