# optimizer.py – Facade: Verbraucher-State und Re-Exports für Abwärtskompatibilität
"""
Öffentliche Einstiegsschnittstelle für main.py, app.py und Tests.

Implementierung liegt in optimizer.battery, optimizer.milp, optimizer.simulation,
optimizer.targets und optimizer.charging_context. Neue Aufrufer sollen diese Facade nutzen,
nicht die Submodule direkt.
"""
from datetime import datetime, timezone
import json
import logging
import os

import config
from settings.flexible_consumers import flex_kw_lookup
from settings.json_io import write_bytes_atomic
from . import schedule
from .charge_immediate import (
    apply_immediate_charge_to_matrix,
    apply_immediate_charge_chart_display,
    prepare_optimization_matrix,
)
from .charging_context import (
    apply_horizon_charging_limits as _apply_horizon_charging_limits,
    resolve_charging_contexts,
    serialize_charging_contexts,
)
from .charging_session import (
    add_session_delivery,
    charging_session_remaining_kwh,
    is_charging_session_context,
    normalize_consumer_state,
    session_delivered_kwh,
    session_target_fulfilled,
    ist_soc_still_needs_energy,
    sync_open_charging_deadlines,
    sync_plug_cycle_fulfilled,
    sync_plug_cycle_reached,
)
from .delivery_tracking import (
    assess_session_delivery,
    booking_power_kw,
    build_delivery_compliance_row,
)
from .filter_context import (
    adjust_targets_for_native_filter,
    resolve_filter_contexts,
    serialize_filter_contexts,
)
from .battery import (
    MODE_AUTOMATIK,
    MODE_ENTLADESPERRE,
    MODE_ZWANGS_ENTLADEN,
    MODE_ZWANGS_LADEN,
    apply_soc_change as _apply_soc_change,
    battery_plan_kw_from_control,
    import_cap_discharge_cap_kw,
    steuerbefehl_for_mode,
)
from .milp import milp_optimizer
from .simulation import (
    calculate_optimization_savings,
    build_savings_snapshot,
    calculate_step_cost_euro_from_row as _calculate_step_cost_euro_from_row,
    calculate_step_cost_parts_from_row as _calculate_step_cost_parts_from_row,
    delivered_flex_kwh_from_rows as _delivered_flex_kwh_from_rows,
    flexible_consumer_power_kw as _flexible_consumer_power_kw,
    simulate_baseline_horizon,
    simulate_matched_baseline_horizon,
    simulate_horizon,
    horizon_end_soc_from_chart_rows,
    horizon_end_soc_percent,
    sync_chart_row_netzbezug,
    total_consumption_kwh_from_rows as _total_consumption_kwh_from_rows,
)
from .targets import (
    build_applied_targets_detail,
    build_baseline_targets_detail,
    build_energy_comparison_detail,
    consumer_column_name as _consumer_column_name,
    consumer_pv_follow_column_name as _consumer_pv_follow_column_name,
    consumer_immediate_charge_column_name as _consumer_immediate_charge_column_name,
    is_measured_thermal_target,
    resolve_applied_daily_targets,
    resolve_baseload_kwh,
    resolve_horizon_consumer_targets_kwh,
)
from runtime_store.file_metadata import (
    CONSUMER_STATE_SCHEMA,
    read_schema_version,
    stamp_payload,
    strip_metadata,
)

from runtime_store.persist_paths import consumer_state_file
from runtime_store.planning_clock import planning_now

CONSUMER_STATE_FILE = consumer_state_file()

