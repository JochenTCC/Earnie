"""Stündliche Wetterprognose des Standorts (Open-Meteo): Außentemperatur und Einstrahlung.

One request per site carries the air temperature and the irradiance components; the irradiance
of every surface is computed from it (:mod:`data.tilted_irradiance`).
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone as _timezone
from typing import Callable, Iterator, Optional
from zoneinfo import ZoneInfo

import config
from data import opendata_session
from data.tilted_irradiance import tilted_irradiance_wm2
from opendata import open_meteo
from opendata.http import requests_transport
from opendata.open_meteo import utc_forecast_params  # noqa: F401  (re-export, used by eu_market_features)
from runtime_store.cycle_duration_stats import (
    EVENT_WEATHER_FETCH,
    record_event as record_cycle_event,
)
from runtime_store.planning_clock import cache_entry_fresh, planning_now

logger = logging.getLogger(__name__)

_UTC = _timezone.utc

HOURLY_TEMP_VAR = "temperature_2m"
HOURLY_GHI_VAR = "shortwave_radiation"
HOURLY_DNI_VAR = "direct_normal_irradiance"
HOURLY_DIFFUSE_VAR = "diffuse_radiation"
SITE_HOURLY_VARS = (HOURLY_TEMP_VAR, HOURLY_GHI_VAR, HOURLY_DNI_VAR, HOURLY_DIFFUSE_VAR)
# Only for the picture of the sky in the Cockpit: no plan reads it, so a gap never fails a request.
HOURLY_CLOUD_VAR = "cloud_cover"


@dataclass
class SiteWeather:
    """Hourly forecast of one site on UTC stamps, as answered by one request.

    A ``None`` value is an hour Open-Meteo did not fill; reading that hour fails loud.
    """

    latitude: float
    longitude: float
    stamps_utc: list[datetime]
    series: dict[str, list[float | None]]
    # Cloud cover in % per stamp; ``None`` when the answer carried none.
    cloud_cover_pct: list[float | None] | None = None
    # (tilt, azimuth, horizon token) → W/m² per stamp, computed on first use.
    tilted: dict[tuple[int, int, str], list[float | None]] = field(default_factory=dict)

    def tilted_wm2(self, tilt: int, azimuth: int, shading) -> list[float | None]:
        key = (tilt, azimuth, shading.token() if shading is not None else "")
        if key not in self.tilted:
            self.tilted[key] = tilted_irradiance_wm2(
                self.stamps_utc,
                ghi_wm2=self.series[HOURLY_GHI_VAR],
                dni_wm2=self.series[HOURLY_DNI_VAR],
                diffuse_wm2=self.series[HOURLY_DIFFUSE_VAR],
                lat=self.latitude,
                lon=self.longitude,
                tilt_deg=float(tilt),
                azimuth_deg=float(azimuth),
                horizon=shading,
            )
        return self.tilted[key]


@dataclass
class _CachedSite:
    fetched_at: datetime
    forecast_days: int
    weather: SiteWeather
    # Longest span a caller needed from this entry.
    needed_days: int

    @property
    def last_day(self) -> date:
        return self.fetched_at.date() + timedelta(days=self.forecast_days - 1)


# (lat, lon) → the site's latest forecast
_SITE_CACHE: dict[tuple[float, float], _CachedSite] = {}
# Two cycles plus the margin the prefetch looks ahead (start of the next cycle + 2 min). With
# exactly 30 min every prefetch would find the entry expired and fetch once per cycle.
_CACHE_TTL = timedelta(minutes=35)
# Longest series fetched while a cycle is open (recorder). None outside a cycle.
_capture: ContextVar[dict | None] = ContextVar("earnie_outdoor_forecast_capture", default=None)
# Recorded series while replaying. ``_REPLAY_MISSING`` forbids a live fetch.
_serve: ContextVar[dict | None] = ContextVar("earnie_outdoor_forecast_serve", default=None)
_REPLAY_MISSING: dict = {"missing": True}
# Recorded tilted irradiance while replaying (an :class:`_IrradianceReplay`), or
# ``_IRRADIANCE_NOT_RECORDED`` for an entry recorded before the field existed.
# Recording per surface: ``{"hours": {hour iso: W/m²}, "reads": [{"start", "horizon", "ok"}]}``,
# one read per call in call order, so a failed and a successful read of one surface in the
# same cycle replay as they happened.
_irradiance_serve: ContextVar[object | None] = ContextVar(
    "earnie_tilted_irradiance_serve", default=None
)
_IRRADIANCE_NOT_RECORDED: dict = {"not_recorded": True}
# Key of the capture bucket that holds the tilted irradiance read during a cycle.
CAPTURE_TILTED_KEY = "tilted_irradiance"
_capture_token = None


class IrradianceNotRecorded(LookupError):
    """Replay of an entry recorded before ``start_state.tilted_irradiance`` existed.

    Callers take their archive path explicitly; no live fetch is made.
    """


class RecordedIrradianceMissing(ValueError):
    """Replay of an entry that recorded irradiance, but not this surface / hour: fail loud."""


class IrradianceFetchFailedWhenRecorded(IrradianceNotRecorded):
    """Replay of a cycle whose live read of this surface failed: the cycle took the archive
    path, so the replay takes it too (callers catch :class:`IrradianceNotRecorded`)."""


_HOURS_KEY = "hours"
_READS_KEY = "reads"
# Air temperature of the same request, recorded when the PV model read it (SUSI P3b).
_TEMPERATURE_KEY = "temperature_c"


class _IrradianceReplay:
    """Recorded surfaces plus the replay's position in each read sequence."""

    def __init__(self, recorded: dict) -> None:
        self.recorded = recorded
        self.next_read: dict[tuple[str, str, int], int] = {}
