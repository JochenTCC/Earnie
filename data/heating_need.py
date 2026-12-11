"""Thermischer Jahresbedarf (WP-Strom) — extrahiert aus config/prognosis-heating-need.py."""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

import pandas as pd
from data.heating_need_pwm import (  # noqa: F401  (re-exported)
    _THERMAL_PWM_MAX_ON_H,
    _THERMAL_PWM_MIN_ON_H,
    _apply_pwm_pulse,
    _pwm_pulse_durations,
    _pwm_pulse_start_hours,
    _thermal_pwm_day_hourly,
    thermal_daily_pwm_hourly_profile,
    thermal_on_off_hourly_profile,
)
from data.heating_need_pwm import (  # noqa: F401  (re-exported)
    hourly_profile_for_year,
    weekly_sums_from_daily,
)

_BUILDING_KWH_M2 = {1: 15.0, 2: 45.0, 3: 80.0, 4: 130.0}
_SOLAR_THERMAL_EFFICIENCY = 0.40
SOLAR_THERMAL_EFFICIENCY = _SOLAR_THERMAL_EFFICIENCY
_CLIMATE_CACHE_CANDIDATES = (
    Path("data/cache/heating_climate_default.json"),
    Path("data/fixtures/heating_climate_default.json"),
)


def specific_heating_kwh_m2(
    building_class: int,
    *,
    hwb_kwh_m2: float | None = None,
) -> float:
    if hwb_kwh_m2 is not None and float(hwb_kwh_m2) > 0:
        return float(hwb_kwh_m2)
    return _BUILDING_KWH_M2.get(int(building_class), 80.0)


def warm_water_kwh_week(persons: int) -> float:
    if persons <= 0:
        return 0.0
    return persons * 2.0 * 7.0


def _daily_hdd_values(
    daily_temps: list[float],
    target_temp_c: float,
    heating_limit_c: float,
) -> list[float]:
    return [
        max(0.0, target_temp_c - t) if t < heating_limit_c else 0.0
        for t in daily_temps
    ]


def _require_full_year_of_daily_temps(daily_temps: list[float] | None) -> None:
    """HDD factors spread the annual heat over the year: they need (almost) all its days."""
    count = len(daily_temps or [])
    if count < 364:
        raise ValueError(
            "Heizgradtag-Verteilung braucht Tagestemperaturen eines ganzen Jahres "
            f"(mindestens 364 Tage, vorhanden: {count})."
        )


def daily_heating_factors(
    daily_temps: list[float],
    target_temp_c: float,
    heating_limit_c: float,
) -> list[float]:
    _require_full_year_of_daily_temps(daily_temps)
    hdd = _daily_hdd_values(daily_temps, target_temp_c, heating_limit_c)
    total = sum(hdd)
    if total == 0:
        return [1.0 / len(hdd)] * len(hdd)
    return [h / total for h in hdd]


def weekly_heating_factors(
    daily_temps: list[float],
    target_temp_c: float,
    heating_limit_c: float,
) -> list[float]:
    _require_full_year_of_daily_temps(daily_temps)
    hdd = _daily_hdd_values(daily_temps, target_temp_c, heating_limit_c)
    weekly = weekly_sums_from_daily(hdd)
    total = sum(weekly)
    if total == 0:
        return [1.0 / 52] * 52
    return [h / total for h in weekly]


def daily_transposition_factor(
    lat: float,
    day_of_year: int,
    tilt: float,
    azimuth: float,
) -> float:
    """Geometrischer Umrechnungsfaktor von horizontaler zu geneigter Fläche."""
    lat_rad, tilt_rad, az_rad = map(math.radians, [lat, tilt, azimuth])
    decl = math.radians(23.45 * math.sin(math.radians(360 / 365 * (284 + day_of_year))))
    cos_zenith = math.cos(lat_rad - decl)
    cos_zenith = max(0.1, cos_zenith)
    cos_theta = (
        math.cos(lat_rad - decl) * math.cos(tilt_rad)
        + math.sin(lat_rad - decl) * math.sin(tilt_rad) * math.cos(az_rad)
    )
    cos_theta = max(0.0, cos_theta)
    return 0.5 * (cos_theta / cos_zenith) + 0.5 * ((1.0 + math.cos(tilt_rad)) / 2.0)


