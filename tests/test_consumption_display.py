# tests/test_consumption_display.py
"""Tests für Verbrauchs-UI-Kern (1.25.a)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import pytest

from data.consumption_profiles import (
    build_modeled_hourly_kw_by_consumer,
    build_modeled_hourly_kw_profile,
)
from ui.consumption_display.adapters import bundle_from_cons_data, bundle_from_csv_validation, bundle_from_modeled_profile
from ui.consumption_display.aggregation import (
    iso_weeks_in_timestamps,
    months_in_timestamps,
    monthly_kwh_by_consumer,
    monthly_total_kwh,
    slice_bundle_for_iso_week,
    slice_bundle_for_month,
)
from ui.consumption_display.charts import (
    stack_monthly_sum_matches_total,
    stacked_monthly_chart,
    week_scenario_consumer_timeseries_chart,
    week_timeseries_chart,
)
from ui.backtesting_scenario_consumption import build_scenario_consumer_overlays
from ui.consumption_display.navigation import (
    parse_iso_week_jump,
    parse_iso_week_number_only,
    resolve_iso_week_jump_target,
    week_index_for_iso,
)


def _sample_profile() -> dict:
    return {
        "annual_kwh": 120.0,
        "baseload_kwh": 48.0,
        "consumers": [
            {"id": "pool", "type": "generic", "annual_kwh": 72.0},
        ],
    }


def test_modeled_thermal_annual_prefers_open_meteo_collector(monkeypatch):
    """Hausprofil monthly model must use archive + collector, not fixture-only."""
    from data import consumption_profiles as cp

    calls: dict[str, object] = {}

    class _FakeBundle:
        temperature_c = None
        def collector_surface_series(self, _surface):
            calls["collector"] = True
            return "wm2"

    def fake_daily(**kwargs):
        calls["hourly_wm2"] = kwargs.get("hourly_collector_wm2")
        calls["hourly_temp"] = kwargs.get("hourly_temperature_c")
        return [1.0] * 365

    monkeypatch.setattr(cp, "daily_electric_kwh", fake_daily)
    monkeypatch.setattr(
        cp,
        "_thermal_annual_archive_kwargs",
        lambda consumer: {"hourly_temperature_c": "temps", "hourly_collector_wm2": "wm2"},
    )
    consumer = {
        "id": "wp",
        "type": "thermal_annual",
        "nominal_power_kw": 2.0,
        "thermal": {
            "living_area_m2": 100.0,
            "building_class": 3,
            "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"}, "heating_surface_w_per_m2": 70.0,
            "persons": 2,
            "latitude": 47.4,
            "longitude": 9.7,
            "solar_thermal_area_m2": 6.0,
        },
    }
    profile = cp._modeled_thermal_annual_hourly_kw(consumer, hours=48)
    assert len(profile) == 48
    assert calls.get("hourly_wm2") == "wm2"
    assert sum(profile) > 0


def test_modeled_thermal_annual_archive_requests_collector(monkeypatch):
    from data import consumption_profiles as cp
    import config as cfg

    monkeypatch.setattr(cfg, "CONFIG", object(), raising=False)
    monkeypatch.setattr(cfg, "get_planning_timezone", lambda: "Europe/Vienna")

    recorded: dict[str, object] = {}

    class _FakeBundle:
        temperature_c = "temps"

        def temperature_wall_clock(self):
            return self.temperature_c

        def collector_surface_series(self, surface):
            recorded["surface"] = surface
            return "wm2-series"

    def fake_bundle(year, *, lat, lon, timezone, surfaces, horizon=None):
        recorded["surfaces"] = surfaces
        recorded["lat"] = lat
        return _FakeBundle()

    def fake_daily(**kwargs):
        recorded["kwargs"] = kwargs
        return [0.5] * 10

    monkeypatch.setattr(
        "data.open_meteo_solar_archive.build_open_meteo_climate_bundle_for_year",
        fake_bundle,
    )
    monkeypatch.setattr(
        "data.open_meteo_solar_archive.last_full_archive_year",
        lambda: 2025,
    )
    monkeypatch.setattr(cp, "daily_electric_kwh", fake_daily)

    consumer = {
        "nominal_power_kw": 1.6,
        "thermal": {
            "living_area_m2": 157.0,
            "building_class": 3,
            "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"}, "heating_surface_w_per_m2": 70.0,
            "persons": 2,
            "latitude": 47.4,
            "longitude": 9.74,
            "timezone_name": "Europe/Vienna",
            "solar_thermal_area_m2": 6.0,
            "solar_thermal_tilt_deg": 18.0,
            "solar_thermal_azimuth_deg": 26.0,
            "hwb_kwh_m2": 40.0,
        },
    }
    daily = cp._thermal_annual_daily_from_archive(consumer)
    assert daily == [0.5] * 10
    assert recorded["surfaces"]
    assert recorded["kwargs"]["hourly_collector_wm2"] == "wm2-series"
    assert recorded["kwargs"]["hourly_temperature_c"] == "temps"



def test_build_modeled_hourly_kw_by_consumer_baseload_constant():
    profile = {"annual_kwh": 24.0, "baseload_kwh": 24.0, "consumers": []}
    by_consumer = build_modeled_hourly_kw_by_consumer(profile, hours=24)
    assert by_consumer["baseload"] == pytest.approx([1.0] * 24)


def test_modeled_bundle_monthly_stack_matches_total():
    bundle = bundle_from_modeled_profile(_sample_profile(), hours=48)
    assert stack_monthly_sum_matches_total(bundle)
    totals = monthly_total_kwh(bundle)
    by_month = monthly_kwh_by_consumer(bundle)
    for month, total in totals.items():
        assert sum(by_month[month].values()) == pytest.approx(total)


def test_months_in_timestamps_respects_nav_bounds():
    start = datetime(2024, 2, 28, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(96)
    ]
    bounds = (datetime(2024, 3, 1), datetime(2024, 3, 31, 23, 59, 59))
    months = months_in_timestamps(timestamps, nav_bounds=bounds)
    assert months == ["2024-03"]


def test_iso_weeks_in_timestamps_nav_bounds():
    start = datetime(2024, 3, 18, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(336)
    ]
    bounds = (datetime(2024, 3, 20), datetime(2024, 3, 27, 23, 59, 59))
    weeks = iso_weeks_in_timestamps(timestamps, nav_bounds=bounds)
    assert weeks == [(2024, 12), (2024, 13)]


def test_slice_bundle_for_month():
    from data.consumption_profiles import modeled_profile_ref_start

    month_key = f"{modeled_profile_ref_start().year}-01"
    bundle = bundle_from_modeled_profile(_sample_profile(), hours=72)
    sliced = slice_bundle_for_month(bundle, month_key)
    assert sliced.hour_count() == 72
    assert all(ts.startswith(month_key) for ts in sliced.timestamps)


def test_slice_bundle_for_iso_week_full_week():
    start = datetime(2024, 3, 18, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(168)
    ]
    bundle = bundle_from_modeled_profile(_sample_profile(), hours=168)
    bundle = bundle.__class__(
        timestamps=timestamps,
        consumer_series=bundle.consumer_series,
        baseload=bundle.baseload,
        consumer_labels=bundle.consumer_labels,
    )
    sliced = slice_bundle_for_iso_week(bundle, iso_year=2024, iso_week=12)
    assert sliced.hour_count() == 168


def test_cons_data_bundle_pv_not_in_stack(monkeypatch):
    _profile_consumers(monkeypatch, ["pool"])
    idx = pd.date_range("2024-01-01", periods=3, freq="h", name="timestamp")
    df = pd.DataFrame(
        {
            "total_kw": [3.0, 3.0, 3.0],
            "baseload_kw": [1.0, 1.0, 1.0],
            "pv_kw": [0.5, 1.0, 0.0],
            "pool_kw": [2.0, 2.0, 2.0],
        },
        index=idx,
    )
    bundle = bundle_from_cons_data(df)
    assert bundle.pv is not None
    assert sum(bundle.pv) == pytest.approx(1.5)
    fig = stacked_monthly_chart(bundle)
    trace_names = [trace.name for trace in fig.data]
    assert "PV-Erzeugung" in trace_names
    bar_names = [trace.name for trace in fig.data if trace.type == "bar"]
    assert "PV-Erzeugung" not in bar_names
    assert stack_monthly_sum_matches_total(bundle)


def test_build_modeled_hourly_kw_by_consumer_ev_sums_to_profile():
    ev_consumer = {
        "id": "ev",
        "type": "ev",
        "nominal_power_kw": 3.5,
        "min_power_kw": 1.4,
        "min_on_quarterhours": 4,
        "battery_capacity_kwh": 60.0,
        "charging_schedule": {
            "target_soc_percent": 100.0,
            "charging_efficiency": 0.95,
            "forecast_when_absent": True,
            "weekday": {
                "car_available_from_hour": 18,
                "ready_by_hour": 7,
                "daily_rest_soc": 40.0,
            },
            "weekend": {
                "car_available_from_hour": 20,
                "ready_by_hour": 9,
                "daily_rest_soc": 30.0,
            },
        },
    }
    profile = {
        "annual_kwh": 5000.0,
        "baseload_kwh": 1000.0,
        "consumers": [ev_consumer],
    }
    hours = 168
    by_consumer = build_modeled_hourly_kw_by_consumer(profile, hours=hours)
    total = build_modeled_hourly_kw_profile(profile, hours=hours)
    summed = [0.0] * hours
    for series in by_consumer.values():
        summed = [a + b for a, b in zip(summed, series)]
    assert summed == pytest.approx(total)
    assert "ev" in by_consumer


def test_cons_data_monthly_total_matches_total_kw_column(monkeypatch):
    _profile_consumers(monkeypatch, ["pool"])
    idx = pd.date_range("2024-01-01", periods=24, freq="h", name="timestamp")
    df = pd.DataFrame(
        {
            "total_kw": [2.0] * 24,
            "baseload_kw": [0.5] * 24,
            "pv_kw": [0.0] * 24,
            "pool_kw": [1.5] * 24,
        },
        index=idx,
    )
    bundle = bundle_from_cons_data(df)
    monthly = monthly_total_kwh(bundle)
    assert monthly["2024-01"] == pytest.approx(48.0)


def test_week_timeseries_chart_uses_datetime_axis_and_lines():
    start = datetime(2024, 3, 18, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(168)
    ]
    profile = _sample_profile()
    series = [(ts, 2.0) for ts in timestamps]
    bundle = bundle_from_csv_validation(series, profile)
    fig = week_timeseries_chart(bundle, iso_year=2024, iso_week=12)
    assert fig.layout.xaxis.type == "date"
    for trace in fig.data:
        assert trace.mode == "lines"
        assert getattr(trace, "stackgroup", None) is None
    trace_names = {trace.name for trace in fig.data}
    assert "Ist-Verbrauch" in trace_names
    assert "pool" in trace_names


def test_week_scenario_consumer_timeseries_chart_uses_consumer_color_and_scenario_dash():
    start = datetime(2024, 3, 18, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(168)
    ]
    profile_a = _sample_profile()
    profile_b = {
        "annual_kwh": 240.0,
        "baseload_kwh": 48.0,
        "consumers": [{"id": "other", "type": "generic", "annual_kwh": 192.0}],
    }
    overlay_bundle = build_scenario_consumer_overlays(
        {
            "a": {"_house_profile": profile_a},
            "b": {"_house_profile": profile_b},
        },
        {"a": "Szenario A", "b": "Szenario B"},
        timestamps,
    )
    assert overlay_bundle is not None
    fig = week_scenario_consumer_timeseries_chart(
        timestamps,
        overlay_bundle,
        iso_year=2024,
        iso_week=12,
    )
    pool_traces = [trace for trace in fig.data if trace.name.endswith("— pool")]
    assert len(pool_traces) == 2
    assert pool_traces[0].line.color == pool_traces[1].line.color
    assert pool_traces[0].line.dash != pool_traces[1].line.dash
    other_traces = [trace for trace in fig.data if trace.name.endswith("— other")]
    assert len(other_traces) == 2
    assert other_traces[0].line.dash != other_traces[1].line.dash
    assert max(other_traces[0].y) == 0.0
    assert max(other_traces[1].y) > 0.0


def test_parse_iso_week_jump_formats():
    assert parse_iso_week_jump("12/2025") == (2025, 12)
    assert parse_iso_week_jump("KW 12/2025") == (2025, 12)
    assert parse_iso_week_jump("2025-W12") == (2025, 12)
    assert parse_iso_week_jump("2025/12") == (2025, 12)
    assert parse_iso_week_jump("") is None
    assert parse_iso_week_jump("invalid") is None
    assert parse_iso_week_jump("12") is None


def test_parse_iso_week_number_only():
    assert parse_iso_week_number_only("12") == 12
    assert parse_iso_week_number_only("KW 12") == 12
    assert parse_iso_week_number_only("53") == 53
    assert parse_iso_week_number_only("0") is None
    assert parse_iso_week_number_only("54") is None
    assert parse_iso_week_number_only("") is None


def test_resolve_iso_week_jump_target_week_only():
    weeks = [(2024, 11), (2024, 12), (2025, 12), (2025, 13)]
    assert resolve_iso_week_jump_target("12", weeks, current_idx=1) == (2024, 12)
    assert resolve_iso_week_jump_target("12", weeks, current_idx=3) == (2025, 12)
    assert resolve_iso_week_jump_target("99", weeks) is None
    assert resolve_iso_week_jump_target("12/2025", weeks) == (2025, 12)


def test_week_index_for_iso():
    weeks = [(2024, 11), (2024, 12), (2024, 13)]
    assert week_index_for_iso(weeks, 2024, 12) == 1
    assert week_index_for_iso(weeks, 2024, 99) is None


def test_resolve_rolling_window_inclusive_bounds():
    from ui.consumption_display.period import PeriodKind, resolve_rolling_window

    end = datetime(2026, 9, 14, 15, 0, 0)
    window = resolve_rolling_window(end, days=7)
    assert window.kind == PeriodKind.ROLLING_7
    assert window.end == end
    assert window.start == end - timedelta(days=7)


def test_list_rolling_windows_steps_by_days_newest_last():
    from ui.consumption_display.period import (
        PeriodKind,
        format_window_label,
        list_rolling_windows,
    )

    start = datetime(2026, 8, 1, 12, 0, 0)
    timestamps = [
        (start + timedelta(days=index)).isoformat() for index in range(21)
    ]
    windows = list_rolling_windows(timestamps, days=7)
    assert len(windows) >= 2
    assert windows[0].start < windows[-1].start
    assert windows[-1].kind == PeriodKind.ROLLING_7
    assert windows[-1].end == datetime.fromisoformat(timestamps[-1])
    label = format_window_label(windows[-1])
    assert "7 Tage" in label
    assert "–" in label


def test_slice_bundle_for_window_matches_iso_week_wrapper():
    from ui.consumption_display.aggregation import slice_bundle_for_window
    from ui.consumption_display.period import iso_week_time_window

    start = datetime(2024, 3, 18, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(168)
    ]
    bundle = bundle_from_modeled_profile(_sample_profile(), hours=168)
    bundle = bundle.__class__(
        timestamps=timestamps,
        consumer_series=bundle.consumer_series,
        baseload=bundle.baseload,
        consumer_labels=bundle.consumer_labels,
    )
    via_iso = slice_bundle_for_iso_week(bundle, iso_year=2024, iso_week=12)
    via_window = slice_bundle_for_window(
        bundle, iso_week_time_window(2024, 12)
    )
    assert via_iso.timestamps == via_window.timestamps


def test_parse_date_jump_formats():
    from datetime import date

    from ui.consumption_display.navigation import parse_date_jump

    assert parse_date_jump("14.09.2026") == date(2026, 9, 14)
    assert parse_date_jump("1.2.26") == date(2026, 2, 1)
    assert parse_date_jump("invalid") is None
    assert parse_date_jump("") is None


def test_list_iso_week_windows_matches_iso_weeks_in_timestamps():
    from ui.consumption_display.period import list_iso_week_windows

    start = datetime(2024, 3, 18, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(336)
    ]
    weeks = iso_weeks_in_timestamps(timestamps)
    windows = list_iso_week_windows(timestamps)
    assert [(w.iso_year, w.iso_week) for w in windows] == weeks


def test_week_baseline_optimized_timeseries_chart_dashed_vs_solid():
    from datetime import datetime, timedelta

    from ui.backtesting_scenario_consumption import build_baseline_optimized_overlay
    from ui.consumption_display.charts import week_baseline_optimized_timeseries_chart

    start = datetime(2024, 3, 18, 0, 0, 0)
    timestamps = [
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(168)
    ]
    profile = _sample_profile()
    hourly_rows = []
    for index, ts_raw in enumerate(timestamps):
        pool_kw = 2.0 if 40 <= index < 44 else 0.0
        hourly_rows.append(
            {
                "ts": ts_raw,
                "scenario_id": "live",
                "consumption_kw": 0.5 + pool_kw,
                "baseload_kw": 0.5,
                "pool_kw": pool_kw,
            }
        )
    hourly_df = pd.DataFrame(hourly_rows)
    overlay = build_baseline_optimized_overlay(
        {"live": {"_house_profile": profile}},
        {"live": "Live"},
        "live",
        timestamps,
        hourly_df,
    )
    assert overlay is not None
    fig = week_baseline_optimized_timeseries_chart(
        timestamps,
        overlay,
        iso_year=2024,
        iso_week=12,
    )
    pool_baseline = next(trace for trace in fig.data if trace.name == "pool — Baseline")
    pool_optimized = next(trace for trace in fig.data if trace.name == "pool — Optimiert")
    assert pool_baseline.line.dash == "dash"
    assert pool_optimized.line.dash == "solid"
    assert pool_baseline.line.color == pool_optimized.line.color
    assert max(pool_optimized.y) > 0.0


def test_detect_period_timing_shift_same_energy_different_shape():
    from ui.backtesting_scenario_consumption import detect_period_timing_shift

    baseline = {"pool": [0.0] * 10 + [2.0, 2.0, 2.0, 2.0] + [0.0] * 10}
    optimized = {"pool": [0.0] * 20 + [2.0, 2.0, 2.0, 2.0]}
    assert detect_period_timing_shift(
        {"pool": baseline["pool"], "baseload": [0.5] * 24},
        {"pool": optimized["pool"], "baseload": [0.5] * 24},
        energy_tolerance_kwh=0.1,
        hourly_l1_threshold_kwh=5.0,
    ) is True


def test_annual_metrics_use_trailing_8760_hours_not_full_horizon():
    from ui.consumption_display.aggregation import (
        annual_kwh_actual,
        annual_kwh_from_bundle,
    )
    from ui.consumption_display.types import ConsumptionSeriesBundle

    hours = 8760 + 1000
    start = datetime(2023, 1, 1)
    timestamps = [
        (start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(hours)
    ]
    # First 1000 h at 10 kW, last 8760 h at 1 kW → trailing year = 8760 kWh
    actual = [10.0] * 1000 + [1.0] * 8760
    baseload = list(actual)
    bundle = ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series={},
        baseload=baseload,
        actual_total=actual,
    )
    assert annual_kwh_actual(bundle) == pytest.approx(8760.0)
    assert annual_kwh_from_bundle(bundle) == pytest.approx(8760.0)


def test_timeseries_chart_adds_temp_yaxis2():
    from data.modeled_temperatures import TEMP_AMBIENT, TEMP_HOUSE_SETPOINT
    from ui.consumption_display.charts import timeseries_chart
    from ui.consumption_display.types import ConsumptionSeriesBundle

    start = datetime(2023, 1, 2)
    timestamps = [
        (start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(24)
    ]
    bundle = ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series={"pool": [1.0] * 24},
        baseload=[0.5] * 24,
        consumer_labels={"pool": "Pool"},
        temp_series={
            TEMP_AMBIENT: [5.0] * 24,
            TEMP_HOUSE_SETPOINT: [21.5] * 24,
        },
        temp_labels={
            TEMP_AMBIENT: "Außentemperatur",
            TEMP_HOUSE_SETPOINT: "Haus-Solltemperatur",
        },
    )
    fig = timeseries_chart(bundle, title="Stündlicher Verlauf — test")
    assert "yaxis2" in fig.layout
    assert fig.layout.yaxis2.title.text == "°C"
    names = {trace.name for trace in fig.data}
    assert "Außentemperatur" in names
    assert "Haus-Solltemperatur" in names
    temp_traces = [t for t in fig.data if t.name in names and getattr(t, "yaxis", None) == "y2"]
    assert len(temp_traces) == 2


def test_timeseries_chart_without_temps_has_no_yaxis2():
    from ui.consumption_display.charts import timeseries_chart
    from ui.consumption_display.types import ConsumptionSeriesBundle

    start = datetime(2023, 1, 2)
    timestamps = [
        (start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(24)
    ]
    bundle = ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series={"pool": [1.0] * 24},
        baseload=[0.5] * 24,
    )
    fig = timeseries_chart(bundle, title="kW only")
    assert "yaxis2" not in fig.layout


def test_modeled_temperature_series_house_setpoint_without_climate():
    from data.modeled_temperatures import (
        TEMP_HOUSE_SETPOINT,
        build_modeled_temperature_series,
    )

    profile = {
        "consumers": [
            {
                "id": "wp",
                "type": "thermal_annual",
                "thermal": {"target_temp_c": 20.0, "living_area_m2": 100.0},
            }
        ]
    }
    series, labels = build_modeled_temperature_series(profile, hours=48)
    assert series[TEMP_HOUSE_SETPOINT] == [20.0] * 48
    assert labels[TEMP_HOUSE_SETPOINT] == "Haus-Solltemperatur"


def test_modeled_temperature_series_passes_collector_irradiance(monkeypatch):
    """HK temp chart must feed collector wm2 into house_year_result (solar → store)."""
    import pandas as pd

    import config as cfg
    from data.modeled_temperatures import build_modeled_temperature_series
    from data.open_meteo_solar_archive import TiltedSurface

    recorded: dict[str, object] = {}
    ambient = pd.Series(
        [10.0] * 24,
        index=pd.date_range("2024-01-01", periods=24, freq="h"),
    )
    wm2 = pd.Series(
        [0.0] * 24,
        index=pd.date_range("2024-01-01", periods=24, freq="h"),
    )

    class _FakeBundle:
        temperature_c = ambient

        def temperature_wall_clock(self):
            return self.temperature_c

        def collector_surface_series(self, surface):
            recorded["collector_surface"] = surface
            return wm2

    def fake_bundle(year, *, lat, lon, timezone, surfaces, horizon=None):
        recorded["surfaces"] = surfaces
        return _FakeBundle()

    def fake_house_year(**kwargs):
        recorded["house_kwargs"] = kwargs
        from optimizer.thermal_house import HouseYearResult

        return HouseYearResult(
            daily_electric_kwh=[1.0],
            hourly_house_temp_c=[21.0] * 24,
            hourly_store_temp_c=[50.0] * 24,
        )

    monkeypatch.setattr(cfg, "CONFIG", {"planning": {}})
    monkeypatch.setattr(cfg, "get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(
        "data.open_meteo_solar_archive.build_open_meteo_climate_bundle_for_year",
        fake_bundle,
    )
    monkeypatch.setattr(
        "data.open_meteo_solar_archive.last_full_archive_year",
        lambda: 2024,
    )
    monkeypatch.setattr(
        "optimizer.thermal_house.house_year_result",
        fake_house_year,
    )

    profile = {
        "consumers": [
            {
                "id": "wp",
                "type": "thermal_annual",
                "nominal_power_kw": 3.0,
                "thermal": {
                    "living_area_m2": 100.0,
                    "building_class": 3,
                    "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
                    "persons": 2,
                    "latitude": 48.2,
                    "longitude": 11.0,
                    "target_temp_c": 21.5,
                    "heating_limit_c": 15.0,
                    "solar_thermal_area_m2": 6.0,
                    "solar_thermal_tilt_deg": 18.0,
                    "solar_thermal_azimuth_deg": 26.0,
                    "heat_storage": {
                        "volume_liters": 500.0,
                        "heat_loss_kw_per_k": 0.02,
                        "setpoint_c": 45.0,
                        "tolerance_c": 5.0,
                    },
                },
            }
        ]
    }
    series, _labels = build_modeled_temperature_series(profile, hours=24)
    assert recorded["surfaces"]
    assert isinstance(recorded["surfaces"][0], TiltedSurface)
    assert recorded["house_kwargs"]["hourly_collector_wm2"] is wm2
    assert "heat_storage_c" in series
    assert series["heat_storage_c"] == [50.0] * 24


def test_slice_bundle_preserves_temp_series():
    from data.modeled_temperatures import TEMP_AMBIENT
    from ui.consumption_display.types import ConsumptionSeriesBundle

    start = datetime(2023, 1, 2)
    timestamps = [
        (start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(48)
    ]
    bundle = ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series={},
        baseload=[0.0] * 48,
        temp_series={TEMP_AMBIENT: list(range(48))},
        temp_labels={TEMP_AMBIENT: "Außentemperatur"},
    )
    week = timestamps[0]
    iso = datetime.strptime(week, "%Y-%m-%d %H:%M:%S").isocalendar()
    sliced = slice_bundle_for_iso_week(
        bundle, iso_year=iso.year, iso_week=iso.week
    )
    assert TEMP_AMBIENT in sliced.temp_series
    assert len(sliced.temp_series[TEMP_AMBIENT]) == len(sliced.timestamps)
    assert sliced.temp_labels[TEMP_AMBIENT] == "Außentemperatur"


def test_heat_content_from_temperature_series_store_and_pool():
    from data.modeled_temperatures import (
        HC_HEAT_STORAGE,
        TEMP_HEAT_STORAGE,
        heat_content_from_temperature_series,
    )
    from optimizer.thermal_model import capacity_kwh_per_k_from_volume, heat_content_kwh

    profile = {
        "consumers": [
            {
                "id": "wp_heating",
                "type": "thermal_annual",
                "thermal": {
                    "heat_storage": {
                        "volume_liters": 887.0,
                        "heat_loss_kw_per_k": 0.006,
                        "setpoint_c": 45.0,
                        "tolerance_c": 5.0,
                    }
                },
            },
            {
                "id": "pool",
                "type": "thermal_rc",
                "label": "Pool",
                "thermal_rc": {"water_volume_liters": 5000.0},
            },
        ]
    }
    temps = {
        TEMP_HEAT_STORAGE: [50.0, 51.0],
        "pool_pool": [28.0, 29.0],
    }
    series, labels = heat_content_from_temperature_series(profile, temps)
    store_c = capacity_kwh_per_k_from_volume(887.0)
    assert series[HC_HEAT_STORAGE][0] == pytest.approx(
        heat_content_kwh(50.0, store_c)
    )
    assert "pool_q_pool" in series
    assert "Wärmespeicher" in labels[HC_HEAT_STORAGE]


def test_slice_bundle_preserves_heat_content_series():
    from data.modeled_temperatures import HC_HEAT_STORAGE
    from ui.consumption_display.types import ConsumptionSeriesBundle

    start = datetime(2023, 1, 2)
    timestamps = [
        (start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(48)
    ]
    bundle = ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series={},
        baseload=[0.0] * 48,
        heat_content_series={HC_HEAT_STORAGE: [float(i) for i in range(48)]},
        heat_content_labels={HC_HEAT_STORAGE: "Wärmespeicher Wärmeinhalt (Modell)"},
    )
    week = timestamps[0]
    iso = datetime.strptime(week, "%Y-%m-%d %H:%M:%S").isocalendar()
    sliced = slice_bundle_for_iso_week(
        bundle, iso_year=iso.year, iso_week=iso.week
    )
    assert HC_HEAT_STORAGE in sliced.heat_content_series
    assert len(sliced.heat_content_series[HC_HEAT_STORAGE]) == len(sliced.timestamps)


def test_live_heat_content_chart_sim_and_meas():
    from data.modeled_temperatures import HC_HEAT_STORAGE
    from ui.consumption_display.charts import live_heat_content_chart
    from ui.consumption_display.heat_content_history import (
        HeatContentForecastLine,
        LiveHeatContentForecastFan,
    )

    start = datetime(2023, 1, 2)
    timestamps = [
        (start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(48)
    ]
    fan = LiveHeatContentForecastFan(
        lines_by_key={
            HC_HEAT_STORAGE: [
                HeatContentForecastLine(
                    hour_start=start + timedelta(hours=h),
                    x_timestamps=[
                        start + timedelta(hours=h + i) for i in range(4)
                    ],
                    q_sim_kwh=[50.0 - i * 0.2 for i in range(4)],
                )
                for h in range(3)
            ]
        },
        labels={HC_HEAT_STORAGE: "Wärmespeicher"},
        common_horizon_h=4,
    )
    fig = live_heat_content_chart(
        timestamps,
        q_sim_by_key={HC_HEAT_STORAGE: [40.0 + i * 0.1 for i in range(48)]},
        q_meas_by_key={
            HC_HEAT_STORAGE: [41.0 if i % 3 == 0 else None for i in range(48)]
        },
        labels={HC_HEAT_STORAGE: "Wärmespeicher"},
        forecast_fan=fan,
    )
    assert fig is not None
    assert len(fig.data) == 5  # Sim + Ist + 3 forecast lines
    assert fig.layout.meta["has_measured"] is True
    assert fig.layout.meta["has_sim"] is True
    assert fig.layout.meta["forecast_fan_traces"] == 3
    assert fig.layout.meta["forecast_fan_horizon_h"] == 4


def test_measured_heat_content_aligns_hours(tmp_path, monkeypatch):
    import json

    from data.modeled_temperatures import HC_HEAT_STORAGE
    from runtime_store import optimization_history
    from ui.consumption_display.heat_content_history import (
        live_heat_content_for_window,
        measured_heat_content_for_timestamps,
    )

    hist = tmp_path / "optimization_history.jsonl"
    entry = {
        "completed_at": "2023-01-02T03:15:00",
        "thermal_observability": [
            {
                "consumer_id": "wp_heating",
                "kind": "heat_storage",
                "heat_content_kwh": {"q_meas": 55.5, "q_sim": 54.0},
            }
        ],
    }
    hist.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    monkeypatch.setattr(optimization_history, "HISTORY_FILE", str(hist))
    monkeypatch.setattr(optimization_history, "RUNTIME_DIR", str(tmp_path))
    optimization_history._JSONL_HISTORY_CACHE = None
    optimization_history._JSONL_HISTORY_CACHE_PATH = None

    timestamps = [
        "2023-01-02 02:00:00",
        "2023-01-02 03:00:00",
        "2023-01-02 04:00:00",
    ]
    series = measured_heat_content_for_timestamps(
        timestamps, series_keys=[HC_HEAT_STORAGE]
    )
    assert series[HC_HEAT_STORAGE][0] is None
    assert series[HC_HEAT_STORAGE][1] == pytest.approx(55.5)
    assert series[HC_HEAT_STORAGE][2] is None

    live = live_heat_content_for_window(
        datetime(2023, 1, 2, 0, 0, 0),
        datetime(2023, 1, 2, 5, 0, 0),
    )
    assert live is not None
    assert HC_HEAT_STORAGE in live.q_sim_by_key
    hour_idx = live.timestamps.index("2023-01-02 03:00:00")
    assert live.q_meas_by_key[HC_HEAT_STORAGE][hour_idx] == pytest.approx(55.5)
    assert live.q_sim_by_key[HC_HEAT_STORAGE][hour_idx] == pytest.approx(54.0)

    from datetime import timezone

    live_aware = live_heat_content_for_window(
        datetime(2023, 1, 2, 0, 0, 0, tzinfo=timezone.utc),
        datetime(2023, 1, 2, 5, 0, 0, tzinfo=timezone.utc),
    )
    assert live_aware is not None
    assert live_aware.q_meas_by_key[HC_HEAT_STORAGE][
        live_aware.timestamps.index("2023-01-02 03:00:00")
    ] == pytest.approx(55.5)


def test_live_heat_content_forecast_fan_latest_12_common_horizon(
    tmp_path, monkeypatch
):
    import json

    from data.modeled_temperatures import HC_HEAT_STORAGE
    from runtime_store import optimization_history
    from ui.consumption_display.heat_content_history import (
        live_heat_content_forecast_fan,
    )

    hist = tmp_path / "optimization_history.jsonl"
    lines: list[str] = []
    # 14 hourly samples; horizons of length 30 and 20 → common ≤ 24 → 20
    for hour in range(14):
        completed = datetime(2023, 1, 2, hour, 15, 0)
        horizon_len = 30 if hour < 10 else 20
        entry = {
            "completed_at": completed.isoformat(),
            "thermal_observability": [
                {
                    "consumer_id": "wp_heating",
                    "kind": "heat_storage",
                    "heat_content_kwh": {"q_meas": 50.0, "q_sim": 49.0},
                    "horizon_q_sim_kwh": [
                        float(40 + hour) - 0.1 * i for i in range(horizon_len)
                    ],
                },
                {
                    "consumer_id": "swimspa",
                    "heat_content_kwh": {"q_meas": 80.0, "q_sim": 79.0},
                    "horizon_q_sim_kwh": [
                        float(70 + hour) - 0.05 * i for i in range(horizon_len)
                    ],
                },
            ],
        }
        lines.append(json.dumps(entry))
    hist.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(optimization_history, "HISTORY_FILE", str(hist))
    monkeypatch.setattr(optimization_history, "RUNTIME_DIR", str(tmp_path))
    optimization_history._JSONL_HISTORY_CACHE = None
    optimization_history._JSONL_HISTORY_CACHE_PATH = None

    fan = live_heat_content_forecast_fan(datetime(2023, 1, 2, 13, 30, 0))
    assert fan is not None
    assert fan.has_lines()
    assert HC_HEAT_STORAGE in fan.lines_by_key
    assert "pool_q_swimspa" in fan.lines_by_key
    hs_lines = fan.lines_by_key[HC_HEAT_STORAGE]
    assert len(hs_lines) == 12
    assert hs_lines[0].hour_start == datetime(2023, 1, 2, 2, 0, 0)
    assert hs_lines[-1].hour_start == datetime(2023, 1, 2, 13, 0, 0)
    assert fan.common_horizon_h == 20
    assert all(len(line.q_sim_kwh) == 20 for line in hs_lines)
    assert all(len(line.x_timestamps) == 20 for line in hs_lines)


def test_thermal_rc_returns_hourly_temps():
    from house_config.thermal_rc_profile import thermal_rc_hourly_kw_and_temp_from_ambient

    consumer = {
        "nominal_power_kw": 2.0,
        "thermal_rc": {
            "setpoint_c": 30.0,
            "tolerance_c": 1.0,
            "water_volume_liters": 5000.0,
            "heat_loss_kw_per_k": 0.05,
            "heating_efficiency": 1.0,
        },
    }
    ambient = [0.0] * 24
    kw, temps = thermal_rc_hourly_kw_and_temp_from_ambient(consumer, ambient)
    assert len(kw) == 24
    assert len(temps) == 24
    assert all(t >= 28.0 for t in temps)


def test_month_keys_fast_path_matches_parsing():
    from datetime import datetime

    from ui.consumption_display.aggregation import month_keys, parse_timestamp

    timestamps = [
        "2025-01-31 23:00:00",
        "2025-02-01T00:00:00",
        "2025-12-31 23:00:00+01:00",
        "2024-02-29 12:00",
    ]
    expected = [f"{parse_timestamp(ts).year}-{parse_timestamp(ts).month:02d}" for ts in timestamps]
    assert month_keys(timestamps) == expected
    assert datetime.fromisoformat("2025-02-01T00:00:00").month == 2


def test_indices_in_iso_week_window_match_hourly_parsing():
    from datetime import datetime, timedelta

    from ui.consumption_display.period import (
        indices_in_window,
        iso_week_time_window,
        parse_period_timestamp,
        timestamp_in_window,
    )

    start = datetime(2025, 12, 22)  # ISO week 52/2025 → week 1/2026 boundary inside
    timestamps = [
        (start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(24 * 21)
    ]
    for iso_year, iso_week in ((2025, 52), (2026, 1), (2026, 2)):
        window = iso_week_time_window(iso_year, iso_week)
        naive = [
            i
            for i, ts in enumerate(timestamps)
            if timestamp_in_window(parse_period_timestamp(ts), window)
        ]
        assert indices_in_window(timestamps, window) == naive
        assert len(naive) == 24 * 7



def _profile_consumers(monkeypatch, ids: list[str]) -> None:
    """The house profile's cons_data consumers; the test must not read the machine's profile."""
    monkeypatch.setattr(
        "ui.consumption_display.adapters.expected_cons_data_consumer_ids", lambda: list(ids)
    )


def test_cons_data_columns_unknown_to_the_profile_fail_loud(monkeypatch):
    """Review 2026-11-28 ui 27 (decision 2026-11-30): without a matching profile consumer the
    display took every ``*_kw`` column and showed consumers the profile does not know."""
    _profile_consumers(monkeypatch, ["wp"])
    idx = pd.date_range("2024-01-01", periods=2, freq="h", name="timestamp")
    df = pd.DataFrame(
        {"total_kw": [2.0, 2.0], "baseload_kw": [0.5, 0.5], "pv_kw": [0.0, 0.0], "pool_kw": [1.5, 1.5]},
        index=idx,
    )

    with pytest.raises(ValueError, match="pool_kw"):
        bundle_from_cons_data(df)
