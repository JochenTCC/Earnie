"""Cockpit inputs E1–E4 (Cockpit P3): ready-by time, charge limit, charge now, absence.

Design: ``docs/dev/cockpit-inputs.md``. The file ``runtime/cockpit_inputs.json`` is the truth:
each run seeds the widgets from it before they render, writes run only in ``on_change`` /
``on_click`` callbacks (rule ``streamlit-ui-state.md``). Every input shows where its active
value comes from (Cockpit, smarthome, house profile). The page never reads the smarthome
itself: the smarthome value shown is the one the daemon stored at its last tick.

Exceptions expire: „Fertig um“ at the deadline, charge limit and „Jetzt laden“ at the
ready-by time in force (also when it changes later), absence at the return date. Below each EV the
permanent weekly plan (P4, ``ui/cockpit_week_plan_panel.py``, house profile).

Demo mode (P7, ``ui/cockpit_demo.py``): the same inputs act on a state in the browser
session instead of the file, at the demo clock; no input is bound to a smarthome there.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import config
from optimizer import cockpit_inputs_resolve as rule
from runtime_store import cockpit_inputs as store
from ui.frontend import st
from ui import cockpit_demo as demo
from ui.pv_snow_panel import fmt_moment

_ERROR_KEY = "cockpit_inputs_error"
_KEY = "cockpit_input::"
_LIMIT_STEPS = list(range(20, 101, 5))


def _now() -> datetime:
    if demo.active():
        return demo.day().now
    return datetime.now(ZoneInfo(config.get_planning_timezone()))


def read_state() -> dict:
    """The inputs: the file, or the session state in demo mode (ValueError / OSError as the file)."""
    return demo.inputs_state() if demo.active() else store.load_state()


def _save_state(state: dict) -> None:
    if demo.active():
        demo.save_inputs_state(state)
    else:
        store.save_state(state)


def _key(*parts: str) -> str:
    return _KEY + "::".join(parts)


def _ev_consumers() -> list[dict]:
    if demo.active():
        return demo.evs()
    from integrations.cockpit_inputs_live import ev_consumers

    return ev_consumers(config.get_flexible_consumers())


def _ev_label(ev: dict) -> str:
    return str(ev.get("name") or ev.get("label") or ev["id"])


def _bound(ev: dict, kind: str) -> bool:
    if demo.active():
        return False
    from settings import ehal_marker_resolve as markers

    marker = {
        store.KIND_READY_BY: markers.marker_get_evcs_ready_by_time,
        store.KIND_LIMIT_SOC: markers.marker_get_evcs_limit_soc,
        store.KIND_SOC_MIN_IMMEDIATE: markers.marker_get_evcs_soc_min_immediate,
    }[kind]
    return bool(marker(ev))


def _default(ev: dict, kind: str, now: datetime):
    """House profile default of an unbound input (§ 2 of the design note)."""
    if kind == store.KIND_READY_BY:
        return rule.default_ready_by(ev, now)
    if kind == store.KIND_LIMIT_SOC:
        sched = ev.get("charging_schedule") or {}
        return int(round(float(sched.get("target_soc_percent", 100.0) or 100.0)))
    return 0


def active_input(state: dict, ev: dict, kind: str, now: datetime) -> tuple[object, rule.Origin]:
    """Active value of an EV input and its origin; ``None`` while the daemon has not read it."""
    qid = store.ev_qid(str(ev["id"]), kind)
    origin = rule.describe(state, qid, now, bound=_bound(ev, kind))
    if origin.origin == rule.ORIGIN_COCKPIT:
        return origin.cockpit_value, origin
    if origin.origin == rule.ORIGIN_SMARTHOME:
        return origin.smarthome_value, origin
    return _default(ev, kind, now), origin


def origin_label(origin: rule.Origin, now: datetime) -> str:
    if origin.origin == rule.ORIGIN_COCKPIT:
        return (
            f"im Cockpit geändert, {fmt_moment(origin.set_at, now)} · gilt bis "
            f"{fmt_moment(origin.expires_at, now)}"
        )
    if origin.origin == rule.ORIGIN_SMARTHOME:
        if origin.smarthome_value is None:
            return "aus dem Smarthome (noch nicht gelesen)"
        if origin.smarthome_changed_at is not None:
            return f"aus dem Smarthome, geändert {fmt_moment(origin.smarthome_changed_at, now)}"
        return "aus dem Smarthome"
    if origin.no_alarm:
        return "kein Wecker im Smarthome · Standard aus dem Hausprofil"
    return "Standard aus dem Hausprofil"


def next_deadline(clock: time, now: datetime) -> datetime:
    """Next occurrence of ``clock`` after ``now``, by instant.

    Times in one zone compare by wall clock, which is wrong in the repeated hour of the
    autumn clock change: there ``clock`` occurs twice, and the first occurrence may have
    passed although it reads later than ``now``. The second one (``fold=1``) is then next.
    """
    first = datetime.combine(now.date(), clock, tzinfo=now.tzinfo)
    # The wall clock check keeps a time skipped in spring from counting as still to come.
    if first > now and first.timestamp() > now.timestamp():
        return first
    second = first.replace(fold=1)
    if second.timestamp() > now.timestamp():
        return second
    return first + timedelta(days=1)


def apply_change(change) -> None:
    """Load fresh, apply ``change(state, now)``, save (ValueError / OSError on failure)."""
    _save_state(change(read_state(), _now()))


def _write(change) -> None:
    """``apply_change`` for a widget callback; errors go to the panel."""
    try:
        apply_change(change)
        st.session_state.pop(_ERROR_KEY, None)
    except (ValueError, OSError) as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _cycle_deadline(state: dict, ev: dict, now: datetime) -> datetime:
    deadline, _origin = active_input(state, ev, store.KIND_READY_BY, now)
    if not isinstance(deadline, datetime) or deadline <= now:
        raise ValueError("Für diese Änderung braucht das Auto zuerst eine Zeit bei „Fertig um“.")
    return deadline


# --- changes, shared by the widgets below and the web UI (``ui/web/payload.py``) ---------------


def ready_change(ev: dict, clock: time):
    def change(state, now):
        deadline = next_deadline(clock, now)
        qid = store.ev_qid(str(ev["id"]), store.KIND_READY_BY)
        state = store.set_cockpit(state, qid, deadline, now=now, expires_at=deadline)
        # The daemon does the same each cycle; here at once, so the captions show the new end.
        return rule.follow_ready_by(state, str(ev["id"]), now, default=None)[0]

    return change


def limit_change(ev: dict, value: int):
    def change(state, now):
        deadline = _cycle_deadline(state, ev, now)
        floor, origin = active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
        if origin.origin == rule.ORIGIN_COCKPIT and floor:
            # „Jetzt laden“ is on and means up to the charge limit, also the new one.
            floor_qid = store.ev_qid(str(ev["id"]), store.KIND_SOC_MIN_IMMEDIATE)
            state = store.set_cockpit(state, floor_qid, value, now=now, expires_at=deadline)
        qid = store.ev_qid(str(ev["id"]), store.KIND_LIMIT_SOC)
        return store.set_cockpit(state, qid, value, now=now, expires_at=deadline)

    return change


def charge_now_on(floor, origin: rule.Origin, limit) -> bool:
    """Whether the immediate minimum (E3) means „Jetzt laden“, i.e. reaches the charge limit.

    A smarthome can hold a permanent lower minimum (e.g. 15 %), which is not „Jetzt laden“.
    A Cockpit floor above 0 was set by the switch itself. While the limit is not read yet,
    any smarthome floor counts, so that the switch stays usable for switching off.
    """
    if floor is None or float(floor) <= 0:
        return False
    if origin.origin == rule.ORIGIN_COCKPIT or limit is None:
        return True
    return float(floor) >= float(limit)


def charge_now_change(ev: dict, on: bool):
    def change(state, now):
        limit, _origin = active_input(state, ev, store.KIND_LIMIT_SOC, now)
        if on and limit is None:
            raise ValueError("„Jetzt laden“ braucht ein bekanntes Ladeziel.")
        qid = store.ev_qid(str(ev["id"]), store.KIND_SOC_MIN_IMMEDIATE)
        if not on:
            # Back to the smarthome's own minimum; 0 only if that alone is „Jetzt laden“.
            cleared = store.clear_cockpit(state, qid)
            own, own_origin = active_input(cleared, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
            if not charge_now_on(own, own_origin, limit):
                return cleared
        floor = int(limit) if on else 0
        return store.set_cockpit(
            state, qid, floor, now=now, expires_at=_cycle_deadline(state, ev, now)
        )

    return change


def reset_ev_change(ev: dict):
    def change(state, now):
        del now
        for kind in store.EV_INPUT_KINDS:
            state = store.clear_cockpit(state, store.ev_qid(str(ev["id"]), kind))
        return state

    return change


def _return_moment(day: date, now: datetime) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=now.tzinfo)


def absence_change(on: bool, day: date | None):
    def change(state, now):
        if not on:
            return store.clear_cockpit(state, store.ABSENT_QID)
        if not isinstance(day, date):
            raise ValueError("Abwesenheit braucht ein Rückkehrdatum.")
        return store.set_cockpit(
            state, store.ABSENT_QID, True, now=now, expires_at=_return_moment(day, now)
        )

    return change


# --- widget callbacks --------------------------------------------------------------------------


def _on_ready(ev: dict) -> None:
    clock = st.session_state.get(_key(ev["id"], "ready"))
    if isinstance(clock, time):
        _write(ready_change(ev, clock))


def _on_limit(ev: dict) -> None:
    _write(limit_change(ev, int(st.session_state.get(_key(ev["id"], "limit")))))


def _on_charge_now(ev: dict) -> None:
    _write(charge_now_change(ev, bool(st.session_state.get(_key(ev["id"], "now")))))


def _on_reset_ev(ev: dict) -> None:
    _write(reset_ev_change(ev))


def _on_absence() -> None:
    on = bool(st.session_state.get(_key("absent")))
    _write(absence_change(on, st.session_state.get(_key("absent_until"))))


def _on_reset_file() -> None:
    try:
        store.reset_file()
        st.session_state.pop(_ERROR_KEY, None)
    except OSError as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def ready_caption(known: bool, origin: rule.Origin, now: datetime) -> str:
    if not known and origin.origin == rule.ORIGIN_HOUSE_PROFILE:
        return "Heute kein Ladeplan im Hausprofil"
    return origin_label(origin, now)


def charge_now_caption(floor, origin: rule.Origin, on: bool, now: datetime) -> str:
    label = origin_label(origin, now)
    if floor and not on:
        return f"Bis mindestens {int(floor)} % lädt Earnie immer sofort · {label}"
    return label


def _render_ready(state: dict, ev: dict, now: datetime) -> rule.Origin:
    """E1; an empty field when no ready-by time applies (no day plan for today)."""
    key = _key(str(ev["id"]), "ready")
    deadline, origin = active_input(state, ev, store.KIND_READY_BY, now)
    known = isinstance(deadline, datetime)
    st.session_state[key] = deadline.astimezone(now.tzinfo).time() if known else None
    st.time_input(
        "Fertig um", key=key, step=timedelta(minutes=15), on_change=_on_ready, args=(ev,)
    )
    st.caption(ready_caption(known, origin, now))
    return origin


def limit_options(limit: int, origin: rule.Origin) -> list[int]:
    """The steps plus the value in force and the smarthome's own, which can lie between them."""
    own = origin.smarthome_value
    return sorted({*_LIMIT_STEPS, limit, *(() if own is None else (int(own),))})