def daily_solar_thermal_kwh(
    radiation_mj_year: list[float],
    day_idx: int,
    area_m2: float,
    lat: float,
    tilt: float,
    azimuth: float,
) -> float:
    """Thermischer Solarertrag eines Tages (kWh_th) mit Tilt und Azimuth."""
    if not radiation_mj_year or area_m2 <= 0.0:
        return 0.0
    day_of_year = day_idx + 1
    if day_of_year > len(radiation_mj_year):
        return 0.0
    horizontal_kwh = radiation_mj_year[day_of_year - 1] / 3.6
    r_factor = daily_transposition_factor(lat, day_of_year, tilt, azimuth)
    return horizontal_kwh * r_factor * area_m2 * _SOLAR_THERMAL_EFFICIENCY


def weekly_solar_thermal_kwh(
    radiation_mj_year: list[float],
    week_idx: int,
    area_m2: float,
    lat: float,
    tilt: float,
    azimuth: float,
) -> float:
    """Thermischer Solarertrag einer Woche (kWh_th) mit Tilt und Azimuth."""
    if not radiation_mj_year or area_m2 <= 0.0:
        return 0.0
    week_yield = 0.0
    for day_offset in range(7):
        week_yield += daily_solar_thermal_kwh(
            radiation_mj_year,
            (week_idx * 7) + day_offset,
            area_m2,
            lat,
            tilt,
            azimuth,
        )
    return week_yield


def _parse_climate_daily(data: dict) -> tuple[list[float], list[float]]:
    daily = data.get("daily", {})
    temps = daily.get("temperature_2m_mean", [])
    radiation = daily.get("shortwave_radiation_sum", [])
    if len(temps) < 364:
        raise ValueError("Klimadaten: temperature_2m_mean unvollständig.")
    if len(radiation) < 364:
        raise ValueError("Klimadaten: shortwave_radiation_sum unvollständig.")
    return [float(t) for t in temps], [float(r) for r in radiation]


def _resolve_climate_fixture_path() -> Path | None:
    for path in _CLIMATE_CACHE_CANDIDATES:
        if path.is_file():
            return path
    return None


def load_climate_fixture() -> list[float]:
    temps, _ = load_climate_daily()
    return temps


def load_climate_daily(*, lat: float | None = None, lon: float | None = None) -> tuple[list[float], list[float]]:
    """Lädt Tages-Temperaturen und Globalstrahlung (Offline-Fixture)."""
    del lat, lon
    fixture_path = _resolve_climate_fixture_path()
    if fixture_path is None:
        raise FileNotFoundError(
            "Klimadaten-Fixture fehlt: data/fixtures/heating_climate_default.json "
            "(optional auch data/cache/heating_climate_default.json)."
        )
    with fixture_path.open(encoding="utf-8") as handle:
        return _parse_climate_daily(json.load(handle))


def _net_electric_kwh(
    heat_kwh: float,
    warm_water_kwh: float,
    solar_kwh: float,
    jaz: float,
) -> float:
    gross_heat = heat_kwh + warm_water_kwh
    net_heat = max(0.0, gross_heat - solar_kwh)
    return net_heat / jaz


def _daily_solar_kwh_by_date_from_hourly_wm2(
    hourly_wm2: pd.Series,
    area_m2: float,
    *,
    eta: float = _SOLAR_THERMAL_EFFICIENCY,
) -> dict[date, float]:
    from data.open_meteo_solar_archive import irradiance_wm2_to_thermal_kwh

    if hourly_wm2.empty:
        raise ValueError("hourly_collector_wm2 ist leer.")
    by_date: dict[date, float] = {}
    for ts, wm2 in hourly_wm2.items():
        day = pd.Timestamp(ts).date()
        by_date[day] = by_date.get(day, 0.0) + irradiance_wm2_to_thermal_kwh(
            wm2,
            area_m2,
            eta=eta,
        )
    return by_date


def _daily_temperatures_from_hourly(
    hourly_temperature_c: pd.Series,
) -> tuple[list[date], list[float]]:
    if hourly_temperature_c.empty:
        raise ValueError("hourly_temperature_c ist leer.")
    grouped = hourly_temperature_c.groupby(hourly_temperature_c.index.date).mean()
    dates = sorted(grouped.index)
    return dates, [float(grouped[day]) for day in dates]


