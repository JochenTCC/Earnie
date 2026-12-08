"""Bug group G5 (consumption display): imported PV gaps and PV unit in the cost chart.

- "PV importiert" showed 0 kW for hours outside the CSV span instead of a gap, and the
  monthly sums did not say which months the CSV covers only partly.
- The consumer cost chart drew PV in kW next to bars in kWh per quarter hour on one axis.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

import pytest

from ui.consumption_display.types import ConsumptionSeriesBundle


def _hourly_bundle(start: datetime, hours: int) -> ConsumptionSeriesBundle:
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(hours)
    ]
    return ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series={},
        baseload=[0.1] * hours,
        consumer_labels={"baseload": "Basislast"},
    )


def _write_pv_csv(path, start: datetime, hours: int, kw: float) -> None:
    lines = [
        f"{(start + timedelta(hours=index)).strftime('%Y-%m-%d %H:%M:%S')};{kw}"
        for index in range(hours)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_imported_pv_is_a_gap_outside_the_csv_span(tmp_path) -> None:
    from ui.consumption_display.adapters import with_imported_pv_overlay

    csv_path = tmp_path / "pv.csv"
    _write_pv_csv(csv_path, datetime(2026, 1, 1, 2), hours=2, kw=1.5)
    bundle = with_imported_pv_overlay(
        _hourly_bundle(datetime(2026, 1, 1, 0), 6),
        profile={"pv_profile_csv": str(csv_path)},
    )
    values = bundle.pv_imported
    assert values is not None
    assert [math.isnan(v) for v in values] == [True, True, False, False, True, True]
    assert values[2:4] == [1.5, 1.5]


def test_imported_pv_hourly_trace_shows_gap_not_zero(tmp_path) -> None:
    from ui.consumption_display.adapters import with_imported_pv_overlay
    from ui.consumption_display.charts import _add_pv_timeseries

    import plotly.graph_objects as go

    csv_path = tmp_path / "pv.csv"
    _write_pv_csv(csv_path, datetime(2026, 1, 1, 1), hours=1, kw=2.0)
    bundle = with_imported_pv_overlay(
        _hourly_bundle(datetime(2026, 1, 1, 0), 3),
        profile={"pv_profile_csv": str(csv_path)},
    )
    fig = go.Figure()
    _add_pv_timeseries(fig, bundle, list(bundle.timestamps))
    trace = next(t for t in fig.data if t.name == "PV importiert")
    assert not trace.connectgaps
    assert math.isnan(trace.y[0]) and trace.y[1] == 2.0 and math.isnan(trace.y[2])


def test_monthly_imported_pv_marks_partial_months_and_gaps_uncovered_ones(tmp_path) -> None:
    from ui.consumption_display.adapters import with_imported_pv_overlay
    from ui.consumption_display.charts import stacked_monthly_chart

    # Bundle: all of January and February 2026 (59 days); CSV: 10 days from 2026-01-22.
    csv_path = tmp_path / "pv.csv"
    _write_pv_csv(csv_path, datetime(2026, 1, 22, 0), hours=10 * 24, kw=1.0)
    bundle = with_imported_pv_overlay(
        _hourly_bundle(datetime(2026, 1, 1, 0), 59 * 24),
        profile={"pv_profile_csv": str(csv_path)},
    )
    fig = stacked_monthly_chart(bundle)
    trace = next(t for t in fig.data if t.name == "PV importiert")
    by_month = dict(zip(trace.x, trace.y))
    # January: 22.–31. covered = 240 h of 744 h → partial, sum of covered hours only.
    assert by_month["2026-01"] == pytest.approx(240.0)
    # February: not covered at all → gap, not 0 kWh.
    assert by_month["2026-02"] is None
    symbols = dict(zip(trace.x, trace.marker.symbol))
    assert symbols["2026-01"] == "circle-open"
    texts = dict(zip(trace.x, trace.text))
    assert "Teilmonat: 240 von 744 Stunden" in texts["2026-01"]
    assert "keine Daten" in texts["2026-02"]


def test_monthly_imported_pv_full_month_is_not_marked_partial() -> None:
    from ui.consumption_display.charts import csv_validation_monthly_chart

    bundle = _hourly_bundle(datetime(2026, 3, 1, 0), 31 * 24)
    bundle = ConsumptionSeriesBundle(
        timestamps=bundle.timestamps,
        consumer_series={},
        baseload=bundle.baseload,
        consumer_labels=bundle.consumer_labels,
        pv_imported=[0.5] * (31 * 24),
    )
    fig = csv_validation_monthly_chart(bundle, {"2026-03": 100.0})
    trace = next(t for t in fig.data if t.name == "PV importiert")
    assert list(trace.y) == [pytest.approx(372.0)]
    assert list(trace.marker.symbol) == ["circle"]
    assert "Teilmonat" not in trace.text[0]


def test_cost_chart_draws_pv_in_kwh_per_slot_like_the_bars() -> None:
    from ui.consumer_cost_analysis_charts import window_usage_vs_price_pv_chart
    from ui.consumer_cost_analysis_data import BASELOAD_ID, build_slot_from_powers
    from ui.consumption_display.period import resolve_rolling_window

    slot = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 12, 0),
        price_cent=20.0,
        pv_kw=4.0,
        load_by_id={BASELOAD_ID: 4.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=0.0,
        grid_export_kw=0.0,
    )
    window = resolve_rolling_window(datetime(2026, 7, 21, 0, 0), days=7)
    fig = window_usage_vs_price_pv_chart((slot,), labels={BASELOAD_ID: "Grundlast"}, window=window)
    bars = next(t for t in fig.data if t.name == "Grundlast")
    pv = next(t for t in fig.data if t.name.startswith("PV"))
    # 4 kW PV covering 4 kW load for a quarter hour: both are 1 kWh on the shared axis.
    assert list(bars.y) == [pytest.approx(1.0)]
    assert list(pv.y) == [pytest.approx(1.0)]
    assert pv.name == "PV (kWh)"
    assert "kW" not in fig.layout.yaxis.title.text.replace("kWh", "")