_OPEN_METEO_MAX_FORECAST_DAYS = 16
_OPEN_METEO_MIN_FORECAST_DAYS = 2
# Fixed span of the site request, so callers with different horizons share it.
_SITE_FORECAST_DAYS = 7


def _required_forecast_days(start: datetime, horizon: int) -> int:
    """Kalendertage für Open-Meteo ab heute, damit start..start+horizon abgedeckt ist."""
    if horizon < 1:
        raise ValueError("horizon muss mindestens 1 sein")
    end = start + timedelta(hours=horizon - 1)
    # Real clock: Open-Meteo counts forecast_days from the request's real today
    # (an early-started cycle before midnight must still ask for enough days).
    today = datetime.now().date()
    days_ahead = (end.date() - today).days + 1
    return max(
        _OPEN_METEO_MIN_FORECAST_DAYS,
        min(_OPEN_METEO_MAX_FORECAST_DAYS, days_ahead),
    )


def _fetch_site_weather(lat: float, lon: float, *, forecast_days: int) -> SiteWeather:
    payload = open_meteo.forecast(
        opendata_session.session(transport=_shadow_transport),
        latitude=lat,
        longitude=lon,
        forecast_days=forecast_days,
        hourly=(*SITE_HOURLY_VARS, HOURLY_CLOUD_VAR),
    )
    return _site_weather_from_payload(payload, lat, lon)


def _site_weather_from_payload(payload, lat: float, lon: float) -> SiteWeather:
    """Series of a ``timezone=UTC`` response; a missing or short variable fails loud."""
    hourly = payload.get("hourly", {}) if isinstance(payload, dict) else {}
    times = hourly.get("time") or []
    series: dict[str, list[float | None]] = {}
    for var in SITE_HOURLY_VARS:
        values = hourly.get(var) or []
        if not times or len(times) != len(values):
            raise ValueError(f"Open-Meteo: hourly {var} unvollständig")
        series[var] = [None if value is None else float(value) for value in values]
    cloud = hourly.get(HOURLY_CLOUD_VAR) or []
    if len(cloud) != len(times):
        logger.warning("Open-Meteo: hourly %s unvollständig, Himmel im Cockpit ohne Wetter", HOURLY_CLOUD_VAR)
        cloud = None
    return SiteWeather(
        latitude=lat,
        longitude=lon,
        stamps_utc=[datetime.fromisoformat(str(raw)) for raw in times],
        series=series,
        cloud_cover_pct=(
            None if cloud is None else [None if value is None else float(value) for value in cloud]
        ),
    )


