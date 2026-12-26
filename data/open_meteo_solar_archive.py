"""Open-Meteo archive irradiance and temperature for PV / solar-thermal synthesis."""
from __future__ import annotations

from collections import OrderedDict
from datetime import date, timedelta
from pathlib import Path
from typing import Any
import json
import logging
import os
import threading

import pandas as pd

from data import opendata_session
from data.eu_market_features import month_ranges
from data.solar_horizon import DNI_VAR, HorizonProfile
from opendata import FetchBudgetExceeded, fetch_budget, open_meteo
from runtime_store.env_vars import climate_year_is_settled, natural_climate_reference_year, read_env

# Parsing, conversion and the bundle type live in ``data.open_meteo_climate_series``; re-exported
# here (callers and tests use ``data.open_meteo_solar_archive.<name>``).
from data.open_meteo_climate_series import (  # noqa: F401
    DEFAULT_THERMAL_EFFICIENCY,
    HOURLY_TEMP_VAR,
    HOURLY_VAR,
    REFERENCE_WM2,
    OpenMeteoClimateBundle,
    TiltedSurface,
    _bundle_from_raw,
    _bundle_to_frame,
    _chunk_series,
    _concat_hourly_chunks,
    _frame_to_bundle,
    _hourly_series_from_payload,
    _parse_hourly_times,
    _raw_key,
    _raw_requests,
    _surface_cache_token,
    _surface_wm2_column,
    _tilted_request,
    _unique_surfaces,
    DEFAULT_PV_DC_LOSS_FRACTION,
    irradiance_wm2_to_pv_kw,
    irradiance_wm2_to_thermal_kwh,
    pv_temperature_factor,
    validate_dc_loss_fraction,
    utc_hourly_index_to_local_naive,
)

OPEN_METEO_ARCHIVE = open_meteo.ARCHIVE_URL
# "_utc": files written before the UTC-request fix hold timestamps shifted by the UTC offset
# of the fetch day (Open-Meteo applies one fixed offset per response), so they are not reused.
OPEN_METEO_CACHE_DIR = Path("data/cache/open_meteo_utc")
HOURLY_VAR_DAY1_FORECAST = f"{HOURLY_VAR}_previous_day1"
DNI_VAR_DAY1_FORECAST = f"{DNI_VAR}_previous_day1"
# The download budget is the shared one of ``opendata`` (all requests inside the block).
ClimateFetchBudgetExceeded = FetchBudgetExceeded
climate_fetch_budget = fetch_budget


logger = logging.getLogger(__name__)

# Process-wide mem-cache: disk JSON → bundle; invalidate on file mtime change.
_BUNDLE_MEM_MAX = 16
_bundle_mem_cache: dict[str, tuple[int, "OpenMeteoClimateBundle"]] = {}
_bundle_mem_lock = threading.Lock()
# Shaded bundles (SUSI P3a) are not written to disk:
# (raw file, horizon token) -> (mtime of the raw file, bundle).
_shaded_mem_cache: "OrderedDict[tuple[str, str], tuple[int, OpenMeteoClimateBundle]]" = OrderedDict()
_SHADED_MEM_MAX = 8
RAW_CACHE_VERSION = 1


def _remember_bundle(key: str, mtime_ns: int, bundle: "OpenMeteoClimateBundle") -> None:
    """Call with ``_bundle_mem_lock`` held. The current year gets a new file name every day."""
    _bundle_mem_cache.pop(key, None)
    _bundle_mem_cache[key] = (mtime_ns, bundle)
    while len(_bundle_mem_cache) > _BUNDLE_MEM_MAX:
        _bundle_mem_cache.pop(next(iter(_bundle_mem_cache)))


def clear_open_meteo_bundle_mem_cache() -> None:
    """Reset in-process climate bundle cache (tests / forced reload)."""
    with _bundle_mem_lock:
        _bundle_mem_cache.clear()
        _shaded_mem_cache.clear()


