"""Datenadapter für die drei Verbrauchs-UI-Modi."""
from __future__ import annotations

import functools
from dataclasses import replace

import pandas as pd

from data.consumption_profiles import build_modeled_hourly_kw_by_consumer
from data.cons_data_house_profile import (
    consumer_labels_for_ids,
    expected_cons_data_consumer_ids,
)
from data.modeled_temperatures import (
    build_modeled_temperature_series,
    heat_content_from_temperature_series,
    temperature_series_for_timestamps,
)
from ui.consumption_display.types import ConsumptionSeriesBundle
from ui.consumption_validation_charts import csv_series_to_monthly_kwh


def bundle_from_modeled_profile(
    profile: dict,
    *,
    hours: int | None = None,
) -> ConsumptionSeriesBundle:
    # UI "Leistungsprofil (Modell)": never use meter residual from total_profile_csv.
    model_profile = {**profile, "total_profile_csv": ""}
    resolved_hours = hours if hours is not None else 8760
    by_consumer = build_modeled_hourly_kw_by_consumer(model_profile, hours=resolved_hours)
    baseload = by_consumer.pop("baseload")
    timestamps = _hourly_timestamps(resolved_hours)
    labels = _consumer_labels_from_profile(profile)
    temp_series, temp_labels = build_modeled_temperature_series(
        profile, hours=resolved_hours
    )
    heat_content_series, heat_content_labels = heat_content_from_temperature_series(
        profile, temp_series
    )
    return ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series=by_consumer,
        baseload=baseload,
        consumer_labels=labels,
        temp_series=temp_series,
        temp_labels=temp_labels,
        heat_content_series=heat_content_series,
        heat_content_labels=heat_content_labels,
    )


def bundle_from_csv_validation(
    series: list[tuple[str, float]],
    profile: dict,
) -> ConsumptionSeriesBundle:
    """Ist = CSV; Modell = independent profile (not meter residual)."""
    from data.consumption_profiles import build_modeled_kw_for_timestamps

    timestamps = [ts for ts, _ in series]
    actual_total = [float(kw) for _, kw in series]
    by_consumer = build_modeled_kw_for_timestamps(profile, timestamps)
    baseload = by_consumer.pop("baseload")
    labels = _consumer_labels_from_profile(profile)
    temp_series, temp_labels = temperature_series_for_timestamps(profile, timestamps)
    heat_content_series, heat_content_labels = heat_content_from_temperature_series(
        profile, temp_series
    )
    return ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series=by_consumer,
        baseload=baseload,
        actual_total=actual_total,
        consumer_labels=labels,
        temp_series=temp_series,
        temp_labels=temp_labels,
        heat_content_series=heat_content_series,
        heat_content_labels=heat_content_labels,
    )


def bundle_from_cons_data(df: pd.DataFrame) -> ConsumptionSeriesBundle:
    if df.empty:
        raise ValueError("cons_data DataFrame ist leer.")
    timestamps = [ts.strftime("%Y-%m-%d %H:%M:%S") for ts in df.index]
    consumer_ids = _cons_data_consumer_ids(df)
    consumer_series = {
        cid: df[f"{cid}_kw"].astype(float).tolist() for cid in consumer_ids
    }
    baseload = df["baseload_kw"].astype(float).tolist()
    pv = df["pv_kw"].astype(float).tolist() if "pv_kw" in df.columns else None
    labels = consumer_labels_for_ids(consumer_ids)
    return ConsumptionSeriesBundle(
        timestamps=timestamps,
        consumer_series=consumer_series,
        baseload=baseload,
        pv=pv,
        consumer_labels=labels,
    )


def collect_unique_planning_pv(scenarios: dict[str, dict]) -> list[dict]:
    """Union of ``_planning_pv_systems`` across scenarios (dedupe by id, first wins)."""
    ordered: list[dict] = []
    seen: set[str] = set()
    for settings in scenarios.values():
        if not isinstance(settings, dict):
            continue
        planning = settings.get("_planning_pv_systems")
        if not isinstance(planning, list):
            continue
        for item in planning:
            if not isinstance(item, dict):
                continue
            pv_id = str(item.get("id") or "").strip()
            if not pv_id or pv_id in seen:
                continue
            seen.add(pv_id)
            ordered.append(dict(item))
    return ordered


def pv_config_key(pv_ids: frozenset[str] | set[str] | list[str]) -> str:
    """Stable key for a unique PV configuration (sorted ids joined by ``+``)."""
    return "+".join(sorted(pv_ids))