def _site_weather(lat: float, lon: float, start: datetime, horizon: int) -> SiteWeather:
    """Forecast of the site covering ``start`` … ``start + horizon``: cached, else one request.

    A refresh asks for the longest span a caller needed from the previous entry; otherwise
    callers with a short and a long horizon would fetch in turns. Once nobody needs the long
    span, the request returns to ``_SITE_FORECAST_DAYS``.
    """
    needed_days = _required_forecast_days(start, horizon)
    cache_key = (round(lat, 4), round(lon, 4))
    cached = _SITE_CACHE.get(cache_key)
    now = datetime.now()
    if (
        cached is not None
        and cached.last_day >= now.date() + timedelta(days=needed_days - 1)
        and cache_entry_fresh(
            cached.fetched_at.timestamp(),
            _CACHE_TTL.total_seconds(),
            now_epoch=now.timestamp(),
        )
    ):
        cached.needed_days = max(cached.needed_days, needed_days)
        return cached.weather
    forecast_days = max(
        _SITE_FORECAST_DAYS, needed_days, cached.needed_days if cached is not None else 0
    )
    record_cycle_event(EVENT_WEATHER_FETCH)
    weather = _fetch_site_weather(lat, lon, forecast_days=forecast_days)
    _SITE_CACHE[cache_key] = _CachedSite(now, forecast_days, weather, needed_days)
    return weather


def known_cloud_cover_pct(now: datetime, *, hours: int = 3) -> dict[str, float]:
    """Cloud cover from the hour before ``now`` to ``hours`` ahead, keyed by UTC hour (ISO).

    Reads the site forecast this process already holds and never fetches; empty without one.
    """
    lat = round(config.get("LATITUDE", cast=float), 4)
    lon = round(config.get("LONGITUDE", cast=float), 4)
    cached = _SITE_CACHE.get((lat, lon))
    if cached is None or cached.weather.cloud_cover_pct is None:
        return {}
    now_utc = now.astimezone(_UTC).replace(tzinfo=None)
    first, last = now_utc - timedelta(hours=1), now_utc + timedelta(hours=hours)
    pairs = zip(cached.weather.stamps_utc, cached.weather.cloud_cover_pct, strict=True)
    return {
        stamp.replace(tzinfo=_UTC).isoformat(): value
        for stamp, value in pairs
        if value is not None and first <= stamp <= last
    }


class _ReplayedResponse:
    """A recorded Open-Meteo payload served in shadow mode."""

    status_code = 200
    headers: dict[str, str] = {}

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        return None


def _shadow_transport(url: str, params: dict, timeout_s: float):
    """``opendata`` transport for Open-Meteo: replay in shadow mode, record in prod."""
    from runtime_store.shadow.feed import url_hash
    from runtime_store.shadow.mode import is_shadow_mode
    from runtime_store.shadow.hooks import replay_ext_payload
    from runtime_store.shadow.transport import ext_get, safe_record

    # Hash path+params only (no secrets).
    param_key = "&".join(f"{k}={params[k]}" for k in sorted(params))
    feed_key = f"ext:outdoor:{url_hash(url + '?' + param_key)}"

    def _replay() -> _ReplayedResponse | None:
        payload = replay_ext_payload(feed_key)
        return _ReplayedResponse(payload) if isinstance(payload, dict) else None

    def _live():
        # Family B: Shadow fallback must not record; Prod records.
        if is_shadow_mode():
            return requests_transport(url, params, timeout_s)
        try:
            response = requests_transport(url, params, timeout_s)
        except Exception as exc:
            safe_record(feed_key, ok=False, error=str(exc))
            raise
        try:
            payload = response.json()
        except ValueError:
            payload = response.text
        status = int(response.status_code)
        if status >= 400:
            safe_record(feed_key, ok=False, status=status, payload=payload, error=f"HTTP {status}")
        else:
            safe_record(feed_key, ok=True, payload=payload, status=status)
        return response

    return ext_get(replay=_replay, live=_live, allow_live_fallback=True)


