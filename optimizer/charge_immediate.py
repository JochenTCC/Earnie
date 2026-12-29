"""Sofort-Laden (E-Auto_SOFORT_LADEN): fixer Verbraucher, keine MILP-Planung."""
from __future__ import annotations

import copy
import logging
import math
from typing import Any

import config
from integrations import ehal_live
from optimizer.consumer_power import power_limits_kw
from integrations.loxone_value_parse import parse_binary_value
from optimizer.ev_soc_tracking import fetch_loxone_actual_soc_percent
from optimizer.slot_duration import SLOTS_PER_HOUR
from settings.ehal_marker_resolve import (
    marker_charge_immediate,
    resolve_get_evcs_limit_soc,
)
from settings.flexible_consumers import (
    flex_kw_lookup,
    flex_kw_pop_for_consumer,
    flex_kw_to_canonical,
    target_kwh_from_rest_soc,
)

logger = logging.getLogger(__name__)

_SECONDS_PER_HOUR = 3600.0
_MIN_PLANNED_KW = 1.0
_PLANNED_TARGET_SOURCES = ("config", "loxone")


def fetch_charge_immediate_switch(consumer: dict) -> bool | None:
    io_name = marker_charge_immediate(consumer)
    if not io_name:
        return None
    return parse_binary_value(ehal_live.read_generic_value(io_name))


def charging_power_threshold_kw() -> float:
    return float(config.get_threshold_power())


def _energy_to_limit_kwh(
    consumer: dict,
    base_context: dict,
    *,
    capacity: float,
    actual_soc: float | None,
    session: dict | None,
) -> float | None:
    from .charging_session import charging_session_remaining_kwh

    label = consumer.get("name") or consumer.get("id")
    if actual_soc is None:
        target_kwh = base_context.get("target_kwh")
        if target_kwh is None:
            logger.warning(
                "%s: Sofort-Laden — Ist-SOC fehlt und kein target_kwh.",
                label,
            )
            return None
        return charging_session_remaining_kwh(
            {"soc_unknown": True},
            daily_target=float(target_kwh),
            delivered_kwh=float((session or {}).get("delivered_kwh") or 0.0),
            session=session,
        )
    try:
        limit_soc = resolve_get_evcs_limit_soc(consumer)
    except ValueError as exc:
        logger.warning("%s: %s", label, exc)
        return None
    energy = target_kwh_from_rest_soc(
        consumer,
        actual_soc,
        capacity_kwh=capacity,
        limit_soc_percent=limit_soc,
    )
    return None if energy is None else float(energy)


def _planned_kw(live_kw: float | None, max_kw: float) -> float:
    if live_kw is not None and float(live_kw) >= min(_MIN_PLANNED_KW, 0.5 * max_kw):
        return float(live_kw)
    return float(max_kw)


def _charge_power_for_remaining(
    *,
    live_kw: float | None,
    max_kw: float,
    label: object,
) -> float | None:
    power_kw = _planned_kw(live_kw, max_kw)
    if power_kw <= 1e-9:
        logger.warning(
            "%s: Sofort-Laden — Ladeleistung <= 0, Restzeit nicht berechenbar.",
            label,
        )
        return None
    return power_kw


def compute_immediate_remaining_seconds(
    consumer: dict,
    base_context: dict,
    *,
    live_kw: float | None,
    max_kw: float,
    session: dict | None = None,
) -> float | None:
    """Restzeit Sofortladen (s)."""
    label = consumer.get("name") or consumer.get("id")
    capacity = ehal_live.resolve_consumer_battery_capacity_kwh(consumer)
    if capacity is None:
        logger.warning(
            "%s: Sofort-Laden — Akkukapazität fehlt, Restzeit nicht berechenbar.",
            label,
        )
        return None
    energy_kwh = _energy_to_limit_kwh(
        consumer,
        base_context,
        capacity=float(capacity),
        actual_soc=fetch_loxone_actual_soc_percent(consumer),
        session=session,
    )
    if energy_kwh is None:
        return None
    power_kw = _charge_power_for_remaining(
        live_kw=live_kw, max_kw=max_kw, label=label
    )
    if power_kw is None:
        return None
    return energy_kwh / power_kw * _SECONDS_PER_HOUR


def is_immediate_charging_active(
    consumer: dict,
    base_context: dict,
    *,
    switch_on: bool | None,
    live_kw: float | None,
) -> bool:
    if not switch_on or not marker_charge_immediate(consumer):
        return False
    if base_context.get("plugged_in") is not True:
        return False

    threshold = charging_power_threshold_kw()
    if live_kw is not None and live_kw >= threshold:
        return True

    if base_context.get("soc_unknown"):
        return True
    target_kwh = base_context.get("target_kwh")
    return target_kwh is not None and float(target_kwh) > threshold


