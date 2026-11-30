"""Tests for consumer cost attribution (2.3.e option I)."""
from __future__ import annotations

from datetime import datetime

import pytest

from ui.number_format import format_decimal
from ui.consumer_cost_analysis_data import (
    BASELOAD_ID,
    aggregate_slots,
    attribute_load_shares,
    build_slot_from_powers,
    filter_slots_calendar_month,
    filter_slots_iso_week,
    filter_slots_trailing_days,
    filter_slots_window,
    iso_weeks_in_slots,
)
from ui.consumption_display.period import PeriodKind, resolve_rolling_window


def test_attribute_pro_rata_equal_loads() -> None:
    shares = attribute_load_shares(
        load_by_id={BASELOAD_ID: 2.0, "ev": 2.0},
        pv_to_load=2.0,
        grid_to_load=1.0,
        discharge_to_load=1.0,
        price_cent=40.0,
        dt_hours=0.25,
    )
    assert len(shares) == 2
    by_id = {s.consumer_id: s for s in shares}
    assert by_id[BASELOAD_ID].pv_kwh == pytest.approx(0.25)
    assert by_id["ev"].pv_kwh == pytest.approx(0.25)
    assert by_id[BASELOAD_ID].grid_kwh == pytest.approx(0.125)
    assert by_id["ev"].battery_kwh == pytest.approx(0.125)
    # Option I: only grid costs money
    assert by_id[BASELOAD_ID].cost_euro == pytest.approx(0.05)
    assert by_id["ev"].cost_euro == pytest.approx(0.05)


def test_attribute_zero_load_returns_empty() -> None:
    shares = attribute_load_shares(
        load_by_id={BASELOAD_ID: 0.0, "ev": 0.0},
        pv_to_load=1.0,
        grid_to_load=1.0,
        discharge_to_load=0.0,
        price_cent=30.0,
    )
    assert shares == ()


def test_build_slot_pv_covers_load_zero_cost() -> None:
    slot = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 12, 0),
        price_cent=50.0,
        pv_kw=4.0,
        load_by_id={BASELOAD_ID: 1.0, "pool": 1.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=0.0,
        grid_export_kw=2.0,
    )
    assert slot.house_grid_cost_euro == pytest.approx(0.0)
    assert sum(s.cost_euro for s in slot.shares) == pytest.approx(0.0)
    assert sum(s.pv_kwh for s in slot.shares) == pytest.approx(0.5)


def test_build_slot_grid_only_costs() -> None:
    slot = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 18, 0),
        price_cent=40.0,
        pv_kw=0.0,
        load_by_id={"ev": 4.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=4.0,
        grid_export_kw=0.0,
    )
    assert len(slot.shares) == 1
    share = slot.shares[0]
    assert share.grid_kwh == pytest.approx(1.0)
    assert share.cost_euro == pytest.approx(0.4)
    assert share.pv_kwh == pytest.approx(0.0)
    assert share.battery_kwh == pytest.approx(0.0)


def test_build_slot_battery_discharge_zero_cost() -> None:
    slot = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 20, 0),
        price_cent=60.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 2.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=2.0,
        grid_import_kw=0.0,
        grid_export_kw=0.0,
    )
    share = slot.shares[0]
    assert share.battery_kwh == pytest.approx(0.5)
    assert share.cost_euro == pytest.approx(0.0)
    assert slot.battery_discharge_kwh == pytest.approx(0.5)
    assert slot.discharge_to_load_kwh == pytest.approx(0.5)
    assert slot.export_from_battery_kwh == pytest.approx(0.0)


def test_build_slot_discharge_export_split() -> None:
    slot = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 14, 0),
        price_cent=10.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=3.0,
        grid_import_kw=0.0,
        grid_export_kw=2.0,
    )
    assert slot.discharge_to_load_kwh == pytest.approx(0.25)
    assert slot.export_from_battery_kwh == pytest.approx(0.5)
    assert slot.battery_discharge_kwh == pytest.approx(0.75)
    assert slot.export_from_pv_kwh == pytest.approx(0.0)