__all__ = [
    "CONSUMER_STATE_FILE",
    "MODE_AUTOMATIK",
    "MODE_ENTLADESPERRE",
    "MODE_ZWANGS_ENTLADEN",
    "MODE_ZWANGS_LADEN",
    "battery_plan_kw_from_control",
    "import_cap_discharge_cap_kw",
    "build_applied_targets_detail",
    "build_baseline_targets_detail",
    "build_energy_comparison_detail",
    "build_savings_snapshot",
    "calculate_optimization_savings",
    "get_consumer_remaining_kwh",
    "milp_optimizer",
    "overlay_main_run_on_rows",
    "register_consumer_delivery",
    "resolve_applied_daily_targets",
    "resolve_baseload_kwh",
    "apply_immediate_charge_to_matrix",
    "prepare_optimization_matrix",
    "resolve_charging_contexts",
    "resolve_filter_contexts",
    "serialize_charging_contexts",
    "serialize_filter_contexts",
    "resolve_horizon_consumer_targets_kwh",
    "simulate_baseline_horizon",
    "simulate_matched_baseline_horizon",
    "simulate_horizon",
    "horizon_end_soc_from_chart_rows",
    "horizon_end_soc_percent",
    "steuerbefehl_for_mode",
    # Von optimization_consistency / simulation_engine genutzt:
    "_apply_soc_change",
    "_calculate_step_cost_euro_from_row",
    "_calculate_step_cost_parts_from_row",
    "_delivered_flex_kwh_from_rows",
    "_flexible_consumer_power_kw",
    "_total_consumption_kwh_from_rows",
]


def _overlay_consumer_columns(row: dict, consumer: dict, main_state: dict) -> None:
    """Setzt die Verbraucher-Spalten von Stunde 0 aus dem Produktiv-Durchlauf."""
    col = _consumer_column_name(consumer)
    if col in row:
        cid = consumer["id"]
        row[col] = float((main_state.get("consumer_powers_kw") or {}).get(cid, 0.0) or 0.0)
    pv_col = _consumer_pv_follow_column_name(consumer)
    if pv_col in row:
        cid = consumer["id"]
        row[pv_col] = int((main_state.get("consumer_pv_follow") or {}).get(cid, 0) or 0)
    imm_col = _consumer_immediate_charge_column_name(consumer)
    if imm_col in row:
        row[imm_col] = 0


def overlay_main_run_on_rows(rows: list[dict], main_state: dict | None) -> list[dict]:
    """Ersetzt Stunde 0 durch den Produktiv-Durchlauf von main.py."""
    if not rows or not main_state or not main_state.get("success"):
        return rows
    updated = [dict(row) for row in rows]
    row = updated[0]
    mode = int(main_state.get("mode", MODE_AUTOMATIK))
    target_power = float(main_state.get("target_power_kw", 0.0) or 0.0)
    row["Steuerbefehl"] = steuerbefehl_for_mode(mode, target_power)
    if "battery_plan_kw" in main_state:
        row["Geplante Batterie-Aktion (kW)"] = float(main_state["battery_plan_kw"])
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        _overlay_consumer_columns(row, consumer, main_state)
    contexts = main_state.get("charging_contexts") or {}
    flex_live = main_state.get("flex_live_kw")
    apply_immediate_charge_chart_display(
        row, 0, contexts, flex_live_kw=flex_live
    )
    sync_chart_row_netzbezug(row)
    updated[0] = row
    return updated


def _active_consumers(consumers: list | None = None) -> list:
    return consumers if consumers is not None else config.get_flexible_consumers(optimizer_only=True)


def _consumers_by_id(consumers: list | None = None) -> dict[str, dict]:
    return {consumer["id"]: consumer for consumer in _active_consumers(consumers)}


