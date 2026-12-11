"""Synthetische Verbrauchsprofile aus Hausprofilen für Backtesting."""
from __future__ import annotations

import calendar
import os
from collections.abc import Callable
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING

from data.heating_need import (
    daily_electric_kwh,
    heating_params_from_thermal,
    hourly_heat_pump_cop,
    thermal_daily_pwm_hourly_profile,
)
from data.heating_need_pwm import weekly_flat_hourly_profile_from_daily
from data.open_meteo_solar_archive import last_full_archive_year
from house_config.baseload import consumer_annual_kwh, profile_baseload_kwh
from house_config.consumption_csv import consumer_uses_profile_csv, load_hourly_profile_csv
from house_config.ev_profile import ev_hourly_kw_for_day

MODELED_PROFILE_HOURS_PER_YEAR = 8760


def modeled_profile_ref_start() -> datetime:
    """Jan 1 of the reference archive year — per call, so a long-running daemon
    (and an early-started cycle before New Year) follows the planning year."""
    return datetime(last_full_archive_year(), 1, 1)

if TYPE_CHECKING:
    from data.modeled_climate import ModeledClimateContext


def build_hourly_kw_profile(profile: dict, *, hours: int = 8760) -> list[float]:
    """
    Erzeugt stündliches kW-Profil: Grundlast + Verbraucher-Anteile gleichmäßig verteilt.
    Bei total_profile_csv wird diese Datei bevorzugt.
    """
    csv_path = profile.get("total_profile_csv", "")
    if csv_path:
        series = load_hourly_profile_csv(csv_path)
        values = [kw for _, kw in series]
        if len(values) >= hours:
            return values[:hours]
        pad = values[-1] if values else 0.0
        return values + [pad] * (hours - len(values))

    return build_modeled_hourly_kw_profile(profile, hours=hours)


def _consumer_id(consumer: dict, fallback_index: int) -> str:
    cid = consumer.get("id") or consumer.get("label")
    if cid:
        return str(cid)
    return f"consumer_{fallback_index}"


