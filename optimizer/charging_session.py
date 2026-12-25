"""Ladesession-Zustand für Verbraucher mit Fertigstellungs-Deadline (über Mitternacht)."""
from __future__ import annotations

import datetime as dt
from typing import Any

from .charging_context import charging_schedule_enabled
from runtime_store.planning_clock import planning_now

SESSION_FULFILL_EPSILON_KWH = 0.05
NEW_DEMAND_SOC_DROP_PCT = 5.0
"""A plugged-in car whose charge fell this far since its target was reached charges again."""


def _parse_deadline(value: str | dt.datetime | None) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    return dt.datetime.fromisoformat(text)


def deadline_reached(now: dt.datetime, deadline: dt.datetime) -> bool:
    """Compare now/deadline even if only one side is timezone-aware."""
    if now.tzinfo is None and deadline.tzinfo is not None:
        return now >= deadline.replace(tzinfo=None)
    if now.tzinfo is not None and deadline.tzinfo is None:
        return now.replace(tzinfo=None) >= deadline
    return now >= deadline


def is_charging_session_context(consumer: dict, ctx: dict | None) -> bool:
    """True wenn Ladeziel an eine Deadline gebunden ist (nicht Tageszähler)."""
    if not charging_schedule_enabled(consumer):
        return False
    if not ctx or not ctx.get("active", True):
        return False
    deadline = ctx.get("deadline")
    target = ctx.get("target_kwh")
    return isinstance(deadline, dt.datetime) and target is not None and float(target) > 0


def session_target_fulfilled(session: dict[str, Any] | None) -> bool:
    """True wenn gebuchte Energie das Session-Ziel (fast) erreicht hat."""
    if not session:
        return False
    target = float(session.get("target_kwh") or 0.0)
    if target <= SESSION_FULFILL_EPSILON_KWH:
        return False
    delivered = float(session.get("delivered_kwh") or 0.0)
    return delivered >= target - SESSION_FULFILL_EPSILON_KWH


def ist_soc_still_needs_energy(ctx: dict | None) -> bool:
    """True wenn angesteckt und Ist-SOC-Rest (ctx.target_kwh) noch über Epsilon liegt."""
    if not ctx or ctx.get("plugged_in") is not True or ctx.get("soc_unknown"):
        return False
    try:
        return float(ctx.get("target_kwh") or 0.0) > SESSION_FULFILL_EPSILON_KWH
    except (TypeError, ValueError):
        return False


def healed_session_target_kwh(
    prev_target: float,
    delivered_kwh: float,
    ctx_target: float,
    *,
    soc_remaining: bool,
    soc_based: bool = False,
) -> float:
    """Keep original target; raise to booked + Ist remaining while the car's SoC is known.

    Without a SoC, ``ctx_target`` is the configured day energy. It does not replace a target
    that came from the car's SoC (``soc_based``), only an earlier day energy.
    """
    if soc_remaining:
        return max(prev_target, round(float(delivered_kwh) + float(ctx_target), 3))
    if ctx_target > prev_target and not soc_based:
        return ctx_target
    return prev_target


def _asks_for_more(ctx: dict, reached: dict) -> bool:
    """New demand since the target was reached: user request, higher limit, or a used car."""
    if ctx.get("immediate_charge") or float(ctx.get("urgent_min_kwh") or 0.0) > 0.0:
        return True
    limit, old_limit = ctx.get("limit_soc"), reached.get("limit_soc")
    if limit is not None and old_limit is not None and float(limit) > float(old_limit):
        return True
    soc, old_soc = ctx.get("actual_soc"), reached.get("actual_soc")
    if soc is None or old_soc is None:
        return False
    return float(soc) <= float(old_soc) - NEW_DEMAND_SOC_DROP_PCT


def drop_latch_on_new_demand(
    fulfilled: dict[str, bool],
    charging_contexts: dict[str, dict],
    reached: dict[str, dict],
) -> dict[str, bool]:
    """Clear the latch of a car that stays plugged in but needs energy again.

    A SoC below the target alone does not count: some cars report the value from plug-in.
    """
    out = {cid: True for cid, flag in fulfilled.items() if flag}
    for cid, ctx in charging_contexts.items():
        if cid in out and _asks_for_more(ctx, reached.get(cid) or {}):
            out.pop(cid)
    return out


