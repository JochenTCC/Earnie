"""
live_consumption.py – Read-only Live-Snapshot aus Loxone für app.py (Sankey, What-if).

Schreibt keine cons_data; nur Lesen über ehal_live.
"""
from __future__ import annotations

import copy
import logging
import statistics
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import config
from data.live_pv_slot import apply_measured_pv_by_system
from integrations import ehal_live
from optimizer.filter_context import filter_schedule_enabled
from settings.flexible_consumers import flex_kw_to_canonical

logger = logging.getLogger(__name__)

_DEAD_TELEMETRY_EPS = 1e-6

# Samples of this time decide on the base load the plan starts with. The grid meter of a smart
# home can follow a device by most of a minute (seen live: about 50 s), so the readings of one
# moment may not fit together; over five minutes such a stretch stays in the minority.
STEADY_BASELOAD_WINDOW_SEC = 5 * 60
_MIN_STEADY_READINGS = 3
_BASELOAD_TOLERANCE_KW = 0.15  # meters that agree still differ by this much


def is_dead_telemetry_snapshot(snapshot: dict[str, Any] | None) -> bool:
    """
    True when live meters all read exactly zero (EHAL/Loxone outage pattern).

    Observed in prod when Chart 1 shows empty history bars despite present log slots.
    """
    if not snapshot:
        return False
    for key in ("house_kw", "pv_kw", "grid_kw", "battery_kw"):
        if abs(float(snapshot.get(key, 0.0) or 0.0)) > _DEAD_TELEMETRY_EPS:
            return False
    return True


def reject_live_matrix_snapshot_reason(snapshot: dict[str, Any] | None) -> str | None:
    """Why a live snapshot must not overwrite the forecast matrix (or None if OK).

    Negative ``house_kw`` collapses ``baseload_kw`` to 0 via ``max(0, house-flex)``
    and can flip full-control from Entladesperre to Automatik (dump 20261011_082448).
    """
    if not snapshot:
        return None
    if is_dead_telemetry_snapshot(snapshot):
        return "all_zero"
    if float(snapshot.get("house_kw") or 0.0) < 0.0:
        return "negative_house"
    return None


def build_consumption_snapshot(
    live_power: dict[str, float],
    flex_kw: dict[str, float],
) -> dict[str, Any]:
    """Snapshot aus bereits gelesenen Live-Werten (kein weiterer API-Call)."""
    flex_sum = round(sum(flex_kw.values()), 3)
    house = float(live_power["house"])
    baseload = round(max(0.0, house - flex_sum), 3)
    return {
        "house_kw": round(house, 3),
        "baseload_kw": baseload,
        "flex_kw": flex_kw,
        "flex_sum_kw": flex_sum,
        "pv_kw": float(live_power["pv"]),
        "grid_kw": float(live_power["grid"]),
        "battery_kw": float(live_power["battery"]),
    }


def steady_baseload_kw(
    snapshot: dict[str, Any], samples: list[dict[str, Any]]
) -> float | None:
    """Base load to plan with: median over ``samples`` and the reading of now.

    House minus the devices of ``snapshot``, per sample and not cut off at 0. A sample holds
    only measured devices: one that is missing there and takes power now makes the sample not
    comparable, one at 0 now (also a device without a meter) counts as 0. Samples of a meter
    outage (all exactly 0) are left out. With fewer than three readings the one of now counts.
    ``None``: the devices take more than the house gets, so their readings say nothing about
    the base load. Without measured devices the house is the base load, nothing to compare.
    """
    devices = snapshot["flex_kw"]
    now_kw = float(snapshot["house_kw"]) - sum(devices.values())
    if not devices:
        return now_kw
    readings = [now_kw]
    for sample in samples:
        if is_dead_telemetry_snapshot(sample):
            continue
        measured = sample.get("flex_kw") or {}
        if all(cid in measured or not kw for cid, kw in devices.items()):
            taken = sum(measured.get(cid, 0.0) for cid in devices)
            readings.append(float(sample["house_kw"]) - taken)
    kw = statistics.median(readings) if len(readings) >= _MIN_STEADY_READINGS else now_kw
    return None if kw < -_BASELOAD_TOLERANCE_KW else round(max(0.0, kw), 3)


