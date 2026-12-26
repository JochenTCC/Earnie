"""SUSI P7 stage 5 — heat-load hint next to the heating power (never written).

Design: internal doc susi-p7-cop § 6.5.
"""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from data import heat_load
from data.heat_load import (
    DesignClimate,
    daily_means_c,
    design_climate_from_years,
    heat_load_kw,
    hgt_20_12_kd,
)


def _year_series(year: int, daily_c: list[float]) -> pd.Series:
    index = pd.date_range(f"{year}-01-01", periods=len(daily_c) * 24, freq="h")
    return pd.Series([t for t in daily_c for _hour in range(24)], index=index)


def _daily(year: int, cold_c: float) -> pd.Series:
    days = 366 if pd.Timestamp(year=year, month=1, day=1).is_leap_year else 365
    # One cold day, 100 days at 2 °C, the rest above the heating limit.
    temps = [cold_c] + [2.0] * 100 + [15.0] * (days - 101)
    return daily_means_c(_year_series(year, temps))


def test_heat_load_follows_the_heizrechner_rule():
    climate = DesignClimate(design_temp_c=-12.0, hgt_kd_per_year=3200.0, first_year=2016, last_year=2025)

    load = heat_load_kw(annual_space_heat_kwh=12000.0, persons=3, climate=climate)

    assert load == pytest.approx(12000.0 * 32.0 / (3200.0 * 24.0) + 3 * 0.6)


def test_heat_load_rejects_negative_inputs():
    climate = DesignClimate(-12.0, 3200.0, 2016, 2025)
    with pytest.raises(ValueError, match="Raumwärme"):
        heat_load_kw(annual_space_heat_kwh=-1.0, persons=2, climate=climate)
    with pytest.raises(ValueError, match="Personenzahl"):
        heat_load_kw(annual_space_heat_kwh=1.0, persons=-1, climate=climate)


def test_daily_means_drop_incomplete_days():
    series = _year_series(2025, [4.0, 6.0])
    means = daily_means_c(series.iloc[:-2])
    assert list(means) == [pytest.approx(4.0)]


def test_hgt_counts_only_days_below_12_c():
    means = pd.Series([0.0, 11.9, 12.0, 18.0])
    assert hgt_20_12_kd(means) == pytest.approx(20.0 + 8.1)


def test_design_climate_takes_the_coldest_day_and_the_mean_hgt():
    years = {2024: _daily(2024, -10.0), 2025: _daily(2025, -14.0)}

    climate = design_climate_from_years(years)

    assert climate.design_temp_c == pytest.approx(-14.0)
    assert climate.hgt_kd_per_year == pytest.approx((30.0 + 34.0) / 2 + 100 * 18.0)
    assert (climate.first_year, climate.last_year) == (2024, 2025)


def test_design_climate_fails_loud_on_an_incomplete_year_or_no_heating_days():
    with pytest.raises(ValueError, match="vollständige Tage"):
        design_climate_from_years({2025: _daily(2025, -5.0).iloc[:200]})
    warm = daily_means_c(_year_series(2025, [15.0] * 365))
    with pytest.raises(ValueError, match="keine Heizgradtage"):
        design_climate_from_years({2025: warm})
    with pytest.raises(ValueError, match="keine Archivjahre"):
        design_climate_from_years({})


def test_archive_design_climate_reads_the_last_ten_full_years(monkeypatch):
    import data.open_meteo_solar_archive as archive

    asked: list[int] = []

    def fake_bundle(year, *, lat, lon, timezone, surfaces):
        asked.append(year)
        assert surfaces == []
        series = _year_series(year, [-5.0 - (year - 2016)] + [2.0] * 364)
        return SimpleNamespace(temperature_wall_clock=lambda: series)

    monkeypatch.setattr(archive, "build_open_meteo_climate_bundle_for_year", fake_bundle)
    monkeypatch.setattr(heat_load, "_DESIGN_CLIMATE_MEMO", {})

    climate = heat_load.archive_design_climate(
        latitude=47.4, longitude=9.7, timezone="Europe/Vienna", last_year=2025
    )

    assert asked == list(range(2016, 2026))
    assert climate.design_temp_c == pytest.approx(-14.0)
    # A second call reads the memo, not the archive.
    heat_load.archive_design_climate(
        latitude=47.4, longitude=9.7, timezone="Europe/Vienna", last_year=2025
    )
    assert len(asked) == 10