def _resolve_climate_series(
    *,
    latitude: float,
    longitude: float,
    daily_temps: list[float] | None,
    daily_radiation_mj: list[float] | None,
    solar_thermal_area_m2: float,
    hourly_temperature_c: pd.Series | None = None,
    hourly_collector_wm2: pd.Series | None = None,
) -> tuple[list[float], list[float] | None, list[date] | None]:
    area_m2 = float(solar_thermal_area_m2)
    calendar_dates: list[date] | None = None

    if hourly_temperature_c is not None:
        calendar_dates, daily_temps = _daily_temperatures_from_hourly(hourly_temperature_c)

    if daily_temps is None or (
        area_m2 > 0.0
        and daily_radiation_mj is None
        and hourly_collector_wm2 is None
    ):
        fixture_temps, fixture_radiation = load_climate_daily(
            lat=latitude,
            lon=longitude,
        )
        if daily_temps is None:
            daily_temps = fixture_temps
        if area_m2 > 0.0 and daily_radiation_mj is None and hourly_collector_wm2 is None:
            daily_radiation_mj = fixture_radiation

    if area_m2 > 0.0 and hourly_collector_wm2 is not None:
        daily_radiation_mj = None
    elif area_m2 > 0.0 and not daily_radiation_mj:
        raise ValueError(
            "solar_thermal_area_m2 > 0 erfordert shortwave_radiation_sum "
            "oder hourly_collector_wm2 in den Klimadaten."
        )
    return daily_temps, daily_radiation_mj, calendar_dates


def daily_electric_kwh(**kwargs) -> list[float]:
    """Elektrischer Bedarf der Wärmequelle pro Kalendertag (kWh); 0 bei Brennstoffen."""
    daily, fuel = _daily_input_kwh(**kwargs)
    return daily if not fuel else [0.0] * len(daily)


def daily_fuel_kwh(**kwargs) -> list[float]:
    """Brennstoffbedarf (Endenergie, kWh) pro Kalendertag; 0 bei elektrischer Wärmequelle."""
    daily, fuel = _daily_input_kwh(**kwargs)
    return daily if fuel else [0.0] * len(daily)


def daily_heat_kwh(**kwargs) -> list[float]:
    """Wärme der Wärmequelle pro Kalendertag (kWh_th).

    Raumwärme und Warmwasser abzüglich Solarthermie, inklusive Speicherverlust; für jede
    Wärmequelle (elektrisch oder Brennstoff). Mit Hausmodell (Wohnfläche > 0) die Wärme, die
    das Modell je Stunde gebucht hat (bei der Wärmepumpe mit dem COP der Stunde, SUSI P7);
    im HDD-Pfad ohne Wohnfläche Eingangsenergie × JAZ bzw. Nutzungsgrad.
    """
    if float(kwargs["living_area_m2"]) > 0.0:
        return list(house_year_for_params(**kwargs).daily_heat_kwh)
    daily, _fuel = _daily_input_kwh(**kwargs)
    efficiency = float(kwargs["heat_efficiency"])
    return [round(value * efficiency, 3) for value in daily]


def hourly_heat_pump_cop(**kwargs) -> list[float] | None:
    """The heat pump's COP per hour of the year model (SUSI P7), same keywords as ``daily_heat_kwh``.

    None where the year has no COP by the hour: every heat source but a heat pump
    (``heat_pump_cop`` not set) and the HDD path without living area, which only knows the
    constant efficiency.
    """
    if kwargs.get("heat_pump_cop") is None or float(kwargs["living_area_m2"]) <= 0.0:
        return None
    return list(house_year_for_params(**kwargs).hourly_cop)