def _ui_slot_datetime() -> datetime:
    """Aktueller Zeitpunkt für Live-UI (Filter-Inferenz im nativen Fenster), Planungszeitzone."""
    return datetime.now(tz=ZoneInfo(config.get_planning_timezone()))


def _filter_contexts_from_config_fallback() -> dict[str, dict]:
    """Minimale Fenster-Infos aus config_fallback, wenn run_state keine hat."""
    contexts: dict[str, dict] = {}
    for consumer in config.get_flexible_consumers():
        if not filter_schedule_enabled(consumer):
            continue
        fallback = (consumer.get("filter_schedule") or {}).get("config_fallback") or {}
        start = fallback.get("native_start_hour")
        duration = fallback.get("native_duration_hours")
        if start is None or duration is None:
            continue
        contexts[consumer["id"]] = {
            "native_start_hour": float(start),
            "native_duration_hours": float(duration),
            "source_label": "config_fallback",
        }
    return contexts


def filter_contexts_for_ui(main_state: dict[str, Any] | None) -> dict[str, dict] | None:
    """Filter-Fenster für Live-UI: run_state oder config_fallback."""
    if main_state:
        stored = main_state.get("filter_contexts")
        if stored:
            return stored
    fallback = _filter_contexts_from_config_fallback()
    return fallback or None


def fetch_live_flex_kw_for_ui(main_state: dict[str, Any] | None = None) -> dict[str, float]:
    """
    Flex-Leistungen für Sankey/Live-UI mit Filter-Inferenz (Fall B).

    Nutzt filter_contexts aus dem letzten Produktiv-Lauf oder config_fallback.
    """
    return ehal_live.resolve_flexible_consumers_live_power(
        filter_contexts=filter_contexts_for_ui(main_state),
        slot_datetime=_ui_slot_datetime(),
    ).kw


def fetch_live_consumption_snapshot(
    main_state: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    Aktueller Verbrauchs-Snapshot: Haus gesamt, Grundlast, Flex je id, PV/Netz/Batterie.

    PV/Netz/Batterie aus ``ehal_live.read_live_power_kw`` (EHAL-Adapter, wie das
    Live-Sankey); ``None``, wenn der EHAL-Read fehlschlägt (geloggt).
    """
    live_power = ehal_live.read_live_power_kw()
    if live_power is None:
        return None
    flex_kw = fetch_live_flex_kw_for_ui(main_state)
    return build_consumption_snapshot(live_power, flex_kw)


def apply_live_snapshot_to_matrix(
    matrix: list,
    snapshot: dict[str, Any],
    hour_index: int = 0,
    *,
    baseload_kw: float | None,
) -> list:
    """Ersetzt die aktuelle Stunde in der Optimierungsmatrix durch Live-Messwerte.

    ``baseload_kw`` ``None``: the base load of the forecast stays (``steady_baseload_kw``).
    """
    if not matrix or not snapshot:
        return matrix
    if hour_index < 0 or hour_index >= len(matrix):
        return matrix

    updated = copy.deepcopy(matrix)
    row = updated[hour_index]
    if baseload_kw is not None:
        row["expected_p_act"] = baseload_kw
    row["expected_p_total"] = round(
        float(row["expected_p_act"]) + sum(snapshot["flex_kw"].values()), 3
    )
    row["expected_flex_kw"] = flex_kw_to_canonical(
        snapshot["flex_kw"],
        config.get_flexible_consumers(),
    )
    row["expected_p_pv"] = snapshot["pv_kw"]
    apply_measured_pv_by_system(row, snapshot)
    row["consumption_mode"] = "live_snapshot"
    return updated
