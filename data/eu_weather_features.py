"""EU weather features: capacity-weighted wind and radiation from an Open-Meteo grid."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pandas as pd

from data import opendata_session
from data.eu_market_time import _dedupe_hourly_mean, month_ranges, normalize_hour_slot, planning_timezone
from opendata import open_meteo

EU_WEATHER_VARS = ("wind_speed_10m", "shortwave_radiation")


@dataclass(frozen=True)
class WeatherGridPoint:
    """Kapazitätsnaher Gitterpunkt für EU-Wetter-Mittelung."""

    name: str
    latitude: float
    longitude: float
    wind_weight: float
    solar_weight: float


WEATHER_GRID: tuple[WeatherGridPoint, ...] = (
    WeatherGridPoint("de", 51.0, 10.5, 0.30, 0.28),
    WeatherGridPoint("fr", 46.5, 2.5, 0.10, 0.12),
    WeatherGridPoint("es", 40.0, -3.5, 0.08, 0.15),
    WeatherGridPoint("it", 42.5, 12.5, 0.05, 0.10),
    WeatherGridPoint("nl", 52.2, 5.5, 0.12, 0.05),
    WeatherGridPoint("pl", 52.0, 19.5, 0.08, 0.06),
    WeatherGridPoint("at", 47.5, 14.0, 0.02, 0.04),
    WeatherGridPoint("be", 50.5, 4.5, 0.03, 0.03),
    WeatherGridPoint("dk", 56.0, 10.0, 0.10, 0.02),
    WeatherGridPoint("se", 62.0, 15.0, 0.08, 0.03),
    WeatherGridPoint("cz", 49.8, 15.5, 0.02, 0.04),
    WeatherGridPoint("pt", 39.5, -8.0, 0.02, 0.08),
)


def _fetch_open_meteo_archive_month(
    point: WeatherGridPoint,
    start: date,
    end: date,
) -> pd.DataFrame:
    # One UTC day earlier: the first local hours of ``start`` belong to the previous UTC day.
    payload = open_meteo.archive(
        opendata_session.session(),
        latitude=point.latitude,
        longitude=point.longitude,
        start_date=start - timedelta(days=1),
        end_date=end - timedelta(days=1),
        hourly=EU_WEATHER_VARS,
        cached=True,
    )
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    wind = hourly.get("wind_speed_10m") or []
    radiation = hourly.get("shortwave_radiation") or []
    if not times or len(times) != len(wind) or len(times) != len(radiation):
        raise ValueError(f"Open-Meteo unvollständig für {point.name}.")
    tz = planning_timezone()
    index = pd.DatetimeIndex(
        [
            normalize_hour_slot(datetime.fromisoformat(str(ts)).replace(tzinfo=timezone.utc).astimezone(tz))
            for ts in times
        ]
    )
    frame = pd.DataFrame(
        {
            "wind_speed_kmh": wind,
            "shortwave_radiation_wm2": radiation,
        },
        index=index,
    )
    first = datetime.combine(start, datetime.min.time(), tzinfo=tz)
    stop = datetime.combine(end, datetime.min.time(), tzinfo=tz)
    return frame.loc[(frame.index >= first) & (frame.index < stop)]


def _weighted_eu_weather_from_points(
    point_frames: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """Capacity-weighted EU mean of the grid points, per hour over the points with a value.

    An hour without any value for a column is left out: the caller treats it as missing.
    """
    columns = (
        ("wind_speed_kmh", "wind_weight", "eu_wind_speed_kmh"),
        ("shortwave_radiation_wm2", "solar_weight", "eu_shortwave_radiation_wm2"),
    )
    values: dict[str, dict[str, pd.Series]] = {source: {} for source, _w, _eu in columns}
    for point in WEATHER_GRID:
        point_frame = point_frames.get(point.name)
        if point_frame is None or point_frame.empty:
            raise ValueError(f"EU-Wetterdaten fehlen für Gitterpunkt {point.name}.")
        point_frame = _dedupe_hourly_mean(point_frame)
        for source, _weight, _eu in columns:
            values[source][point.name] = point_frame[source]
    result: dict[str, pd.Series] = {}
    for source, weight, eu_name in columns:
        frame = pd.DataFrame(values[source]).astype(float)
        weights = pd.Series({p.name: float(getattr(p, weight)) for p in WEATHER_GRID})
        present = frame.notna().mul(weights, axis=1).sum(axis=1)
        result[eu_name] = frame.mul(weights, axis=1).sum(axis=1) / present.where(present > 0.0)
    return pd.DataFrame(result).dropna().sort_index()


def fetch_eu_weather_hourly(start: date, end: date) -> pd.DataFrame:
    """Kapazitätsgewichteter EU-Mittelwert Wind und Einstrahlung (Archiv)."""
    point_frames: dict[str, pd.DataFrame] = {}
    for point in WEATHER_GRID:
        frames: list[pd.DataFrame] = []
        for chunk_start, chunk_end in month_ranges(start, end):
            frames.append(_fetch_open_meteo_archive_month(point, chunk_start, chunk_end))
        point_frames[point.name] = pd.concat(frames)
    result = _weighted_eu_weather_from_points(point_frames)
    mask = (result.index.date >= start) & (result.index.date < end)
    return result.loc[mask].sort_index()


def _hourly_frame_from_open_meteo_payload(payload: dict[str, Any]) -> pd.DataFrame:
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    wind = hourly.get("wind_speed_10m") or []
    radiation = hourly.get("shortwave_radiation") or []
    if not times or len(times) != len(wind) or len(times) != len(radiation):
        raise ValueError("Open-Meteo Forecast unvollständig.")
    tz = planning_timezone()
    index = pd.DatetimeIndex(
        [
            normalize_hour_slot(datetime.fromisoformat(str(ts)).replace(tzinfo=timezone.utc).astimezone(tz))
            for ts in times
        ]
    )
    return pd.DataFrame(
        {
            "wind_speed_kmh": wind,
            "shortwave_radiation_wm2": radiation,
        },
        index=index,
    )


def _fetch_open_meteo_forecast_point(
    point: WeatherGridPoint,
    *,
    forecast_days: int,
) -> pd.DataFrame:
    payload = open_meteo.forecast(
        opendata_session.session(),
        latitude=point.latitude,
        longitude=point.longitude,
        forecast_days=forecast_days,
        hourly=EU_WEATHER_VARS,
    )
    try:
        return _hourly_frame_from_open_meteo_payload(payload)
    except ValueError as exc:
        raise ValueError(f"{exc} ({point.name})") from exc


def _fetch_open_meteo_forecast_grid(*, forecast_days: int) -> dict[str, pd.DataFrame]:
    """One multi-location Open-Meteo call for the full EU weather grid."""
    payload = open_meteo.forecast(
        opendata_session.session(),
        latitude=[p.latitude for p in WEATHER_GRID],
        longitude=[p.longitude for p in WEATHER_GRID],
        forecast_days=forecast_days,
        hourly=EU_WEATHER_VARS,
    )
    locations = payload if isinstance(payload, list) else [payload]
    if len(locations) != len(WEATHER_GRID):
        raise ValueError(
            f"Open-Meteo Forecast: erwartet {len(WEATHER_GRID)} Standorte, "
            f"erhalten {len(locations)}."
        )
    return {
        point.name: _hourly_frame_from_open_meteo_payload(loc)
        for point, loc in zip(WEATHER_GRID, locations, strict=True)
    }