def immediate_horizon_slots(remaining_seconds: float | None, matrix_horizon: int) -> int:
    """Number of 15-minute slots with immediate charging."""
    if remaining_seconds is None or remaining_seconds <= 0:
        return 0
    hours = float(remaining_seconds) / _SECONDS_PER_HOUR
    slots = int(math.ceil(hours * SLOTS_PER_HOUR - 1e-9))
    return min(max(0, slots), int(matrix_horizon))


def _measured_kw(live_kw: float | None) -> float:
    if live_kw is None or float(live_kw) < charging_power_threshold_kw():
        return 0.0
    return round(float(live_kw), 3)


def build_immediate_context(
    consumer: dict,
    base_context: dict,
    *,
    live_kw: float | None,
    max_kw: float,
    horizon_slots: int,
    remaining_seconds: float | None,
) -> dict:
    measured_kw = _measured_kw(live_kw)
    current_kw = measured_kw or round(max_kw, 3)
    seconds = None if remaining_seconds is None else round(float(remaining_seconds), 1)
    hours = None if seconds is None else round(float(remaining_seconds) / _SECONDS_PER_HOUR, 2)

    return {
        **base_context,
        "active": False,
        "immediate_charge": True,
        "skip_loxone_output": True,
        "immediate_charge_kw": round(_planned_kw(live_kw, max_kw), 3),
        "immediate_charge_current_kw": current_kw,
        "immediate_measured_kw": measured_kw,
        "immediate_horizon_slots": int(horizon_slots),
        "immediate_remaining_seconds": seconds,
        "immediate_remaining_hours": hours,
        "source_label": "loxone (Sofort laden, Volllast)",
    }


def _log_immediate_context(consumer: dict, result: dict) -> None:
    if result["immediate_remaining_seconds"] is None:
        logger.warning(
            "%s: Sofort-Laden aktiv, aber Restladezeit nicht berechenbar "
            "(Ist-SOC / Leistung) – geplant ist nur die gemessene Leistung dieser Viertelstunde.",
            consumer["name"],
        )
        return
    logger.info(
        "%s: Sofort-Laden aktiv (%s=1) – %.2f kW fix für noch %.2f h "
        "(%s s, %s Slots), keine flexible MILP-Planung.",
        consumer["name"],
        marker_charge_immediate(consumer),
        result["immediate_charge_kw"],
        result["immediate_remaining_hours"],
        int(result["immediate_remaining_seconds"]),
        result["immediate_horizon_slots"],
    )


def _read_live_kw(consumer: dict) -> float | None:
    if ehal_live.is_ehal_network_backend():
        return ehal_live.fetch_network_flex_live_kw([consumer]).get(consumer["id"])
    return ehal_live.resolve_consumer_live_power_kw(consumer)


def enrich_context_with_immediate_charge(
    consumer: dict,
    context: dict,
    *,
    live_kw: float | None,
    horizon: int,
    session: dict | None = None,
) -> dict:
    if not marker_charge_immediate(consumer):
        return context
    if consumer.get("daily_target_source") not in _PLANNED_TARGET_SOURCES:
        return context

    switch_on = fetch_charge_immediate_switch(consumer)
    if live_kw is None:
        live_kw = _read_live_kw(consumer)

    if not is_immediate_charging_active(
        consumer, context, switch_on=switch_on, live_kw=live_kw
    ):
        return context

    _, max_kw = power_limits_kw(consumer)
    remaining_seconds = compute_immediate_remaining_seconds(
        consumer, context, live_kw=live_kw, max_kw=max_kw, session=session
    )
    horizon_slots = immediate_horizon_slots(remaining_seconds, horizon)
    if horizon_slots <= 0:
        if remaining_seconds is not None and not context.get("soc_unknown"):
            logger.info(
                "%s: Sofort-Laden aktiv, Ladelimit erreicht – keine Planung.", consumer["name"]
            )
            return context
        horizon_slots = min(1, int(horizon)) if _measured_kw(live_kw) > 0 else 0

    result = build_immediate_context(
        consumer,
        context,
        live_kw=live_kw,
        max_kw=max_kw,
        horizon_slots=horizon_slots,
        remaining_seconds=remaining_seconds,
    )
    _log_immediate_context(consumer, result)
    return result


def _fixed_kw_for_slot(
    t: int,
    *,
    max_kw: float,
    current_kw: float,
    flex_eauto: float,
) -> float:
    if t == 0:
        if flex_eauto > 0:
            return max(current_kw, flex_eauto)
        return current_kw
    return max_kw