def joined_pv_config_label(pv_ids: frozenset[str] | set[str], labels: dict[str, str]) -> str:
    """Joined legend name: labels sorted alphabetically, separated by `` + ``."""
    return " + ".join(sorted(str(labels.get(pv_id) or pv_id) for pv_id in pv_ids))


def _planning_pv_ids(settings: dict) -> frozenset[str]:
    planning = settings.get("_planning_pv_systems")
    if not isinstance(planning, list):
        return frozenset()
    ids: set[str] = set()
    for item in planning:
        if not isinstance(item, dict):
            continue
        pv_id = str(item.get("id") or "").strip()
        if pv_id:
            ids.add(pv_id)
    return frozenset(ids)


def collect_unique_pv_configs(scenarios: dict[str, dict]) -> list[frozenset[str]]:
    """Unique frozensets of PV ids across scenarios (first-seen order)."""
    ordered: list[frozenset[str]] = []
    seen: set[frozenset[str]] = set()
    for settings in scenarios.values():
        if not isinstance(settings, dict):
            continue
        config = _planning_pv_ids(settings)
        if not config or config in seen:
            continue
        seen.add(config)
        ordered.append(config)
    return ordered


def _sum_hourly_series(series_list: list[list[float]]) -> list[float]:
    if not series_list:
        return []
    length = len(series_list[0])
    return [sum(series[index] for series in series_list) for index in range(length)]


def _scenario_plans_pv(settings: object, pv_id: str) -> bool:
    planning = settings.get("_planning_pv_systems") if isinstance(settings, dict) else None
    return isinstance(planning, list) and any(
        isinstance(item, dict) and str(item.get("id") or "").strip() == pv_id
        for item in planning
    )


def _scenario_settings_for_pv(
    scenarios: dict[str, dict],
    pv_id: str,
    *,
    prefer_scenario_id: str | None,
) -> dict | None:
    if prefer_scenario_id and prefer_scenario_id in scenarios:
        settings = scenarios[prefer_scenario_id]
        if _scenario_plans_pv(settings, pv_id):
            return settings
    for settings in scenarios.values():
        if _scenario_plans_pv(settings, pv_id):
            return settings
    return None


