"""ThermalHorizon P3 — collector irradiance from the Open-Meteo forecast."""
from __future__ import annotations

import logging
from datetime import datetime
from unittest.mock import patch

import pytest

from data import outdoor_forecast as of
from data.open_meteo_solar_archive import irradiance_wm2_to_thermal_kwh
from optimizer import thermal_live_store as tls
from tests.fixtures.site_weather import fixed_surface_weather

_NOW = datetime(2026, 10, 15, 10, 0, 0)


@pytest.fixture(autouse=True)
def _clear_forecast_caches():
    of._SITE_CACHE.clear()
    yield
    of._SITE_CACHE.clear()


def test_tilted_forecast_rounds_surface_and_shares_the_request_with_temperature(monkeypatch):
    calls: list = []
    surfaces: list = []

    def _fetch(lat, lon, *, forecast_days):
        calls.append((lat, lon, forecast_days))
        weather = fixed_surface_weather(
            _NOW.replace(hour=0),
            24 * forecast_days,
            irradiance=lambda h: 100 * (h % 24),
            temperature=lambda h: 5.0 + h * 0.1,
        )
        compute = weather.tilted_wm2
        weather.tilted_wm2 = lambda *a: surfaces.append(a) or compute(*a)
        return weather

    monkeypatch.setattr(of, "_fetch_site_weather", _fetch)
    with patch.object(of, "datetime") as mock_dt:
        mock_dt.now.return_value = _NOW
        mock_dt.side_effect = lambda *a, **k: datetime(*a, **k)
        wm2 = of.get_hourly_tilted_irradiance_forecast_wm2(
            horizon=6,
            tilt_deg=18.4,
            azimuth_deg=27.6,
            latitude=47.4,
            longitude=9.7,
            start=_NOW,
        )
        temps = of.get_hourly_outdoor_forecast_c(
            horizon=6, latitude=47.4, longitude=9.7, start=_NOW
        )

    assert wm2 == [1000.0, 1100.0, 1200.0, 1300.0, 1400.0, 1500.0]
    assert surfaces == [(18, 28, None)]
    assert calls == [(47.4, 9.7, 7)]
    assert temps[0] == 6.0


def _thermal(area: float = 10.3) -> dict:
    return {
        "solar_thermal_area_m2": area,
        "solar_thermal_tilt_deg": 18.0,
        "solar_thermal_azimuth_deg": 28.0,
    }


_PROFILE = {"latitude": 47.4, "longitude": 9.7}


def test_collector_solar_from_forecast(monkeypatch):
    seen: dict = {}

    def _forecast(**kwargs):
        seen.update(kwargs)
        return [0.0, 400.0, 800.0]

    monkeypatch.setattr(of, "get_hourly_tilted_irradiance_forecast_wm2", _forecast)
    solar, source = tls.resolve_live_collector_solar_kw(
        _thermal(), _PROFILE, 3, start=_NOW
    )

    assert source == tls.SOLAR_SOURCE_FORECAST
    assert solar == [
        round(irradiance_wm2_to_thermal_kwh(value, 10.3), 6) for value in (0.0, 400.0, 800.0)
    ]
    assert (seen["tilt_deg"], seen["azimuth_deg"]) == (18.0, 28.0)
    assert (seen["latitude"], seen["longitude"], seen["horizon"]) == (47.4, 9.7, 3)


def test_collector_solar_falls_back_to_archive_year_with_warning(monkeypatch, caplog):
    def _fail(**_kwargs):
        raise ValueError("HTTP 503")

    monkeypatch.setattr(of, "get_hourly_tilted_irradiance_forecast_wm2", _fail)
    monkeypatch.setattr(
        tls, "_archive_year_collector_solar_kw", lambda *_a, **_k: [0.1, 0.2, 0.3]
    )
    with caplog.at_level(logging.WARNING, logger=tls.logger.name):
        solar, source = tls.resolve_live_collector_solar_kw(
            _thermal(), _PROFILE, 3, start=_NOW
        )

    assert (solar, source) == ([0.1, 0.2, 0.3], tls.SOLAR_SOURCE_ARCHIVE_FALLBACK)
    assert "Vorjahreswerte" in caplog.text


def test_collector_solar_without_collector_area():
    solar, source = tls.resolve_live_collector_solar_kw(_thermal(0.0), _PROFILE, 4)

    assert (solar, source) == ([0.0] * 4, tls.SOLAR_SOURCE_NONE)


@patch("optimizer.thermal_live_store.resolve_heat_storage_readings")
def test_observability_reports_collector_source(mock_readings, monkeypatch):
    mock_readings.return_value = tls.HeatStorageReadings(
        temp_eq_c=44.0, temp_low_c=None, used_measured_eq=True, used_measured_low=False
    )
    monkeypatch.setattr(
        tls,
        "resolve_live_collector_solar_kw",
        lambda *_a, **_k: ([0.0] * 4, tls.SOLAR_SOURCE_ARCHIVE_FALLBACK),
    )
    consumer = {
        "id": "wp",
        "type": "thermal_annual",
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "nominal_power_kw": 1.9,
        "thermal": {
            "living_area_m2": 0.0,
            "solar_thermal_area_m2": 10.3,
            "heat_storage": {
                "volume_liters": 887.0,
                "heat_loss_kw_per_k": 0.01,
                "setpoint_c": 47.0,
                "tolerance_c": 5.0,
            },
        },
    }
    item = tls.build_heat_storage_observability(
        consumer, house_profile=_PROFILE, ambient_forecast_c=[8.0] * 4
    )

    assert item["collector_solar_source"] == tls.SOLAR_SOURCE_ARCHIVE_FALLBACK