def last_full_archive_year(*, reference: date | None = None) -> int:
    """Letztes vollständiges Archiv-Kalenderjahr (z. B. 2025 bei Referenz 2026-07-13).

    Das neue Jahr gilt ab dem 8. Januar: Bis dahin sind seine letzten Tage vorläufige Werte.

    Ohne ``reference`` gilt ``EARNIE_CLIMATE_REFERENCE_YEAR``, wenn gesetzt: Ein eingefrorener
    Lauf (Studie mit anderem Preisjahr) rechnet Wärmemodell, Grundlast und Profile mit diesem
    Archivjahr. Ein Jahr nach dem letzten vollen Archivjahr ist ein Fehler.
    """
    if reference is not None:
        return natural_climate_reference_year(reference)
    from runtime_store.env_vars import read_climate_reference_year
    from runtime_store.planning_clock import planning_now

    today = planning_now().date()
    pinned = read_climate_reference_year()
    if pinned is None:
        return natural_climate_reference_year(today)
    if pinned > today.year - 1:
        raise ValueError(
            f"EARNIE_CLIMATE_REFERENCE_YEAR={pinned} liegt nach dem letzten vollen Archivjahr "
            f"{today.year - 1}."
        )
    return pinned


def archive_latest_complete_date() -> date:
    """Letzter Kalendertag mit vollständigen Open-Meteo-Archivdaten.

    ``EARNIE_OPEN_METEO_AS_OF`` (ISO-Datum) pinnt den Tag: Der Cache-Schlüssel des
    laufenden Jahres bleibt dann stabil (eingefrorene Offline-Läufe). Ein Datum nach
    dem tatsächlich letzten Archivtag ist ein Fehler.
    """
    from data.price_forecast_live import _archive_latest_complete_day

    latest = _archive_latest_complete_day()
    raw = read_env("OPEN_METEO_AS_OF")
    if not raw:
        return latest
    try:
        pinned = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(
            f"EARNIE_OPEN_METEO_AS_OF={raw!r} ist kein ISO-Datum (JJJJ-MM-TT)."
        ) from exc
    if pinned > latest:
        raise ValueError(
            f"EARNIE_OPEN_METEO_AS_OF={raw} liegt nach dem letzten Archivtag "
            f"{latest.isoformat()}."
        )
    return pinned


def _cap_inclusive_end(end: date) -> date:
    latest = archive_latest_complete_date()
    return min(end, latest)


def _request_ranges(start: date, end: date) -> list[tuple[date, date]]:
    """Calendar-year pieces of ``[start, end)``: one archive request per year and series.

    Open-Meteo answers a year in about the time of one month, so a year bundle with a
    collector and four window surfaces takes 6 requests instead of 72 (sequential month
    requests ran past the 30 s budget of the house configurator on Streamlit Cloud).
    """
    if end <= start:
        raise ValueError("end muss nach start liegen.")
    ranges: list[tuple[date, date]] = []
    cursor = start
    while cursor < end:
        next_year = date(cursor.year + 1, 1, 1)
        ranges.append((cursor, min(next_year, end)))
        cursor = next_year
    return ranges


def _fetch_hourly_archive_chunk(
    *,
    lat: float,
    lon: float,
    timezone: str,
    start: date,
    end: date,
    hourly_vars: str,
    extra_params: dict[str, Any] | None = None,
    fetch=open_meteo.archive,
    payload_transform=None,
) -> dict[str, pd.Series]:
    # One UTC day earlier: the first local hours of ``start`` belong to the previous UTC day.
    payload = fetch(
        opendata_session.session(),
        latitude=lat,
        longitude=lon,
        start_date=start - timedelta(days=1),
        end_date=end - timedelta(days=1),
        hourly=hourly_vars,
        extra_params=extra_params,
    )
    return _chunk_series(
        payload,
        timezone=timezone,
        start=start,
        end=end,
        hourly_vars=hourly_vars,
        payload_transform=payload_transform,
    )


def fetch_hourly_temperature_c_series(
    start: date,
    end: date,
    *,
    lat: float,
    lon: float,
    timezone: str,
) -> pd.Series:
    """Stündliche Lufttemperatur (°C) aus Open-Meteo archive."""
    if end < start:
        raise ValueError("Open-Meteo Temperatur: end muss nicht vor start liegen.")
    chunks: list[pd.Series] = []
    for chunk_start, chunk_end in _request_ranges(start, end + timedelta(days=1)):
        payload = _fetch_hourly_archive_chunk(
            lat=lat,
            lon=lon,
            timezone=timezone,
            start=chunk_start,
            end=chunk_end,
            hourly_vars=HOURLY_TEMP_VAR,
        )
        chunks.append(payload[HOURLY_TEMP_VAR])
    return _concat_hourly_chunks(chunks)


