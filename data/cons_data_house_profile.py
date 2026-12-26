"""Hausprofil-Auflösung und Synthese für cons_data.csv."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date, datetime, time
from typing import TYPE_CHECKING

import pandas as pd

import config
from data.consumption_profiles import (
    _consumer_id,
    csv_kw_at_datetime,
    modeled_consumer_kw_at_datetime,
)
from house_config.baseload import profile_baseload_kwh
from house_config.profiles_store import load_house_profiles_document
from runtime_store.persist_paths import resolve_house_profiles_json_path
from settings.flexible_consumers import runtime_consumer_id

if TYPE_CHECKING:
    from data.modeled_climate import ModeledClimateContext


# (done share 0…1, slot being computed): progress of the hourly synthesis.
SynthesisProgress = Callable[[float, datetime], None]

def _parse_hourly_timestamp(ts_raw: str) -> datetime:
    return datetime.fromisoformat(ts_raw.replace(" ", "T", 1)[:19])


def total_kw_at_datetime(profile: dict, slot_dt: datetime) -> float:
    """Gesamtverbrauch (kW) zum Kalenderzeitpunkt aus Hausprofil."""
    csv_path = profile.get("total_profile_csv", "")
    if csv_path:
        return csv_kw_at_datetime(csv_path, slot_dt)
    by_consumer = {}
    for index, consumer in enumerate(profile.get("consumers", [])):
        by_consumer[_consumer_id(consumer, index)] = modeled_consumer_kw_at_datetime(
            consumer, slot_dt
        )
    from optimizer.house_cooling import cooling_kw_for_slots

    baseload_kw = profile_baseload_kwh(profile) / 8760.0
    cooling_kw = cooling_kw_for_slots(profile, [slot_dt])[0]
    return baseload_kw + sum(by_consumer.values()) + cooling_kw


def hourly_kw_by_consumer_for_timestamps(
    profile: dict,
    timestamps: list[str],
    *,
    climate: ModeledClimateContext | None = None,
) -> dict[str, list[float]]:
    """Stündlicher kW je Verbraucher + Basislast (metric flat, wie HK Modell / MILP).

    With „Kühlung betrachten“ the air conditioning is its own series ``<heating id>_cooling``
    as in the cons_data synthesis (the Grundlast has it taken out).
    """
    consumers = list(profile.get("consumers", []))
    consumer_ids = [_consumer_id(consumer, index) for index, consumer in enumerate(consumers)]
    series: dict[str, list[float]] = {cid: [] for cid in consumer_ids}
    baseload_kw = profile_baseload_kwh(profile) / 8760.0
    slot_datetimes = [_parse_hourly_timestamp(ts_raw) for ts_raw in timestamps]
    for slot_dt in slot_datetimes:
        for index, cid in enumerate(consumer_ids):
            kw = modeled_consumer_kw_at_datetime(
                consumers[index],
                slot_dt,
                climate=climate,
            )
            series[cid].append(kw)
    cooling_id = _cooling_column_id(profile)
    if cooling_id is not None:
        from optimizer.house_cooling import cooling_kw_for_slots

        series[cooling_id] = list(cooling_kw_for_slots(profile, slot_datetimes, climate=climate))
    series["baseload"] = [baseload_kw] * len(timestamps)
    return series


def hourly_total_kw_for_timestamps(
    profile: dict,
    timestamps: list[str],
) -> list[float]:
    """Gesamtverbrauch (kW) je Timestamp-String, kalenderbasiert wie cons_data-Synthese."""
    return [
        total_kw_at_datetime(profile, _parse_hourly_timestamp(ts_raw))
        for ts_raw in timestamps
    ]


def resolve_runtime_house_profile() -> dict | None:
    """Aktives Hausprofil aus runtime_settings.house_profile_id."""
    from house_config.live_profile import get_live_scenario_refs, load_house_profiles

    profile_id = str(get_live_scenario_refs().get("house_profile_id", "") or "").strip()
    if not profile_id:
        return None
    profiles = load_house_profiles().get("profiles", {})
    if isinstance(profiles, dict):
        return profiles.get(profile_id)
    if isinstance(profiles, list):
        return next((item for item in profiles if item.get("id") == profile_id), None)
    return None


def require_runtime_house_profile() -> dict:
    """Active house profile of the live scenario; raises a clear error when there is none.

    The cons_data synthesis needs it: consumers, PV orientation and climate all come from
    the house profile, so there is nothing to generate without one.
    """
    from house_config.live_profile import get_live_scenario_refs

    profile = resolve_runtime_house_profile()
    if profile is not None:
        return profile
    profile_id = str(get_live_scenario_refs().get("house_profile_id", "") or "").strip()
    if not profile_id:
        raise ValueError(
            "Das Ist-Szenario hat kein Hausprofil. Verbrauchsdaten entstehen aus dem "
            "Hausprofil: zuerst im Szenarienkonfigurator ein Hausprofil für das "
            "Ist-Szenario wählen und speichern."
        )
    raise ValueError(
        f"Das Hausprofil '{profile_id}' des Ist-Szenarios wurde nicht gefunden. "
        "Im Szenarienkonfigurator ein vorhandenes Hausprofil für das Ist-Szenario wählen."
    )


def _house_profile_consumer_ids(profile: dict) -> list[str]:
    """Alle modellierten Verbraucher-IDs des Hausprofils (ohne Klimaanlage)."""
    from data.consumption_profiles import _consumer_id as cid_fn

    return [
        cid_fn(consumer, index)
        for index, consumer in enumerate(profile.get("consumers", []))
    ]


def _cooling_column_id(profile: dict) -> str | None:
    """cons_data column id of the air conditioning (``<heating id>_cooling``), None when off."""
    from house_config.house_cooling import cooling_consumer, cooling_id

    carrier = cooling_consumer(profile)
    return None if carrier is None else cooling_id(carrier)


def cons_data_consumer_ids(profile: dict) -> list[str]:
    """Verbraucher-Spalten der cons_data-Synthese: Hausprofil-Verbraucher plus Klimaanlage.

    The air conditioning is no consumer of the profile (``cooling`` on the heating consumer)
    but a fixed load of its own; its column keeps the synthetic total consistent with the
    Grundlast, which already has it taken out.
    """
    ids = _house_profile_consumer_ids(profile)
    cooling = _cooling_column_id(profile)
    return ids if cooling is None else [*ids, cooling]


# Bump when the synthesis algorithm changes the generated series for unchanged inputs,
# so existing cons_data files are reported as stale.
# 2: WP envelope H fixed from the reference year (no per-bundle recalibration).
# 3: PV per PV system on its own surface (before: the whole kWp on the profile's roof).
CONS_DATA_SYNTHESIS_VERSION = 3


# What the synthesis reads of a PV system (``modeled_climate.ModeledPvSystem``).
_PV_SYNTHESIS_KEYS = ("pv_kwp", "pv_tilt", "pv_azimuth", "dc_loss_fraction")


def house_profile_cons_data_fingerprint(
    profile: dict,
    *,
    pv_kwp: float | None = None,
    pv_systems: list[dict] | None = None,
) -> str:
    """Stabiler Hash über alle für cons_data-Synthese relevanten Eingaben.

    Nur Eingaben, keine abgeleiteten Felder (``baseload_kwh``, ``consumer_kwh``,
    ``baseload_min_kwh``): Die Grundlast folgt deterministisch aus ``annual_kwh``,
    den Verbrauchern und dem Klima-Referenzjahr. Das Referenzjahr ist Teil des Hashs,
    damit ein Jahreswechsel die Daten als veraltet markiert (wird durch das
    Referenzfenster ersetzt, siehe internal doc reference-climate-window-plan).
    """
    from data.open_meteo_solar_archive import last_full_archive_year
    from data.solar_horizon import horizon_from_profile, horizon_token

    payload = {
        "id": profile.get("id"),
        "annual_kwh": profile.get("annual_kwh"),
        "climate_reference_year": last_full_archive_year(),
        "synthesis_version": CONS_DATA_SYNTHESIS_VERSION,
        "baseload_distribution": profile.get("baseload_distribution"),
        "latitude": profile.get("latitude"),
        "longitude": profile.get("longitude"),
        "timezone_name": profile.get("timezone_name"),
        "default_pv_tilt": profile.get("default_pv_tilt"),
        "default_pv_azimuth": profile.get("default_pv_azimuth"),
        "horizon": horizon_token(horizon_from_profile(profile)),
        "total_profile_csv": profile.get("total_profile_csv"),
        "consumers": profile.get("consumers", []),
    }
    # Only with the switch on, so the fingerprint of houses without cooling is unchanged.
    if profile.get("cooling_enabled"):
        payload["cooling"] = {
            "heating_enabled": profile.get("heating_enabled"),
            "inactive_consumers": profile.get("inactive_consumers", []),
        }
    if pv_kwp is not None:
        payload["pv_kwp"] = round(float(pv_kwp), 6)
    if pv_systems is not None:
        payload["pv_systems"] = [
            {
                key: None if system.get(key) is None else round(float(system[key]), 6)
                for key in _PV_SYNTHESIS_KEYS
            }
            for system in pv_systems
        ]
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def current_cons_data_synthesis_fingerprint() -> str | None:
    """Fingerprint des aktiven Hausprofils inkl. PV-Anlagen des Ist-Szenarios; None ohne Profil."""
    profile = resolve_runtime_house_profile()
    if profile is None:
        return None
    return house_profile_cons_data_fingerprint(
        profile, pv_systems=config.get_planning_pv_systems()
    )


def expected_cons_data_consumer_ids() -> list[str]:
    """Verbraucher-IDs für cons_data: aktives Hausprofil."""
    profile = resolve_runtime_house_profile()
    if not profile:
        return []
    return cons_data_consumer_ids(profile)


# Column names of the profile frame (``data.profile_manager``) next to the consumer labels.
_RESERVED_PROFILE_COLUMNS = frozenset({"Total", "BaseLoad", "Month", "Weekday", "Hour"})


def consumer_labels_for_ids(consumer_ids: list[str]) -> dict[str, str]:
    """Display label per consumer id; unique over all cons_data consumers.

    The labels name the columns of the profile frame, so two consumers with the same
    name (or a name equal to a frame column) get their id appended instead of sharing
    one column.
    """
    all_ids = list(dict.fromkeys([*expected_cons_data_consumer_ids(), *consumer_ids]))
    raw = _raw_consumer_labels(all_ids)
    counts: dict[str, int] = {}
    for label in raw.values():
        counts[label] = counts.get(label, 0) + 1
    unique = {
        cid: (
            f"{label} ({cid})"
            if counts[label] > 1 or label in _RESERVED_PROFILE_COLUMNS
            else label
        )
        for cid, label in raw.items()
    }
    return {cid: unique[cid] for cid in consumer_ids}


def _raw_consumer_labels(consumer_ids: list[str]) -> dict[str, str]:
    labels = {cid: cid for cid in consumer_ids}
    config_by_runtime_id = {
        runtime_consumer_id(c): str(c.get("name") or c["id"])
        for c in config.get_flexible_consumers()
        if c.get("id")
    }
    for cid in consumer_ids:
        if cid in config_by_runtime_id:
            labels[cid] = config_by_runtime_id[cid]
    profile = resolve_runtime_house_profile()
    if not profile:
        return labels
    by_id = {
        str(c["id"]): str(c.get("label") or c["id"])
        for c in profile.get("consumers", [])
        if c.get("id")
    }
    cooling = _cooling_column_id(profile)
    if cooling is not None:
        by_id[cooling] = "Klimaanlage"
    for cid in consumer_ids:
        if cid not in config_by_runtime_id:
            labels[cid] = by_id.get(cid, labels[cid])
    return labels


def _cooling_kw_for_timestamps(
    profile: dict,
    cooling_id: str | None,
    timestamps: pd.DatetimeIndex,
    climate: ModeledClimateContext | None,
) -> list[float]:
    """Air conditioning kW per hour; empty without air conditioning."""
    if cooling_id is None:
        return []
    from optimizer.house_cooling import cooling_kw_for_slots

    return cooling_kw_for_slots(
        profile, [ts.to_pydatetime() for ts in timestamps], climate=climate
    )


def _report_progress(
    progress: SynthesisProgress | None,
    hour_index: int,
    hours: int,
    slot_dt: datetime,
    reported_percent: int,
) -> int:
    """Call *progress* when the done share passes a whole percent; returns the last percent."""
    if progress is None:
        return reported_percent
    percent = hour_index * 100 // hours
    if percent != reported_percent:
        progress(hour_index / hours, slot_dt)
    return percent


def build_synthetic_dataframe_from_house_profile(
    profile: dict,
    *,
    start: date,
    end: date,
    kwp: float,
    source: str,
    climate: ModeledClimateContext | None = None,
    pv_kw_at_datetime: Callable[[datetime], float] | None = None,
    progress: SynthesisProgress | None = None,
) -> pd.DataFrame:
    """Stündliche cons_data aus modelliertem Hausprofil (Verbraucher + Basislast).

    ``progress(fraction, month)`` is called whenever the done share of the hours passes a
    whole percent (about 100 calls, ``month`` = the slot being computed). The first hour of
    each calendar year may load that year's climate data, so a step can take a while.
    """
    if climate is None and pv_kw_at_datetime is None:
        from data.modeled_climate import ModeledClimateContext

        climate = ModeledClimateContext.for_house_profile(profile, kwp=kwp)
    start_dt = datetime.combine(start, time(0))
    end_dt = datetime.combine(end, time(23))
    hours = int((end_dt - start_dt).total_seconds() // 3600) + 1
    if hours <= 0:
        raise ValueError("Ungültiger Zeitraum für cons_data-Synthese.")

    default_baseload_kw = profile_baseload_kwh(profile) / 8760.0
    consumers = list(profile.get("consumers", []))
    consumer_ids = [_consumer_id(consumer, index) for index, consumer in enumerate(consumers)]
    timestamps = pd.date_range(start_dt, periods=hours, freq="h")
    # Air conditioning: a column of its own (the Grundlast above has it taken out).
    cooling_id = _cooling_column_id(profile)
    cooling_kw = _cooling_kw_for_timestamps(profile, cooling_id, timestamps, climate)
    # total_profile_csv is for HK Ist-vs-Modell only; SE/cons_data Basislast
    # matches HK Modell + MILP profile_spec (metric flat), not meter residual.

    rows: list[dict] = []
    reported_percent = -1
    for hour_index, ts in enumerate(timestamps):
        slot_dt = ts.to_pydatetime()
        reported_percent = _report_progress(progress, hour_index, hours, slot_dt, reported_percent)
        flex_vals = {
            cid: modeled_consumer_kw_at_datetime(
                consumers[index],
                slot_dt,
                climate=climate,
            )
            for index, cid in enumerate(consumer_ids)
        }
        if cooling_id is not None:
            flex_vals[cooling_id] = cooling_kw[hour_index]
        flex_sum = sum(flex_vals.values())
        hour_baseload = default_baseload_kw
        total_kw = hour_baseload + flex_sum
        if climate is not None:
            pv_kw = climate.pv_kw_at(slot_dt)
        else:
            pv_kw = pv_kw_at_datetime(slot_dt)
        rows.append(
            {
                "timestamp": ts,
                "total_kw": round(total_kw, 3),
                "baseload_kw": round(hour_baseload, 3),
                "pv_kw": pv_kw,
                "source": source,
                **{f"{cid}_kw": round(kw, 3) for cid, kw in flex_vals.items()},
            }
        )
    if progress is not None:
        progress(1.0, end_dt)
    return pd.DataFrame(rows).set_index("timestamp")