def _local_hourly(
    stamps_utc: list[datetime], values: list[float | None], *, timezone: str
) -> list[tuple[datetime, float]]:
    """Hourly UTC series as naive local wall clock of ``timezone``.

    The repeated hour of the autumn clock change is averaged; the skipped spring hour is absent.
    An hour with a missing value is absent too: the reader of that hour fails loud.
    """
    tz = ZoneInfo(timezone)
    grouped: dict[datetime, list[float | None]] = {}
    for stamp, value in zip(stamps_utc, values, strict=True):
        local = stamp.replace(tzinfo=_UTC).astimezone(tz).replace(tzinfo=None)
        grouped.setdefault(local, []).append(value)
    return [
        (local, sum(vals) / len(vals)) for local, vals in grouped.items() if None not in vals
    ]


def _site_vector(
    weather: SiteWeather,
    values: list[float | None],
    start: datetime,
    horizon: int,
    *,
    series_label: str,
) -> list[float]:
    """One value per hour from ``start``.

    Aware ``start`` (Live slots): real hours, so the days of a clock change have 23 or 25 of
    them. Naive ``start``: hours of the planning timezone's wall clock.
    """
    if start.tzinfo is not None:
        return _real_hours(weather, values, start, horizon, series_label=series_label)
    hourly = _local_hourly(
        weather.stamps_utc, values, timezone=config.get_planning_timezone()
    )
    return _map_to_horizon(hourly, start, horizon, series_label=series_label)


def _real_hours(
    weather: SiteWeather,
    values: list[float | None],
    start: datetime,
    horizon: int,
    *,
    series_label: str,
) -> list[float]:
    by_utc = dict(zip(weather.stamps_utc, values, strict=True))
    first = start.astimezone(_UTC).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    vector: list[float] = []
    for offset in range(horizon):
        stamp = first + timedelta(hours=offset)
        value = by_utc.get(stamp)
        if value is None:
            raise ValueError(f"Open-Meteo: keine {series_label} für {stamp.isoformat()} UTC")
        vector.append(round(value, 3))
    return vector