def fetch_hourly_tilted_irradiance_wm2_series(
    start: date,
    end: date,
    *,
    lat: float,
    lon: float,
    tilt: float,
    azimuth: float,
    timezone: str,
    horizon: HorizonProfile | None = None,
) -> pd.Series:
    """Stündliche geneigte Einstrahlung (W/m²) für eine Oberfläche.

    With ``horizon`` the direct beam is removed while the sun is behind it (SUSI P3a); only
    then the request also asks for ``direct_normal_irradiance``.
    """
    if end < start:
        raise ValueError("Open-Meteo Irradianz: end muss nicht vor start liegen.")
    hourly_vars, transform = _tilted_request(
        HOURLY_VAR, DNI_VAR, lat=lat, lon=lon, tilt=tilt, azimuth=azimuth, horizon=horizon
    )
    chunks: list[pd.Series] = []
    for chunk_start, chunk_end in _request_ranges(start, end + timedelta(days=1)):
        payload = _fetch_hourly_archive_chunk(
            lat=lat,
            lon=lon,
            timezone=timezone,
            start=chunk_start,
            end=chunk_end,
            hourly_vars=hourly_vars,
            extra_params={
                "tilt": int(round(tilt)),
                "azimuth": int(round(azimuth)),
            },
            **transform,
        )
        chunks.append(payload[HOURLY_VAR])
    return _concat_hourly_chunks(chunks)


def fetch_hourly_tilted_irradiance_day1_forecast_wm2_series(
    start: date,
    end: date,
    *,
    lat: float,
    lon: float,
    tilt: float,
    azimuth: float,
    timezone: str,
    horizon: HorizonProfile | None = None,
) -> pd.Series:
    """Tilted irradiance as forecast 24 h earlier, local wall clock; NaN where no run is archived.

    With ``horizon`` shaded like the archive series, with the DNI of the same forecast run.
    """
    if end < start:
        raise ValueError("Open-Meteo Prognosearchiv: end muss nicht vor start liegen.")
    hourly_vars, transform = _tilted_request(
        HOURLY_VAR_DAY1_FORECAST,
        DNI_VAR_DAY1_FORECAST,
        lat=lat,
        lon=lon,
        tilt=tilt,
        azimuth=azimuth,
        horizon=horizon,
    )
    chunks: list[pd.Series] = []
    for chunk_start, chunk_end in month_ranges(start, end + timedelta(days=1)):
        payload = _fetch_hourly_archive_chunk(
            lat=lat,
            lon=lon,
            timezone=timezone,
            start=chunk_start,
            end=chunk_end,
            hourly_vars=hourly_vars,
            extra_params={
                "tilt": int(round(tilt)),
                "azimuth": int(round(azimuth)),
            },
            fetch=open_meteo.previous_runs,
            **transform,
        )
        chunks.append(payload[HOURLY_VAR_DAY1_FORECAST])
    return _concat_hourly_chunks(chunks)


def _default_cache_dir() -> Path:
    """``EARNIE_OPEN_METEO_CACHE_PATH`` if set, else ``OPEN_METEO_CACHE_DIR``."""
    override = read_env("OPEN_METEO_CACHE_PATH")
    return Path(override) if override else OPEN_METEO_CACHE_DIR


def open_meteo_cache_path(
    lat: float,
    lon: float,
    timezone: str,
    start: date,
    end: date,
    surfaces: list[TiltedSurface],
    *,
    cache_dir: Path | None = None,
    horizon: HorizonProfile | None = None,
) -> Path:
    token = _surface_cache_token(_unique_surfaces(surfaces))
    if horizon is not None:
        # Unshaded UTC payloads with DNI, the same file for every horizon; the mask is
        # applied on reading. Without a horizon the name is unchanged.
        token = f"{token}_hzraw"
    if end == date(end.year, 12, 31) and not climate_year_is_settled(end.year, date.today()):
        # The name of a full year never changes: without a mark, the provisional values of its
        # last days would stay for good.
        token = f"{token}_provisional"
    tz_token = timezone.replace("/", "-")
    name = (
        f"{lat:.4f}_{lon:.4f}_{start.isoformat()}_{end.isoformat()}_"
        f"{tz_token}_{token}.json"
    )
    return (cache_dir or _default_cache_dir()) / name


