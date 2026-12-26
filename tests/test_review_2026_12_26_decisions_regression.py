"""Regression tests for the review findings the maintainer decided on 2026-12-26."""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from ui.consumption_display.period import PeriodKind, TimeWindow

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


# --- Analyse: no efficiency / standby recommendation with several house batteries -------------


def _battery_caption(monkeypatch, batteries: list[dict]) -> str:
    from ui import consumer_cost_analysis_charts as charts
    from ui.consumer_cost_analysis_data import BASELOAD_ID, CostAnalysisSeries, build_slot_from_powers

    captions: list[str] = []
    fake = SimpleNamespace(
        caption=captions.append,
        plotly_chart=lambda *a, **k: None,
        columns=lambda n: [_Column() for _ in range(n)],
    )
    monkeypatch.setattr(charts, "st", fake)
    monkeypatch.setattr(charts, "render_period_kpis", lambda *a, **k: None)
    monkeypatch.setattr(charts, "_consumers_by_id", dict)
    monkeypatch.setattr(charts.config, "get_battery_params", lambda: batteries[0])
    monkeypatch.setattr(charts.config, "get_battery_params_list", lambda: batteries)
    start = datetime(2026, 9, 14)
    common = {"price_cent": 30.0, "pv_kw": 0.0, "load_by_id": {BASELOAD_ID: 20.0}, "grid_export_kw": 0.0}
    slots = (
        build_slot_from_powers(
            slot_start=start, battery_charge_kw=40.0, battery_discharge_kw=0.0, grid_import_kw=60.0, **common
        ),
        build_slot_from_powers(
            slot_start=start + timedelta(minutes=15),
            battery_charge_kw=0.0,
            battery_discharge_kw=20.0,
            grid_import_kw=0.0,
            **common,
        ),
    )
    series = CostAnalysisSeries(
        slots=slots, consumer_labels={}, data_start=start, data_end=slots[-1].slot_start
    )
    window = TimeWindow(start=start - timedelta(days=1), end=start + timedelta(days=6), kind=PeriodKind.ROLLING_7)
    charts.render_window_analysis(series, window=window, now=window.end)
    return next(c for c in captions if c.startswith("Batterie"))


class _Column:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _battery(battery_id: str, capacity: float) -> dict:
    return {
        "id": battery_id,
        "battery_capacity_kwh": capacity,
        "efficiency": 0.95,
        "standby_power_kw": 0.02,
        "control": "full",
        "ac_connection": "grid_tied",
    }


def test_several_batteries_get_a_note_instead_of_a_recommendation(monkeypatch):
    text = _battery_caption(monkeypatch, [_battery("a", 5.0), _battery("b", 15.0)])
    assert "Keine Empfehlung für Wirkungsgrad und Standby" in text
    assert "Empfehlung für HK" not in text and "Empfehlung Standby" not in text
    assert "Laden 10,00 kWh · Entladen 5,00 kWh" in text
    assert "Summe 0,040 kW" in text


def test_one_battery_keeps_its_recommendation(monkeypatch):
    text = _battery_caption(monkeypatch, [_battery("a", 5.0)])
    assert "Empfehlung für HK" in text and "Keine Empfehlung" not in text


# --- Scenario Explorer: a window computed after the run says so -------------------------------


@pytest.mark.parametrize("kind", ["on_demand", "strict_slow"])
def test_recalculated_window_shows_a_note(monkeypatch, kind):
    from ui import backtesting_deviation_list as dl
    from ui import backtesting_display_bundle as bundle_mod
    from ui.simulation_display_bundle import OptimizationDisplayBundle

    fields = dict.fromkeys(OptimizationDisplayBundle.__dataclass_fields__)
    fields.update(savings_info={}, window_recalculated=False)
    monkeypatch.setattr(
        bundle_mod, "build_optimization_display_bundle", lambda *a, **k: OptimizationDisplayBundle(**fields)
    )
    row = {"slot_datetime": "2026-06-25T00:00:00", "Simulierter SoC (%)": 50.0}
    monkeypatch.setattr(bundle_mod, "_build_backtesting_savings_info", lambda *a, **k: {})
    monkeypatch.setattr(bundle_mod, "build_backtesting_chart_context", lambda *a, **k: None)
    monkeypatch.setattr(bundle_mod, "_battery_params_from_snapshot", lambda s: {})
    monkeypatch.setattr(bundle_mod, "flex_consumers_from_snapshot", lambda s: [])
    snapshot = {
        "window_anchor": "2026-06-25T00:00:00",
        "scenario_id": "live",
        "kind": kind,
        "chart_rows_24h": [row],
        "matrix_24h": [dict(row)],
    }
    monkeypatch.setattr(
        dl,
        "resolve_backtesting_display_bundle",
        lambda *a, **k: bundle_mod.build_backtesting_display_bundle(snapshot),
    )
    notes: list[str] = []
    monkeypatch.setattr(dl, "st", SimpleNamespace(info=notes.append, caption=lambda *_: None))
    monkeypatch.setattr(dl, "render_optimization_chart1", lambda *a, **k: None)
    monkeypatch.setattr(dl, "render_optimization_chart2", lambda *a, **k: None)
    monkeypatch.setattr(dl, "standard_rules_caption", lambda info: None)
    monkeypatch.setattr(dl, "_resolve_chart_view", lambda *a, **k: ("24h", 0))
    dl._render_deviation_charts(
        "2026-06-25T00:00:00", "live", {}, "log", pd.DataFrame(), segment_toggle=""
    )
    assert bool(notes) is (kind == "on_demand")
    if notes:
        assert notes[0].startswith("Nachrechnung:")
        # Also shown when the run stored a plan without the SoC per battery (replace_stale).
        assert "keinen Plan gespeichert" not in notes[0]