def _hour_start(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def _planning_wall_clock(moment: datetime) -> datetime:
    """Naive wall clock of the planning timezone; the hourly series are keyed that way.

    Live slots are timezone-aware; an aware ``start`` never matches a naive key.
    """
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(ZoneInfo(config.get_planning_timezone())).replace(tzinfo=None)


def _is_skipped_local_hour(moment: datetime) -> bool:
    """True for a wall-clock time that does not exist (spring clock change gap)."""
    tz = ZoneInfo(config.get_planning_timezone())
    round_trip = moment.replace(tzinfo=tz).astimezone(_UTC).astimezone(tz)
    return round_trip.replace(tzinfo=None) != moment


def _map_to_horizon(
    hourly: list[tuple[datetime, float]],
    start: datetime,
    horizon: int,
    *,
    series_label: str = "Temperatur",
) -> list[float]:
    by_hour = {dt.replace(minute=0, second=0, microsecond=0): temp for dt, temp in hourly}
    vector: list[float] = []
    for offset in range(horizon):
        key = (start + timedelta(hours=offset)).replace(minute=0, second=0, microsecond=0)
        if key not in by_hour and _is_skipped_local_hour(key):
            # The clock jumps over this hour: the planning grid is hour-indexed wall clock,
            # so the position carries the value of the hour the clock lands on.
            key += timedelta(hours=1)
        if key not in by_hour:
            raise ValueError(f"Open-Meteo: keine {series_label} für {key.isoformat()}")
        vector.append(round(by_hour[key], 3))
    return vector


def outdoor_temps_for_slots(
    slot_datetimes: list[datetime],
    *,
    latitude: float | None = None,
    longitude: float | None = None,
) -> list[float]:
    """Outdoor °C for each planning slot (hourly Open-Meteo held onto QH)."""
    if not slot_datetimes:
        return []
    # Real time for aware slots: with one tzinfo Python would add and subtract wall clock.
    slot_datetimes = [
        slot if slot.tzinfo is None else slot.astimezone(_UTC) for slot in slot_datetimes
    ]
    start = min(slot_datetimes).replace(minute=0, second=0, microsecond=0)
    end = max(slot_datetimes)
    wall_hours = max(1, int((end - start).total_seconds() // 3600) + 1)
    hourly_vals = get_hourly_outdoor_forecast_c(
        horizon=wall_hours,
        latitude=latitude,
        longitude=longitude,
        start=start,
    )
    by_hour = {
        (start + timedelta(hours=i)).replace(minute=0, second=0, microsecond=0): hourly_vals[i]
        for i in range(len(hourly_vals))
    }
    out: list[float] = []
    for slot in slot_datetimes:
        key = slot.replace(minute=0, second=0, microsecond=0)
        if key not in by_hour:
            raise ValueError(f"Open-Meteo: keine Temperatur für {key.isoformat()}")
        out.append(by_hour[key])
    return out


def get_hourly_outdoor_forecast_c(
    *,
    horizon: int = 24,
    latitude: float | None = None,
    longitude: float | None = None,
    start: datetime | None = None,
) -> list[float]:
    """
    Stündliche Außentemperatur in °C für die nächsten `horizon` Stunden ab `start`.
    """
    if horizon < 1:
        raise ValueError("horizon muss mindestens 1 sein")
    lat = float(latitude if latitude is not None else config.get("LATITUDE", cast=float))
    lon = float(longitude if longitude is not None else config.get("LONGITUDE", cast=float))
    first = _hour_start(start or planning_now())
    start_dt = _planning_wall_clock(first)
    weather = _site_weather(lat, lon, start_dt, horizon)
    try:
        return _site_vector(
            weather,
            weather.series[HOURLY_TEMP_VAR],
            first,
            horizon,
            series_label="Temperatur",
        )
    except ValueError as exc:
        logger.warning("Open-Meteo-Mapping fehlgeschlagen: %s", exc)
        raise


def get_hourly_tilted_irradiance_forecast_wm2(
    *,
    horizon: int,
    tilt_deg: float,
    azimuth_deg: float,
    latitude: float,
    longitude: float,
    start: datetime | None = None,
    shading=None,
) -> list[float]:
    """Hourly global tilted irradiance (W/m²) for one surface over ``horizon`` hours.

    See :func:`_tilted_forecast`.
    """
    return _tilted_forecast(
        horizon=horizon,
        tilt_deg=tilt_deg,
        azimuth_deg=azimuth_deg,
        latitude=latitude,
        longitude=longitude,
        start=start,
        shading=shading,
        with_temperature=False,
    )[0]


def get_hourly_tilted_pv_forecast_inputs(
    *,
    horizon: int,
    tilt_deg: float,
    azimuth_deg: float,
    latitude: float,
    longitude: float,
    start: datetime | None = None,
    shading=None,
) -> tuple[list[float], list[float]]:
    """Tilted irradiance (W/m²) and air temperature (°C) per hour from the same request, for
    the PV temperature model (SUSI P3b). Both are recorded for the replay; a recording made
    before the temperature was recorded raises :class:`RecordedIrradianceMissing`.
    """
    wm2, temps = _tilted_forecast(
        horizon=horizon,
        tilt_deg=tilt_deg,
        azimuth_deg=azimuth_deg,
        latitude=latitude,
        longitude=longitude,
        start=start,
        shading=shading,
        with_temperature=True,
    )
    assert temps is not None
    return wm2, temps


def _tilted_forecast(
    *,
    horizon: int,
    tilt_deg: float,
    azimuth_deg: float,
    latitude: float,
    longitude: float,
    start: datetime | None,
    shading,
    with_temperature: bool,
) -> tuple[list[float], list[float] | None]:
    """Hourly global tilted irradiance (W/m²) for one surface over ``horizon`` hours, plus the
    air temperature of the same request when ``with_temperature``.

    Same conventions as the archive path (``tilt``/``azimuth`` rounded to whole degrees,
    azimuth 0° = south). All surfaces, horizons and the outdoor temperature of a site share one
    request; the surface value is computed from it (:mod:`data.tilted_irradiance`).

    ``shading``: the site's :class:`data.solar_horizon.HorizonProfile` (SUSI P3a); the beam is
    left out while the sun is behind it. (``horizon`` here is the number of hours.)
    """
    if horizon < 1:
        raise ValueError("horizon muss mindestens 1 sein")
    lat = float(latitude)
    lon = float(longitude)
    tilt = int(round(float(tilt_deg)))
    azimuth = int(round(float(azimuth_deg)))
    first = _hour_start(start or planning_now())
    start_dt = _planning_wall_clock(first)
    surface_key = tilted_surface_key(tilt, azimuth, shading)
    served = _irradiance_serve.get()
    if served is not None:
        wm2 = _irradiance_from_recording(served, surface_key, start_dt, horizon)
        if not with_temperature:
            return wm2, None
        return wm2, _temperatures_from_recording(served, surface_key, start_dt, horizon)
    try:
        weather = _site_weather(lat, lon, start_dt, horizon)
        vector = _site_vector(
            weather,
            weather.tilted_wm2(tilt, azimuth, shading),
            first,
            horizon,
            series_label=f"Einstrahlung (Fläche {surface_key})",
        )
        temps = (
            _site_vector(
                weather,
                weather.series[HOURLY_TEMP_VAR],
                first,
                horizon,
                series_label="Temperatur",
            )
            if with_temperature
            else None
        )
    except Exception:
        # The caller takes its archive path; the replay must take it too (review 2026-11-30).
        _note_irradiance_read(surface_key, start_dt, horizon, ok=False)
        raise
    _note_irradiance_read(
        surface_key, start_dt, horizon, ok=True, vector=vector, temperatures=temps
    )
    return vector, temps


def tilted_surface_key(tilt: int, azimuth: int, shading=None) -> str:
    """Recording key of one surface: whole-degree tilt / azimuth and the horizon token."""
    token = shading.token() if shading is not None else ""
    return f"{int(tilt)}|{int(azimuth)}|{token}"


def _hour_key(start: datetime, offset: int) -> str:
    return (start + timedelta(hours=offset)).isoformat(timespec="minutes")


def _note_irradiance_read(
    surface_key: str,
    start: datetime,
    horizon: int,
    *,
    ok: bool,
    vector: list[float] | None = None,
    temperatures: list[float] | None = None,
) -> None:
    """Record one read (start, horizon, outcome) and, when it succeeded, its hours (and the
    air temperature of the same request when the PV model asked for it)."""
    bucket = _capture.get()
    if bucket is None:
        return
    surface = bucket.setdefault(CAPTURE_TILTED_KEY, {}).setdefault(
        surface_key, {_HOURS_KEY: {}, _READS_KEY: []}
    )
    surface[_READS_KEY].append(
        {"start": _hour_key(start, 0), "horizon": int(horizon), "ok": bool(ok)}
    )
    for offset, value in enumerate(vector or []):
        surface[_HOURS_KEY][_hour_key(start, offset)] = float(value)
    if temperatures is not None:
        by_hour = surface.setdefault(_TEMPERATURE_KEY, {})
        for offset, value in enumerate(temperatures):
            by_hour[_hour_key(start, offset)] = float(value)


def _recorded_read_ok(
    served: _IrradianceReplay, surface_key: str, start_key: str, horizon: int
) -> bool:
    """Outcome of the recorded read the replay is at for this surface / start / horizon.

    Reads are taken in call order. When the replay reads more often than the cycle did, the
    recorded outcome is reused only if every recorded read of these parameters had it.
    """
    surface = served.recorded.get(surface_key)
    if not isinstance(surface, dict):
        raise RecordedIrradianceMissing(
            f"start_state.tilted_irradiance hat keine Fläche {surface_key} "
            f"(aufgezeichnet: {sorted(served.recorded) or 'keine'})"
        )
    reads = surface.get(_READS_KEY)
    if not isinstance(reads, list):
        raise TypeError(
            f"start_state.tilted_irradiance, Fläche {surface_key}: 'reads' fehlt oder ist "
            "keine Liste"
        )
    outcomes = [
        bool(read["ok"])
        for read in reads
        if read.get("start") == start_key and int(read.get("horizon", -1)) == horizon
    ]
    if not outcomes:
        recorded = ", ".join(f"{r.get('horizon')} h ab {r.get('start')}" for r in reads)
        raise RecordedIrradianceMissing(
            f"start_state.tilted_irradiance, Fläche {surface_key}: kein Abruf über {horizon} h "
            f"ab {start_key} aufgezeichnet (aufgezeichnet: {recorded or 'keine'})"
        )
    position_key = (surface_key, start_key, horizon)
    position = served.next_read.get(position_key, 0)
    served.next_read[position_key] = position + 1
    if position < len(outcomes):
        return outcomes[position]
    if len(set(outcomes)) == 1:
        return outcomes[0]
    raise RecordedIrradianceMissing(
        f"start_state.tilted_irradiance, Fläche {surface_key}: der Replay liest {horizon} h ab "
        f"{start_key} öfter als der Zyklus ({len(outcomes)}×) mit wechselndem Ergebnis"
    )


def _irradiance_from_recording(
    served: object, surface_key: str, start: datetime, horizon: int
) -> list[float]:
    if served is _IRRADIANCE_NOT_RECORDED:
        raise IrradianceNotRecorded(
            "Aufzeichnung ohne start_state.tilted_irradiance (vor diesem Feld aufgezeichnet); "
            "der Replay ruft keine Einstrahlungsprognose live ab"
        )
    start_key = _hour_key(start, 0)
    if not _recorded_read_ok(served, surface_key, start_key, horizon):
        raise IrradianceFetchFailedWhenRecorded(
            f"Einstrahlung Fläche {surface_key}: Abruf ab {start_key} im aufgezeichneten Zyklus "
            "fehlgeschlagen; der Replay nimmt wie der Zyklus die Vorjahreswerte"
        )
    by_hour = served.recorded[surface_key].get(_HOURS_KEY) or {}
    vector: list[float] = []
    for offset in range(horizon):
        key = _hour_key(start, offset)
        if key not in by_hour:
            raise RecordedIrradianceMissing(
                f"start_state.tilted_irradiance, Fläche {surface_key}: keine Einstrahlung "
                f"für {key} (Replay fragt {horizon} h ab {start_key})"
            )
        vector.append(float(by_hour[key]))
    return vector


def _temperatures_from_recording(
    served: _IrradianceReplay, surface_key: str, start: datetime, horizon: int
) -> list[float]:
    """Recorded air temperature of the PV read; fail loud when the cycle did not record it."""
    by_hour = served.recorded[surface_key].get(_TEMPERATURE_KEY)
    if not isinstance(by_hour, dict):
        raise RecordedIrradianceMissing(
            f"start_state.tilted_irradiance, Fläche {surface_key}: keine Lufttemperatur "
            "aufgezeichnet (Zyklus vor dem PV-Temperaturmodell aufgezeichnet)"
        )
    vector: list[float] = []
    for offset in range(horizon):
        key = _hour_key(start, offset)
        if key not in by_hour:
            raise RecordedIrradianceMissing(
                f"start_state.tilted_irradiance, Fläche {surface_key}: keine Lufttemperatur "
                f"für {key} (Replay fragt {horizon} h ab {_hour_key(start, 0)})"
            )
        vector.append(float(by_hour[key]))
    return vector


@contextmanager
def replay_tilted_irradiance(recorded: dict | None) -> Iterator[None]:
    """Serve recorded tilted irradiance during replay; never fetch it live.

    ``recorded`` is ``start_state.tilted_irradiance`` (``{}`` when the cycle read none:
    every read fails loud). ``None`` marks an entry recorded before the field existed:
    every read raises :class:`IrradianceNotRecorded`, so callers take their archive path.
    """
    if recorded is not None and not isinstance(recorded, dict):
        raise TypeError("start_state.tilted_irradiance must be a dict when present")
    token = _irradiance_serve.set(
        _IrradianceReplay(recorded) if recorded is not None else _IRRADIANCE_NOT_RECORDED
    )
    try:
        yield
    finally:
        _irradiance_serve.reset(token)


def open_forecast_capture() -> dict:
    """Start storing the longest outdoor series fetched until :func:`close_forecast_capture`."""
    global _capture_token
    bucket: dict = {}
    _capture_token = _capture.set(bucket)
    return bucket


def close_forecast_capture() -> dict | None:
    """Stop capture and return the bucket, or None when capture was not open."""
    global _capture_token
    if _capture_token is None:
        return None
    bucket = _capture.get()
    _capture.reset(_capture_token)
    _capture_token = None
    return bucket


@contextmanager
def replay_outdoor_forecast(recorded: dict | None) -> Iterator[None]:
    """Serve ``recorded`` during replay. ``None`` fails on the next forecast read.

    Callers that replay cycles recorded before ``outdoor_forecast`` existed should
    not enter this context at all, so the live fetch / ambient fallback stays.
    """
    token = _serve.set(recorded if recorded else _REPLAY_MISSING)
    try:
        yield
    finally:
        _serve.reset(token)


def _note_captured_forecast(series: list[float], source: str) -> None:
    bucket = _capture.get()
    if bucket is None:
        return
    previous = bucket.get("values_c")
    if isinstance(previous, list) and len(previous) > len(series):
        return
    bucket["values_c"] = [float(value) for value in series]
    bucket["source"] = source


def _fetch_outdoor_forecast_or_fallback(
    *,
    horizon: int,
    fallback_ambient_c: float,
    start: datetime | None,
) -> tuple[list[float], str]:
    try:
        return get_hourly_outdoor_forecast_c(horizon=horizon, start=start), "open_meteo"
    except Exception as exc:
        logger.warning(
            "Außentemperatur-Prognose fehlgeschlagen (%s) – konstante Fallback-Temperatur %.2f °C",
            exc,
            fallback_ambient_c,
        )
        return [round(float(fallback_ambient_c), 3)] * horizon, "fallback_constant"


def _series_from_recording(recorded: dict, horizon: int) -> tuple[list[float], str]:
    if recorded.get("missing"):
        raise ValueError(
            "entry recorded start_state.outdoor_forecast as empty (no forecast "
            "was read during the live cycle); replay must not fetch one"
        )
    values = recorded.get("values_c")
    source = recorded.get("source")
    if not isinstance(values, list) or not values or not isinstance(source, str):
        raise ValueError(
            "start_state.outdoor_forecast must be {values_c: [float, ...], source: str}"
        )
    if horizon > len(values):
        raise ValueError(
            f"recorded outdoor forecast has {len(values)} hours, replay asked for {horizon}"
        )
    return [float(value) for value in values[:horizon]], source


def get_outdoor_forecast_with_fallback(
    *,
    horizon: int = 24,
    fallback_ambient_c: Optional[float] = None,
    start: datetime | None = None,
) -> tuple[list[float], str]:
    """Prognose mit Quellenlabel; bei Fehler konstante Fallback-Temperatur."""
    if fallback_ambient_c is None:
        raise ValueError(
            "fallback_ambient_c fehlt – für Open-Meteo-Fallback eine gemessene Außentemperatur angeben."
        )
    recorded = _serve.get()
    if recorded is not None:
        series, source = _series_from_recording(recorded, horizon)
    else:
        series, source = _fetch_outdoor_forecast_or_fallback(
            horizon=horizon,
            fallback_ambient_c=float(fallback_ambient_c),
            start=start,
        )
        _note_captured_forecast(series, source)
    return series, source


def get_outdoor_forecast_or_live_reading(
    *,
    horizon: int,
    read_live_ambient_c: Callable[[], float | None],
    start: datetime | None = None,
) -> tuple[list[float], str]:
    """Open-Meteo forecast; only if that fails, the live outdoor reading held constant.

    ``read_live_ambient_c`` is called only when the forecast fetch fails. Without a forecast
    and without a live reading there is no outdoor temperature: fail loud, never invent one.
    """
    recorded = _serve.get()
    if recorded is not None:
        return _series_from_recording(recorded, horizon)
    try:
        series = get_hourly_outdoor_forecast_c(horizon=horizon, start=start)
        source = "open_meteo"
    except Exception as exc:
        live = read_live_ambient_c()
        if live is None:
            raise ValueError(
                f"Außentemperatur fehlt: Open-Meteo-Prognose fehlgeschlagen ({exc}) und "
                "sens_temperature_outside liefert keinen Wert – Außentemperatur-Sensor "
                "mappen oder Internetverbindung prüfen."
            ) from exc
        logger.warning(
            "Außentemperatur-Prognose fehlgeschlagen (%s) – konstante Live-Außentemperatur "
            "%.2f °C",
            exc,
            float(live),
        )
        series, source = [round(float(live), 3)] * horizon, "fallback_constant"
    _note_captured_forecast(series, source)
    return series, source
