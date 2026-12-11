"""Chart-1 display peel for earnie_role=known generics (Grundlast → named traces)."""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

import pandas as pd

from house_config.earnie_role import is_earnie_known
from house_config.planning_flex_bridge import (
    _allocate_chart_color_index,
    _used_chart_color_indices,
    split_planning_generic_consumers,
)


def _known_fixed_for_chart(house_profile: dict) -> list[dict]:
    """Fixed overlay consumers that get named Chart-1 peel (known only).

    ``earnie_role: manual`` is MILP-flex in SE; on Live, named bars come only
    from ``appliance_schedules.json`` (user-planned runs).

    When live absent is effective, opted-in known consumers are omitted (same
    skip set as the live baseload overlay).
    """
    fixed, _flex = split_planning_generic_consumers(house_profile)
    known = [consumer for consumer in fixed if is_earnie_known(consumer)]
    from optimizer.absent_mode import resolve_live_absent_skip_ids

    skip = resolve_live_absent_skip_ids(house_profile)
    if not skip:
        return known
    return [
        consumer
        for consumer in known
        if str(consumer.get("id") or "") not in skip
    ]


def _resolve_house_profile(house_profile: dict | None) -> dict:
    if house_profile is not None:
        return house_profile
    import config

    return (config.get_resolved_runtime_settings() or {}).get("_house_profile") or {}


def _slot_datetime(row: dict[str, Any]) -> datetime | None:
    raw = row.get("slot_datetime") or row.get("date")
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw
    try:
        return datetime.fromisoformat(str(raw))
    except ValueError:
        return None


def _row_has_logged_ist(row: dict[str, Any]) -> bool:
    """True for Produktiv-Log history slots (Ist columns present, incl. 0.0)."""
    for key in ("Ist Batterie-Leistung (kW)", "PV-Ist (kW)"):
        raw = row.get(key)
        if raw is None:
            continue
        try:
            number = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isnan(number):
            return True
    return False


def known_column_name(consumer: dict) -> str:
    label = str(consumer.get("label") or consumer.get("name") or consumer["id"])
    return f"{label} (kW)"


def known_as_chart_consumer(
    consumer: dict,
    *,
    chart_color_index: int,
) -> dict[str, Any]:
    """MILP-free Chart-stack entry for a known generic consumer."""
    return {
        "id": str(consumer["id"]),
        "name": str(consumer.get("label") or consumer["id"]),
        "chart_color_index": int(chart_color_index),
    }


def chart_known_generics(
    house_profile: dict | None = None,
    *,
    used_color_indices: set[int] | None = None,
) -> list[dict]:
    """Known generics as Chart consumers with allocated palette indices."""
    profile = _resolve_house_profile(house_profile)
    fixed = _known_fixed_for_chart(profile)
    if not fixed:
        return []
    used = set(used_color_indices or ())
    used |= _used_chart_color_indices(fixed)
    result: list[dict] = []
    for consumer in fixed:
        consumer_id = str(consumer["id"])
        raw = consumer.get("chart_color_index")
        if raw is None:
            index = _allocate_chart_color_index(used, consumer_id)
        else:
            try:
                index = int(raw)
            except (TypeError, ValueError):
                index = _allocate_chart_color_index(used, consumer_id)
        used.add(index)
        result.append(known_as_chart_consumer(consumer, chart_color_index=index))
    return result


def apply_known_generic_to_chart_rows(
    chart_rows: list[dict[str, Any]],
    *,
    house_profile: dict | None = None,
) -> None:
    """
    Split known power out of Verbrauch-Prognose into named kW columns.

    Uses CSV when ``use_profile_csv`` is active, otherwise the weekly schedule.
    Skips Produktiv-Log history slots (``Ist Batterie-Leistung`` / ``PV-Ist`` set)
    so assumed schedules cannot invent phantom bars or hide battery export.
    Manuals are not peeled here — use ``apply_appliance_schedules_to_chart_rows``.
    """
    if not chart_rows:
        return
    from data.consumption_profiles import modeled_consumer_kw_at_datetime

    profile = _resolve_house_profile(house_profile)
    fixed = _known_fixed_for_chart(profile)
    if not fixed:
        return

    for chart_row in chart_rows:
        slot = _slot_datetime(chart_row)
        if slot is None:
            continue
        if _row_has_logged_ist(chart_row):
            continue
        _peel_known_into_row(chart_row, slot, fixed, modeled_consumer_kw_at_datetime)


def _peel_known_into_row(
    chart_row: dict[str, Any],
    slot: datetime,
    fixed: list[dict],
    modeled_kw: Any,
) -> None:
    """Move each known consumer's scheduled kW out of the row's Verbrauch-Prognose."""
    baseload = float(chart_row.get("Verbrauch-Prognose (kW)", 0.0) or 0.0)
    # The peel splits the forecast: named bars never stack above it.
    remaining = max(0.0, baseload)
    moved_kw = 0.0
    for consumer in fixed:
        peeled = _known_peel_kw(chart_row, consumer, slot, remaining, modeled_kw)
        if peeled is None:
            continue
        chart_row[known_column_name(consumer)] = round(peeled, 3)
        remaining -= peeled
        moved_kw += peeled
    if moved_kw <= 1e-6:
        return
    chart_row["Verbrauch-Prognose (kW)"] = round(max(0.0, remaining), 3)


def _known_peel_kw(
    chart_row: dict[str, Any],
    consumer: dict,
    slot: datetime,
    remaining: float,
    modeled_kw: Any,
) -> float | None:
    """kW to peel for one consumer, or None when its column stays untouched."""
    col = known_column_name(consumer)
    scheduled = float(modeled_kw(consumer, slot) or 0.0)
    if scheduled <= 1e-9:
        return None
    if float(chart_row.get(col, 0.0) or 0.0) > 1e-9:
        return None
    peeled = min(scheduled, remaining)
    if peeled <= 1e-9:
        return None
    return peeled


def apply_known_generic_to_dataframe(
    df: pd.DataFrame,
    *,
    house_profile: dict | None = None,
) -> pd.DataFrame:
    """DataFrame wrapper for Chart-1 known peel."""
    if df is None or df.empty:
        return df
    rows = df.to_dict(orient="records")
    apply_known_generic_to_chart_rows(rows, house_profile=house_profile)
    out = pd.DataFrame.from_records(rows)
    # Keep original column order; append new known columns at the end.
    original = list(df.columns)
    extra = [col for col in out.columns if col not in original]
    return out.reindex(columns=original + extra)
