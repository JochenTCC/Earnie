"""Auflösung von Ladekontexten (Loxone, Config, Historie)."""
from __future__ import annotations

import json
import logging
from datetime import datetime

import config
from integrations import ehal_live
from optimizer.charging_schedule import (
    _facade_loxone_ready_raw,
    charging_schedule_enabled,
    charging_deadline_after,
    config_day_schedule,
    matrix_charging_anchor,
    matrix_slot_start,
    parse_loxone_ready_by_time,
    resolve_charging_deadline,
)
from optimizer.ev_connect_prognosis import (
    LATE_RETURN_CONNECT_BUFFER_H,
    PHASE_INACTIVE,
    _today_connect_slot_missed,
    absent_source_label,
    late_return_available_from,
    resolve_absent_availability,
    resolve_connect_prognosis,
)
from house_config.wallboxes import VIEW_POOL_KEY, is_pool_ev
from settings.ehal_marker_resolve import marker_sens_evcs_connected
from settings.flexible_consumers import flex_kw_lookup
from optimizer.charging_urgent import urgent_min_kwh_from_soc
from optimizer.consumer_power import power_limits_kw
from runtime_store.planning_clock import planning_now

logger = logging.getLogger(__name__)


def _cc():
    """Facade module — tests patch symbols on optimizer.charging_context."""
    from optimizer import charging_context as cc

    return cc


def suppresses_live_charging_output(ctx: dict | None) -> bool:
    """Kein Loxone-Sollwert und keine Buchung: Prognose bei Abwesenheit ohne Anschluss."""
    if not ctx:
        return False
    return bool(ctx.get("anticipated") and not ctx.get("plugged_in"))


def _loxone_inactive_context(source_label: str) -> dict:
    return {
        "active": False,
        "plugged_in": False,
        "deadline": None,
        "target_kwh": 0.0,
        "use_time_window": False,
        "source_label": source_label,
    }


def _loxone_plugged_in_complete_context() -> dict:
    """Angeschlossen, Ladeziel erreicht (Ist-SOC) — FertigUm wird nicht verwendet."""
    return {
        "active": False,
        "plugged_in": True,
        "deadline": None,
        "target_kwh": 0.0,
        "use_time_window": False,
        "source_label": "loxone (angeschlossen, Ladung abgeschlossen — FertigUm ignoriert)",
    }


def _plugged_in_fulfilled_context(ctx: dict) -> dict:
    """Angeschlossen, Sessionziel in diesem Plug-Zyklus bereits erfüllt."""
    return {
        **{key: ctx[key] for key in ("limit_soc", "actual_soc") if key in ctx},
        "active": False,
        "plugged_in": True,
        "deadline": None,
        "target_kwh": 0.0,
        "use_time_window": False,
        "source_label": (
            "session (angeschlossen, Ladeziel im Plug-Zyklus erfüllt — FertigUm ignoriert)"
        ),
    }


def _context_from_connect_prognosis(
    prognosis,
    *,
    path: str,
    target_kwh: float,
) -> dict:
    """Build anticipated charging context from ``ConnectPrognosis``."""
    if prognosis.phase == PHASE_INACTIVE:
        reason = prognosis.inactive_reason or "keine gültige Fertigstellungszeit"
        if path == "loxone":
            if reason == "kein Ladeziel":
                label = "loxone (abwesend, kein Ladeziel aus daily_rest_soc)"
            elif reason == "kein car_available_from_hour in Config":
                label = "loxone (abwesend, kein car_available_from_hour in Config)"
            else:
                label = f"loxone (abwesend, {reason})"
        else:
            label = f"config (abwesend, {reason})"
        inactive = _loxone_inactive_context(label)
        inactive["connect_phase"] = PHASE_INACTIVE
        return inactive
    return {
        "active": True,
        "plugged_in": False,
        "anticipated": True,
        "available_from": prognosis.available_from,
        "deadline": prognosis.deadline,
        "target_kwh": target_kwh,
        "use_time_window": False,
        "connect_phase": prognosis.phase,
        "ready_at_source": prognosis.ready_at_source,
        "source_label": absent_source_label(
            path=path, ready_at_source=prognosis.ready_at_source
        ),
    }