def _cache_path_key(path: Path) -> str:
    return str(path.resolve())


def _store_bundle_mem(path: Path, bundle: OpenMeteoClimateBundle) -> None:
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return
    with _bundle_mem_lock:
        _remember_bundle(_cache_path_key(path), mtime_ns, bundle)


def _load_bundle_from_cache(
    lat: float,
    lon: float,
    timezone: str,
    start: date,
    end: date,
    surfaces: list[TiltedSurface],
    *,
    cache_dir: Path | None = None,
) -> OpenMeteoClimateBundle | None:
    path = open_meteo_cache_path(
        lat,
        lon,
        timezone,
        start,
        end,
        surfaces,
        cache_dir=cache_dir,
    )
    if not path.exists():
        return None
    key = _cache_path_key(path)
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return None
    with _bundle_mem_lock:
        hit = _bundle_mem_cache.get(key)
        if hit is not None and hit[0] == mtime_ns:
            return hit[1]
    try:
        frame = pd.read_json(path, orient="split")
        frame.index = pd.to_datetime(frame.index)
    except Exception as exc:
        raise ValueError(f"Open-Meteo cache unlesbar ({path}): {exc}") from exc
    bundle = _frame_to_bundle(frame, surfaces)
    with _bundle_mem_lock:
        _remember_bundle(key, mtime_ns, bundle)
    return bundle


def _write_cache_file(path: Path, text: str) -> None:
    """Replace the file as a whole: a cut one makes every later read raise."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


_PROVISIONAL_SUFFIX = "_provisional.json"
_PINNED_SUFFIX = ".pinned"


def _mark_pinned(path: Path) -> None:
    """Keep the file of a run with ``EARNIE_OPEN_METEO_AS_OF`` from the cleanup of other runs."""
    marker = path.with_name(path.name + _PINNED_SUFFIX)
    if marker.exists():
        return
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    except OSError as exc:
        logger.warning("Open-Meteo cache: %s nicht als fixiert markiert: %s", path, exc)


def _cache_name_parts(name: str) -> tuple[str, str, str] | None:
    """(site and start day, end day, zone and surfaces) of a cache file name, else None."""
    parts = name.split("_", 4)
    if len(parts) != 5 or not name.endswith(".json"):
        return None
    lat, lon, start, end, rest = parts
    if rest.endswith(_PROVISIONAL_SUFFIX):
        rest = f"{rest.removesuffix(_PROVISIONAL_SUFFIX)}.json"
    return f"{lat}_{lon}_{start}", end, rest


def _remove_superseded_year_files(path: Path) -> None:
    """Delete the older files of the calendar year that ``path`` holds now.

    The file of the running year has its last day in the name, so every day adds one. Only
    files of the same site, start day, zone and surfaces that end earlier (or hold the
    provisional full year) go; files a pinned run uses stay (:func:`_mark_pinned`). Call after
    ``path`` is written.
    """
    new = _cache_name_parts(path.name)
    if new is None:
        raise ValueError(f"Open-Meteo cache: unerwarteter Dateiname {path.name}.")
    site, new_end, rest = new
    for old in path.parent.glob(f"{site}_*.json"):
        parts = _cache_name_parts(old.name)
        if old.name == path.name or parts is None or parts[0] != site or parts[2] != rest:
            continue
        # ISO days compare as text; an equal end is the other of the two full-year names.
        if parts[1][:4] != new_end[:4] or parts[1] > new_end:
            continue
        if old.with_name(old.name + _PINNED_SUFFIX).exists():
            continue
        try:
            old.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Open-Meteo cache: %s nicht gelöscht: %s", old, exc)


def _save_bundle_to_cache(
    bundle: OpenMeteoClimateBundle,
    lat: float,
    lon: float,
    timezone: str,
    start: date,
    end: date,
    surfaces: list[TiltedSurface],
    *,
    cache_dir: Path | None = None,
    whole_year: bool = False,
) -> None:
    path = open_meteo_cache_path(
        lat,
        lon,
        timezone,
        start,
        end,
        surfaces,
        cache_dir=cache_dir,
    )
    _write_cache_file(path, _bundle_to_frame(bundle).to_json(orient="split", date_format="iso"))
    if whole_year:
        _remove_superseded_year_files(path)
    _store_bundle_mem(path, bundle)


def _fetch_archive_payload(
    *,
    lat: float,
    lon: float,
    start: date,
    end: date,
    hourly_vars: str,
    extra_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Raw UTC archive payload of the chunk ``[start, end)`` (one UTC day earlier, as above)."""
    return open_meteo.archive(
        opendata_session.session(),
        latitude=lat,
        longitude=lon,
        start_date=start - timedelta(days=1),
        end_date=end - timedelta(days=1),
        hourly=hourly_vars,
        extra_params=extra_params,
    )


