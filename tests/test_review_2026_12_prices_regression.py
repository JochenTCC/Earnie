"""Prices and weather around clock changes and gaps (review December 2026, PRICE-2, 4, 9, 10)."""
from __future__ import annotations

import json
import shutil
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from data import eu_market_features as emf
from data import eu_weather_features as ewf
from data import outdoor_forecast as of

VIENNA = ZoneInfo("Europe/Vienna")


@pytest.fixture
def weather(monkeypatch):
    """Temperature and irradiance are the running number of the UTC hour."""

    def install(first_utc: datetime) -> datetime:
        stamps = [first_utc + timedelta(hours=n) for n in range(96)]
        numbers = [float(n) for n in range(96)]
        site = of.SiteWeather(47.4, 9.7, stamps, {var: numbers for var in of.SITE_HOURLY_VARS})
        monkeypatch.setattr(of, "_site_weather", lambda *_a: site)
        monkeypatch.setattr(of.SiteWeather, "tilted_wm2", lambda *_a: numbers)
        return first_utc

    return install


def _utc_number(slot: datetime, first_utc: datetime) -> float:
    return (slot.astimezone(timezone.utc).replace(tzinfo=None) - first_utc) // timedelta(hours=1)


@pytest.mark.parametrize("day", [date(2027, 3, 28), date(2027, 10, 31), date(2027, 6, 1)])
def test_price2_every_live_slot_gets_the_value_of_its_own_hour(weather, day):
    first_utc = weather(datetime.combine(day, datetime.min.time()) - timedelta(days=1))
    start = datetime.combine(day, datetime.min.time(), tzinfo=VIENNA)
    begin = start.astimezone(timezone.utc)
    slots = [(begin + timedelta(minutes=15 * n)).astimezone(VIENNA) for n in range(36 * 4)]
    expected = [_utc_number(slot, first_utc) for slot in slots]
    assert of.outdoor_temps_for_slots(slots, latitude=47.4, longitude=9.7) == expected
    hourly = of.get_hourly_outdoor_forecast_c(horizon=36, start=start, latitude=47.4, longitude=9.7)
    assert hourly == expected[::4]
    irradiance, temps = of.get_hourly_tilted_pv_forecast_inputs(
        horizon=36, tilt_deg=30, azimuth_deg=0, latitude=47.4, longitude=9.7, start=start
    )
    assert irradiance == temps == expected[::4]


def test_price2_a_missing_hour_still_fails(weather):
    weather(datetime(2027, 3, 27))
    with pytest.raises(ValueError, match="keine Temperatur"):
        of.get_hourly_outdoor_forecast_c(
            horizon=100, start=datetime(2027, 3, 28, tzinfo=VIENNA), latitude=47.4, longitude=9.7
        )


def test_price2_day_forecasts_keep_24_hours_per_day(weather):
    from data.pv_snow import fetch_day_forecasts

    first_utc = weather(datetime(2027, 3, 27))
    days = fetch_day_forecasts(datetime(2027, 3, 28, 9, tzinfo=VIENNA), days=2)
    assert [len(values) for values in days.values()] == [24, 24]
    noon = datetime(2027, 3, 29, 12, tzinfo=VIENNA)
    assert days[date(2027, 3, 29)][12] == _utc_number(noon, first_utc)


def test_price4_a_changed_levy_set_changes_the_digest(tmp_path):
    from data.tared_slot_prices import pricing_digest
    from tests.test_tared_p3b import CATALOG, GRID_FEES

    tariffs, grid = tmp_path / "tariffs.json", tmp_path / "grid_fees.json"
    shutil.copy(CATALOG, tariffs)
    shutil.copy(GRID_FEES, grid)
    doc = json.loads(grid.read_text(encoding="utf-8"))
    area = next(a for a in doc["areas"] if a.get("levy_set"))
    ref = {
        "tariffs_path": str(tariffs), "grid_fees_path": str(grid), "import_tariff_id": "awattar_at",
        "export_tariff_id": "dynamic_epex", "netznutzung": {"area_id": area["id"]},
    }
    before = pricing_digest(ref)
    assert pricing_digest(ref) == before
    doc["levy_sets"][area["levy_set"]]["review"] = "2027 value"
    grid.write_text(json.dumps(doc), encoding="utf-8")
    assert pricing_digest(ref) != before