def sync_plug_cycle_reached(
    reached: dict[str, dict],
    fulfilled: dict[str, bool],
    charging_contexts: dict[str, dict],
) -> dict[str, dict]:
    """Charge limit and SoC at the time each latch was set (compared by ``_asks_for_more``)."""
    out: dict[str, dict] = {}
    for cid in fulfilled:
        ctx = charging_contexts.get(cid) or {}
        now = {key: ctx[key] for key in ("limit_soc", "actual_soc") if ctx.get(key) is not None}
        out[cid] = {**now, **(reached.get(cid) or {})}
    return out


def drop_stale_plug_cycle_latch(
    fulfilled: dict[str, bool],
    charging_contexts: dict[str, dict],
    sessions: dict[str, dict] | None,
) -> dict[str, bool]:
    """Clear latch while an open session still has Ist-SOC remaining."""
    out = {cid: True for cid, flag in fulfilled.items() if flag}
    open_sessions = sessions if isinstance(sessions, dict) else {}
    for cid, ctx in charging_contexts.items():
        if cid in open_sessions and ist_soc_still_needs_energy(ctx):
            out.pop(cid, None)
    return out


def purge_expired_sessions(
    sessions: dict[str, dict],
    now: dt.datetime,
) -> set[str]:
    """Entfernt abgelaufene Sessions; liefert IDs die beim Purge erfüllt waren."""
    fulfilled_purged: set[str] = set()
    for cid in list(sessions):
        deadline = _parse_deadline(sessions[cid].get("deadline"))
        if deadline is not None and deadline_reached(now, deadline):
            if session_target_fulfilled(sessions[cid]):
                fulfilled_purged.add(cid)
            del sessions[cid]
    return fulfilled_purged


def sync_plug_cycle_fulfilled(
    fulfilled: dict[str, bool],
    charging_contexts: dict[str, dict],
    sessions: dict[str, dict],
    *,
    fulfilled_from_purge: set[str] | None = None,
) -> dict[str, bool]:
    """
    Latch: Ziel erreicht → erfüllt bis Unplug; Unplug löscht den Latch.
    Überlebt Deadline-Purge, solange das Auto angesteckt bleibt.
    """
    out = {cid: True for cid, flag in fulfilled.items() if flag}
    for cid in fulfilled_from_purge or ():
        out[cid] = True
    for cid, session in sessions.items():
        ctx = charging_contexts.get(cid) or {}
        if not session_target_fulfilled(session):
            continue
        if ist_soc_still_needs_energy(ctx):
            out.pop(cid, None)
        else:
            out[cid] = True
    for cid, ctx in charging_contexts.items():
        if ctx.get("plugged_in") is False:
            out.pop(cid, None)
    return drop_stale_plug_cycle_latch(out, charging_contexts, sessions)


def _context_marks_cycle_complete(ctx: dict) -> bool:
    """True wenn angesteckt und Ladung für diesen Zyklus als erledigt gilt."""
    if ctx.get("plugged_in") is not True:
        return False
    if ctx.get("active", True):
        return False
    src = str(ctx.get("source_label") or "").lower()
    return "abgeschlossen" in src or "erfüllt" in src or "erfuellt" in src


def sync_open_charging_deadlines(
    open_deadlines: dict[str, str],
    charging_contexts: dict[str, dict],
    *,
    plug_cycle_fulfilled: dict[str, bool] | None = None,
    now: dt.datetime,
) -> dict[str, str]:
    """
    Latch: aktive Plug-Deadline bleibt über kurzes Unplug erhalten.

    Gesetzt solange angesteckt + aktiver Ladekontext mit Deadline.
    Gelöscht bei Deadline-Ablauf, Ziel erreicht oder Ladung abgeschlossen.
    Unplug allein löscht den Latch nicht (Kurzunterbrechung vor FertigUm).
    """
    fulfilled = plug_cycle_fulfilled or {}
    out = _still_open_deadlines(open_deadlines, fulfilled, now)
    for cid, ctx in charging_contexts.items():
        _sync_context_deadline(out, str(cid), ctx, fulfilled, now)
    return out