def apply_immediate_charge_to_matrix(
    matrix: list[dict[str, Any]],
    contexts: dict[str, dict],
    consumers: list | None = None,
) -> list:
    """Verlagert E-Auto-Last von flex in Grundlast für die Planungsmatrix."""
    if not matrix:
        return matrix

    source = consumers if consumers is not None else config.get_flexible_consumers(
        optimizer_only=True
    )
    updated = copy.deepcopy(matrix)
    horizon = len(updated)

    for consumer in source:
        cid = consumer["id"]
        ctx = contexts.get(cid) or {}
        if not ctx.get("immediate_charge"):
            continue

        max_kw = float(ctx["immediate_charge_kw"])
        current_kw = float(ctx.get("immediate_charge_current_kw", max_kw))
        slots = int(ctx["immediate_horizon_slots"])

        for t in range(min(slots, horizon)):
            row = updated[t]
            flex = dict(row.get("expected_flex_kw") or {})
            flex_eauto = flex_kw_pop_for_consumer(flex, consumer)
            add_kw = _fixed_kw_for_slot(
                t, max_kw=max_kw, current_kw=current_kw, flex_eauto=flex_eauto
            )
            row["expected_p_act"] = round(float(row.get("expected_p_act", 0.0)) + add_kw, 3)
            row["expected_flex_kw"] = flex
            total_flex = sum(float(v or 0.0) for v in flex.values())
            row["expected_p_total"] = round(float(row.get("expected_p_act", 0.0)) + total_flex, 3)

    return updated


def live_flex_kw_from_matrix(matrix: list) -> dict[str, float] | None:
    if not matrix or matrix[0].get("consumption_mode") != "live_snapshot":
        return None
    flex = matrix[0].get("expected_flex_kw")
    if not isinstance(flex, dict) or not flex:
        return None
    return flex_kw_to_canonical(flex, config.get_flexible_consumers(optimizer_only=True))


def prepare_optimization_matrix(
    matrix: list,
    consumer_daily_targets_kwh: dict | None = None,
    *,
    consumers: list | None = None,
) -> tuple[list, dict[str, dict], dict[str, float]]:
    """Ladekontexte auflösen und Sofort-Laden in die Optimierungsmatrix einrechnen."""
    from data import consumer_targets
    from .charging_context import resolve_charging_contexts

    targets = consumer_daily_targets_kwh
    if targets is None:
        targets = consumer_targets.resolve_consumer_daily_targets(matrix=matrix)

    live_flex_kw = live_flex_kw_from_matrix(matrix)
    live_consumers = consumers
    if live_consumers is None and live_flex_kw is not None:
        live_consumers = ehal_live.consumers_with_live_nominal_power()

    contexts = resolve_charging_contexts(
        matrix,
        targets,
        live_flex_kw=live_flex_kw,
        consumers=live_consumers,
    )
    prepared = apply_immediate_charge_to_matrix(matrix, contexts, live_consumers)
    from optimizer.appliance_schedule import apply_appliance_schedules_to_matrix
    from runtime_store.appliance_schedules import purge_expired

    schedules = purge_expired()
    prepared = apply_appliance_schedules_to_matrix(prepared, schedules)
    return prepared, contexts, targets


def immediate_charge_kw_for_hour(hour_index: int, ctx: dict) -> float:
    """Immediate charging power of one chart or matrix slot [kW]."""
    if not ctx.get("immediate_charge"):
        return 0.0
    slots = int(ctx.get("immediate_horizon_slots", 0))
    if hour_index < 0 or hour_index >= slots:
        return 0.0
    if hour_index == 0:
        return float(ctx.get("immediate_charge_current_kw", ctx.get("immediate_charge_kw", 0.0)))
    return float(ctx.get("immediate_charge_kw", 0.0))


def shown_immediate_charge_kw(
    consumer: dict,
    hour_index: int,
    charging_contexts: dict[str, dict],
    *,
    flex_live_kw: dict[str, float] | None = None,
) -> float:
    """Immediate charging power of a consumer in one slot [kW]; 0 when it does not charge immediately."""
    ctx = charging_contexts.get(consumer["id"]) or {}
    kw = immediate_charge_kw_for_hour(hour_index, ctx)
    if hour_index == 0 and flex_live_kw is not None and ctx.get("immediate_charge"):
        live = flex_kw_lookup(flex_live_kw, consumer)
        if live >= charging_power_threshold_kw():
            kw = max(kw, float(live))
    return kw if kw > 1e-6 else 0.0


def set_immediate_charge_columns(
    chart_row: dict,
    hour_index: int,
    charging_contexts: dict[str, dict] | None,
    *,
    flex_live_kw: dict[str, float] | None = None,
) -> float:
    """Set power and marker of immediate charging in a chart row; returns their sum [kW]."""
    from optimizer.targets import (
        consumer_column_name,
        consumer_immediate_charge_column_name,
    )

    if not charging_contexts:
        return 0.0
    total_kw = 0.0
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        kw = shown_immediate_charge_kw(
            consumer, hour_index, charging_contexts, flex_live_kw=flex_live_kw
        )
        chart_row[consumer_immediate_charge_column_name(consumer)] = int(kw > 0.0)
        if kw > 0.0:
            chart_row[consumer_column_name(consumer)] = round(kw, 2)
        total_kw += kw
    return total_kw