def house_year_for_params(
    *,
    living_area_m2: float,
    building_class: int,
    heat_efficiency: float,
    heat_electric: bool = True,
    persons: int,
    latitude: float,
    longitude: float,
    target_temp_c: float,
    heating_limit_c: float,
    daily_temps: list[float] | None = None,
    daily_radiation_mj: list[float] | None = None,
    hourly_temperature_c: pd.Series | None = None,
    hourly_collector_wm2: pd.Series | None = None,
    hwb_kwh_m2: float | None = None,
    solar_thermal_area_m2: float = 0.0,
    solar_thermal_tilt_deg: float = 18.0,
    solar_thermal_azimuth_deg: float = 0.0,
    heat_storage: dict | None = None,
    hp_electric_kw: float = 3.0,
    building_mass: str | None = None,
    house_tolerance_c: float | None = None,
    house_heat_loss_kw_per_k: float | None = None,
    gross_floor_area_m2: float | None = None,
    internal_gains: dict | None = None,
    solar_gains: dict | None = None,
    hourly_solar_gain_kw: pd.Series | None = None,
    heat_pump_cop: dict | None = None,
    cooling: dict | None = None,
    heating_booked: bool = True,
) -> "HouseYearResult":
    """House-RC year result for heating parameters (same defaults as ``daily_electric_kwh``).

    One canonical keyword set, so every caller hits the same memo entry (``HOUSE_YEAR_CACHE``).
    """
    from optimizer.thermal_house import house_year_result

    if float(living_area_m2) <= 0.0:
        raise ValueError("house_year_for_params: living_area_m2 muss > 0 sein.")
    return house_year_result(
        living_area_m2=living_area_m2,
        building_class=building_class,
        heat_efficiency=heat_efficiency,
        heat_electric=heat_electric,
        persons=persons,
        latitude=latitude,
        longitude=longitude,
        target_temp_c=target_temp_c,
        heating_limit_c=heating_limit_c,
        daily_temps=daily_temps,
        daily_radiation_mj=daily_radiation_mj,
        hourly_temperature_c=hourly_temperature_c,
        hourly_collector_wm2=hourly_collector_wm2,
        hwb_kwh_m2=hwb_kwh_m2,
        solar_thermal_area_m2=solar_thermal_area_m2,
        solar_thermal_tilt_deg=solar_thermal_tilt_deg,
        solar_thermal_azimuth_deg=solar_thermal_azimuth_deg,
        heat_storage=heat_storage,
        hp_electric_kw=float(hp_electric_kw),
        building_mass=building_mass,
        house_tolerance_c=house_tolerance_c,
        house_heat_loss_kw_per_k=house_heat_loss_kw_per_k,
        gross_floor_area_m2=gross_floor_area_m2,
        internal_gains=internal_gains,
        solar_gains=solar_gains,
        hourly_solar_gain_kw=hourly_solar_gain_kw,
        heat_pump_cop=heat_pump_cop,
        cooling=cooling,
        heating_booked=heating_booked,
    )