def _modeled_pv_by_system(
    timestamps: list[str],
    unique: list[dict],
    scenarios: dict[str, dict],
    live_scenario_id: str | None,
) -> tuple[dict[str, list[float]], dict[str, str]]:
    from datetime import datetime

    from data.modeled_climate import ModeledClimateContext

    slots = [datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") for ts in timestamps]
    by_system: dict[str, list[float]] = {}
    labels: dict[str, str] = {}
    for pv in unique:
        pv_id = str(pv.get("id") or "").strip()
        if not pv_id:
            continue
        settings = _scenario_settings_for_pv(
            scenarios,
            pv_id,
            prefer_scenario_id=live_scenario_id,
        )
        if settings is None:
            raise ValueError(f"PV-Feld '{pv_id}': in keinem Szenario aufgelöst.")
        single = dict(settings)
        single["_planning_pv_systems"] = [pv]
        climate = ModeledClimateContext.from_scenario(single)
        series_map = climate.pv_kw_by_system_for_slots(slots)
        values = series_map.get(pv_id)
        if values is None:
            raise ValueError(f"PV-Feld '{pv_id}': keine modellierte PV-Leistung berechnet.")
        by_system[pv_id] = values
        labels[pv_id] = str(pv.get("label") or pv_id)
    return by_system, labels


def with_modeled_pv_from_all_scenarios(
    bundle: ConsumptionSeriesBundle,
    scenarios: dict[str, dict] | None,
    *,
    live_scenario_id: str | None = None,
) -> ConsumptionSeriesBundle:
    """Attach per-PV series plus unique config sums across scenarios."""
    if not scenarios or not bundle.timestamps:
        return bundle
    unique = collect_unique_planning_pv(scenarios)
    if not unique:
        return bundle

    by_system, labels = _modeled_pv_by_system(
        bundle.timestamps, unique, scenarios, live_scenario_id
    )
    if not by_system:
        return bundle

    by_config: dict[str, list[float]] = {}
    config_labels: dict[str, str] = {}
    for config in collect_unique_pv_configs(scenarios):
        available = frozenset(pv_id for pv_id in config if pv_id in by_system)
        if not available:
            continue
        key = pv_config_key(available)
        by_config[key] = _sum_hourly_series([by_system[pv_id] for pv_id in sorted(available)])
        config_labels[key] = joined_pv_config_label(available, labels)

    return replace(
        bundle,
        pv_by_system=by_system,
        pv_system_labels=labels,
        pv_by_config=by_config,
        pv_config_labels=config_labels,
    )


def _scenario_house_pv_csv(settings: object) -> str:
    if not isinstance(settings, dict):
        return ""
    house = settings.get("_house_profile")
    if not isinstance(house, dict):
        return ""
    return str(house.get("pv_profile_csv", "") or "").strip()


def _resolve_pv_profile_csv_path(
    profile: dict | None,
    scenarios: dict[str, dict] | None,
) -> str:
    if isinstance(profile, dict):
        path = str(profile.get("pv_profile_csv", "") or "").strip()
        if path:
            return path
    if scenarios:
        for settings in scenarios.values():
            path = _scenario_house_pv_csv(settings)
            if path:
                return path
    return ""


def with_imported_pv_overlay(
    bundle: ConsumptionSeriesBundle,
    *,
    profile: dict | None = None,
    scenarios: dict[str, dict] | None = None,
) -> ConsumptionSeriesBundle:
    """Attach house-profile ``pv_profile_csv`` as dotted overlay (plot only).

    Hours the CSV does not cover are NaN, so the charts draw a gap there instead of
    a zero line, and monthly sums can tell partial months apart.
    """
    if not bundle.timestamps:
        return bundle
    path = _resolve_pv_profile_csv_path(profile, scenarios)
    if not path:
        return bundle
    from datetime import datetime
    from pathlib import Path

    from data.consumption_profiles import csv_kw_at_datetime_or_none

    if not Path(path).is_file():
        raise FileNotFoundError(f"PV-Import-CSV (pv_profile_csv) nicht gefunden: {path}")
    values = []
    for ts in bundle.timestamps:
        kw = csv_kw_at_datetime_or_none(path, datetime.strptime(ts, "%Y-%m-%d %H:%M:%S"))
        values.append(float("nan") if kw is None else kw)
    return replace(bundle, pv_imported=values)


def actual_monthly_from_csv(series: list[tuple[str, float]]) -> dict[str, float]:
    return csv_series_to_monthly_kwh(series)


def _cons_data_consumer_ids(df: pd.DataFrame) -> list[str]:
    skip = {"total", "baseload", "pv"}
    present = [
        col[: -len("_kw")]
        for col in df.columns
        if col.endswith("_kw") and col[: -len("_kw")] not in skip
    ]
    configured = expected_cons_data_consumer_ids()
    matched = [cid for cid in configured if f"{cid}_kw" in df.columns]
    if matched or not present:
        return matched
    # No consumer of the house profile in the file: taking every ``*_kw`` column would show
    # consumers the profile does not know (review ui 27; decision 2026-11-30: fail loud).
    raise ValueError(
        "cons_data.csv passt nicht zum Hausprofil: Spalten "
        + ", ".join(f"{cid}_kw" for cid in present)
        + " gehören zu keinem Verbraucher des Hausprofils"
        + (f" ({', '.join(configured)})" if configured else " (keine Verbraucher)")
        + ". cons_data.csv im Hauskonfigurator neu erzeugen."
    )


def _consumer_labels_from_profile(profile: dict) -> dict[str, str]:
    from house_config.house_cooling import cooling_consumer, cooling_id

    labels: dict[str, str] = {"baseload": "Basislast"}
    for consumer in profile.get("consumers", []):
        cid = consumer.get("id") or consumer.get("label")
        if cid:
            labels[str(cid)] = str(consumer.get("label") or cid)
    carrier = cooling_consumer(profile)
    if carrier is not None:
        labels[cooling_id(carrier)] = "Klimaanlage"
    return labels


def _hourly_timestamps(hours: int) -> list[str]:
    from data.consumption_profiles import modeled_profile_ref_start

    return list(_hourly_timestamps_from(modeled_profile_ref_start(), hours))


@functools.lru_cache(maxsize=4)
def _hourly_timestamps_from(start, hours: int) -> tuple[str, ...]:
    """Formatted once per (reference year, hours): every bundle build reuses it."""
    from datetime import timedelta

    return tuple(
        (start + timedelta(hours=index)).strftime("%Y-%m-%d %H:%M:%S")
        for index in range(hours)
    )