def _loxone_absent_forecast_context(
    consumer: dict,
    horizon_start: datetime,
    *,
    open_cycle_deadline: datetime | None = None,
) -> dict:
    ready_raw = _facade_loxone_ready_raw(consumer)
    day_sched = config_day_schedule(consumer, horizon_start)
    capacity_kwh = ehal_live.resolve_consumer_battery_capacity_kwh(consumer)
    limit_soc = _cc().resolve_get_evcs_limit_soc(consumer)
    target_kwh = config.Config.target_kwh_from_rest_soc(
        consumer,
        day_sched.get("daily_rest_soc"),
        capacity_kwh=capacity_kwh,
        limit_soc_percent=limit_soc,
    )
    if target_kwh is None or target_kwh <= 0:
        return _loxone_inactive_context(
            "loxone (abwesend, kein Ladeziel aus daily_rest_soc)"
        )
    target_rounded = round(float(target_kwh), 3)
    _, max_kw = power_limits_kw(consumer)
    prognosis = resolve_connect_prognosis(
        horizon_start,
        consumer,
        ready_raw=ready_raw,
        open_cycle_deadline=open_cycle_deadline,
        target_kwh=target_rounded,
        max_kw=max_kw,
    )
    return _context_from_connect_prognosis(
        prognosis, path="loxone", target_kwh=target_rounded
    )


def _immediate_minimum_fields(
    consumer: dict, actual_soc: float | None, capacity_kwh: float | None
) -> dict:
    """Immediate minimum SoC of a plugged-in car („Jetzt laden“ or smarthome) and its energy."""
    soc_min_immediate = _cc().resolve_get_evcs_soc_min_immediate(consumer)
    urgent_min_kwh = urgent_min_kwh_from_soc(
        consumer,
        actual_soc=actual_soc,
        soc_min_immediate=soc_min_immediate,
        capacity_kwh=capacity_kwh,
    )
    return {
        "soc_min_immediate": soc_min_immediate,
        "urgent_min_kwh": round(urgent_min_kwh, 3),
    }


def _read_plugged_in(consumer: dict, plug_name: str) -> bool | None:
    """Plug state from the mapped signal; ``None`` (logged) when it has no value.

    The push inbox holds the last plug state without a time limit, also over a restart. No
    value therefore means a signal that never arrived or cannot be read, not a short dropout.
    With a link the inbox assumes 0 for a signal that never arrived; here that is no value.
    The inbox rule itself stays: the wallbox assignment needs that 0 to see the first plug-in.
    """
    value = ehal_live.read_generic_value(plug_name)
    if value is None or (value == 0 and ehal_live.push_value_never_sent(plug_name)):
        logger.warning(
            "%s: Steckersignal '%s' ohne Wert – Earnie plant wie ohne angeschlossenes Auto.",
            consumer.get("name") or consumer.get("id"),
            plug_name,
        )
        return None
    return int(round(float(value))) == 1


def _name_missing_plug_value(ctx: dict, plugged_in: bool | None) -> dict:
    """The context of an absent car; without a plug value its label says so, not „absent“."""
    if plugged_in is not None:
        return ctx
    label = str(ctx["source_label"])
    for claim in ("nicht angeschlossen", "abwesend"):
        label = label.replace(claim, "Steckersignal ohne Wert")
    return {**ctx, "plug_unknown": True, "source_label": label}


def fetch_loxone_charging_context(
    consumer: dict,
    horizon_start: datetime,
    *,
    open_cycle_deadline: datetime | None = None,
) -> dict:
    sched = consumer.get("charging_schedule") or {}
    if is_pool_ev(consumer):
        plugged_in = False  # not assigned: at no wallbox yet (multi-EV M4, D8)
    else:
        plug_name = marker_sens_evcs_connected(consumer)
        plugged_in = _read_plugged_in(consumer, plug_name) if plug_name else False
    if not plugged_in:
        if sched.get("forecast_when_absent"):
            absent = _loxone_absent_forecast_context(
                consumer,
                horizon_start,
                open_cycle_deadline=open_cycle_deadline,
            )
        else:
            absent = _loxone_inactive_context("loxone (nicht angeschlossen)")
        return _name_missing_plug_value(absent, plugged_in)
    if _cc().loxone_reports_charge_complete(consumer):
        return _loxone_plugged_in_complete_context()
    ready_raw = _facade_loxone_ready_raw(consumer)
    deadline = parse_loxone_ready_by_time(ready_raw, horizon_start)
    soc_val = _cc().fetch_loxone_actual_soc_percent(consumer)
    capacity_kwh = ehal_live.resolve_consumer_battery_capacity_kwh(consumer)
    limit_soc = _cc().resolve_get_evcs_limit_soc(consumer)
    target_kwh = config.Config.target_kwh_from_rest_soc(
        consumer,
        soc_val,
        capacity_kwh=capacity_kwh,
        limit_soc_percent=limit_soc,
    )
    return {
        "active": True,
        "plugged_in": True,
        "deadline": deadline,
        "target_kwh": round(target_kwh, 3) if target_kwh is not None else None,
        "use_time_window": False,
        "limit_soc": limit_soc,
        "actual_soc": soc_val,
        "source_label": "loxone (angeschlossen, SOC → kWh)",
        **_immediate_minimum_fields(consumer, soc_val, capacity_kwh),
    }