def test_usage_vs_price_pv_chart_monitor_colors_and_export() -> None:
    from ui.chart_colors import (
        CHART_PV_FILL_COLOR,
        CHART_PV_LINE_COLOR,
        COLOR_BASELOAD,
        MUTED_BATTERY_EXPORT,
        MUTED_EXPORT_PV,
    )
    from ui.consumer_cost_analysis_charts import window_usage_vs_price_pv_chart

    pv_export = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 12, 0),
        price_cent=20.0,
        pv_kw=5.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=0.0,
        grid_export_kw=4.0,
    )
    batt_export = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 20, 0),
        price_cent=40.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=3.0,
        grid_import_kw=0.0,
        grid_export_kw=2.0,
    )
    assert pv_export.export_from_pv_kwh == pytest.approx(1.0)
    window = resolve_rolling_window(datetime(2026, 7, 21, 0, 0), days=7)
    fig = window_usage_vs_price_pv_chart(
        (pv_export, batt_export), labels={BASELOAD_ID: "Grundlast"}, window=window
    )
    traces = {t.name: t for t in fig.data}
    assert fig.layout.barmode == "relative"
    assert traces["Grundlast"].marker.color == COLOR_BASELOAD
    assert list(traces["Einspeisung (PV)"].y) == pytest.approx([-1.0, 0.0])
    assert traces["Einspeisung (PV)"].marker.color == MUTED_EXPORT_PV
    assert list(traces["Einspeisung (Batterie)"].y) == pytest.approx([0.0, -0.5])
    assert traces["Einspeisung (Batterie)"].marker.color == MUTED_BATTERY_EXPORT
    assert traces["PV (kWh)"].line.color == CHART_PV_LINE_COLOR
    assert traces["PV (kWh)"].fillcolor == CHART_PV_FILL_COLOR
    assert traces["Importpreis"].line.color == "red"


def test_battery_flow_chart_stacked_totals() -> None:
    from ui.consumer_cost_analysis_charts import (
        battery_flow_balance_caption,
        battery_flow_chart,
    )
    from ui.consumer_cost_battery_metrics import build_battery_period_metrics

    slot = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 12, 0),
        price_cent=20.0,
        pv_kw=5.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=2.0,
        battery_discharge_kw=0.0,
        grid_import_kw=0.0,
        grid_export_kw=2.0,
    )
    disc = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 20, 0),
        price_cent=40.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=2.0,
        grid_import_kw=0.0,
        grid_export_kw=1.0,
    )
    totals = aggregate_slots((slot, disc))
    assert totals.charge_from_pv_kwh == pytest.approx(0.5)
    assert totals.discharge_to_load_kwh + totals.export_from_battery_kwh == pytest.approx(
        totals.battery_discharge_kwh
    )
    metrics = build_battery_period_metrics(
        totals, eta_nominal=0.95, standby_power_kw=0.1, capacity_kwh=10.0
    )
    fig = battery_flow_chart(totals, title="t", standby_a_kwh=metrics.standby_a_kwh)
    assert fig.layout.barmode == "stack"
    names = {t.name for t in fig.data}
    assert names == {
        "PV",
        "Netz (Laden)",
        "Verbrauch",
        "Netz (Einspeisung)",
        "Standby",
    }
    caption = battery_flow_balance_caption(metrics)
    assert "Laden" in caption and "Entladen" in caption and "Δ" in caption
    assert "Gemessener Wirkungsgrad" in caption
    assert "Empfehlung für HK" in caption
    assert "Kleine Abweichungen sind normal" not in caption


def test_battery_period_metrics_helpers() -> None:
    from ui.consumer_cost_battery_metrics import (
        build_battery_period_metrics,
        configured_standby_kwh,
        measured_battery_efficiency,
        recommended_standby_power_kw,
        residual_standby_kwh,
        standby_diff_significant,
    )

    assert measured_battery_efficiency(4.0, 3.61) == pytest.approx(0.95)
    assert measured_battery_efficiency(0.0, 1.0) is None
    assert measured_battery_efficiency(1.0, 0.0) is None

    assert configured_standby_kwh(0.1, 4) == pytest.approx(0.1)
    assert residual_standby_kwh(10.0, 8.0, 0.95) == pytest.approx(10.0 * 0.95**2 - 8.0)
    assert residual_standby_kwh(10.0, 9.5, 0.95) == pytest.approx(0.0)

    assert recommended_standby_power_kw(1.0, 4) == pytest.approx(1.0)
    assert recommended_standby_power_kw(0.5, 0) is None

    assert standby_diff_significant(1.0, 1.05) is False
    assert standby_diff_significant(1.0, 1.3) is True
    assert standby_diff_significant(0.0, 0.0) is False
    assert standby_diff_significant(0.0, 1.0) is True

    slot = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 12, 0),
        price_cent=20.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=4.0,
        battery_discharge_kw=0.0,
        grid_import_kw=1.0,
        grid_export_kw=0.0,
    )
    disc = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 20, 0),
        price_cent=40.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=2.0,
        grid_import_kw=0.0,
        grid_export_kw=0.0,
    )
    totals = aggregate_slots((slot, disc))
    metrics = build_battery_period_metrics(
        totals, eta_nominal=1.0, standby_power_kw=0.0, capacity_kwh=10.0
    )
    assert metrics.recommended_standby_kw == pytest.approx(
        metrics.standby_b_kwh / 0.5
    )
    assert metrics.standby_hint is True
    from ui.consumer_cost_analysis_charts import battery_flow_balance_caption

    caption = battery_flow_balance_caption(metrics)
    assert "Empfehlung Standby-Leistung" in caption
    assert f"{format_decimal(metrics.recommended_standby_kw, 3)} kW" in caption