def _still_open_deadlines(
    open_deadlines: dict[str, str] | None,
    fulfilled: dict[str, bool],
    now: dt.datetime,
) -> dict[str, str]:
    """Latched deadlines that are neither fulfilled nor reached."""
    out: dict[str, str] = {}
    for cid, raw_dl in (open_deadlines or {}).items():
        if fulfilled.get(cid):
            continue
        deadline = _parse_deadline(raw_dl)
        if deadline is None or deadline_reached(now, deadline):
            continue
        out[str(cid)] = deadline.isoformat(timespec="seconds")
    return out


def _sync_context_deadline(
    out: dict[str, str],
    key: str,
    ctx: dict,
    fulfilled: dict[str, bool],
    now: dt.datetime,
) -> None:
    """Drops the latch of a finished cycle; latches the deadline of an active plugged context."""
    if fulfilled.get(key):
        out.pop(key, None)
        return
    if _context_marks_cycle_complete(ctx):
        out.pop(key, None)
        return
    if ctx.get("plugged_in") is not True or not ctx.get("active", True):
        return
    deadline = ctx.get("deadline")
    if not isinstance(deadline, dt.datetime) or deadline_reached(now, deadline):
        return
    out[key] = deadline.isoformat(timespec="seconds")


def parse_open_charging_deadline(
    open_deadlines: dict[str, str] | None,
    consumer_id: str,
) -> dt.datetime | None:
    if not open_deadlines:
        return None
    return _parse_deadline(open_deadlines.get(str(consumer_id)))


def _update_session(sessions: dict[str, dict], cid: str, ctx: dict) -> None:
    """Creates the session of ``cid`` or updates its target and deadline."""
    target = round(float(ctx["target_kwh"]), 3)
    soc_remaining = ctx.get("plugged_in") is True and not ctx.get("soc_unknown")
    session = sessions.setdefault(cid, {"target_kwh": target, "delivered_kwh": 0.0})
    session["target_kwh"] = healed_session_target_kwh(
        float(session.get("target_kwh") or 0.0),
        float(session.get("delivered_kwh") or 0.0),
        target,
        soc_remaining=soc_remaining,
        soc_based=bool(session.get("soc_based")),
    )
    session["deadline"] = ctx["deadline"].isoformat(timespec="seconds")
    if soc_remaining:
        session["soc_based"] = True


def sync_charging_sessions(
    sessions: dict[str, dict],
    charging_contexts: dict[str, dict],
    consumers_by_id: dict[str, dict],
    now: dt.datetime,
    *,
    plug_cycle_fulfilled: dict[str, bool] | None = None,
) -> set[str]:
    """Legt Sessions an oder aktualisiert Ziel/Deadline; entfernt abgelaufene."""
    fulfilled_from_purge = purge_expired_sessions(sessions, now)
    latched = {
        cid
        for cid, flag in (plug_cycle_fulfilled or {}).items()
        if flag
    } | set(fulfilled_from_purge)
    for cid, ctx in charging_contexts.items():
        consumer = consumers_by_id.get(cid)
        if consumer is None or not is_charging_session_context(consumer, ctx):
            continue
        if cid in latched and ctx.get("plugged_in") is True:
            continue
        _update_session(sessions, cid, ctx)
    return fulfilled_from_purge


def charging_session_remaining_kwh(
    ctx: dict | None,
    *,
    daily_target: float,
    delivered_kwh: float,
    session: dict | None = None,
) -> float:
    """Energy still needed for MILP.

    ``ctx.soc_unknown`` (plug signal, but no SoC of the car): the target is the energy of the
    whole session, so the booked energy counts against it.

    Plugged-in ctx.target_kwh is already Ist-SOC remaining. Subtracting booked
    delivery again double-counts the same energy (dump 20260813_075350).
    """
    target = max(0.0, float(daily_target))
    if (ctx or {}).get("soc_unknown"):
        target = float((session or {}).get("target_kwh") or target)
    elif (ctx or {}).get("plugged_in") is True:
        return target
    return max(0.0, target - float(delivered_kwh))


def session_delivered_kwh(sessions: dict[str, dict], consumer_id: str) -> float:
    session = sessions.get(consumer_id)
    if not session:
        return 0.0
    return float(session.get("delivered_kwh", 0.0) or 0.0)