def _daily_input_kwh(
    *,
    living_area_m2: float,
    building_class: int,
    heat_efficiency: float,
    heat_electric: bool = True,
    persons: int,
    latitude: float,
    longitude: float,
    target_temp_c: float,
    heating_limit_c: float,
    daily_temps: list[float] | None = None,
    daily_radiation_mj: list[float] | None = None,
    hourly_temperature_c: pd.Series | None = None,
    hourly_collector_wm2: pd.Series | None = None,
    hwb_kwh_m2: float | None = None,
    solar_thermal_area_m2: float = 0.0,
    solar_thermal_tilt_deg: float = 18.0,
    solar_thermal_azimuth_deg: float = 0.0,
    heat_storage: dict | None = None,
    hp_electric_kw: float = 3.0,
    building_mass: str | None = None,
    house_tolerance_c: float | None = None,
    house_heat_loss_kw_per_k: float | None = None,
    gross_floor_area_m2: float | None = None,
    internal_gains: dict | None = None,
    solar_gains: dict | None = None,
    hourly_solar_gain_kw: pd.Series | None = None,
    heat_pump_cop: dict | None = None,
) -> tuple[list[float], bool]:
    """Eingangsenergie der Wärmequelle pro Tag (Wärme / Nutzungsgrad) und ob sie Brennstoff ist."""
    if float(living_area_m2) > 0.0:
        result = house_year_for_params(
            living_area_m2=living_area_m2,
            building_class=building_class,
            heat_efficiency=heat_efficiency,
            heat_electric=heat_electric,
            persons=persons,
            latitude=latitude,
            longitude=longitude,
            target_temp_c=target_temp_c,
            heating_limit_c=heating_limit_c,
            hp_electric_kw=float(hp_electric_kw),
            heat_storage=heat_storage,
            daily_temps=daily_temps,
            daily_radiation_mj=daily_radiation_mj,
            hourly_temperature_c=hourly_temperature_c,
            hourly_collector_wm2=hourly_collector_wm2,
            hwb_kwh_m2=hwb_kwh_m2,
            solar_thermal_area_m2=solar_thermal_area_m2,
            solar_thermal_tilt_deg=solar_thermal_tilt_deg,
            solar_thermal_azimuth_deg=solar_thermal_azimuth_deg,
            building_mass=building_mass,
            house_tolerance_c=house_tolerance_c,
            house_heat_loss_kw_per_k=house_heat_loss_kw_per_k,
            gross_floor_area_m2=gross_floor_area_m2,
            internal_gains=internal_gains,
            solar_gains=solar_gains,
            hourly_solar_gain_kw=hourly_solar_gain_kw,
            heat_pump_cop=heat_pump_cop,
        )
        if heat_electric:
            return result.daily_electric_kwh, False
        return result.daily_fuel_kwh, True

    # Fallback without Wohnfläche: legacy open-loop HDD path (no house RC).
    hdd = _daily_electric_kwh_hdd(
        living_area_m2=living_area_m2,
        building_class=building_class,
        heat_efficiency=heat_efficiency,
        persons=persons,
        latitude=latitude,
        longitude=longitude,
        target_temp_c=target_temp_c,
        heating_limit_c=heating_limit_c,
        daily_temps=daily_temps,
        daily_radiation_mj=daily_radiation_mj,
        hourly_temperature_c=hourly_temperature_c,
        hourly_collector_wm2=hourly_collector_wm2,
        hwb_kwh_m2=hwb_kwh_m2,
        solar_thermal_area_m2=solar_thermal_area_m2,
        solar_thermal_tilt_deg=solar_thermal_tilt_deg,
        solar_thermal_azimuth_deg=solar_thermal_azimuth_deg,
    )
    return hdd, not heat_electric


def _daily_electric_kwh_hdd(
    *,
    living_area_m2: float,
    building_class: int,
    heat_efficiency: float,
    persons: int,
    latitude: float,
    longitude: float,
    target_temp_c: float,
    heating_limit_c: float,
    daily_temps: list[float] | None,
    daily_radiation_mj: list[float] | None,
    hourly_temperature_c: pd.Series | None,
    hourly_collector_wm2: pd.Series | None,
    hwb_kwh_m2: float | None,
    solar_thermal_area_m2: float,
    solar_thermal_tilt_deg: float,
    solar_thermal_azimuth_deg: float,
) -> list[float]:
    """Legacy open-loop HDD path of ``_daily_input_kwh`` (no house RC)."""
    area_m2 = float(solar_thermal_area_m2)
    daily_temps, daily_radiation_mj, calendar_dates = _resolve_climate_series(
        latitude=latitude,
        longitude=longitude,
        daily_temps=daily_temps,
        daily_radiation_mj=daily_radiation_mj,
        solar_thermal_area_m2=area_m2,
        hourly_temperature_c=hourly_temperature_c,
        hourly_collector_wm2=hourly_collector_wm2,
    )
    solar_by_date: dict[date, float] | None = None
    if area_m2 > 0.0 and hourly_collector_wm2 is not None:
        solar_by_date = _daily_solar_kwh_by_date_from_hourly_wm2(
            hourly_collector_wm2,
            area_m2,
        )
    annual_heat = living_area_m2 * specific_heating_kwh_m2(
        building_class,
        hwb_kwh_m2=hwb_kwh_m2,
    )
    factors = daily_heating_factors(daily_temps, target_temp_c, heating_limit_c)
    ww_day = warm_water_kwh_week(persons) / 7.0
    jaz = float(heat_efficiency)
    daily: list[float] = []
    for day_idx, factor in enumerate(factors):
        heat_day = annual_heat * factor
        solar_day = 0.0
        if solar_by_date is not None and calendar_dates is not None:
            if day_idx < len(calendar_dates):
                solar_day = solar_by_date.get(calendar_dates[day_idx], 0.0)
        elif area_m2 > 0.0 and daily_radiation_mj:
            solar_day = daily_solar_thermal_kwh(
                daily_radiation_mj,
                day_idx,
                area_m2,
                latitude,
                float(solar_thermal_tilt_deg),
                float(solar_thermal_azimuth_deg),
            )
        daily.append(
            round(_net_electric_kwh(heat_day, ww_day, solar_day, jaz), 3)
        )
    return daily