def _load_consumer_state(
    charging_contexts: dict[str, dict] | None = None,
    consumers: list | None = None,
) -> dict:
    today = planning_now().date().isoformat()
    consumers_by_id = _consumers_by_id(consumers)
    if not os.path.exists(CONSUMER_STATE_FILE):
        return normalize_consumer_state(
            {"date": today, "delivered": {}, "charging_sessions": {}, "generic_flex_run": {}},
            today,
            charging_contexts,
            consumers_by_id,
        )
    try:
        with open(CONSUMER_STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        schema_version = read_schema_version(state, default=1)
        if schema_version > CONSUMER_STATE_SCHEMA:
            logging.getLogger(__name__).warning(
                "flexible_consumers_state: neuere Schema-Version %s (aktuell %s) – lese best effort",
                schema_version,
                CONSUMER_STATE_SCHEMA,
            )
        state = strip_metadata(state)
        return normalize_consumer_state(state, today, charging_contexts, consumers_by_id)
    except (OSError, TypeError, ValueError) as exc:
        logging.getLogger(__name__).warning(
            "flexible_consumers_state: %s nicht lesbar (%s) – die heute gebuchte Energie der "
            "Verbraucher geht verloren.",
            CONSUMER_STATE_FILE,
            exc,
        )
        return normalize_consumer_state(
            {"date": today, "delivered": {}, "charging_sessions": {}, "generic_flex_run": {}},
            today,
            charging_contexts,
            consumers_by_id,
        )


def _save_consumer_state(state: dict) -> None:
    payload = stamp_payload(strip_metadata(state), schema_version=CONSUMER_STATE_SCHEMA)
    write_bytes_atomic(CONSUMER_STATE_FILE, json.dumps(payload, indent=2).encode("utf-8"))


def _remaining_daily_targets(
    optimization_matrix: list | None,
    consumer_daily_targets_kwh: dict | None,
    contexts: dict[str, dict] | None,
) -> dict:
    """Tagesziele für die Restenergie: Horizont-Ziele mit Matrix, sonst Tagesziele."""
    from data import consumer_targets

    if optimization_matrix is None:
        return consumer_targets.resolve_consumer_daily_targets()
    daily_targets = resolve_horizon_consumer_targets_kwh(
        optimization_matrix, consumer_daily_targets_kwh
    )
    if contexts is not None:
        daily_targets = _apply_horizon_charging_limits(daily_targets, contexts)
    return daily_targets


def _charging_session_remaining(
    consumer: dict,
    ctx: dict,
    sessions: dict,
    daily_target: float,
    plausibility: dict[str, dict],
    *,
    live_flex_kw: dict[str, float] | None,
    trigger_snapshot: dict | None,
) -> float:
    """Restenergie einer Ladesession; trägt Plausibilitäts-Hinweise in ``plausibility`` ein."""
    cid = consumer["id"]
    booked = session_delivered_kwh(sessions, cid)
    live_kw = flex_kw_lookup(live_flex_kw, consumer)
    session = sessions.get(cid)
    already, note = assess_session_delivery(
        consumer,
        ctx,
        booked,
        live_kw=live_kw,
        trigger_snapshot=trigger_snapshot,
        session=session,
    )
    if note is not None:
        plausibility[cid] = note
    return charging_session_remaining_kwh(
        ctx, daily_target=daily_target, delivered_kwh=already, session=session
    )


def get_consumer_remaining_kwh(
    consumers: list | None = None,
    optimization_matrix: list | None = None,
    consumer_daily_targets_kwh: dict | None = None,
    charging_contexts: dict[str, dict] | None = None,
    filter_contexts: dict[str, dict] | None = None,
    *,
    live_flex_kw: dict[str, float] | None = None,
    trigger_snapshot: dict | None = None,
    delivery_plausibility: dict[str, dict] | None = None,
) -> dict[str, float]:
    """Verbleibende Zielenergie aller optimierbaren Verbraucher (inkl. Loxone E-Auto)."""
    from data.consumer_targets import uses_loxone_debt_counter
    active = _active_consumers(consumers)
    contexts = charging_contexts
    if contexts is None and optimization_matrix is not None:
        contexts = resolve_charging_contexts(
            optimization_matrix, consumer_daily_targets_kwh
        )
    state = _load_consumer_state(contexts, active)
    delivered = state.get("delivered", {})
    sessions = state.get("charging_sessions", {})
    daily_targets = _remaining_daily_targets(
        optimization_matrix, consumer_daily_targets_kwh, contexts
    )
    remaining = {}
    plausibility = delivery_plausibility if delivery_plausibility is not None else {}
    plausibility.clear()
    for consumer in active:
        cid = consumer["id"]
        daily_target = float(daily_targets.get(cid, consumer["daily_target_kwh"]))
        ctx = (contexts or {}).get(cid)
        if uses_loxone_debt_counter(consumer) or is_measured_thermal_target(
            consumer, optimization_matrix
        ):
            already = 0.0
        elif is_charging_session_context(consumer, ctx):
            remaining[cid] = _charging_session_remaining(
                consumer,
                ctx,
                sessions,
                daily_target,
                plausibility,
                live_flex_kw=live_flex_kw,
                trigger_snapshot=trigger_snapshot,
            )
            continue
        else:
            already = float(delivered.get(cid, 0.0))
        remaining[cid] = max(0.0, daily_target - already)
    if optimization_matrix is not None:
        remaining = adjust_targets_for_native_filter(
            remaining, active, optimization_matrix, filter_contexts
        )
    return remaining


def get_generic_flex_continue_on(
    charging_contexts: dict[str, dict] | None = None,
    consumers: list | None = None,
) -> dict[str, bool]:
    """Consumers that run on at the plan start (Live path).

    Generic flex: an open min_on block. House heat pump: running at the cycle start
    (``heat_pump_run_store``, HeatControl § 8.7), so the plan continues its run instead of
    counting a new start.
    """
    from runtime_store import heat_pump_run_store

    from .generic_flex_run import continue_on_from_state
    from .thermal_flex_base import is_heating_rod_consumer, is_thermal_flex_consumer

    active = _active_consumers(consumers)
    state = _load_consumer_state(charging_contexts, active)
    result = continue_on_from_state(state, active)
    now = planning_now()
    for consumer in active:
        if is_thermal_flex_consumer(consumer) or is_heating_rod_consumer(consumer):
            cid = str(consumer["id"])
            result[cid] = heat_pump_run_store.plan_run_inputs(cid, now).running_now
    return result


def _book_active_consumer_deliveries(
    active: list,
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None,
    *,
    live_flex_kw: dict[str, float] | None,
    sent_flex_kw: dict[str, float] | None,
    book_planned: bool,
    interval_h: float,
    delivered: dict,
    sessions: dict,
    generic_flex_run: dict,
) -> dict[str, dict]:
    from .generic_flex_run import update_generic_flex_run_state

    compliance: dict[str, dict] = {}
    for consumer in active:
        cid = consumer["id"]
        planned_kw = float(consumer_powers.get(cid, 0.0) or 0.0)
        live_kw = flex_kw_lookup(live_flex_kw, consumer)
        sent_kw = (sent_flex_kw or {}).get(cid)
        ctx = (charging_contexts or {}).get(cid)
        power_kw = booking_power_kw(
            consumer,
            ctx,
            planned_kw=planned_kw,
            live_kw=live_kw,
            book_planned=book_planned,
        )
        compliance[cid] = build_delivery_compliance_row(
            consumer,
            ctx,
            planned_kw=planned_kw,
            live_kw=live_kw,
            sent_kw=sent_kw,
            booked_kw=power_kw,
        )
        if power_kw <= 0:
            update_generic_flex_run_state(generic_flex_run, consumer, 0.0)
            continue
        delta_kwh = power_kw * interval_h
        if is_charging_session_context(consumer, ctx):
            add_session_delivery(sessions, cid, delta_kwh)
        else:
            delivered[cid] = round(float(delivered.get(cid, 0.0)) + delta_kwh, 3)
        update_generic_flex_run_state(generic_flex_run, consumer, power_kw)
    return compliance


def _update_plug_cycle_after_delivery(
    state: dict,
    active: list,
    charging_contexts: dict[str, dict] | None,
    sessions: dict,
) -> None:
    fulfilled = dict(state.get("plug_cycle_fulfilled") or {})
    for consumer in active:
        cid = consumer["id"]
        ctx = (charging_contexts or {}).get(cid)
        if session_target_fulfilled(sessions.get(cid)) and not ist_soc_still_needs_energy(ctx):
            fulfilled[cid] = True
        if (ctx or {}).get("plugged_in") is False:
            fulfilled.pop(cid, None)
    state["plug_cycle_fulfilled"] = sync_plug_cycle_fulfilled(
        fulfilled,
        charging_contexts or {},
        sessions,
    )
    state["plug_cycle_reached"] = sync_plug_cycle_reached(
        dict(state.get("plug_cycle_reached") or {}),
        state["plug_cycle_fulfilled"],
        charging_contexts or {},
    )
    state["open_charging_deadlines"] = sync_open_charging_deadlines(
        dict(state.get("open_charging_deadlines") or {}),
        charging_contexts or {},
        plug_cycle_fulfilled=state["plug_cycle_fulfilled"],
        now=planning_now(),
    )


def _book_house_states(
    state: dict,
    active: list,
    consumer_powers: dict[str, float],
    live_flex_kw: dict[str, float] | None,
) -> None:
    """House temperature after this slot, where the next cycle's heat plan starts.

    Always the whole slot: a second run in the same slot starts from the slot's first state again.
    """
    from .thermal_flex_base import is_thermal_flex_consumer
    from .thermal_live_carry import STATE_KEY, next_house_states

    heat_pumps = [c for c in active if is_thermal_flex_consumer(c)]
    if not heat_pumps:
        return
    state[STATE_KEY] = next_house_states(
        state.get(STATE_KEY),
        planned_kw={str(c["id"]): float(consumer_powers.get(c["id"], 0.0) or 0.0) for c in heat_pumps},
        live_kw={
            str(c["id"]): (
                flex_kw_lookup(live_flex_kw, c)
                if (live_flex_kw or {}).get(str(c["id"])) is not None
                else None
            )
            for c in heat_pumps
        },
        interval_h=schedule.optimization_interval_hours(),
    )


def hours_to_book() -> float:
    """Hours the running cycle books for the reserves (before ``register_consumer_delivery``)."""
    from .slot_duration import DEFAULT_DT_H

    last_booking_at = _load_consumer_state().get("last_booking_at")
    return _hours_to_book(last_booking_at, planning_now(timezone.utc), DEFAULT_DT_H)


def _hours_to_book(last_booking_at: str | None, now: datetime, interval_h: float) -> float:
    """Hours since the last booking, one interval at most.

    A second run in the same quarter hour (event, "optimise now") books only the time since the
    first one. Without a previous booking the whole interval counts.
    """
    if not last_booking_at:
        return interval_h
    elapsed_h = (now - datetime.fromisoformat(last_booking_at)).total_seconds() / 3600.0
    return interval_h if elapsed_h < 0.0 else min(interval_h, elapsed_h)


def register_consumer_delivery(
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None = None,
    consumers: list | None = None,
    *,
    live_flex_kw: dict[str, float] | None = None,
    sent_flex_kw: dict[str, float] | None = None,
    book_planned: bool = True,
) -> dict[str, dict]:
    """Bucht gelieferte Energie und liefert Soll-Ist-Kennzahlen je Verbraucher."""
    interval_h = schedule.optimization_interval_hours()
    active = _active_consumers(consumers)
    state = _load_consumer_state(charging_contexts, active)
    now = planning_now(timezone.utc)
    interval_h = _hours_to_book(state.get("last_booking_at"), now, interval_h)
    state["last_booking_at"] = now.isoformat(timespec="seconds")
    delivered = dict(state.get("delivered", {}))
    sessions = dict(state.get("charging_sessions", {}))
    generic_flex_run = dict(state.get("generic_flex_run") or {})
    compliance = _book_active_consumer_deliveries(
        active,
        consumer_powers,
        charging_contexts,
        live_flex_kw=live_flex_kw,
        sent_flex_kw=sent_flex_kw,
        book_planned=book_planned,
        interval_h=interval_h,
        delivered=delivered,
        sessions=sessions,
        generic_flex_run=generic_flex_run,
    )
    state["delivered"] = delivered
    state["charging_sessions"] = sessions
    state["generic_flex_run"] = generic_flex_run
    _update_plug_cycle_after_delivery(state, active, charging_contexts, sessions)
    _book_house_states(state, active, consumer_powers, live_flex_kw)
    _save_consumer_state(state)
    return compliance