_HOURS = pd.date_range("2026-12-01", "2026-12-02", freq="h", tz="Europe/Vienna", inclusive="left")


def _points(wind=20.0) -> dict[str, pd.DataFrame]:
    return {
        point.name: pd.DataFrame(
            {"wind_speed_kmh": wind, "shortwave_radiation_wm2": 100.0}, index=_HOURS
        )
        for point in ewf.WEATHER_GRID
    }


def test_price9_a_null_of_one_point_is_left_out_of_the_mean():
    frames = _points()
    frames["de"].iloc[3, 0] = np.nan
    result = ewf._weighted_eu_weather_from_points(frames)
    assert result["eu_wind_speed_kmh"].tolist() == pytest.approx([20.0] * 24)
    assert result["eu_shortwave_radiation_wm2"].tolist() == pytest.approx([100.0] * 24)


def test_price9_an_hour_without_any_value_is_missing_not_nan():
    frames = _points()
    for frame in frames.values():
        frame.iloc[3, 0] = np.nan
    result = ewf._weighted_eu_weather_from_points(frames)
    assert len(result) == 23 and _HOURS[3] not in result.index
    assert result.notna().all().all()


def _eu_power(monkeypatch, change) -> tuple[pd.DataFrame, tuple[str, ...], emf.CountryShares]:
    """Every country reports the same power; ``change(country, frame)`` cuts it."""
    shares = emf.load_country_shares()

    def fetch(country, *_a, **_k):
        # Values in proportion to the stored shares, so a correct stand-in is exact.
        frame = pd.DataFrame(
            {
                base: [1e5 * shares.share(country, base, h.month, h.hour) for h in _HOURS]
                for base, _eu in emf.EU_POWER_COLUMNS
            },
            index=_HOURS,
        )
        change(country, frame)
        return frame

    monkeypatch.setattr(emf, "fetch_country_power_hourly", fetch)
    total, countries = emf.fetch_eu_power_hourly_with_stand_in(date(2026, 12, 1), date(2026, 12, 2), shares)
    return total, countries, shares


def test_price10_missing_load_of_one_country_is_stood_in(monkeypatch):
    complete, countries, shares = _eu_power(monkeypatch, lambda *_a: None)
    assert countries == ()
    country = next(
        c for c in emf.GENERATION_COUNTRIES if 0.02 < shares.share(c, "load_mw", 12, 12) < 0.1
    )

    def cut(name, frame):
        if name == country:
            frame.loc[_HOURS[10]:, ["load_mw", "residual_load_mw"]] = np.nan

    cut_total, countries, _shares = _eu_power(monkeypatch, cut)
    assert countries == (country,)
    pd.testing.assert_series_equal(cut_total["eu_load_mw"], complete["eu_load_mw"], rtol=1e-3)
    pd.testing.assert_series_equal(cut_total["eu_wind_mw"], complete["eu_wind_mw"])


def test_price10_a_column_a_country_never_reports_is_no_gap(monkeypatch):
    shares = emf.load_country_shares()
    silent = [
        (c, base)
        for c in emf.GENERATION_COUNTRIES
        for base, _eu in emf.EU_POWER_COLUMNS
        if all(shares.share(c, base, 12, hour) == 0.0 for hour in range(24))
    ]
    if not silent:  # none in the shipped table: make one
        shares.shares["cz"]["wind_mw"] = [[0.0] * 24 for _ in range(12)]
        silent = [("cz", "wind_mw")]
    monkeypatch.setattr(emf, "load_country_shares", lambda *_a: shares)

    def cut(name, frame):
        for country, base in silent:
            if name == country:
                frame[base] = np.nan

    _total, countries, _shares = _eu_power(monkeypatch, cut)
    assert countries == ()