def _modeled_hour_index(slot_dt: datetime) -> int:
    """Hour of the modeled reference year for the slot's calendar day and hour.

    By calendar date, not hours modulo 8760: a leap reference year would otherwise shift
    every slot of the following year by one day. 29 Feb maps to 28 Feb when the
    reference year has none; the last day of a leap reference year (beyond 8760 h)
    maps to the day before.
    """
    naive = slot_dt.replace(tzinfo=None) if slot_dt.tzinfo else slot_dt
    ref_year = modeled_profile_ref_start().year
    day = naive.day
    if naive.month == 2 and day == 29 and not calendar.isleap(ref_year):
        day = 28
    day_index = (date(ref_year, naive.month, day) - date(ref_year, 1, 1)).days
    day_index = min(day_index, MODELED_PROFILE_HOURS_PER_YEAR // 24 - 1)
    return day_index * 24 + naive.hour


def _parse_profile_timestamp(ts_raw: str) -> datetime:
    return datetime.fromisoformat(ts_raw.replace(" ", "T", 1)[:19])


def _timestamp_hour_key(slot_dt: datetime) -> str:
    naive = slot_dt.replace(tzinfo=None) if slot_dt.tzinfo else slot_dt
    naive = naive.replace(minute=0, second=0, microsecond=0)
    return naive.strftime("%Y-%m-%d %H:%M:%S")


@lru_cache(maxsize=32)
def _csv_kw_lookup_cached(path: str, _mtime_ns: int, _size: int) -> dict[str, float]:
    return {ts: float(kw) for ts, kw in load_hourly_profile_csv(path)}


def _csv_kw_lookup(path: str) -> dict[str, float]:
    """Hour → kW of a profile CSV; re-read when the file changes.

    Imports overwrite fixed paths, so the path alone is no cache key: mtime and size
    are part of it. The path is resolved like ``load_hourly_profile_csv`` does
    (``config/…`` prefixes); a missing file raises there with its own message.
    """
    from runtime_store.persist_paths import resolve_config_prefixed_path

    resolved = resolve_config_prefixed_path(path)
    if not os.path.isfile(resolved):
        return _csv_kw_lookup_cached(path, -1, -1)  # raises FileNotFoundError
    stat = os.stat(resolved)
    return _csv_kw_lookup_cached(path, stat.st_mtime_ns, stat.st_size)


def csv_kw_at_datetime(path: str, slot_dt: datetime) -> float:
    """kW from a historical CSV at the calendar hour (0 if missing)."""
    return float(_csv_kw_lookup(path).get(_timestamp_hour_key(slot_dt), 0.0))


def csv_kw_at_datetime_or_none(path: str, slot_dt: datetime) -> float | None:
    """kW from a historical CSV at the calendar hour; None for hours the CSV lacks."""
    value = _csv_kw_lookup(path).get(_timestamp_hour_key(slot_dt))
    return None if value is None else float(value)


def _day_schedule_kw(
    day_hourly_kw: Callable[[dict, date], list[float]],
    consumer: dict,
    slot_dt: datetime,
) -> float:
    """kW at the local wall-clock hour of *slot_dt* from a per-day hourly profile."""
    naive = slot_dt.replace(tzinfo=None) if slot_dt.tzinfo else slot_dt
    day_hourly = day_hourly_kw(consumer, naive.date())
    return float(day_hourly[naive.hour])


def modeled_consumer_kw_at_datetime(
    consumer: dict,
    slot_dt: datetime,
    *,
    climate: ModeledClimateContext | None = None,
) -> float:
    """kW für einen Verbraucher zum Kalenderzeitpunkt (wie Backtesting-Overlay)."""
    # CSV wins over climate/synthetic models when use_profile_csv is set.
    if consumer_uses_profile_csv(consumer):
        return csv_kw_at_datetime(consumer["profile_csv"], slot_dt)
    if climate is not None and consumer.get("type") == "thermal_annual":
        return climate.thermal_consumer_kw_at(consumer, slot_dt)
    if climate is not None and consumer.get("type") == "thermal_rc":
        return climate.thermal_rc_consumer_kw_at(consumer, slot_dt)
    if consumer.get("type") == "ev":
        return _day_schedule_kw(ev_hourly_kw_for_day, consumer, slot_dt)
    if consumer.get("type") == "thermal_annual":
        profile = _modeled_consumer_hourly_kw(
            consumer,
            hours=MODELED_PROFILE_HOURS_PER_YEAR,
        )
        return float(profile[_modeled_hour_index(slot_dt)])
    if consumer.get("type") == "thermal_rc":
        profile = _modeled_consumer_hourly_kw(
            consumer,
            hours=MODELED_PROFILE_HOURS_PER_YEAR,
        )
        hour_index = _modeled_hour_index(slot_dt)
        return float(profile[hour_index]) if hour_index < len(profile) else 0.0
    if consumer.get("type") == "generic" and consumer.get("schedule"):
        from house_config.generic_schedule import generic_hourly_kw_for_day

        return _day_schedule_kw(generic_hourly_kw_for_day, consumer, slot_dt)
    consumer_kwh = consumer_annual_kwh(consumer)
    return consumer_kwh / MODELED_PROFILE_HOURS_PER_YEAR


def modeled_consumer_kw_for_slots(
    consumer: dict,
    slot_datetimes: list[datetime],
    *,
    climate: ModeledClimateContext | None = None,
) -> list[float]:
    """kW per slot like ``modeled_consumer_kw_at_datetime``; year models built once."""
    # thermal_* without climate: modeled_consumer_kw_at_datetime rebuilds the
    # full 8760 h year model per slot (~0.1 s each → seconds per MILP solve).
    if (
        climate is None
        and not consumer_uses_profile_csv(consumer)
        and consumer.get("type") in ("thermal_annual", "thermal_rc")
    ):
        year = _modeled_consumer_hourly_kw(
            consumer,
            hours=MODELED_PROFILE_HOURS_PER_YEAR,
        )
        values: list[float] = []
        for slot_dt in slot_datetimes:
            idx = _modeled_hour_index(slot_dt)
            values.append(float(year[idx]) if idx < len(year) else 0.0)
        return values
    return [
        modeled_consumer_kw_at_datetime(consumer, slot_dt, climate=climate)
        for slot_dt in slot_datetimes
    ]


def modeled_heat_pump_cop_for_slots(
    consumer: dict,
    slot_datetimes: list[datetime],
    *,
    climate: ModeledClimateContext | None = None,
) -> list[float] | None:
    """The year model's heat pump COP per slot (SUSI P7), aligned like ``modeled_consumer_kw_for_slots``.

    None where the modeled electricity has no COP by the hour: a measured profile CSV, a
    ``thermal_rc`` consumer, every heat source but a heat pump, the HDD path without living
    area. The caller then converts with the constant efficiency (JAZ).
    """
    if consumer_uses_profile_csv(consumer) or consumer.get("type") != "thermal_annual":
        return None
    if climate is not None:
        values = [climate.heat_pump_cop_at(consumer, slot_dt) for slot_dt in slot_datetimes]
        if any(value is None for value in values):
            return None
        return [float(value) for value in values]
    year = hourly_heat_pump_cop(**_thermal_annual_year_kwargs(consumer))
    if year is None:
        return None
    out: list[float] = []
    for slot_dt in slot_datetimes:
        index = _modeled_hour_index(slot_dt)
        if not 0 <= index < len(year):
            raise ValueError(
                f"Wärmepumpen-COP: Jahresmodell hat {len(year)} Stunden, Stunde {index} fehlt."
            )
        out.append(float(year[index]))
    return out


def _flat_annual_hourly_kw(consumer: dict, *, hours: int) -> list[float]:
    consumer_kwh = consumer_annual_kwh(consumer)
    add_kw = consumer_kwh / max(1, hours)
    return [add_kw] * hours


def _modeled_ev_hourly_kw(consumer: dict, *, hours: int) -> list[float]:
    return _tile_daily_profiles(lambda day: ev_hourly_kw_for_day(consumer, day), hours=hours)


def _tile_daily_profiles(day_profile, *, hours: int) -> list[float]:
    """Hour-of-year series from a per-day 24 h profile (each day computed once)."""
    hourly: list[float] = []
    start_day = modeled_profile_ref_start().date()
    days = (hours + 23) // 24
    for day_offset in range(days):
        hourly.extend(day_profile(start_day + timedelta(days=day_offset)))
    return hourly[:hours]


def _pwm_or_weekly_thermal_profile(
    consumer: dict,
    daily: list[float],
    *,
    hours: int,
) -> list[float]:
    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    if nominal > 0.0:
        return thermal_daily_pwm_hourly_profile(
            daily,
            nominal_power_kw=nominal,
            hours_per_year=hours,
        )
    return weekly_flat_hourly_profile_from_daily(daily, hours_per_year=hours)


def _thermal_annual_daily_from_archive(consumer: dict) -> list[float] | None:
    """Open-Meteo daily WP kWh when lat/lon + Config available; else None."""
    kwargs = _thermal_annual_archive_kwargs(consumer)
    return None if kwargs is None else daily_electric_kwh(**kwargs)


def _thermal_annual_year_kwargs(consumer: dict) -> dict:
    """Year-model keywords of the modeled profile: Open-Meteo archive, else the climate fixture."""
    kwargs = _thermal_annual_archive_kwargs(consumer)
    if kwargs is not None:
        return kwargs
    from house_config.heating_systems import consumer_input_power_kw

    params = heating_params_from_thermal(consumer.get("thermal") or consumer)
    if "hp_electric_kw" not in params:
        params["hp_electric_kw"] = consumer_input_power_kw(consumer)
    return params


def _thermal_annual_archive_kwargs(consumer: dict) -> dict | None:
    """Year-model keywords with the Open-Meteo archive when lat/lon are set; else None."""
    thermal = consumer.get("thermal") or consumer
    lat = thermal.get("latitude")
    lon = thermal.get("longitude")
    if lat is None or lon is None:
        return None
    import config as _cfg

    if getattr(_cfg, "CONFIG", None) is None:
        raise RuntimeError(
            "WP-Wetterprofil vor dem Config-Aufbau angefordert "
            f"(Verbraucher '{consumer.get('id') or consumer.get('label')}')."
        )

    from data.modeled_climate import collector_surface_from_thermal
    from data.open_meteo_solar_archive import (
        build_open_meteo_climate_bundle_for_year,
        last_full_archive_year,
    )

    from house_config.heating_systems import consumer_input_power_kw

    params = heating_params_from_thermal(thermal)
    if "hp_electric_kw" not in params:
        params["hp_electric_kw"] = consumer_input_power_kw(consumer)
    from data.solar_horizon import horizon_from_profile
    from optimizer.house_gains import thermal_bundle_surfaces, thermal_climate_kwargs

    area_m2 = float(params.get("solar_thermal_area_m2", 0.0) or 0.0)
    year = last_full_archive_year()
    timezone = str(thermal.get("timezone_name") or _cfg.get_planning_timezone())
    collector = collector_surface_from_thermal(thermal, {})
    bundle = build_open_meteo_climate_bundle_for_year(
        year,
        lat=float(lat),
        lon=float(lon),
        timezone=timezone,
        surfaces=thermal_bundle_surfaces(thermal, collector if area_m2 > 0.0 else None),
        horizon=horizon_from_profile(thermal),
    )
    return {**params, **thermal_climate_kwargs(bundle, thermal, collector)}


def _modeled_thermal_annual_hourly_kw(consumer: dict, *, hours: int) -> list[float]:
    """Hourly WP profile; prefer Open-Meteo + collector irradiance over fixture."""
    daily = daily_electric_kwh(**_thermal_annual_year_kwargs(consumer))
    profile = _pwm_or_weekly_thermal_profile(consumer, daily, hours=hours)
    if len(profile) >= hours:
        return profile[:hours]
    pad = profile[-1] if profile else 0.0
    return profile + [pad] * (hours - len(profile))


def _modeled_thermal_rc_hourly_kw(consumer: dict, *, hours: int) -> list[float]:
    from house_config.thermal_rc_profile import thermal_rc_hourly_kw_from_ambient

    rc = consumer.get("thermal_rc") or consumer
    lat = rc.get("latitude")
    lon = rc.get("longitude")
    if lat is None or lon is None:
        return _flat_annual_hourly_kw(consumer, hours=hours)
    import config as _cfg

    if getattr(_cfg, "CONFIG", None) is None:
        raise RuntimeError(
            "thermal_rc-Wetterprofil vor dem Config-Aufbau angefordert "
            f"(Verbraucher '{consumer.get('id') or consumer.get('label')}')."
        )
    from data.open_meteo_solar_archive import (
        build_open_meteo_climate_bundle_for_year,
        last_full_archive_year,
    )

    year = last_full_archive_year()
    bundle = build_open_meteo_climate_bundle_for_year(
        year,
        lat=float(lat),
        lon=float(lon),
        timezone=str(rc.get("timezone_name") or _cfg.get_planning_timezone()),
        surfaces=[],
    )
    profile = thermal_rc_hourly_kw_from_ambient(consumer, bundle.temperature_wall_clock())
    if len(profile) >= hours:
        return profile[:hours]
    pad = profile[-1] if profile else 0.0
    return profile + [pad] * (hours - len(profile))


def _modeled_generic_schedule_hourly_kw(consumer: dict, *, hours: int) -> list[float]:
    from house_config.generic_schedule import generic_hourly_kw_for_day

    return _tile_daily_profiles(
        lambda day: generic_hourly_kw_for_day(consumer, day), hours=hours
    )


def _modeled_consumer_hourly_kw(consumer: dict, *, hours: int) -> list[float]:
    if consumer_uses_profile_csv(consumer):
        path = consumer["profile_csv"]
        return [
            csv_kw_at_datetime(path, modeled_profile_ref_start() + timedelta(hours=i))
            for i in range(hours)
        ]
    if consumer.get("type") == "ev":
        return _modeled_ev_hourly_kw(consumer, hours=hours)
    if consumer.get("type") == "thermal_annual":
        return _modeled_thermal_annual_hourly_kw(consumer, hours=hours)
    if consumer.get("type") == "thermal_rc":
        return _modeled_thermal_rc_hourly_kw(consumer, hours=hours)
    if consumer.get("type") == "generic" and consumer.get("schedule"):
        return _modeled_generic_schedule_hourly_kw(consumer, hours=hours)
    return _flat_annual_hourly_kw(consumer, hours=hours)


def build_modeled_hourly_kw_by_consumer(
    profile: dict,
    *,
    hours: int = 8760,
) -> dict[str, list[float]]:
    """Stündliche kW je Verbraucher; Key ``baseload`` für Grundlast."""
    csv_path = str(profile.get("total_profile_csv", "") or "").strip()
    if csv_path:
        return _by_consumer_aligned_to_total_csv(profile, csv_path, hours=hours)
    result: dict[str, list[float]] = {}
    for index, consumer in enumerate(profile.get("consumers", [])):
        result[_consumer_id(consumer, index)] = _modeled_consumer_hourly_kw(
            consumer,
            hours=hours,
        )
    from optimizer.house_cooling import cooling_modeled_hourly_kw

    # Air conditioning: own series ``<heating id>_cooling`` (never in the heating's kW).
    result.update(cooling_modeled_hourly_kw(profile, hours=hours))
    baseload_kwh = profile_baseload_kwh(profile)
    baseload_kw = baseload_kwh / max(1, hours)
    result["baseload"] = [baseload_kw] * hours
    return result


def _modeled_kw_series_for_timestamps(
    consumer: dict,
    timestamps: list[str],
) -> list[float]:
    """Series aligned to ``timestamps``; expensive year models built once."""
    if consumer_uses_profile_csv(consumer):
        lookup = _csv_kw_lookup(str(consumer["profile_csv"]))
        return [
            float(
                lookup.get(
                    _timestamp_hour_key(_parse_profile_timestamp(ts)),
                    0.0,
                )
            )
            for ts in timestamps
        ]
    return modeled_consumer_kw_for_slots(
        consumer,
        [_parse_profile_timestamp(ts) for ts in timestamps],
    )


def build_modeled_kw_for_timestamps(
    profile: dict,
    timestamps: list[str],
) -> dict[str, list[float]]:
    """Independent model on calendar hours — ignores ``total_profile_csv``.

    Uses metric ``baseload_kwh`` as constant kW (÷ 8760), not meter residual.
    """
    baseload_kwh = profile_baseload_kwh(profile)
    baseload_kw = baseload_kwh / MODELED_PROFILE_HOURS_PER_YEAR
    result: dict[str, list[float]] = {}
    for index, consumer in enumerate(profile.get("consumers", [])):
        cid = _consumer_id(consumer, index)
        result[cid] = _modeled_kw_series_for_timestamps(consumer, timestamps)
    from house_config.house_cooling import cooling_consumer, cooling_id
    from optimizer.house_cooling import cooling_kw_for_slots

    carrier = cooling_consumer(profile)
    if carrier is not None:
        result[cooling_id(carrier)] = cooling_kw_for_slots(
            profile, [_parse_profile_timestamp(ts) for ts in timestamps]
        )
    result["baseload"] = [baseload_kw] * len(timestamps)
    return result


def _by_consumer_aligned_to_total_csv(
    profile: dict,
    csv_path: str,
    *,
    hours: int,
) -> dict[str, list[float]]:
    """Consumer + residual baseload on the total_profile_csv timeline."""
    series = load_hourly_profile_csv(csv_path)
    rows = list(series[:hours])
    if len(rows) < hours:
        pad_ts, pad_kw = rows[-1] if rows else ("1970-01-01 00:00:00", 0.0)
        start = _parse_profile_timestamp(pad_ts)
        while len(rows) < hours:
            start = start + timedelta(hours=1)
            rows.append((start.strftime("%Y-%m-%d %H:%M:%S"), float(pad_kw)))
    timestamps = [ts for ts, _ in rows]
    total = [float(kw) for _, kw in rows]
    result: dict[str, list[float]] = {}
    for index, consumer in enumerate(profile.get("consumers", [])):
        cid = _consumer_id(consumer, index)
        if consumer_uses_profile_csv(consumer):
            lookup = _csv_kw_lookup(consumer["profile_csv"])
            result[cid] = [float(lookup.get(ts, 0.0)) for ts in timestamps]
        else:
            result[cid] = [
                modeled_consumer_kw_at_datetime(
                    consumer, _parse_profile_timestamp(ts)
                )
                for ts in timestamps
            ]
    from house_config.house_cooling import cooling_consumer, cooling_id
    from optimizer.house_cooling import cooling_kw_for_slots

    carrier = cooling_consumer(profile)
    if carrier is not None:
        result[cooling_id(carrier)] = cooling_kw_for_slots(
            profile, [_parse_profile_timestamp(ts) for ts in timestamps]
        )
    result["baseload"] = _residual_baseload_from_aligned(
        csv_path,
        profile,
        _reference_series_for_residual(profile, result, timestamps),
        total=total,
    )
    return result


def _reference_series_for_residual(
    profile: dict, series: dict[str, list[float]], timestamps: list[str]
) -> dict[str, list[float]]:
    """Consumer series the residual subtracts: those of the reference heating systems.

    A scenario heating variant (``baseload_reference_consumers``) swaps only the heat load;
    the baseload stays the residual of the installed system.
    """
    from house_config.heating_systems import BASELOAD_REFERENCE_CONSUMERS_KEY

    out = dict(series)
    reference = profile.get(BASELOAD_REFERENCE_CONSUMERS_KEY)
    if reference is None:
        return out
    for index, consumer in enumerate(reference):
        cid = _consumer_id(consumer, index)
        if consumer_uses_profile_csv(consumer):
            lookup = _csv_kw_lookup(consumer["profile_csv"])
            out[cid] = [float(lookup.get(ts, 0.0)) for ts in timestamps]
        else:
            out[cid] = [
                modeled_consumer_kw_at_datetime(consumer, _parse_profile_timestamp(ts))
                for ts in timestamps
            ]
    return out


def _residual_baseload_from_aligned(
    csv_path: str,
    profile: dict,
    consumer_series: dict[str, list[float]],
    *,
    total: list[float],
) -> list[float]:
    """total − Σ(all stacked consumers); clip at 0 with warning count.

    Subtract every consumer series shown alongside baseload (CSV-instrumented
    and synthetic). Otherwise residual still contains non-CSV loads that are
    also stacked separately → double-counted energy / inflated Basislast.
    """
    import logging

    hours = len(total)
    subtract_ids = {
        cid
        for cid in consumer_series
        if cid != "baseload"
    }
    baseload: list[float] = []
    clipped = 0
    for hour in range(hours):
        flex_sum = sum(
            float(consumer_series[cid][hour])
            for cid in subtract_ids
            if cid in consumer_series and hour < len(consumer_series[cid])
        )
        residual = float(total[hour]) - flex_sum
        if residual < 0.0:
            clipped += 1
            residual = 0.0
        baseload.append(residual)
    if clipped:
        logging.getLogger(__name__).warning(
            "total_profile_csv residual clipped to 0 in %s of %s hours (%s).",
            clipped,
            hours,
            csv_path,
        )
    return baseload


def build_modeled_hourly_kw_profile(profile: dict, *, hours: int = 8760) -> list[float]:
    """Modelliertes Profil aus Verbrauchern — ignoriert total_profile_csv."""
    by_consumer = build_modeled_hourly_kw_by_consumer(profile, hours=hours)
    hourly = [0.0] * hours
    for series in by_consumer.values():
        hourly = [a + b for a, b in zip(hourly, series)]
    return hourly