def test_unreachable_archive_fails_loud(monkeypatch):
    import data.open_meteo_solar_archive as archive

    def broken(*_args, **_kwargs):
        raise ConnectionError("archive down")

    monkeypatch.setattr(archive, "build_open_meteo_climate_bundle_for_year", broken)
    monkeypatch.setattr(heat_load, "_DESIGN_CLIMATE_MEMO", {})
    with pytest.raises(ConnectionError, match="archive down"):
        heat_load.archive_design_climate(
            latitude=47.4, longitude=9.7, timezone="Europe/Vienna", last_year=2025
        )


def test_hint_uses_the_houses_annual_space_heat_and_persons(monkeypatch):
    from optimizer.thermal_house import annual_space_heat_target_kwh

    climate = DesignClimate(-12.0, 3200.0, 2016, 2025)
    monkeypatch.setattr(heat_load, "archive_design_climate", lambda **_kw: climate)
    thermal = {
        "living_area_m2": 140.0,
        "building_class": 3,
        "hwb_kwh_m2": 80.0,
        "persons": 4,
        "timezone_name": "Europe/Vienna",
    }

    hint = heat_load.heat_load_hint(thermal, house_profile={"latitude": 47.4, "longitude": 9.7})

    space = annual_space_heat_target_kwh(
        living_area_m2=140.0, building_class=3, hwb_kwh_m2=80.0
    )
    assert hint.annual_space_heat_kwh == pytest.approx(space)
    assert hint.heat_load_kw == pytest.approx(
        heat_load_kw(annual_space_heat_kwh=space, persons=4, climate=climate)
    )


# --- Hauskonfigurator ------------------------------------------------------------------------


class _FakeSt:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def caption(self, text: str) -> None:
        self.calls.append(("caption", text))

    def info(self, text: str) -> None:
        self.calls.append(("info", text))


_LOCATION = {"latitude": 47.4, "longitude": 9.7}
_THERMAL = {"living_area_m2": 140.0, "building_class": 3, "persons": 2}


def test_configurator_shows_the_hint_as_a_caption(monkeypatch):
    import ui.house_config_profile_thermal_annual as ui_module

    fake = _FakeSt()
    monkeypatch.setattr(ui_module, "st", fake)
    climate = DesignClimate(-12.0, 3200.0, 2016, 2025)
    monkeypatch.setattr(
        heat_load,
        "heat_load_hint",
        lambda thermal, *, house_profile: heat_load.HeatLoadHint(7.4, 12000.0, 2, climate),
    )

    ui_module.render_heat_load_hint(dict(_THERMAL), location=_LOCATION)

    assert [kind for kind, _text in fake.calls] == ["caption"]
    assert "Heizlast-Richtwert" in fake.calls[0][1]
    assert "2016–2025" in fake.calls[0][1]


def test_configurator_shows_an_unreachable_archive_as_a_message(monkeypatch):
    import ui.house_config_profile_thermal_annual as ui_module

    fake = _FakeSt()
    monkeypatch.setattr(ui_module, "st", fake)

    def broken(thermal, *, house_profile):
        raise ConnectionError("archive down")

    monkeypatch.setattr(heat_load, "heat_load_hint", broken)

    ui_module.render_heat_load_hint(dict(_THERMAL), location=_LOCATION)

    assert fake.calls == [
        (
            "info",
            "Heizlast-Richtwert nicht verfügbar: das Open-Meteo-Archiv der letzten 10 Jahre "
            "ließ sich nicht laden (archive down).",
        )
    ]


def test_configurator_asks_for_the_living_area_first(monkeypatch):
    import ui.house_config_profile_thermal_annual as ui_module

    fake = _FakeSt()
    monkeypatch.setattr(ui_module, "st", fake)

    ui_module.render_heat_load_hint({**_THERMAL, "living_area_m2": 0.0}, location=_LOCATION)

    assert fake.calls == [("caption", "Heizlast-Richtwert: Wohnfläche in der Gruppe „Heizung“ eintragen.")]
