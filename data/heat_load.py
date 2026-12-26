"""Heat-load hint for the heating power of a house (SUSI P7 stage 5).

Design: internal doc susi-p7-cop § 6.5. The Heizrechner rule of thumb::

    heat load [kW] = annual space heat × (20 °C − design outdoor temperature)
                     / (HGT 20/12 × 24 h)  +  0.6 kW per person

- **Design outdoor temperature:** the coldest daily mean of the last ``DESIGN_YEARS`` full
  years of the Open-Meteo archive at the house.
- **HGT 20/12** (Heizgradtage): Σ (20 °C − daily mean) over the days with a mean below 12 °C,
  the mean of the same years.
- **Annual space heat:** HWB × reference area of the house (``annual_space_heat_target_kwh``),
  without hot water; the per-person term covers hot water.

The value is a hint next to the configured heating power, never written into the config. An
archive that cannot be reached fails loud here; the Hauskonfigurator shows the message.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

INDOOR_REFERENCE_C = 20.0
HEATING_DAY_LIMIT_C = 12.0
KW_PER_PERSON = 0.6
DESIGN_YEARS = 10

_DESIGN_CLIMATE_MEMO: dict[tuple, "DesignClimate"] = {}


@dataclass(frozen=True)
class DesignClimate:
    """Design outdoor temperature and mean HGT 20/12 over ``first_year``..``last_year``."""

    design_temp_c: float
    hgt_kd_per_year: float
    first_year: int
    last_year: int


@dataclass(frozen=True)
class HeatLoadHint:
    heat_load_kw: float
    annual_space_heat_kwh: float
    persons: int
    climate: DesignClimate


def daily_means_c(hourly_temperature_c: pd.Series) -> pd.Series:
    """Daily mean air temperature of an hourly series (local wall clock); full days only."""
    if hourly_temperature_c.empty:
        raise ValueError("Auslegungsklima: stündliche Temperaturreihe ist leer.")
    grouped = hourly_temperature_c.groupby(hourly_temperature_c.index.date)
    counts = grouped.count()
    means = grouped.mean()
    # A day with a DST change has 23 or 25 hours; fewer means missing data.
    return means[counts >= 23]


def hgt_20_12_kd(daily_means: pd.Series) -> float:
    """Heizgradtage 20/12 [K·d] of the given days."""
    heating = daily_means[daily_means < HEATING_DAY_LIMIT_C]
    return float((INDOOR_REFERENCE_C - heating).sum())


def design_climate_from_years(daily_by_year: dict[int, pd.Series]) -> DesignClimate:
    """Coldest daily mean and mean HGT 20/12 over complete years of daily means."""
    if not daily_by_year:
        raise ValueError("Auslegungsklima: keine Archivjahre.")
    for year, daily in daily_by_year.items():
        if len(daily) < 365:
            raise ValueError(
                f"Auslegungsklima: Archivjahr {year} hat nur {len(daily)} vollständige Tage."
            )
    design = min(float(daily.min()) for daily in daily_by_year.values())
    hgt = sum(hgt_20_12_kd(daily) for daily in daily_by_year.values()) / len(daily_by_year)
    if hgt <= 0.0:
        raise ValueError("Auslegungsklima: keine Heizgradtage im Archiv (kein Heiztag < 12 °C).")
    years = sorted(daily_by_year)
    return DesignClimate(design, hgt, years[0], years[-1])


def heat_load_kw(
    *, annual_space_heat_kwh: float, persons: int, climate: DesignClimate
) -> float:
    """Heizrechner heat load [kW] (module docstring)."""
    if annual_space_heat_kwh < 0.0:
        raise ValueError(f"Jahres-Raumwärme darf nicht negativ sein ({annual_space_heat_kwh:g}).")
    if persons < 0:
        raise ValueError(f"Personenzahl darf nicht negativ sein ({persons}).")
    spread = INDOOR_REFERENCE_C - climate.design_temp_c
    space = float(annual_space_heat_kwh) * spread / (climate.hgt_kd_per_year * 24.0)
    return space + KW_PER_PERSON * int(persons)


def archive_design_climate(
    *, latitude: float, longitude: float, timezone: str, last_year: int | None = None
) -> DesignClimate:
    """Design climate of the last ``DESIGN_YEARS`` full archive years at the location.

    Fetches (or reads from the archive cache) one temperature bundle per year; any failure of
    the archive propagates.
    """
    from data.open_meteo_solar_archive import (
        build_open_meteo_climate_bundle_for_year,
        last_full_archive_year,
    )

    end = last_full_archive_year() if last_year is None else int(last_year)
    key = (round(float(latitude), 4), round(float(longitude), 4), str(timezone), end)
    if key in _DESIGN_CLIMATE_MEMO:
        return _DESIGN_CLIMATE_MEMO[key]
    daily: dict[int, pd.Series] = {}
    for year in range(end - DESIGN_YEARS + 1, end + 1):
        bundle = build_open_meteo_climate_bundle_for_year(
            year, lat=float(latitude), lon=float(longitude), timezone=timezone, surfaces=[]
        )
        daily[year] = daily_means_c(bundle.temperature_wall_clock())
    climate = design_climate_from_years(daily)
    # Archive years are complete and immutable: one derivation per location and last year.
    _DESIGN_CLIMATE_MEMO[key] = climate
    return climate


def heat_load_hint(thermal: dict, *, house_profile: dict) -> HeatLoadHint:
    """Heat-load hint of a house: its annual space heat and persons, the archive's climate."""
    from data.modeled_climate import _planning_timezone_for_thermal
    from optimizer.thermal_house import annual_space_heat_target_kwh

    living = float(thermal["living_area_m2"])
    if living <= 0.0:
        raise ValueError("Heizlast: Wohnfläche fehlt.")
    space = annual_space_heat_target_kwh(
        living_area_m2=living,
        building_class=int(thermal["building_class"]),
        hwb_kwh_m2=thermal.get("hwb_kwh_m2"),
        gross_floor_area_m2=thermal.get("gross_floor_area_m2"),
    )
    climate = archive_design_climate(
        latitude=float(house_profile["latitude"]),
        longitude=float(house_profile["longitude"]),
        timezone=_planning_timezone_for_thermal(thermal, house_profile),
    )
    persons = int(thermal["persons"])
    return HeatLoadHint(
        heat_load_kw=heat_load_kw(annual_space_heat_kwh=space, persons=persons, climate=climate),
        annual_space_heat_kwh=space,
        persons=persons,
        climate=climate,
    )