def historical_charging_context(
    consumer: dict,
    matrix: list,
    consumer_daily_targets_kwh: dict | None,
    horizon_start: datetime,
    *,
    realtime: bool,
) -> dict:
    from . import targets as optimizer_targets

    charging_anchor = matrix_charging_anchor(matrix)
    # Pass the consumer: without a list the helper takes the Live profile's consumers,
    # and an SE scenario on another house profile has consumers Live does not know.
    targets = optimizer_targets.resolve_horizon_consumer_targets_kwh(
        matrix, consumer_daily_targets_kwh, flexible_consumers=[consumer]
    )
    target_kwh = float(targets.get(consumer["id"], 0.0))
    if charging_anchor is not None:
        deadline = charging_anchor
    else:
        deadline = charging_deadline_after(horizon_start, consumer)
    if realtime:
        source_label = "historical (Profil 24h-Horizont + Config-Zeitfenster)"
    else:
        source_label = "historisch (Config-Zeitfenster + Log-Ziel)"
    return {
        "active": target_kwh > 0,
        "deadline": deadline,
        "target_kwh": round(target_kwh, 3) if target_kwh > 0 else 0.0,
        "use_time_window": True,
        "source_label": source_label,
    }


def _config_path_with_plugged_in(
    result: dict,
    consumer: dict,
    sched: dict,
    horizon_start: datetime,
    ready_raw: str | float | None,
    *,
    open_cycle_deadline: datetime | None = None,
) -> dict:
    """Attach Loxone plugged_in; suppress live output when absent (anticipated)."""
    if is_pool_ev(consumer):
        plugged_in = False  # not assigned: at no wallbox yet (multi-EV M4, D8)
    else:
        plug_name = marker_sens_evcs_connected(consumer)
        if not plug_name:
            return result
        plugged_in = _read_plugged_in(consumer, plug_name)
    if plugged_in:
        out = dict(result)
        out["plugged_in"] = True
        return out
    absent = _config_path_absent_context(
        result, consumer, sched, horizon_start, ready_raw, open_cycle_deadline
    )
    return _name_missing_plug_value(absent, plugged_in)


def _config_path_absent_context(
    result: dict,
    consumer: dict,
    sched: dict,
    horizon_start: datetime,
    ready_raw: str | float | None,
    open_cycle_deadline: datetime | None,
) -> dict:
    """Config path without a plugged-in car: forecast of the next charge, or inactive."""
    if not sched.get("forecast_when_absent"):
        return _loxone_inactive_context("config (nicht angeschlossen)")
    target_kwh = float(result.get("target_kwh") or 0.0)
    if target_kwh <= 0:
        return _loxone_inactive_context("config (abwesend, kein Ladeziel)")
    _, max_kw = power_limits_kw(consumer)
    prognosis = resolve_connect_prognosis(
        horizon_start,
        consumer,
        ready_raw=ready_raw,
        open_cycle_deadline=open_cycle_deadline,
        target_kwh=target_kwh,
        max_kw=max_kw,
    )
    base = _context_from_connect_prognosis(
        prognosis, path="config", target_kwh=round(target_kwh, 3)
    )
    if not base.get("active"):
        return base
    out = dict(result)
    out.update(base)
    out["use_time_window"] = False
    return out


def _config_path_apply_live_ist_soc(
    out: dict,
    consumer: dict,
    *,
    capacity_kwh: float | None,
    limit_soc: float,
    from_loxone: bool,
) -> dict:
    """Plugged-in config path: energy from Ist-SOC (not daily_rest_soc forecast)."""
    if out.get("plugged_in") is not True:
        return out
    if _cc().loxone_reports_charge_complete(consumer):
        return _loxone_plugged_in_complete_context()
    soc_val = _cc().fetch_loxone_actual_soc_percent(consumer)
    if soc_val is None:
        # The target stays the energy from the configured rest SoC, not what is still missing.
        return {**out, "limit_soc": limit_soc, "soc_unknown": True}
    target_kwh = config.Config.target_kwh_from_rest_soc(
        consumer,
        soc_val,
        capacity_kwh=capacity_kwh,
        limit_soc_percent=limit_soc,
    )
    updated = {**out, "limit_soc": limit_soc, "actual_soc": soc_val}
    updated["target_kwh"] = round(target_kwh, 3) if target_kwh is not None else None
    updated.update(_immediate_minimum_fields(consumer, soc_val, capacity_kwh))
    if from_loxone:
        updated["source_label"] = "config.json (Ist-SOC → kWh, FertigUm Loxone)"
    else:
        updated["source_label"] = "config.json (Ist-SOC → kWh)"
    return updated