def apply_immediate_charge_chart_display(
    chart_row: dict,
    hour_index: int,
    charging_contexts: dict[str, dict] | None,
    *,
    flex_live_kw: dict[str, float] | None = None,
) -> None:
    """Zeigt Sofort-Laden als Flex-Balken (Karo-Schraffur), Grundlast ohne E-Auto-Anteil."""
    moved_kw = set_immediate_charge_columns(
        chart_row, hour_index, charging_contexts, flex_live_kw=flex_live_kw
    )
    if moved_kw <= 0.0:
        return

    chart_row["Verbrauch-Prognose (kW)"] = round(
        float(chart_row["Verbrauch-Prognose (kW)"]) - moved_kw,
        2,
    )
    from optimizer.sim_chart_rows import sync_chart_row_netzbezug

    sync_chart_row_netzbezug(chart_row)


def apply_immediate_charge_to_chart_rows(
    chart_rows: list[dict],
    charging_contexts: dict[str, dict] | None,
    *,
    flex_live_kw: dict[str, float] | None = None,
) -> None:
    """Wendet Sofort-Laden-Darstellung auf alle Chart-Zeilen an (in-place)."""
    if not chart_rows or not charging_contexts:
        return
    for hour_index, chart_row in enumerate(chart_rows):
        live = flex_live_kw if hour_index == 0 else None
        apply_immediate_charge_chart_display(
            chart_row,
            hour_index,
            charging_contexts,
            flex_live_kw=live,
        )


def immediate_charging_labels(contexts: dict[str, dict]) -> list[str]:
    """Kurztexte für UI/Logs bei aktivem Sofort-Laden."""
    labels: list[str] = []
    for cid, ctx in contexts.items():
        if not ctx.get("immediate_charge"):
            continue
        remaining_h = ctx.get("immediate_remaining_hours")
        if remaining_h is not None:
            labels.append(
                f"{cid}: {ctx.get('immediate_charge_kw')} kW fix "
                f"(noch {remaining_h} h)"
            )
        else:
            labels.append(
                f"{cid}: {ctx.get('immediate_charge_kw')} kW fix "
                "(Restzeit unbekannt)"
            )
    return labels


def _immediate_charge_consumer() -> dict | None:
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        if marker_charge_immediate(consumer):
            return consumer
    return None


def _trigger_snapshot_flag(
    snap: dict,
    consumer: dict,
    suffix: str,
) -> bool | None:
    key = f"{str(consumer['id'])}_{suffix}"
    if key in snap:
        return bool(snap[key])
    return None


def immediate_charging_labels_from_main_state(main_state: dict | None) -> list[str]:
    """Fallback-Labels aus main.py run_state (Event-Trigger + Live-Leistung)."""
    if not main_state:
        return []
    consumer = _immediate_charge_consumer()
    if consumer is None:
        return []
    snap = main_state.get("event_trigger_snapshot") or {}
    if not _trigger_snapshot_flag(snap, consumer, "charge_immediate"):
        return []
    if _trigger_snapshot_flag(snap, consumer, "plugged_in") is False:
        return []
    cid = str(consumer["id"])
    ctx = (main_state.get("charging_contexts") or {}).get(cid) or {}
    if ctx.get("immediate_charge"):
        return immediate_charging_labels({cid: ctx})
    return _live_immediate_charging_labels(main_state, consumer, ctx)


def _live_immediate_charging_labels(main_state: dict, consumer: dict, ctx: dict) -> list[str]:
    cid = str(consumer["id"])
    flex_kw = flex_kw_lookup(main_state.get("flex_live_kw") or {}, consumer)
    threshold = charging_power_threshold_kw()
    target_kwh = ctx.get("target_kwh")
    if flex_kw < threshold:
        if target_kwh is None or float(target_kwh) <= threshold:
            return []
    kw = round(flex_kw, 3) if flex_kw > 0 else None
    if kw is None:
        kw = ctx.get("immediate_charge_kw")
    label = consumer.get("name") or cid
    if kw is None:
        return [f"{label}: Sofort-Laden (Volllast)"]
    return [f"{label}: {kw} kW live (Sofort-Laden)"]


def merge_immediate_charging_labels(
    contexts: dict[str, dict],
    main_state: dict | None,
) -> list[str]:
    labels = immediate_charging_labels(contexts)
    if labels:
        return labels
    return immediate_charging_labels_from_main_state(main_state)
