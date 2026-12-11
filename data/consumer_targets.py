"""
consumer_targets.py – Tagesziele (kWh) je flexiblem Verbraucher.

Kann Live-Loxone-IO lesen (daily_target_source=loxone); profile_manager bleibt datenneutral.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time

import pandas as pd

import config
from integrations import ehal_live
from settings.flexible_consumers import flex_kw_lookup
from . import profile_manager
from runtime_store.planning_clock import planning_now

logger = logging.getLogger(__name__)

LOXONE_DEBT_HOURS_EPS = 1e-6


def uses_loxone_debt_counter(consumer: dict) -> bool:
    """True wenn der Loxone-Schuldenzähler die alleinige Restquelle ist (ohne delivered-Abzug)."""
    return consumer.get("daily_target_source") == "loxone_remaining_hours"


def _loxone_remaining_hours_target_kwh(consumer: dict, hours: float | None) -> float:
    from settings.ehal_marker_resolve import marker_get_filter_remaining_hours

    cid = consumer["id"]
    loxone_name = marker_get_filter_remaining_hours(consumer)
    if hours is None:
        logger.warning(
            "Verbraucher '%s': Merker '%s' nicht lesbar — Verbraucher inaktiv.",
            cid,
            loxone_name or "get_filter_remaining_hours",
        )
        return 0.0
    if hours <= LOXONE_DEBT_HOURS_EPS:
        logger.warning(
            "Verbraucher '%s': Sollstunden=%.4f — Verbraucher inaktiv.",
            cid,
            hours,
        )
        return 0.0
    power = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    return float(hours) * power


def _historical_totals_for_date(target_date: date, cache: dict) -> dict[str, float]:
    """Logged day totals; empty for a day without cons_data rows (caller: configured target)."""
    if target_date not in cache:
        _, totals, _ = profile_manager.get_historical_day_data(target_date)
        if not totals:
            logger.warning(
                "Keine Verbrauchsdaten für %s in cons_data.csv — Tagesziele aus der "
                "Konfiguration (daily_target_kwh).",
                target_date,
            )
        cache[target_date] = totals
    return cache[target_date]


def _historical_target_kwh(
    consumer: dict,
    target_date: date,
    matrix: list | None,
    historical_cache: dict,
) -> float:
    """Historisches Tagesziel unabhängig von daily_target_source."""
    probe = dict(consumer)
    probe["daily_target_source"] = "historical"
    return _resolve_single_consumer_daily_target_kwh(
        probe, target_date, matrix, historical_cache
    )


def _target_from_thermal(
    consumer: dict,
    target_date: date,
    matrix: list | None,
    cache: dict,
) -> float:
    today = planning_now().date()
    if target_date != today:
        return _historical_target_kwh(consumer, target_date, matrix, cache)
    from optimizer.thermal_targets import (
        resolve_thermal_daily_target_kwh,
        thermal_rc_horizon_hours,
    )

    horizon = thermal_rc_horizon_hours(list(matrix)) if matrix else 24
    return resolve_thermal_daily_target_kwh(consumer, horizon=horizon)


def _target_from_config(consumer: dict, target_date: date, fallback: float) -> float:
    if consumer.get("charging_schedule", {}).get("enabled"):
        capacity_kwh = ehal_live.resolve_consumer_battery_capacity_kwh(consumer)
        computed = config.Config.target_kwh_from_day_schedule(
            consumer,
            datetime.combine(target_date, time(12, 0)),
            capacity_kwh=capacity_kwh,
        )
        if computed is not None:
            return computed
    return fallback


def _target_from_historical(
    consumer: dict,
    target_date: date,
    matrix: list | None,
    cache: dict,
    fallback: float,
) -> float:
    from optimizer.slot_duration import DEFAULT_DT_H, energy_kwh_from_kw

    cid = consumer["id"]
    if matrix:
        day_rows = [row for row in matrix if row.get("date") == target_date]
        if day_rows and any(row.get("expected_flex_kw") for row in day_rows):
            # Matrix rows are QH slots of mean kW: energy = sum(kW) * slot length.
            return energy_kwh_from_kw(
                (flex_kw_lookup(row.get("expected_flex_kw"), consumer) for row in day_rows),
                DEFAULT_DT_H,
            )
    totals = _historical_totals_for_date(target_date, cache)
    if cid in totals:
        return float(totals[cid])
    return fallback


def _target_from_loxone(
    consumer: dict,
    target_date: date,
    cache: dict,
    fallback: float,
) -> float:
    cid = consumer["id"]
    loxone_name = consumer.get("loxone_target_kwh_name", "")
    today = planning_now().date()
    if target_date == today:
        value = ehal_live.read_generic_value(loxone_name) if loxone_name else None
        if value is not None and value >= 0:
            return float(value)
        # Today's logged total is a partial day (future hours 0 kW): never a daily target.
        logger.warning(
            "Verbraucher '%s': Tagesziel aus Loxone-Merker '%s' nicht lesbar (Wert %r) — "
            "konfiguriertes Tagesziel %.3f kWh (daily_target_kwh).",
            cid,
            loxone_name or "loxone_target_kwh_name",
            value,
            fallback,
        )
        return fallback
    totals = _historical_totals_for_date(target_date, cache)
    if cid in totals:
        return float(totals[cid])
    return fallback


def _target_from_loxone_remaining_hours(
    consumer: dict,
    target_date: date,
    cache: dict,
    fallback: float,
) -> float:
    from settings.ehal_marker_resolve import marker_get_filter_remaining_hours

    cid = consumer["id"]
    loxone_name = marker_get_filter_remaining_hours(consumer)
    today = planning_now().date()
    if loxone_name and target_date == today:
        hours = ehal_live.read_generic_value(loxone_name)
        return _loxone_remaining_hours_target_kwh(consumer, hours)
    if not loxone_name and target_date == today:
        return _loxone_remaining_hours_target_kwh(consumer, None)
    totals = _historical_totals_for_date(target_date, cache)
    if cid in totals:
        return float(totals[cid])
    return fallback


def _resolve_single_consumer_daily_target_kwh(
    consumer: dict,
    target_date: date,
    matrix: list | None = None,
    historical_cache: dict | None = None,
) -> float:
    """
    Tagesziel (kWh) gemäß daily_target_source:
    config | historical | loxone | loxone_remaining_hours | thermal.
    """
    source = consumer.get("daily_target_source", "config")
    fallback = float(consumer.get("daily_target_kwh", 0.0) or 0.0)
    cache = historical_cache if historical_cache is not None else {}

    if source == "thermal":
        return _target_from_thermal(consumer, target_date, matrix, cache)
    if source == "config":
        return _target_from_config(consumer, target_date, fallback)
    if source == "historical":
        return _target_from_historical(consumer, target_date, matrix, cache, fallback)
    if source == "loxone":
        return _target_from_loxone(consumer, target_date, cache, fallback)
    if source == "loxone_remaining_hours":
        return _target_from_loxone_remaining_hours(
            consumer, target_date, cache, fallback
        )
    return fallback


def resolve_historical_consumer_daily_targets(target_date: date) -> dict[str, float]:
    """Geloggte Tagesenergie je Verbraucher aus cons_data (Szenario-Explorer / Backtesting).

    Raises :class:`data.profile_manager.MissingConsumptionDataError` when the day has no rows
    or misses hours in cons_data.csv: a logged day is not planned with invented zeros.
    """
    if isinstance(target_date, str):
        target_date = pd.to_datetime(target_date).date()
    elif isinstance(target_date, datetime):
        target_date = target_date.date()

    _, totals, _ = profile_manager.get_historical_day_data(target_date, require_complete=True)
    consumers = config.get_flexible_consumers(optimizer_only=True)
    return {c["id"]: float(totals.get(c["id"], 0.0)) for c in consumers}


def resolve_horizon_flex_targets_kwh(
    matrix: list, *, consumers: list | None = None
) -> dict[str, float]:
    """Summiert expected_flex_kw über den gesamten Planungshorizont.

    ``consumers``: flex consumers of the window (default: the live scenario's).
    """
    from optimizer.slot_duration import DEFAULT_DT_H

    if consumers is None:
        consumers = config.get_flexible_consumers(optimizer_only=True)
    totals = {c["id"]: 0.0 for c in consumers}
    for row in matrix:
        flex = row.get("expected_flex_kw") or {}
        for consumer in consumers:
            totals[consumer["id"]] += flex_kw_lookup(flex, consumer)
    dt = float(DEFAULT_DT_H)
    return {cid: round(kwh * dt, 3) for cid, kwh in totals.items()}


def _logged_totals_day(matrix: list | None, target_date: date | None) -> date:
    """Day of the logged totals: *target_date*, else the matrix's only date."""
    day = target_date
    if matrix and not day:
        dates = {row["date"] for row in matrix if row.get("date") is not None}
        if len(dates) == 1:
            day = next(iter(dates))
    if day is None:
        raise ValueError("Historische Tagesziele benötigen ein gültiges Datum.")
    return day


def resolve_consumer_daily_targets(
    matrix: list | None = None,
    target_date: date | None = None,
    prefer_logged_totals: bool = False,
) -> dict:
    """
    Tagesziele pro Verbraucher gemäß config.json.
    prefer_logged_totals=True: nur geloggte Tages-Summen (historischer Tag).
    """
    if prefer_logged_totals:
        return resolve_historical_consumer_daily_targets(_logged_totals_day(matrix, target_date))

    consumers = config.get_flexible_consumers(optimizer_only=True)
    historical_cache: dict = {}

    if matrix:
        dates = sorted({row["date"] for row in matrix if row.get("date") is not None})
        if len(dates) > 1:
            return {
                day: {
                    c["id"]: _resolve_single_consumer_daily_target_kwh(
                        c, day, matrix, historical_cache
                    )
                    for c in consumers
                }
                for day in dates
            }
        day = dates[0] if dates else (target_date or planning_now().date())
        return {
            c["id"]: _resolve_single_consumer_daily_target_kwh(c, day, matrix, historical_cache)
            for c in consumers
        }

    day = target_date or planning_now().date()
    return {
        c["id"]: _resolve_single_consumer_daily_target_kwh(c, day, None, historical_cache)
        for c in consumers
    }


def resolve_historical_baseline_targets_kwh(
    matrix: list | None = None,
    target_date: date | None = None,
) -> dict[str, float]:
    """Historische Tagesziele je Verbraucher (Vergleichsbasis für thermal active)."""
    consumers = config.get_flexible_consumers(optimizer_only=True)
    cache: dict = {}
    if matrix:
        dates = sorted({row["date"] for row in matrix if row.get("date") is not None})
        day = dates[0] if dates else (target_date or planning_now().date())
    else:
        day = target_date or planning_now().date()
    return {
        c["id"]: _historical_target_kwh(c, day, matrix, cache)
        for c in consumers
    }


def get_forecast_consumer_daily_targets(matrix: list) -> dict:
    """Legacy-Alias für resolve_consumer_daily_targets."""
    return resolve_consumer_daily_targets(matrix=matrix)