def _render_limit(ev: dict, limit, origin: rule.Origin, now: datetime) -> None:
    """E2; while its smarthome value is not read yet a line instead of the slider (a slider
    without value would show its first option)."""
    if limit is None:
        st.markdown("Ladeziel: noch nicht gelesen")
        st.caption(origin_label(origin, now))
        return
    key = _key(str(ev["id"]), "limit")
    st.session_state[key] = int(limit)
    st.select_slider(
        "Ladeziel (%)",
        options=limit_options(int(limit), origin),
        key=key,
        on_change=_on_limit,
        args=(ev,),
    )
    st.caption(origin_label(origin, now))


def _render_charge_now(state: dict, ev: dict, now: datetime, *, limit) -> rule.Origin:
    """E3; switching on needs a known charge limit (it charges up to it), switching off not.
    A smarthome minimum below the limit is shown as its own line, not as switched on."""
    key = _key(str(ev["id"]), "now")
    floor, origin = active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
    on = charge_now_on(floor, origin, limit)
    st.session_state[key] = on
    st.toggle(
        "⚡ Jetzt laden (bis zum Ladeziel, ohne auf günstigen Strom zu warten)",
        key=key,
        disabled=limit is None and not on,
        on_change=_on_charge_now,
        args=(ev,),
    )
    st.caption(charge_now_caption(floor, origin, on, now))
    return origin