def _split_raw_payload(payload: dict[str, Any], first: date, stop: date) -> dict[str, Any]:
    """The part of a UTC archive payload a request for the chunk ``[first, stop)`` returns.

    Such a request asks for the UTC days ``first - 1`` … ``stop - 1`` (see
    :func:`_fetch_archive_payload`); the cache keeps one entry per month chunk.
    """
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    low = (first - timedelta(days=1)).isoformat()
    high = (stop - timedelta(days=1)).isoformat()
    keep = [i for i, stamp in enumerate(times) if low <= stamp[:10] <= high]
    return {"hourly": {name: [values[i] for i in keep] for name, values in hourly.items()}}


def _fetch_raw_payloads(
    start: date, end: date, *, lat: float, lon: float, surfaces: list[TiltedSurface]
) -> dict[str, dict]:
    """Unshaded payloads per month chunk, fetched with one request per year and series."""
    by_request: dict[tuple[str, TiltedSurface | None, int], list[tuple[date, date]]] = {}
    for hourly_vars, first, stop, surface in _raw_requests(start, end, surfaces):
        by_request.setdefault((hourly_vars, surface, first.year), []).append((first, stop))
    payloads: dict[str, dict] = {}
    for (hourly_vars, surface, _year), chunks in by_request.items():
        extra = None
        if surface is not None:
            extra = {
                "tilt": int(round(surface.tilt_deg)),
                "azimuth": int(round(surface.azimuth_deg)),
            }
        payload = _fetch_archive_payload(
            lat=lat,
            lon=lon,
            start=chunks[0][0],
            end=chunks[-1][1],
            hourly_vars=hourly_vars,
            extra_params=extra,
        )
        for first, stop in chunks:
            payloads[_raw_key(hourly_vars, first, stop, surface)] = _split_raw_payload(
                payload, first, stop
            )
    return payloads


def _load_raw_from_cache(path: Path) -> dict[str, dict] | None:
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"Open-Meteo cache unlesbar ({path}): {exc}") from exc
    if not isinstance(doc, dict) or doc.get("version") != RAW_CACHE_VERSION:
        raise ValueError(f"Open-Meteo cache ({path}): unbekannte Version.")
    return doc["payloads"]


def _save_raw_to_cache(
    path: Path, payloads: dict[str, dict], *, whole_year: bool = False
) -> None:
    _write_cache_file(path, json.dumps({"version": RAW_CACHE_VERSION, "payloads": payloads}))
    if whole_year:
        _remove_superseded_year_files(path)


def _build_shaded_bundle(
    start: date,
    end: date,
    *,
    lat: float,
    lon: float,
    timezone: str,
    surfaces: list[TiltedSurface],
    use_cache: bool,
    cache_dir: Path | None,
    horizon: HorizonProfile,
    whole_year: bool,
) -> OpenMeteoClimateBundle:
    """Bundle with a horizon: the weather is fetched once per site, the mask per horizon.

    The file holds the unshaded payloads with DNI, so a changed horizon needs no request.
    """
    path = open_meteo_cache_path(
        lat, lon, timezone, start, end, surfaces, cache_dir=cache_dir, horizon=horizon
    )
    mem_key = (_cache_path_key(path), horizon.token())
    payloads = None
    if use_cache:
        try:
            mtime_ns = path.stat().st_mtime_ns
        except OSError:
            mtime_ns = None
        if mtime_ns is not None:
            with _bundle_mem_lock:
                hit = _shaded_mem_cache.get(mem_key)
                if hit is not None and hit[0] == mtime_ns:
                    _shaded_mem_cache.move_to_end(mem_key)
                    return hit[1]
        payloads = _load_raw_from_cache(path)
    if payloads is None:
        payloads = _fetch_raw_payloads(start, end, lat=lat, lon=lon, surfaces=surfaces)
        if use_cache:
            _save_raw_to_cache(path, payloads, whole_year=whole_year)
    bundle = _bundle_from_raw(
        payloads,
        start,
        end,
        lat=lat,
        lon=lon,
        timezone=timezone,
        surfaces=surfaces,
        horizon=horizon,
        source=str(path),
    )
    if use_cache:
        mtime_ns = path.stat().st_mtime_ns
        with _bundle_mem_lock:
            _shaded_mem_cache[mem_key] = (mtime_ns, bundle)
            _shaded_mem_cache.move_to_end(mem_key)
            while len(_shaded_mem_cache) > _SHADED_MEM_MAX:
                _shaded_mem_cache.popitem(last=False)
    return bundle