def add_session_delivery(
    sessions: dict[str, dict],
    consumer_id: str,
    delta_kwh: float,
) -> None:
    session = sessions.get(consumer_id)
    if not session or delta_kwh <= 0:
        return
    session["delivered_kwh"] = round(
        float(session.get("delivered_kwh", 0.0) or 0.0) + delta_kwh,
        3,
    )


def _coerce_flag_maps(
    raw: dict[str, Any],
) -> tuple[dict[str, dict], dict[str, bool], dict[str, str]]:
    sessions = dict(raw.get("charging_sessions") or {})

    fulfilled_raw = dict(raw.get("plug_cycle_fulfilled") or {})
    fulfilled = {str(cid): True for cid, flag in fulfilled_raw.items() if flag}

    open_raw = dict(raw.get("open_charging_deadlines") or {})
    open_deadlines = {
        str(cid): str(dl)
        for cid, dl in open_raw.items()
        if dl is not None and str(dl).strip()
    }
    return sessions, fulfilled, open_deadlines


def _sync_session_flags(
    sessions: dict[str, dict],
    fulfilled: dict[str, bool],
    open_deadlines: dict[str, str],
    charging_contexts: dict[str, dict] | None,
    consumers_by_id: dict[str, dict],
    current: dt.datetime,
) -> tuple[dict[str, bool], dict[str, str]]:
    if charging_contexts:
        purged_fulfilled = sync_charging_sessions(
            sessions,
            charging_contexts,
            consumers_by_id,
            current,
            plug_cycle_fulfilled=fulfilled,
        )
        fulfilled = sync_plug_cycle_fulfilled(
            fulfilled,
            charging_contexts,
            sessions,
            fulfilled_from_purge=purged_fulfilled,
        )
        open_deadlines = sync_open_charging_deadlines(
            open_deadlines,
            charging_contexts,
            plug_cycle_fulfilled=fulfilled,
            now=current,
        )
        return fulfilled, open_deadlines

    purged_fulfilled = purge_expired_sessions(sessions, current)
    for cid in purged_fulfilled:
        fulfilled[cid] = True
    open_deadlines = sync_open_charging_deadlines(
        open_deadlines,
        {},
        plug_cycle_fulfilled=fulfilled,
        now=current,
    )
    return fulfilled, open_deadlines


def _daily_maps_for_today(raw: dict[str, Any], today: str) -> tuple[dict, dict]:
    delivered = dict(raw.get("delivered") or {})
    generic_flex_run = dict(raw.get("generic_flex_run") or {})
    if raw.get("date") != today:
        delivered = {}
        generic_flex_run = {}
    return delivered, generic_flex_run


def normalize_consumer_state(
    raw: dict[str, Any],
    today: str,
    charging_contexts: dict[str, dict] | None,
    consumers_by_id: dict[str, dict],
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """
    Tägliche delivered-Werte nur für Nicht-Session-Verbraucher zurücksetzen.
    charging_sessions bleiben bis zur Deadline erhalten.
    """
    current = now or planning_now()
    sessions, fulfilled, open_deadlines = _coerce_flag_maps(raw)
    reached = dict(raw.get("plug_cycle_reached") or {})
    fulfilled = drop_latch_on_new_demand(fulfilled, charging_contexts or {}, reached)
    fulfilled, open_deadlines = _sync_session_flags(
        sessions,
        fulfilled,
        open_deadlines,
        charging_contexts,
        consumers_by_id,
        current,
    )
    delivered, generic_flex_run = _daily_maps_for_today(raw, today)
    return {
        "date": today,
        "delivered": delivered,
        "charging_sessions": sessions,
        "generic_flex_run": generic_flex_run,
        "plug_cycle_fulfilled": fulfilled,
        "plug_cycle_reached": sync_plug_cycle_reached(
            reached, fulfilled, charging_contexts or {}
        ),
        "open_charging_deadlines": open_deadlines,
        # Carried house state of the heat pumps (``thermal_live_carry``): no daily reset.
        **({"house_states": raw["house_states"]} if raw.get("house_states") else {}),
        "last_booking_at": raw.get("last_booking_at"),
    }