def render_ev_inputs(state: dict, ev: dict, now: datetime, *, heading: bool = True) -> None:
    """Inputs E1–E3 and the weekly plan of one EV (P5: inside its card, without heading)."""
    cid = str(ev["id"])
    if heading:
        st.subheader(f"🚗 {_ev_label(ev)}")
    st.caption("Nur bis zur nächsten Fertig-Zeit – danach gilt wieder der Wochenplan.")
    ready_origin = _render_ready(state, ev, now)
    limit, limit_origin = active_input(state, ev, store.KIND_LIMIT_SOC, now)
    _render_limit(ev, limit, limit_origin, now)
    floor_origin = _render_charge_now(state, ev, now, limit=limit)

    if any(o.origin == rule.ORIGIN_COCKPIT for o in (ready_origin, limit_origin, floor_origin)):
        st.button(
            "Ausnahmen beenden",
            key=_key(cid, "reset"),
            on_click=_on_reset_ev,
            args=(ev,),
            help="Zurück zu den Werten aus dem Smarthome bzw. dem Hausprofil.",
        )
    from ui.cockpit_week_plan_panel import render_week_plan

    render_week_plan(ev)


def render_absence_input(state: dict, now: datetime, *, heading: bool = True) -> None:
    """Input E4 (P5: as its own card, without heading)."""
    from optimizer.absent_mode import resolve_absent_status

    if heading:
        st.subheader("🏖️ Abwesenheit")
    until = store.absence_until(state, now)
    st.session_state[_key("absent")] = until is not None
    earliest = now.date() + timedelta(days=1)
    shown = st.session_state.get(_key("absent_until"))
    if until is not None:
        st.session_state[_key("absent_until")] = until.date()
    elif not isinstance(shown, date) or shown < earliest:
        # Also a date left over from an absence that ended while the tab stayed open.
        st.session_state[_key("absent_until")] = now.date() + timedelta(days=7)
    st.toggle("Ich bin verreist", key=_key("absent"), on_change=_on_absence)
    st.date_input(
        "Zurück am",
        key=_key("absent_until"),
        min_value=earliest,
        format="DD.MM.YYYY",
        on_change=_on_absence if until is not None else None,
    )
    if until is not None:
        st.caption(f"im Cockpit eingeschaltet · gilt bis {fmt_moment(until, now, is_end=False)}")
    if demo.active():
        return
    status = resolve_absent_status()
    if status.get("ehal_live"):
        st.caption(
            "Auch im Smarthome als abwesend gesetzt: Das Cockpit kann das nicht aufheben, "
            "das geht nur im Smarthome."
        )


def ev_consumers() -> list[dict]:
    return _ev_consumers()


def ev_label(ev: dict) -> str:
    return _ev_label(ev)


def load_inputs_state() -> dict | None:
    """The inputs file for this run; ``None`` after showing its error and the reset button.

    Also shows the error of the last write (callbacks put it in the session).
    """
    error = st.session_state.get(_ERROR_KEY)
    try:
        state = read_state()
    except (ValueError, OSError) as exc:
        st.error(
            f"Die Cockpit-Eingaben sind nicht lesbar: {exc}. Earnie plant ohne sie weiter."
        )
        st.button(
            "Eingaben zurücksetzen",
            key=_key("reset_file"),
            on_click=_on_reset_file,
            help="Ersetzt die Datei durch eine leere; alle Cockpit-Ausnahmen entfallen.",
        )
        return None
    if error:
        st.error(error)
    return state


def inputs_now() -> datetime:
    return _now()


def render_cockpit_inputs() -> None:
    """All inputs as one block (P3/P4 layout; the P5 page places them in cards)."""
    now = _now()
    state = load_inputs_state()
    if state is None:
        return
    for ev in _ev_consumers():
        render_ev_inputs(state, ev, now)
    render_absence_input(state, now)