def _resolve_config_path_charging_context(
    consumer: dict,
    sched: dict,
    horizon_start: datetime,
    *,
    open_cycle_deadline: datetime | None = None,
) -> dict:
    """Config daily_target_source: rest-SoC + FertigUm/Ist-SOC overlays."""
    day_sched = config_day_schedule(consumer, horizon_start)
    rest_soc = day_sched.get("daily_rest_soc")
    capacity_kwh = ehal_live.resolve_consumer_battery_capacity_kwh(consumer)
    limit_soc = _cc().resolve_get_evcs_limit_soc(consumer)
    target_kwh = config.Config.target_kwh_from_rest_soc(
        consumer,
        rest_soc,
        capacity_kwh=capacity_kwh,
        limit_soc_percent=limit_soc,
    )
    ready_raw = _facade_loxone_ready_raw(consumer)
    deadline, from_loxone = resolve_charging_deadline(
        consumer, horizon_start, horizon_start, ready_raw=ready_raw
    )
    # FertigUm overrides config ready_by_hour; drop config hour-window so later
    # deadlines (e.g. 14:00) are actually eligible for planning/charging.
    use_time_window = not from_loxone
    if from_loxone:
        source_label = "config.json (daily_rest_soc → kWh, FertigUm Loxone)"
    else:
        source_label = "config.json (daily_rest_soc → kWh)"
        deadline = charging_deadline_after(horizon_start, consumer)
    result = {
        "active": True,
        "deadline": deadline,
        "target_kwh": round(target_kwh, 3) if target_kwh is not None else None,
        "use_time_window": use_time_window,
        "source_label": source_label,
    }
    out = _config_path_with_plugged_in(
        result,
        consumer,
        sched,
        horizon_start,
        ready_raw,
        open_cycle_deadline=open_cycle_deadline,
    )
    return _config_path_apply_live_ist_soc(
        out,
        consumer,
        capacity_kwh=capacity_kwh,
        limit_soc=limit_soc,
        from_loxone=from_loxone,
    )


def resolve_charging_context(
    consumer: dict,
    matrix: list,
    consumer_daily_targets_kwh: dict | None,
    logged_simulation: bool,
    *,
    open_cycle_deadline: datetime | None = None,
) -> dict:
    sched = consumer.get("charging_schedule")
    if not sched or not sched.get("enabled"):
        return {"active": True, "deadline": None, "target_kwh": None, "use_time_window": False}
    horizon_start = matrix_slot_start(matrix, 0)
    target_source = consumer.get("daily_target_source", "config")
    if is_pool_ev(consumer) and not consumer[VIEW_POOL_KEY]:
        return _loxone_inactive_context(
            "dynamisch (keiner Wallbox zugeordnet, keine freie Wallbox)"
        )
    if logged_simulation or target_source == "historical":
        return historical_charging_context(
            consumer,
            matrix,
            consumer_daily_targets_kwh,
            horizon_start,
            realtime=not logged_simulation,
        )
    if target_source == "loxone":
        return fetch_loxone_charging_context(
            consumer,
            horizon_start,
            open_cycle_deadline=open_cycle_deadline,
        )
    return _resolve_config_path_charging_context(
        consumer,
        sched,
        horizon_start,
        open_cycle_deadline=open_cycle_deadline,
    )


def _load_consumer_state_json() -> dict:
    try:
        from runtime_store.persist_paths import consumer_state_file

        path = consumer_state_file()
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("Zustand der Verbraucher nicht lesbar (%s) – beginne leer.", exc)
        return {}


def _load_plug_cycle_fulfilled_flags() -> dict[str, bool]:
    """Leichtgewichtiger Read des Plug-Zyklus-Latch aus flexible_consumers_state."""
    raw = _load_consumer_state_json()
    fulfilled = raw.get("plug_cycle_fulfilled") or {}
    if not isinstance(fulfilled, dict):
        return {}
    return {str(cid): True for cid, flag in fulfilled.items() if flag}


