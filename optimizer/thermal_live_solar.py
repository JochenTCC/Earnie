"""Live collector solar heat input for the store plan."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from optimizer.thermal_live_ref import live
from runtime_store.planning_clock import planning_now

# Same logger name as before the split (callers/tests filter on it).
logger = logging.getLogger("optimizer.thermal_live_store")

SOLAR_SOURCE_NONE = "none"


SOLAR_SOURCE_FORECAST = "open_meteo"


SOLAR_SOURCE_ARCHIVE_FALLBACK = "fallback_archive_year"


# Glazed flat-plate collector; internal doc ``heat-control-sg-ready`` § 8.10.
COLLECTOR_ETA0 = 0.78
COLLECTOR_LOSS_A1_W_M2K = 3.2
COLLECTOR_LOSS_A2_W_M2K2 = 0.015
COLLECTOR_OVER_STORE_K = 5.0

# °C, collector-heated hot water without a modelled store
HOT_WATER_STORE_LOW_C = 40.0


def collector_heat_kw(
    irradiance_wm2: float | None, area_m2: float, *, store_low_c: float, ambient_c: float
) -> float:
    """Collector heat [kW_th] into a store whose lower part has ``store_low_c`` [°C]."""
    if irradiance_wm2 is None or area_m2 <= 0.0:
        return 0.0
    over_air_k = max(0.0, float(store_low_c) + COLLECTOR_OVER_STORE_K - float(ambient_c))
    loss = COLLECTOR_LOSS_A1_W_M2K * over_air_k + COLLECTOR_LOSS_A2_W_M2K2 * over_air_k**2
    return max(0.0, COLLECTOR_ETA0 * float(irradiance_wm2) - loss) * float(area_m2) / 1000.0


@dataclass(frozen=True)
class LiveCollector:
    """Collector area [m²] and tilted irradiance [W/m²], one value per hour."""

    area_m2: float
    irradiance_wm2: list[float]

    def heat_kw(self, hour: int, *, store_low_c: float, ambient_c: float) -> float:
        """Collector heat [kW_th] of one hour."""
        return collector_heat_kw(
            self.irradiance_wm2[hour], self.area_m2, store_low_c=store_low_c, ambient_c=ambient_c
        )


def collector_area_m2(thermal: dict) -> float:
    """Collector area [m²]; 0 = no collector."""
    return float(thermal.get("solar_thermal_area_m2", 0.0) or 0.0)


def resolve_live_collector_wm2(
    thermal: dict,
    house_profile: dict | None,
    horizon: int,
    *,
    start: datetime | None = None,
) -> tuple[list[float], str]:
    """Hourly irradiance on the collector [W/m²] for Live, plus source."""
    if horizon < 1:
        raise ValueError("horizon muss mindestens 1 sein")
    if collector_area_m2(thermal) <= 0.0:
        return [0.0] * horizon, SOLAR_SOURCE_NONE
    from data.modeled_climate import collector_surface_from_thermal
    from data.outdoor_forecast import (
        IrradianceNotRecorded,
        RecordedIrradianceMissing,
        get_hourly_tilted_irradiance_forecast_wm2,
    )
    from data.solar_horizon import horizon_from_profile

    profile = _profile_with_geo(house_profile)
    surface = collector_surface_from_thermal(thermal, profile)
    start_dt = (start or planning_now()).replace(minute=0, second=0, microsecond=0)
    try:
        wm2 = get_hourly_tilted_irradiance_forecast_wm2(
            horizon=horizon,
            tilt_deg=surface.tilt_deg,
            azimuth_deg=surface.azimuth_deg,
            latitude=float(profile["latitude"]),
            longitude=float(profile["longitude"]),
            start=start_dt,
            shading=horizon_from_profile(profile),
        )
    except RecordedIrradianceMissing:
        raise
    except IrradianceNotRecorded:
        logger.info(
            "Replay ohne aufgezeichnete Kollektor-Einstrahlung – Vorjahreswerte "
            "(Open-Meteo-Archiv) für den Speicherplan."
        )
        return (
            live._archive_year_collector_wm2(profile, surface, start_dt, horizon),
            SOLAR_SOURCE_ARCHIVE_FALLBACK,
        )
    except Exception as exc:
        logger.warning(
            "Kollektor-Einstrahlungsprognose fehlgeschlagen (%s) – nutze Vorjahreswerte "
            "(Open-Meteo-Archiv) für den Speicherplan.",
            exc,
        )
        return (
            live._archive_year_collector_wm2(profile, surface, start_dt, horizon),
            SOLAR_SOURCE_ARCHIVE_FALLBACK,
        )
    return [float(value) for value in wm2], SOLAR_SOURCE_FORECAST


def _profile_with_geo(house_profile: dict | None) -> dict:
    profile = dict(house_profile) if isinstance(house_profile, dict) else {}
    if "latitude" not in profile or "longitude" not in profile:
        import config as _cfg

        if getattr(_cfg, "CONFIG", None) is None:
            raise ValueError(
                "solar_thermal_area_m2 > 0 requires house_profile latitude/longitude "
                "or a loaded CONFIG for Live collector irradiance"
            )
        profile.setdefault("latitude", float(_cfg.get("LATITUDE", cast=float)))
        profile.setdefault("longitude", float(_cfg.get("LONGITUDE", cast=float)))
    return profile


def _archive_year_collector_wm2(
    profile: dict,
    surface,
    start_dt: datetime,
    horizon: int,
) -> list[float]:
    from data.modeled_climate import ModeledClimateContext
    from data.open_meteo_solar_archive import last_full_archive_year

    climate = ModeledClimateContext.for_house_profile(profile, kwp=0.0)
    archive_year = last_full_archive_year()
    bundle = climate._bundle_for_calendar_year(archive_year)
    from data.open_meteo_climate_series import local_wall_clock_slot

    values: list[float] = []
    for offset in range(horizon):
        slot = local_wall_clock_slot(start_dt + timedelta(hours=offset), climate.timezone)
        try:
            archive_slot = slot.replace(year=archive_year)
        except ValueError:
            archive_slot = slot.replace(year=archive_year, day=28)
        values.append(float(bundle._irradiance_wm2_at(surface, archive_slot) or 0.0))
    return values