def build_open_meteo_climate_bundle(
    start: date,
    end: date,
    *,
    lat: float,
    lon: float,
    timezone: str,
    surfaces: list[TiltedSurface],
    use_cache: bool = True,
    cache_dir: Path | None = None,
    horizon: HorizonProfile | None = None,
) -> OpenMeteoClimateBundle:
    """
    Lädt Temperatur und geneigte Einstrahlung für alle Oberflächen.
    API-Fehler werden durchgereicht (kein Fallback).

    With ``horizon`` every surface series is shaded (SUSI P3a). The cache file then holds the
    unshaded data with DNI and is the same for every horizon.
    """
    whole_year = (start, end) == (date(end.year, 1, 1), date(end.year, 12, 31))
    end = _cap_inclusive_end(end)
    if end < start:
        raise ValueError(
            f"Open-Meteo Klima: kein Archiv für {start}..{end} "
            f"(letzter Archivtag: {archive_latest_complete_date().isoformat()})."
        )
    unique_surfaces = _unique_surfaces(surfaces)
    if use_cache and whole_year and read_env("OPEN_METEO_AS_OF"):
        _mark_pinned(
            open_meteo_cache_path(
                lat, lon, timezone, start, end, unique_surfaces, cache_dir=cache_dir, horizon=horizon
            )
        )
    if horizon is not None:
        return _build_shaded_bundle(
            start,
            end,
            lat=lat,
            lon=lon,
            timezone=timezone,
            surfaces=unique_surfaces,
            use_cache=use_cache,
            cache_dir=cache_dir,
            horizon=horizon,
            whole_year=whole_year,
        )
    if use_cache:
        cached = _load_bundle_from_cache(
            lat,
            lon,
            timezone,
            start,
            end,
            unique_surfaces,
            cache_dir=cache_dir,
        )
        if cached is not None:
            return cached
    temperature_c = fetch_hourly_temperature_c_series(
        start,
        end,
        lat=lat,
        lon=lon,
        timezone=timezone,
    )
    tilted_wm2: dict[TiltedSurface, pd.Series] = {}
    for surface in unique_surfaces:
        tilted_wm2[surface] = fetch_hourly_tilted_irradiance_wm2_series(
            start,
            end,
            lat=lat,
            lon=lon,
            tilt=surface.tilt_deg,
            azimuth=surface.azimuth_deg,
            timezone=timezone,
        )
    bundle = OpenMeteoClimateBundle(
        temperature_c=temperature_c,
        tilted_wm2=tilted_wm2,
    )
    if use_cache:
        _save_bundle_to_cache(
            bundle,
            lat,
            lon,
            timezone,
            start,
            end,
            unique_surfaces,
            cache_dir=cache_dir,
            whole_year=whole_year,
        )
    return bundle


def build_open_meteo_climate_bundle_for_year(
    year: int,
    *,
    lat: float,
    lon: float,
    timezone: str,
    surfaces: list[TiltedSurface],
    use_cache: bool = True,
    cache_dir: Path | None = None,
    horizon: HorizonProfile | None = None,
) -> OpenMeteoClimateBundle:
    """Volles Kalenderjahr (01-01 .. 12-31)."""
    return build_open_meteo_climate_bundle(
        date(year, 1, 1),
        date(year, 12, 31),
        lat=lat,
        lon=lon,
        timezone=timezone,
        surfaces=surfaces,
        use_cache=use_cache,
        cache_dir=cache_dir,
        horizon=horizon,
    )