def test_aggregate_and_week_filter() -> None:
    s1 = build_slot_from_powers(
        slot_start=datetime(2026, 7, 20, 10, 0),  # ISO week 30
        price_cent=20.0,
        pv_kw=0.0,
        load_by_id={"a": 4.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=4.0,
        grid_export_kw=0.0,
    )
    s2 = build_slot_from_powers(
        slot_start=datetime(2026, 7, 27, 10, 0),  # ISO week 31
        price_cent=20.0,
        pv_kw=0.0,
        load_by_id={"a": 4.0},
        battery_charge_kw=1.0,
        battery_discharge_kw=0.0,
        grid_import_kw=5.0,
        grid_export_kw=0.0,
    )
    week30 = filter_slots_iso_week((s1, s2), iso_year=2026, iso_week=30)
    assert week30 == (s1,)
    totals = aggregate_slots(week30)
    assert totals.cost_euro == pytest.approx(0.2)
    assert totals.slot_count == 1
    assert totals.by_consumer["a"].cost_euro == pytest.approx(0.2)

    month = filter_slots_calendar_month((s1, s2), year=2026, month=7)
    assert len(month) == 2
    weeks = iso_weeks_in_slots((s1, s2))
    assert weeks == [(2026, 30), (2026, 31)]

    week31 = aggregate_slots(filter_slots_iso_week((s1, s2), iso_year=2026, iso_week=31))
    assert week31.battery_charge_kwh == pytest.approx(0.25)
    assert week31.charge_from_grid_kwh == pytest.approx(0.25)


def test_filter_slots_window_and_trailing_days() -> None:
    s1 = build_slot_from_powers(
        slot_start=datetime(2026, 9, 1, 10, 0),
        price_cent=20.0,
        pv_kw=0.0,
        load_by_id={"a": 4.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=4.0,
        grid_export_kw=0.0,
    )
    s2 = build_slot_from_powers(
        slot_start=datetime(2026, 9, 10, 10, 0),
        price_cent=20.0,
        pv_kw=0.0,
        load_by_id={"a": 4.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=4.0,
        grid_export_kw=0.0,
    )
    s3 = build_slot_from_powers(
        slot_start=datetime(2026, 9, 14, 10, 0),
        price_cent=20.0,
        pv_kw=0.0,
        load_by_id={"a": 4.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.0,
        grid_import_kw=4.0,
        grid_export_kw=0.0,
    )
    window = resolve_rolling_window(datetime(2026, 9, 14, 10, 0), days=7)
    assert window.kind == PeriodKind.ROLLING_7
    filtered = filter_slots_window((s1, s2, s3), window)
    assert filtered == (s2, s3)

    trailing = filter_slots_trailing_days(
        (s1, s2, s3), end=datetime(2026, 9, 14, 12, 0), days=5
    )
    assert trailing == (s2, s3)

    yearish = filter_slots_trailing_days(
        (s1, s2, s3), end=datetime(2026, 9, 14, 12, 0), days=365
    )
    assert yearish == (s1, s2, s3)


def test_manual_schedule_peels_from_baseload() -> None:
    import config
    from data.planning_window import align_to_planning_timezone
    from optimizer.appliance_schedule import CHART_KIND_MANUAL_APPLIANCE
    from ui.consumer_cost_analysis_data import _load_by_id_from_entry

    manual = {
        "id": "waschmaschine",
        "name": "Waschmaschine",
        "chart_kind": CHART_KIND_MANUAL_APPLIANCE,
        "default_power_kw": 2.0,
    }
    entry = {
        "consumption_snapshot": {"baseload_kw": 3.0, "pv_kw": 0.0, "flex_kw": {}},
        "forecast_pv_kw": 0.0,
        "forecast_consumption_kw": 3.0,
        "flex_measured_ids": [],
    }
    slot_start = align_to_planning_timezone(
        datetime(2026, 7, 20, 10, 0),
        config.get_planning_timezone(),
    )
    schedules = {
        "waschmaschine": {
            "start_at": slot_start.isoformat(timespec="seconds"),
            "power_kw": 2.0,
            "runtime_h": 1.0,
        }
    }
    loads = _load_by_id_from_entry(
        entry,
        [manual],
        slot_start=slot_start,
        schedules=schedules,
    )
    assert loads["waschmaschine"] == pytest.approx(2.0)
    assert loads["baseload"] == pytest.approx(1.0)


def test_metered_consumer_not_on_the_page_stays_in_baseload() -> None:
    """baseload_kw already lacks every flex_kw entry; unlisted meters go back into it."""
    from ui.consumer_cost_analysis_data import _load_by_id_from_entry

    entry = {
        "consumption_snapshot": {
            "house_kw": 3.0,
            "grid_kw": 3.0,
            "baseload_kw": 0.5,
            "pv_kw": 0.0,
            "flex_kw": {"wp": 1.0, "pool_known": 1.5},
        },
    }
    loads = _load_by_id_from_entry(
        entry,
        [{"id": "wp", "name": "Wärmepumpe"}],
        slot_start=datetime(2026, 7, 20, 10, 0),
    )
    assert loads["wp"] == pytest.approx(1.0)
    assert loads["baseload"] == pytest.approx(2.0)
    assert sum(loads.values()) == pytest.approx(3.0)


def test_grid_fallback_counts_battery_discharge() -> None:
    """Without a measured grid the balance includes the battery, else discharge counts twice."""
    from ui.consumer_cost_analysis_data import _grid_import_export_kw

    grid_import, grid_export = _grid_import_export_kw(
        {},
        3.0,
        0.0,
        battery_charge_kw=0.0,
        battery_discharge_kw=2.0,
        ist_snapshot={},
    )
    assert grid_import == pytest.approx(1.0)
    assert grid_export == 0.0


def test_consecutive_rolling_windows_do_not_share_the_boundary_slot() -> None:
    from datetime import timedelta

    from ui.consumption_display.period import list_rolling_windows, timestamp_in_window

    start = datetime(2026, 9, 1, 0, 0)
    stamps = [start + timedelta(minutes=15 * i) for i in range(4 * 24 * 14)]
    windows = list_rolling_windows(
        [ts.strftime("%Y-%m-%d %H:%M:%S") for ts in stamps], days=7
    )
    counts = [sum(timestamp_in_window(ts, w) for ts in stamps) for w in windows]
    assert sum(counts) == len(stamps)
    assert max(counts) == 4 * 24 * 7


def test_cost_analysis_consumers_includes_manuals(monkeypatch) -> None:
    from ui.consumer_cost_analysis_data import cost_analysis_consumers

    monkeypatch.setattr(
        "ui.consumer_cost_analysis_data.config.get_flexible_consumers",
        lambda optimizer_only=False: [{"id": "eauto", "name": "E-Auto"}],
    )
    monkeypatch.setattr(
        "ui.consumer_cost_analysis_data.config.get_appliances",
        lambda: [{"id": "waschmaschine", "name": "Waschmaschine"}],
    )
    consumers = cost_analysis_consumers()
    ids = [c["id"] for c in consumers]
    assert "eauto" in ids
    assert "waschmaschine" in ids
    manual = next(c for c in consumers if c["id"] == "waschmaschine")
    assert manual.get("chart_kind") == "manual_appliance"


def _discharge_slot_pv_reads_inverter_output(start: datetime):
    """NAS pattern: a hybrid inverter's input power reports battery discharge as PV."""
    return build_slot_from_powers(
        slot_start=start,
        price_cent=30.0,
        pv_kw=0.56,
        load_by_id={BASELOAD_ID: 0.59},
        battery_charge_kw=0.0,
        battery_discharge_kw=0.59,
        grid_import_kw=0.0,
        grid_export_kw=0.0,
    )


def _grid_charge_slot(start: datetime, *, soc_start=None, soc_end=None):
    return build_slot_from_powers(
        slot_start=start,
        price_cent=10.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=4.0,
        battery_discharge_kw=0.0,
        grid_import_kw=5.0,
        grid_export_kw=0.0,
        soc_start_percent=soc_start,
        soc_end_percent=soc_end,
    )


def test_battery_metrics_use_measured_discharge_not_the_clipped_flow() -> None:
    """Flow allocation drops discharge the load does not need; η must not lose it."""
    from ui.consumer_cost_battery_metrics import build_battery_period_metrics

    charge = _grid_charge_slot(datetime(2026, 11, 24, 2, 0))
    disc = _discharge_slot_pv_reads_inverter_output(datetime(2026, 11, 24, 17, 45))
    assert disc.battery_discharge_kwh < 0.1  # chart flow is clipped
    totals = aggregate_slots((charge, disc))
    assert totals.battery_power_charge_kwh == pytest.approx(1.0)
    assert totals.battery_power_discharge_kwh == pytest.approx(0.59 * 0.25)

    metrics = build_battery_period_metrics(
        totals, eta_nominal=0.9, standby_power_kw=0.0, capacity_kwh=10.0
    )
    assert metrics.charge_kwh == pytest.approx(1.0)
    assert metrics.discharge_kwh == pytest.approx(0.1475)
    assert metrics.eta_measured == pytest.approx((0.1475 / 1.0) ** 0.5)
    assert metrics.clipped_discharge_kwh == pytest.approx(
        0.1475 - totals.battery_discharge_kwh
    )


def test_battery_metrics_remove_the_stored_energy_change() -> None:
    """Energy left in the battery at the window end is no roundtrip loss."""
    from ui.consumer_cost_battery_metrics import build_battery_period_metrics

    charge = _grid_charge_slot(datetime(2026, 11, 24, 2, 0), soc_start=20.0, soc_end=25.0)
    disc = build_slot_from_powers(
        slot_start=datetime(2026, 11, 24, 18, 0),
        price_cent=30.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 1.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=1.0,
        grid_import_kw=0.0,
        grid_export_kw=0.0,
        soc_start_percent=25.0,
        soc_end_percent=24.0,
    )
    totals = aggregate_slots((charge, disc))
    assert totals.soc_start_percent == pytest.approx(20.0)
    assert totals.soc_end_percent == pytest.approx(24.0)

    metrics = build_battery_period_metrics(
        totals, eta_nominal=0.9, standby_power_kw=0.0, capacity_kwh=10.0
    )
    stored = 0.4  # (24 % − 20 %) × 10 kWh
    assert metrics.stored_delta_kwh == pytest.approx(stored)
    cycled_charge = 1.0 - stored / 0.9
    assert metrics.eta_measured == pytest.approx((0.25 / cycled_charge) ** 0.5)
    assert metrics.standby_b_kwh == pytest.approx(cycled_charge * 0.81 - 0.25, abs=1e-4)


def test_battery_metrics_count_a_falling_soc_as_discharge_from_stock() -> None:
    from ui.consumer_cost_battery_metrics import build_battery_period_metrics

    charge = _grid_charge_slot(datetime(2026, 11, 24, 2, 0), soc_start=30.0, soc_end=30.0)
    disc = build_slot_from_powers(
        slot_start=datetime(2026, 11, 24, 18, 0),
        price_cent=30.0,
        pv_kw=0.0,
        load_by_id={BASELOAD_ID: 4.0},
        battery_charge_kw=0.0,
        battery_discharge_kw=4.0,
        grid_import_kw=0.0,
        grid_export_kw=0.0,
        soc_start_percent=30.0,
        soc_end_percent=25.0,
    )
    metrics = build_battery_period_metrics(
        aggregate_slots((charge, disc)),
        eta_nominal=0.9,
        standby_power_kw=0.0,
        capacity_kwh=10.0,
    )
    assert metrics.stored_delta_kwh == pytest.approx(-0.5)
    cycled_discharge = 1.0 - 0.5 * 0.9
    assert metrics.eta_measured == pytest.approx((cycled_discharge / 1.0) ** 0.5)


def test_battery_caption_says_when_no_soc_correction_was_possible() -> None:
    from ui.consumer_cost_analysis_charts import battery_flow_balance_caption
    from ui.consumer_cost_battery_metrics import build_battery_period_metrics

    totals = aggregate_slots(
        (
            _grid_charge_slot(datetime(2026, 11, 24, 2, 0)),
            _discharge_slot_pv_reads_inverter_output(datetime(2026, 11, 24, 17, 45)),
        )
    )
    metrics = build_battery_period_metrics(
        totals, eta_nominal=0.9, standby_power_kw=0.0, capacity_kwh=10.0
    )
    assert metrics.stored_delta_kwh is None
    caption = battery_flow_balance_caption(metrics)
    assert "ohne SoC-Korrektur" in caption
    assert "Entladen 0,15 kWh" in caption
    assert "PV-Messung prüfen" in caption


def test_battery_soc_correction_needs_the_soc_at_the_window_start() -> None:
    """A SoC logged only later in the window must not be taken as the start SoC."""
    from ui.consumer_cost_battery_metrics import build_battery_period_metrics

    early = _grid_charge_slot(datetime(2026, 11, 24, 2, 0))
    late = _grid_charge_slot(datetime(2026, 11, 26, 2, 0), soc_start=20.0, soc_end=30.0)
    totals = aggregate_slots((early, late))
    assert totals.soc_start_percent is None
    assert totals.soc_end_percent == pytest.approx(30.0)

    metrics = build_battery_period_metrics(
        totals, eta_nominal=0.9, standby_power_kw=0.0, capacity_kwh=10.0
    )
    assert metrics.stored_delta_kwh is None


def test_battery_caption_names_a_missing_capacity() -> None:
    from ui.consumer_cost_analysis_charts import battery_flow_balance_caption
    from ui.consumer_cost_battery_metrics import build_battery_period_metrics

    totals = aggregate_slots(
        (_grid_charge_slot(datetime(2026, 11, 24, 2, 0), soc_start=20.0, soc_end=30.0),)
    )
    metrics = build_battery_period_metrics(
        totals, eta_nominal=0.9, standby_power_kw=0.0, capacity_kwh=None
    )
    assert metrics.stored_delta_kwh is None
    caption = battery_flow_balance_caption(metrics)
    assert "Batteriekapazität fehlt im Hauskonfigurator" in caption
    assert "kein SoC an beiden Fenstergrenzen" not in caption


def test_slot_from_replay_entry_takes_the_soc_of_the_closed_interval() -> None:
    from runtime_store.slot_ist_powers import closed_interval_key
    from ui.consumer_cost_analysis_data import slot_from_replay_entry

    start = datetime(2026, 11, 24, 17, 45)
    closed = {
        "interval_start": "2026-11-24T17:45:00",
        "sample_count": 30,
        "pv_kw": 0.0,
        "grid_kw": 0.0,
        "battery_kw": 0.5,
        "house_kw": 0.5,
        "baseload_kw": 0.5,
        "flex_kw": {},
        "soc_start_percent": 16.0,
        "soc_end_percent": 15.0,
    }
    slot = slot_from_replay_entry(
        {"completed_at": "2026-11-24T17:45:05"},
        start,
        consumers=[],
        schedules={},
        closed_by_interval={closed_interval_key(start): closed},
    )
    assert slot.soc_start_percent == pytest.approx(16.0)
    assert slot.soc_end_percent == pytest.approx(15.0)
    assert slot.battery_power_discharge_kwh == pytest.approx(0.125)


def test_idle_drain_learner_caption_shows_median_range_and_recent_values() -> None:
    from ui.consumer_cost_analysis_charts import idle_drain_learner_caption

    text = idle_drain_learner_caption(
        {
            "drain_kw": 0.076,
            "episodes": 6,
            "range_kw": (0.023, 0.147),
            "recent_kw": [0.12, 0.076, 0.028],
            "uncounted": 2,
            "unsupported": None,
        },
        0.0,
    )
    assert "0,076 kW — Median aus 6 Messungen (0,023–0,147 kW)" in text
    assert "letzte: 0,120 · 0,076 · 0,028 kW" in text
    assert "2 ältere Messung(en)" in text
    assert "Eingetragen: 0,000 kW" in text


def test_idle_drain_learner_caption_with_too_few_episodes() -> None:
    from ui.consumer_cost_analysis_charts import idle_drain_learner_caption

    text = idle_drain_learner_caption(
        {"drain_kw": None, "episodes": 1, "range_kw": None, "recent_kw": [0.1], "uncounted": 0},
        0.05,
    )
    assert "noch zu wenige Messungen (1 von 3)" in text
    assert "Eingetragen: 0,050 kW" in text