def _load_open_charging_deadlines() -> dict[str, str]:
    """Read open plug-cycle deadlines (survive brief unplug until FertigUm)."""
    from .charging_session import sync_open_charging_deadlines

    raw = _load_consumer_state_json()
    open_raw = raw.get("open_charging_deadlines") or {}
    if not isinstance(open_raw, dict):
        open_raw = {}
    fulfilled_raw = raw.get("plug_cycle_fulfilled") or {}
    fulfilled = {
        str(cid): True
        for cid, flag in fulfilled_raw.items()
        if isinstance(fulfilled_raw, dict) and flag
    }
    return sync_open_charging_deadlines(
        {str(cid): str(dl) for cid, dl in open_raw.items() if dl},
        {},
        plug_cycle_fulfilled=fulfilled,
        now=planning_now(),
    )


def apply_plug_cycle_fulfilled_contexts(
    contexts: dict[str, dict],
    fulfilled: dict[str, bool] | None,
) -> dict[str, dict]:
    """Deaktiviert Ladekontext solange Plug-Zyklus bereits erfüllt und angesteckt."""
    if not fulfilled:
        return contexts
    out = dict(contexts)
    for cid, ctx in contexts.items():
        if not fulfilled.get(cid):
            continue
        if ctx.get("plugged_in") is not True:
            continue
        if ctx.get("immediate_charge"):
            continue
        out[cid] = _plugged_in_fulfilled_context(ctx)
    return out


def resolve_charging_contexts(
    optimization_matrix: list,
    consumer_daily_targets_kwh: dict | None = None,
    *,
    live_flex_kw: dict[str, float] | None = None,
    consumers: list | None = None,
    plug_cycle_fulfilled: dict[str, bool] | None = None,
    open_charging_deadlines: dict[str, str] | None = None,
) -> dict[str, dict]:
    """Ladekontext je Verbraucher mit charging_schedule für den Optimierungshorizont."""
    from . import charge_immediate as ci
    from .charging_session import (
        drop_latch_on_new_demand,
        drop_stale_plug_cycle_latch,
        parse_open_charging_deadline,
    )

    logged_simulation = bool(
        optimization_matrix
        and optimization_matrix[0].get("consumption_mode")
        in ("logged_day", "profile_spec")
    )
    active = consumers if consumers is not None else config.get_flexible_consumers(
        optimizer_only=True
    )
    horizon = len(optimization_matrix) if optimization_matrix else 24
    open_deadlines = (
        open_charging_deadlines
        if open_charging_deadlines is not None
        else _load_open_charging_deadlines()
    )
    contexts: dict[str, dict] = {}
    for consumer in active:
        if not charging_schedule_enabled(consumer):
            continue
        cid = consumer["id"]
        contexts[cid] = resolve_charging_context(
            consumer,
            optimization_matrix,
            consumer_daily_targets_kwh,
            logged_simulation,
            open_cycle_deadline=parse_open_charging_deadline(open_deadlines, cid),
        )
        live_kw = flex_kw_lookup(live_flex_kw, consumer)
        contexts[cid] = ci.enrich_context_with_immediate_charge(
            consumer,
            contexts[cid],
            live_kw=live_kw,
            horizon=horizon,
        )
    fulfilled = (
        plug_cycle_fulfilled
        if plug_cycle_fulfilled is not None
        else _load_plug_cycle_fulfilled_flags()
    )
    raw_state = _load_consumer_state_json()
    sessions = raw_state.get("charging_sessions") or {}
    if not isinstance(sessions, dict):
        sessions = {}
    fulfilled = drop_stale_plug_cycle_latch(fulfilled, contexts, sessions)
    fulfilled = drop_latch_on_new_demand(
        fulfilled, contexts, raw_state.get("plug_cycle_reached") or {}
    )
    return apply_plug_cycle_fulfilled_contexts(contexts, fulfilled)
















def serialize_charging_contexts(contexts: dict[str, dict]) -> dict[str, dict]:
    """Datetime-Felder für JSON-Logs in ISO-Strings wandeln."""
    serialized: dict[str, dict] = {}
    for cid, ctx in contexts.items():
        row = dict(ctx)
        for key in ("deadline", "available_from"):
            value = row.get(key)
            if isinstance(value, datetime):
                row[key] = value.isoformat(timespec="seconds")
        serialized[cid] = row
    return serialized


def apply_horizon_charging_limits(
    horizon_limits: dict[str, float],
    charging_contexts: dict[str, dict],
) -> dict[str, float]:
    adjusted = dict(horizon_limits)
    for cid, ctx in charging_contexts.items():
        if not ctx.get("active", True):
            adjusted[cid] = 0.0
        elif ctx.get("target_kwh") is not None:
            adjusted[cid] = round(float(ctx["target_kwh"]), 3)
    return adjusted