def weekly_electric_kwh(
    *,
    living_area_m2: float,
    building_class: int,
    heat_efficiency: float,
    heat_electric: bool = True,
    persons: int,
    latitude: float,
    longitude: float,
    target_temp_c: float,
    heating_limit_c: float,
    daily_temps: list[float] | None = None,
    daily_radiation_mj: list[float] | None = None,
    hourly_temperature_c: pd.Series | None = None,
    hourly_collector_wm2: pd.Series | None = None,
    hwb_kwh_m2: float | None = None,
    solar_thermal_area_m2: float = 0.0,
    solar_thermal_tilt_deg: float = 18.0,
    solar_thermal_azimuth_deg: float = 0.0,
    heat_storage: dict | None = None,
    hp_electric_kw: float = 3.0,
    building_mass: str | None = None,
    house_tolerance_c: float | None = None,
    house_heat_loss_kw_per_k: float | None = None,
    gross_floor_area_m2: float | None = None,
    internal_gains: dict | None = None,
    solar_gains: dict | None = None,
    hourly_solar_gain_kw: pd.Series | None = None,
    heat_pump_cop: dict | None = None,
) -> list[float]:
    """Elektrischer WP-Bedarf pro Kalenderwoche (kWh)."""
    daily = daily_electric_kwh(
        living_area_m2=living_area_m2,
        building_class=building_class,
        heat_efficiency=heat_efficiency,
        heat_electric=heat_electric,
        persons=persons,
        latitude=latitude,
        longitude=longitude,
        target_temp_c=target_temp_c,
        heating_limit_c=heating_limit_c,
        daily_temps=daily_temps,
        daily_radiation_mj=daily_radiation_mj,
        hourly_temperature_c=hourly_temperature_c,
        hourly_collector_wm2=hourly_collector_wm2,
        hwb_kwh_m2=hwb_kwh_m2,
        solar_thermal_area_m2=solar_thermal_area_m2,
        solar_thermal_tilt_deg=solar_thermal_tilt_deg,
        solar_thermal_azimuth_deg=solar_thermal_azimuth_deg,
        heat_storage=heat_storage,
        hp_electric_kw=hp_electric_kw,
        building_mass=building_mass,
        house_tolerance_c=house_tolerance_c,
        house_heat_loss_kw_per_k=house_heat_loss_kw_per_k,
        gross_floor_area_m2=gross_floor_area_m2,
        internal_gains=internal_gains,
        solar_gains=solar_gains,
        hourly_solar_gain_kw=hourly_solar_gain_kw,
        heat_pump_cop=heat_pump_cop,
    )
    return weekly_sums_from_daily(daily)


def _thermal_hwb_value(thermal: dict) -> float | None:
    hwb = thermal.get("hwb_kwh_m2")
    return float(hwb) if hwb not in (None, "") else None


