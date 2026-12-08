# tests/test_open_meteo_solar_archive.py
"""Tests für Open-Meteo Solar Archive PV in cons_data-Synthese."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import pytest
import requests

import opendata
from data import open_meteo_solar_archive as archive
from opendata import ApiUnreachableError


def test_irradiance_wm2_to_pv_kw_scales_with_kwp():
    assert archive.irradiance_wm2_to_pv_kw(500.0, 10.0) == pytest.approx(5.0)
    assert archive.irradiance_wm2_to_pv_kw(None, 10.0) == 0.0
    assert archive.irradiance_wm2_to_pv_kw(500.0, 0.0) == 0.0


def test_irradiance_wm2_to_thermal_kwh_scales_with_area_and_eta():
    assert archive.irradiance_wm2_to_thermal_kwh(1000.0, 8.0) == pytest.approx(3.2)
    assert archive.irradiance_wm2_to_thermal_kwh(1000.0, 8.0, eta=0.5) == pytest.approx(4.0)
    assert archive.irradiance_wm2_to_thermal_kwh(None, 8.0) == 0.0


def test_last_full_archive_year():
    assert archive.last_full_archive_year(reference=date(2026, 7, 13)) == 2025


def test_climate_bundle_pv_and_thermal_at_slot():
    surface = archive.TiltedSurface(tilt_deg=20.0, azimuth_deg=0.0)
    index = pd.DatetimeIndex([datetime(2024, 7, 13, 13, 0)])
    # GTI is the mean of the preceding hour: slot 13:00 reads the 14:00 stamp.
    bundle = archive.OpenMeteoClimateBundle(
        temperature_c=pd.Series([22.0], index=index),
        tilted_wm2={surface: pd.Series([500.0], index=pd.DatetimeIndex([datetime(2024, 7, 13, 14, 0)]))},
    )
    assert bundle.pv_kw_at(surface, 10.0, datetime(2024, 7, 13, 13, 0)) == pytest.approx(5.0)
    assert bundle.thermal_kwh_at(surface, 8.0, datetime(2024, 7, 13, 13, 0)) == pytest.approx(1.6)


def test_fetch_hourly_pv_kw_series_parses_archive_payload(monkeypatch):
    def _fake_get(url, params, timeout):
        assert url == archive.OPEN_METEO_ARCHIVE
        assert params["hourly"] == "global_tilted_irradiance"
        class Resp:
            status_code = 200
            url = archive.OPEN_METEO_ARCHIVE

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "hourly": {
                        "time": ["2024-07-13T07:00", "2024-07-13T11:00"],
                        "global_tilted_irradiance": [333.8, 666.8],
                    }
                }

        return Resp()

    monkeypatch.setattr(requests, "get", _fake_get)
    series = archive.fetch_hourly_pv_kw_series(
        date(2024, 7, 13),
        date(2024, 7, 13),
        lat=48.0,
        lon=10.0,
        tilt=20.0,
        azimuth=-10.0,
        kwp=10.0,
        timezone="Europe/Berlin",
    )
    assert series[datetime(2024, 7, 13, 9, 0)] == pytest.approx(3.338)
    assert series[datetime(2024, 7, 13, 13, 0)] == pytest.approx(6.668)


def test_build_open_meteo_climate_bundle_parses_payload(monkeypatch):
    surface = archive.TiltedSurface(tilt_deg=20.0, azimuth_deg=-10.0)

    def _fake_get(url, params, timeout):
        hourly_var = params["hourly"]
        if hourly_var == archive.HOURLY_TEMP_VAR:
            payload = {
                "hourly": {
                    "time": ["2024-07-13T07:00", "2024-07-13T11:00"],
                    "temperature_2m": [18.0, 24.0],
                }
            }
        else:
            payload = {
                "hourly": {
                    "time": ["2024-07-13T07:00", "2024-07-13T11:00"],
                    "global_tilted_irradiance": [400.0, 800.0],
                }
            }
        class Resp:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return payload

        return Resp()

    monkeypatch.setattr(requests, "get", _fake_get)
    bundle = archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        lat=48.0,
        lon=10.0,
        timezone="Europe/Berlin",
        surfaces=[surface],
    )
    dates, temps = bundle.daily_mean_temperatures()
    assert dates == [date(2024, 7, 13)]
    assert temps[0] == pytest.approx(21.0)
    # 800 W/m² stamped 13:00 local (11:00 UTC) is the mean of 12:00-13:00: slot 12:00.
    assert bundle.pv_kw_at(surface, 10.0, datetime(2024, 7, 13, 12, 0)) == pytest.approx(8.0)
    assert bundle.pv_kw_at(surface, 10.0, datetime(2024, 7, 13, 13, 0)) == 0.0


def test_archive_payload_is_requested_in_utc_and_converted_per_date():
    """One fixed offset per response is wrong: summer is UTC+2, winter UTC+1, DST days differ."""
    payload = {
        "hourly": {
            "time": [
                "2025-01-15T07:00",  # CET   -> 08:00
                "2025-07-15T07:00",  # CEST  -> 09:00
                "2025-10-26T00:00",  # CEST  -> 02:00 (first)
                "2025-10-26T01:00",  # CET   -> 02:00 (repeated hour, averaged)
                "2025-10-26T02:00",  # CET   -> 03:00
            ],
            "temperature_2m": [1.0, 2.0, 10.0, 20.0, 3.0],
        }
    }
    series = archive._hourly_series_from_payload(
        payload,
        hourly_vars="temperature_2m",
        start=date(2025, 1, 15),
        end=date(2025, 10, 27),
        timezone="Europe/Vienna",
    )["temperature_2m"]
    assert series[datetime(2025, 1, 15, 8)] == pytest.approx(1.0)
    assert series[datetime(2025, 7, 15, 9)] == pytest.approx(2.0)
    assert series[datetime(2025, 10, 26, 2)] == pytest.approx(15.0)
    assert series[datetime(2025, 10, 26, 3)] == pytest.approx(3.0)
    assert not series.index.has_duplicates


def test_fetch_chunk_requests_utc_and_one_day_earlier(monkeypatch):
    seen = {}

    def _fake_get(url, params, timeout):
        seen.update(params)
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response._content = (
            b'{"hourly":{"time":["2025-06-30T23:00","2025-07-01T00:00"],'
            b'"temperature_2m":[1.0,2.0]}}'
        )
        return response

    monkeypatch.setattr(requests, "get", _fake_get)
    payload = archive._fetch_hourly_archive_chunk(
        lat=48.0,
        lon=10.0,
        timezone="Europe/Vienna",
        start=date(2025, 7, 1),
        end=date(2025, 7, 2),
        hourly_vars=archive.HOURLY_TEMP_VAR,
    )
    assert seen["timezone"] == "UTC"
    assert seen["start_date"] == "2025-06-30"
    assert seen["end_date"] == "2025-07-01"
    # 23:00 UTC = 01:00 local on 07-01 stays, nothing before 07-01 00:00 local survives
    series = payload[archive.HOURLY_TEMP_VAR]
    assert list(series.index) == [pd.Timestamp("2025-07-01 01:00"), pd.Timestamp("2025-07-01 02:00")]


def test_build_open_meteo_climate_bundle_raises_on_api_error(monkeypatch):
    def _fake_get(url, params, timeout):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "get", _fake_get)
    monkeypatch.setattr("opendata.http.time.sleep", lambda *_args, **_kwargs: None)
    # A connection error is not retried (opendata, Earnie-TarEd P6 D3).
    with pytest.raises(ApiUnreachableError, match="nicht erreichbar"):
        archive.build_open_meteo_climate_bundle(
            date(2024, 7, 13),
            date(2024, 7, 13),
            lat=48.0,
            lon=10.0,
            timezone="Europe/Berlin",
            surfaces=[archive.TiltedSurface(20.0, 0.0)],
            use_cache=False,
        )


def test_fetch_hourly_archive_chunk_retries_502(monkeypatch):
    calls = {"n": 0}

    def _fake_get(url, params, timeout):
        calls["n"] += 1
        response = requests.Response()
        response.status_code = 502 if calls["n"] < 3 else 200
        response.url = url
        response._content = (
            b'{"hourly":{"time":["2024-07-13T00:00"],"temperature_2m":[21.0]}}'
            if response.status_code == 200
            else b"bad gateway"
        )
        return response

    monkeypatch.setattr(requests, "get", _fake_get)
    monkeypatch.setattr("opendata.http.time.sleep", lambda *_args, **_kwargs: None)
    payload = archive._fetch_hourly_archive_chunk(
        lat=48.0,
        lon=10.0,
        timezone="Europe/Berlin",
        start=date(2024, 7, 13),
        end=date(2024, 7, 14),
        hourly_vars=archive.HOURLY_TEMP_VAR,
    )
    assert calls["n"] == 3
    assert list(payload[archive.HOURLY_TEMP_VAR]) == [21.0]


def test_open_meteo_cache_roundtrip(monkeypatch, tmp_path):
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    archive.clear_open_meteo_bundle_mem_cache()
    install_open_meteo_climate_mock(monkeypatch)
    surface = archive.TiltedSurface(tilt_deg=20.0, azimuth_deg=0.0)
    kwargs = {
        "lat": 48.0,
        "lon": 10.0,
        "timezone": "Europe/Berlin",
        "surfaces": [surface],
        "cache_dir": tmp_path,
    }
    first = archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    call_count = {"n": 0}
    original = archive._fetch_hourly_archive_chunk

    def _counting_fetch(*args, **fetch_kwargs):
        call_count["n"] += 1
        return original(*args, **fetch_kwargs)

    monkeypatch.setattr(archive, "_fetch_hourly_archive_chunk", _counting_fetch)
    second = archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    assert call_count["n"] == 0
    assert len(first.temperature_c) == len(second.temperature_c)


def test_open_meteo_mem_cache_skips_read_json(monkeypatch, tmp_path):
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    archive.clear_open_meteo_bundle_mem_cache()
    install_open_meteo_climate_mock(monkeypatch)
    surface = archive.TiltedSurface(tilt_deg=20.0, azimuth_deg=0.0)
    kwargs = {
        "lat": 48.0,
        "lon": 10.0,
        "timezone": "Europe/Berlin",
        "surfaces": [surface],
        "cache_dir": tmp_path,
    }
    archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    archive.clear_open_meteo_bundle_mem_cache()
    read_count = {"n": 0}
    original_read = archive.pd.read_json

    def _counting_read(*args, **kwargs):
        read_count["n"] += 1
        return original_read(*args, **kwargs)

    monkeypatch.setattr(archive.pd, "read_json", _counting_read)
    archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    assert read_count["n"] == 1
    archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    assert read_count["n"] == 1


def test_open_meteo_mem_cache_invalidates_on_mtime(monkeypatch, tmp_path):
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    archive.clear_open_meteo_bundle_mem_cache()
    install_open_meteo_climate_mock(monkeypatch)
    surface = archive.TiltedSurface(tilt_deg=20.0, azimuth_deg=0.0)
    kwargs = {
        "lat": 48.0,
        "lon": 10.0,
        "timezone": "Europe/Berlin",
        "surfaces": [surface],
        "cache_dir": tmp_path,
    }
    archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    path = archive.open_meteo_cache_path(
        48.0,
        10.0,
        "Europe/Berlin",
        date(2024, 7, 13),
        date(2024, 7, 13),
        [surface],
        cache_dir=tmp_path,
    )
    read_count = {"n": 0}
    original_read = archive.pd.read_json

    def _counting_read(*args, **kwargs):
        read_count["n"] += 1
        return original_read(*args, **kwargs)

    monkeypatch.setattr(archive.pd, "read_json", _counting_read)
    archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    assert read_count["n"] == 0
    # Bump mtime without changing content so mem-cache must re-read.
    new_mtime = path.stat().st_mtime + 2.0
    import os

    os.utime(path, (new_mtime, new_mtime))
    archive.build_open_meteo_climate_bundle(
        date(2024, 7, 13),
        date(2024, 7, 13),
        **kwargs,
    )
    assert read_count["n"] == 1


def test_open_meteo_cache_read_failure_raises(tmp_path):
    archive.clear_open_meteo_bundle_mem_cache()
    surface = archive.TiltedSurface(tilt_deg=20.0, azimuth_deg=0.0)
    path = archive.open_meteo_cache_path(
        48.0,
        10.0,
        "Europe/Berlin",
        date(2024, 7, 13),
        date(2024, 7, 13),
        [surface],
        cache_dir=tmp_path,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="cache unlesbar"):
        archive.build_open_meteo_climate_bundle(
            date(2024, 7, 13),
            date(2024, 7, 13),
            lat=48.0,
            lon=10.0,
            timezone="Europe/Berlin",
            surfaces=[surface],
            cache_dir=tmp_path,
        )


def test_climate_fetch_budget_is_the_opendata_budget():
    assert archive.climate_fetch_budget is opendata.fetch_budget
    assert archive.ClimateFetchBudgetExceeded is opendata.FetchBudgetExceeded


def test_fetch_budget_stops_retries_instead_of_sleeping(monkeypatch):
    calls: list[float] = []

    def throttled_get(url, params=None, timeout=None):
        calls.append(timeout)
        response = requests.Response()
        response.status_code = 429
        response.url = url
        return response

    def no_sleep(seconds):
        raise AssertionError(f"must not sleep {seconds}s past the budget")

    monkeypatch.setattr(requests, "get", throttled_get)
    monkeypatch.setattr("opendata.http.time.sleep", no_sleep)
    with archive.climate_fetch_budget(1.0):
        with pytest.raises(archive.ClimateFetchBudgetExceeded, match="429"):
            archive._fetch_hourly_archive_chunk(
                lat=47.4,
                lon=9.7,
                timezone="Europe/Vienna",
                start=date(2024, 7, 13),
                end=date(2024, 7, 14),
                hourly_vars=archive.HOURLY_TEMP_VAR,
            )
    assert len(calls) == 1
    assert calls[0] <= 1.0


def test_last_full_archive_year_follows_the_pinned_climate_year(monkeypatch):
    natural = archive.last_full_archive_year()
    monkeypatch.setenv("EARNIE_CLIMATE_REFERENCE_YEAR", str(natural - 1))
    assert archive.last_full_archive_year() == natural - 1
    # An explicit reference wins over the pin.
    assert archive.last_full_archive_year(reference=date(2026, 7, 13)) == 2025


def test_pinned_climate_year_after_the_archive_or_invalid_fails_loud(monkeypatch):
    natural = archive.last_full_archive_year()
    monkeypatch.setenv("EARNIE_CLIMATE_REFERENCE_YEAR", str(natural + 1))
    with pytest.raises(ValueError, match="nach dem letzten vollen Archivjahr"):
        archive.last_full_archive_year()
    monkeypatch.setenv("EARNIE_CLIMATE_REFERENCE_YEAR", "24")
    with pytest.raises(ValueError, match="kein Jahr"):
        archive.last_full_archive_year()


def test_ev_reference_year_follows_the_pinned_climate_year(monkeypatch):
    from house_config.ev_profile import _reference_year_start

    monkeypatch.setenv("EARNIE_CLIMATE_REFERENCE_YEAR", "2024")
    assert _reference_year_start() == date(2024, 1, 1)


def test_archive_and_forecast_read_the_same_gti_stamp_per_slot(monkeypatch):
    """Regression (review 2026-11-28 data 1): Open-Meteo GTI is the mean of the preceding
    hour. The forecast path gives slot h the value stamped h+1; the archive read stamp h,
    so backtest/SE PV was one hour late against Live."""
    from data import outdoor_forecast
    from data import pv_forecast as pf

    surface = archive.TiltedSurface(tilt_deg=30.0, azimuth_deg=0.0)
    first_stamp = datetime(2024, 7, 13, 5, 0)
    stamps = [first_stamp + timedelta(hours=i) for i in range(16)]
    gti = pd.Series([float(100 * i) for i in range(16)], index=pd.DatetimeIndex(stamps))

    def fake_forecast(*, horizon, start, **_kwargs):
        offset = int((start - first_stamp).total_seconds() // 3600)
        return [float(v) for v in gti.iloc[offset : offset + horizon]]

    monkeypatch.setattr(outdoor_forecast, "get_hourly_tilted_irradiance_forecast_wm2", fake_forecast)
    slots = [datetime(2024, 7, 13, h, 0) for h in range(6, 19)]

    forecast = pf._open_meteo_pv_vector(
        lat=47.0, lon=9.7, tilt=30.0, azimuth=0.0, kwp=10.0, target_hours=slots, shading=None
    )
    bundle = archive.OpenMeteoClimateBundle(
        temperature_c=pd.Series(20.0, index=gti.index), tilted_wm2={surface: gti}
    )
    archived = [bundle.pv_kw_at(surface, 10.0, slot) for slot in slots]

    assert archived == pytest.approx(forecast)
    # slot 12:00 = mean 12:00-13:00 = value stamped 13:00 (index 8 -> 800 W/m² -> 8 kW)
    assert archived[slots.index(datetime(2024, 7, 13, 12, 0))] == pytest.approx(8.0)


class _SlowArchive:
    """Fake Open-Meteo archive: full UTC payload of the requested days, each request costs
    ``latency_s`` on a fake clock that the fetch budget of ``opendata.http`` reads."""

    def __init__(self, latency_s: float) -> None:
        self.latency_s = latency_s
        self.now = 0.0
        self.requests: list[dict] = []

    def monotonic(self) -> float:
        return self.now

    def get(self, url, params=None, timeout=None):
        self.requests.append(dict(params))
        self.now += self.latency_s
        first = date.fromisoformat(params["start_date"])
        last = date.fromisoformat(params["end_date"])
        stamps = pd.date_range(f"{first}T00:00", f"{last}T23:00", freq="h")
        hourly = {"time": [stamp.strftime("%Y-%m-%dT%H:%M") for stamp in stamps]}
        for name in params["hourly"].split(","):
            # Value encodes the UTC hour: a wrong slice or a shift shows up in the bundle.
            hourly[name] = [float(stamp.dayofyear * 24 + stamp.hour) for stamp in stamps]
        payload = {"hourly": hourly}

        class Resp:
            status_code = 200
            headers: dict = {}

            def raise_for_status(self):
                return None

            def json(self):
                return payload

        return Resp()


def _install_slow_archive(monkeypatch, latency_s: float) -> _SlowArchive:
    import types

    from opendata import http

    fake = _SlowArchive(latency_s)
    monkeypatch.setattr(requests, "get", fake.get)
    monkeypatch.setattr(http, "time", types.SimpleNamespace(monotonic=fake.monotonic, sleep=lambda _s: None))
    return fake


# Collector plus four window directions: the heating system of the house configurator.
_HEATING_SURFACES = [archive.TiltedSurface(tilt_deg=45.0, azimuth_deg=0.0)] + [
    archive.TiltedSurface(tilt_deg=90.0, azimuth_deg=azimuth) for azimuth in (-90.0, 0.0, 90.0, 180.0)
]


@pytest.mark.parametrize("with_horizon", [False, True], ids=["plain", "horizon"])
def test_year_bundle_of_a_heating_system_fits_the_configurator_budget(
    monkeypatch, tmp_path, with_horizon
):
    """Streamlit Cloud, rc.1: 72 sequential month requests ran past the 30 s budget of the
    house configurator, so a heating system could not be created. One request per series
    and year fits easily (0.45 s per request as measured from Austria)."""
    from data.solar_horizon import HorizonProfile

    archive.clear_open_meteo_bundle_mem_cache()
    fake = _install_slow_archive(monkeypatch, latency_s=0.45)
    horizon = HorizonProfile(points=((-180.0, 0.0), (0.0, 0.0))) if with_horizon else None
    with archive.climate_fetch_budget(30.0):
        bundle = archive.build_open_meteo_climate_bundle_for_year(
            2024,
            lat=47.07,
            lon=15.44,
            timezone="Europe/Vienna",
            surfaces=_HEATING_SURFACES,
            cache_dir=tmp_path,
            horizon=horizon,
        )
    assert len(fake.requests) == 1 + len(_HEATING_SURFACES)
    # Every local hour of the year is there exactly once (2024: leap year, one DST hour missing).
    temperature = bundle.temperature_c
    assert temperature.index.min() == pd.Timestamp("2024-01-01 00:00")
    assert temperature.index.max() == pd.Timestamp("2024-12-31 23:00")
    assert len(temperature) == 366 * 24 - 1
    # 1 Jan 00:00 local is 31 Dec 23:00 UTC (day 366 of 2023 is absent: 2023 has 365 days).
    assert temperature.iloc[0] == pytest.approx(365 * 24 + 23)


def test_raw_cache_keeps_one_entry_per_month_with_the_month_request_days(monkeypatch):
    """The horizon cache keys stay per month: entries match what a month request returns."""
    fake = _install_slow_archive(monkeypatch, latency_s=0.0)
    payloads = archive._fetch_raw_payloads(
        date(2024, 11, 15),
        date(2025, 2, 10),
        lat=47.07,
        lon=15.44,
        surfaces=_HEATING_SURFACES[:1],
    )
    # Temperature and one surface, each split at the year boundary.
    assert len(fake.requests) == 4
    keys = [
        (first, stop)
        for _vars, first, stop, surface in archive._raw_requests(
            date(2024, 11, 15), date(2025, 2, 10), _HEATING_SURFACES[:1]
        )
    ]
    assert len(payloads) == len(keys) == 8
    for hourly_vars, first, stop, surface in archive._raw_requests(
        date(2024, 11, 15), date(2025, 2, 10), _HEATING_SURFACES[:1]
    ):
        hourly = payloads[archive._raw_key(hourly_vars, first, stop, surface)]["hourly"]
        assert hourly["time"][0] == f"{first - timedelta(days=1)}T00:00"
        assert hourly["time"][-1] == f"{stop - timedelta(days=1)}T23:00"
        for name in hourly_vars.split(","):
            assert len(hourly[name]) == len(hourly["time"])
