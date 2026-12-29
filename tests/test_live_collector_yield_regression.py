"""Live expects collector heat only when the collector is hotter than the store."""
from __future__ import annotations

from datetime import datetime

import pytest

import optimizer.thermal_live_store as tls
from optimizer.thermal_live_solar import LiveCollector, collector_heat_kw

_AREA_M2 = 10.0
_HORIZON = 4
_PROFILE = {"latitude": 47.4, "longitude": 9.7}


def _consumer() -> dict:
    return {
        "id": "wp",
        "type": "thermal_annual",
        "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"},
        "nominal_power_kw": 1.9,
        "thermal": {
            "living_area_m2": 0.0,
            "persons": 1,
            "solar_thermal_area_m2": _AREA_M2,
            "solar_thermal_tilt_deg": 45.0,
            "solar_thermal_azimuth_deg": 0.0,
            "heat_storage": {
                "volume_liters": 900.0,
                "heat_loss_kw_per_k": 0.002,
                "setpoint_c": 40.0,
                "tolerance_c": 5.0,
            },
        },
    }


def _plan(monkeypatch, wm2: float, *, ambient_c: float, store_c: float = 40.0):
    monkeypatch.setattr(
        tls,
        "resolve_live_collector_wm2",
        lambda *_a, **_k: ([wm2] * _HORIZON, tls.SOLAR_SOURCE_FORECAST),
    )
    monkeypatch.setattr(
        tls,
        "resolve_heat_storage_readings",
        lambda *_a, **_k: tls.HeatStorageReadings(
            temp_eq_c=store_c, temp_low_c=None, used_measured_eq=True, used_measured_low=False
        ),
    )
    return tls.plan_live_store_for_thermal_consumer(
        _consumer(),
        house_profile=_PROFILE,
        ambient_forecast_c=[ambient_c] * _HORIZON,
        start=datetime(2026, 12, 20, 11),
    )


def test_dull_winter_day_brings_no_collector_heat(monkeypatch):
    plan = _plan(monkeypatch, 120.0, ambient_c=3.0)

    assert plan.collector_kw_by_hour == [0.0] * _HORIZON
    assert min(plan.draw_kw_by_hour) > 0.0


def test_sunny_winter_noon_brings_collector_heat(monkeypatch):
    plan = _plan(monkeypatch, 600.0, ambient_c=5.0)

    assert plan.collector_kw_by_hour[0] == pytest.approx(3.16)
    assert plan.store_temp_c[0] > 40.0


def test_yield_falls_while_the_store_warms_up(monkeypatch):
    plan = _plan(monkeypatch, 600.0, ambient_c=5.0)

    assert plan.collector_kw_by_hour == sorted(plan.collector_kw_by_hour, reverse=True)
    assert plan.collector_kw_by_hour[-1] < plan.collector_kw_by_hour[0]


def test_yield_rises_above_proportion_with_the_irradiance():
    low = collector_heat_kw(300.0, _AREA_M2, store_low_c=40.0, ambient_c=5.0)
    high = collector_heat_kw(600.0, _AREA_M2, store_low_c=40.0, ambient_c=5.0)

    assert 0.0 < 2.0 * low < high


@pytest.mark.parametrize("wm2", [None, 0.0])
def test_no_irradiance_is_no_heat(wm2):
    assert collector_heat_kw(wm2, _AREA_M2, store_low_c=20.0, ambient_c=30.0) == 0.0


def test_no_collector_is_no_heat():
    assert collector_heat_kw(800.0, 0.0, store_low_c=20.0, ambient_c=30.0) == 0.0


def test_irradiance_shorter_than_the_horizon_fails_loud():
    with pytest.raises(ValueError, match="Einstrahlung kürzer"):
        tls.plan_live_store_horizon(
            start_temp_c=40.0,
            ambient_forecast_c=[5.0] * 3,
            band=tls.ThermalBand(40.0, 5.0),
            capacity_kwh_per_k=1.0,
            heat_loss_kw_per_k=0.002,
            wp_electric_kw=1.9,
            jaz=4.0,
            collector=LiveCollector(_AREA_M2, [100.0] * 2),
        )


def test_collector_and_given_heat_together_fail_loud():
    with pytest.raises(ValueError, match="zugleich"):
        tls.plan_live_store_horizon(
            start_temp_c=40.0,
            ambient_forecast_c=[5.0],
            band=tls.ThermalBand(40.0, 5.0),
            capacity_kwh_per_k=1.0,
            heat_loss_kw_per_k=0.002,
            wp_electric_kw=1.9,
            jaz=4.0,
            solar_forecast_kw=[1.0],
            collector=LiveCollector(_AREA_M2, [100.0]),
        )


def test_observability_reports_the_planned_collector_heat(monkeypatch):
    _plan(monkeypatch, 600.0, ambient_c=5.0)
    item = tls.build_heat_storage_observability(
        _consumer(), house_profile=_PROFILE, ambient_forecast_c=[5.0] * _HORIZON
    )

    assert item["horizon_collector_kw"][0] == pytest.approx(3.16, abs=0.001)