def heating_params_from_thermal(thermal: dict) -> dict:
    """Gemeinsame Parameter für estimate_annual_kwh / weekly_electric_kwh."""
    from house_config.heat_source import heat_source_efficiency, heat_source_is_electric
    from optimizer.thermal_coupled import normalize_heat_storage
    from optimizer.thermal_house import (
        DEFAULT_HOUSE_TOLERANCE_C,
        normalize_building_mass,
    )

    params = {
        "living_area_m2": float(thermal.get("living_area_m2", 0.0)),
        "building_class": int(thermal.get("building_class", 3)),
        "heat_efficiency": heat_source_efficiency(thermal["heat_source"]),
        "heat_electric": heat_source_is_electric(thermal["heat_source"]),
        "persons": int(thermal.get("persons", 2)),
        "latitude": float(thermal.get("latitude", 48.0)),
        "longitude": float(thermal.get("longitude", 10.0)),
        "target_temp_c": float(thermal.get("target_temp_c", 21.5)),
        "heating_limit_c": float(thermal.get("heating_limit_c", 15.0)),
        "hwb_kwh_m2": _thermal_hwb_value(thermal),
        "solar_thermal_area_m2": float(thermal.get("solar_thermal_area_m2", 0.0) or 0.0),
        "solar_thermal_tilt_deg": float(thermal.get("solar_thermal_tilt_deg", 18.0)),
        "solar_thermal_azimuth_deg": float(thermal.get("solar_thermal_azimuth_deg", 0.0)),
        "building_mass": normalize_building_mass(thermal.get("building_mass")),
        "house_tolerance_c": float(
            thermal.get("house_tolerance_c", DEFAULT_HOUSE_TOLERANCE_C)
            or DEFAULT_HOUSE_TOLERANCE_C
        ),
    }
    h_override = thermal.get("house_heat_loss_kw_per_k")
    if h_override not in (None, "") and float(h_override) > 0.0:
        params["house_heat_loss_kw_per_k"] = float(h_override)
    gross = thermal.get("gross_floor_area_m2")
    if gross not in (None, "") and float(gross) > 0.0:
        params["gross_floor_area_m2"] = float(gross)
    if thermal.get("internal_gains"):
        params["internal_gains"] = thermal["internal_gains"]
    if thermal.get("solar_gains"):
        params["solar_gains"] = thermal["solar_gains"]
    storage = normalize_heat_storage(thermal.get("heat_storage"))
    if storage is not None:
        params["heat_storage"] = storage
    hp_raw = thermal.get("nominal_power_kw")
    if hp_raw not in (None, ""):
        params["hp_electric_kw"] = float(hp_raw)
    from optimizer.heat_pump_default_cop import heat_pump_cop_spec

    # SUSI P7: a heat pump's COP follows the outdoor and flow temperature hour by hour.
    cop_spec = heat_pump_cop_spec(thermal)
    if cop_spec is not None:
        params["heat_pump_cop"] = cop_spec
    return params


def estimate_annual_kwh(
    *,
    living_area_m2: float,
    building_class: int,
    heat_efficiency: float,
    heat_electric: bool = True,
    persons: int,
    latitude: float,
    longitude: float,
    target_temp_c: float = 21.5,
    heating_limit_c: float = 15.0,
    hwb_kwh_m2: float | None = None,
    solar_thermal_area_m2: float = 0.0,
    solar_thermal_tilt_deg: float = 18.0,
    solar_thermal_azimuth_deg: float = 0.0,
    heat_storage: dict | None = None,
    hp_electric_kw: float = 3.0,
    building_mass: str | None = None,
    house_tolerance_c: float | None = None,
    house_heat_loss_kw_per_k: float | None = None,
    gross_floor_area_m2: float | None = None,
    internal_gains: dict | None = None,
    solar_gains: dict | None = None,
    hourly_solar_gain_kw: pd.Series | None = None,
    heat_pump_cop: dict | None = None,
) -> float:
    if living_area_m2 <= 0:
        return 0.0
    weekly = weekly_electric_kwh(
        living_area_m2=living_area_m2,
        building_class=building_class,
        heat_efficiency=heat_efficiency,
        heat_electric=heat_electric,
        persons=persons,
        latitude=latitude,
        longitude=longitude,
        target_temp_c=target_temp_c,
        heating_limit_c=heating_limit_c,
        hwb_kwh_m2=hwb_kwh_m2,
        solar_thermal_area_m2=solar_thermal_area_m2,
        solar_thermal_tilt_deg=solar_thermal_tilt_deg,
        solar_thermal_azimuth_deg=solar_thermal_azimuth_deg,
        heat_storage=heat_storage,
        hp_electric_kw=hp_electric_kw,
        building_mass=building_mass,
        house_tolerance_c=house_tolerance_c,
        house_heat_loss_kw_per_k=house_heat_loss_kw_per_k,
        gross_floor_area_m2=gross_floor_area_m2,
        internal_gains=internal_gains,
        solar_gains=solar_gains,
        hourly_solar_gain_kw=hourly_solar_gain_kw,
        heat_pump_cop=heat_pump_cop,
    )
    return round(sum(weekly), 3)
















