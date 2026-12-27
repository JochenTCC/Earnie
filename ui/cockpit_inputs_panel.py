"""Cockpit inputs: ready-by time, charge limit, charge now, absence; see internal doc ``cockpit-inputs``."""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import config
from optimizer import cockpit_inputs_resolve as rule
from runtime_store import cockpit_inputs as store
from ui.frontend import st
from ui import cockpit_demo as demo
from ui.pv_snow_panel import fmt_moment

logger = logging.getLogger(__name__)

_ERROR_KEY = "cockpit_inputs_error"
_RUN_NOTICE_KEY = "cockpit_inputs_run_notice"
_KEY = "cockpit_input::"
_RUN_LATER = (
    "Ausgeschaltet. Der Optimierer-Dienst ist gerade nicht erreichbar, deshalb gilt die "
    "Änderung erst ab seinem nächsten Lauf."
)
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
    """Next occurrence of ``clock`` after ``now`` in the time zone of ``now``."""
    first = datetime.combine(now.date(), clock, tzinfo=now.tzinfo)
    if first > now and first.timestamp() > now.timestamp():
        return first
    second = first.replace(fold=1)
    if second.timestamp() > now.timestamp():
        return second
    return first + timedelta(days=1)


def apply_change(change) -> None:
    """Save the inputs after ``change(state, now)``; ValueError / OSError on failure."""
    _save_state(change(read_state(), _now()))


def _write(change) -> bool:
    try:
        apply_change(change)
        st.session_state.pop(_ERROR_KEY, None)
    except (ValueError, OSError) as exc:
        st.session_state[_ERROR_KEY] = str(exc)
        return False
    return True


def run_after_charge_now_off() -> str | None:
    """Request a run; the notice to show when the daemon cannot be reached."""
    from runtime_store.optimize_request import OptimizeRequestError, request_optimize

    try:
        request_optimize()
    except OptimizeRequestError as exc:
        logger.warning("Cockpit: no early run after switching charge now off: %s", exc)
        return _RUN_LATER
    return None


def _run_after_charge_now_off(ev: dict) -> None:
    if not demo.active() and run_after_charge_now_off() is not None:
        st.session_state[_RUN_NOTICE_KEY] = str(ev["id"])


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
        return rule.follow_ready_by(state, str(ev["id"]), now, default=None)[0]

    return change


def limit_change(ev: dict, value: int):
    def change(state, now):
        deadline = _cycle_deadline(state, ev, now)
        floor, origin = active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
        if origin.origin == rule.ORIGIN_COCKPIT and floor:
            floor_qid = store.ev_qid(str(ev["id"]), store.KIND_SOC_MIN_IMMEDIATE)
            state = store.set_cockpit(state, floor_qid, value, now=now, expires_at=deadline)
        qid = store.ev_qid(str(ev["id"]), store.KIND_LIMIT_SOC)
        return store.set_cockpit(state, qid, value, now=now, expires_at=deadline)

    return change


def charge_now_on(floor, origin: rule.Origin, limit) -> bool:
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
            cleared = store.clear_cockpit(state, qid)
            own, own_origin = active_input(cleared, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
            if not charge_now_on(own, own_origin, limit):
                return cleared
        floor = int(limit) if on else 0
        return store.set_cockpit(
            state, qid, floor, now=now, expires_at=_cycle_deadline(state, ev, now)
        )

    return change


def end_exceptions(ev: dict, write) -> bool:
    """End the exceptions of ``ev`` through ``write(change)``; True when „Jetzt laden“ was one of them."""
    was_on = False

    def change(state, now):
        nonlocal was_on
        floor, origin = active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
        was_on = origin.origin == rule.ORIGIN_COCKPIT and bool(floor)
        for kind in store.EV_INPUT_KINDS:
            state = store.clear_cockpit(state, store.ev_qid(str(ev["id"]), kind))
        return state

    return write(change) is not False and was_on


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
    on = bool(st.session_state.get(_key(ev["id"], "now")))
    if _write(charge_now_change(ev, on)) and not on:
        _run_after_charge_now_off(ev)


def _on_reset_ev(ev: dict) -> None:
    if end_exceptions(ev, _write):
        _run_after_charge_now_off(ev)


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
    own = origin.smarthome_value
    return sorted({*_LIMIT_STEPS, limit, *(() if own is None else (int(own),))})


def _render_limit(ev: dict, limit, origin: rule.Origin, now: datetime) -> None:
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
    if st.session_state.get(_RUN_NOTICE_KEY) == str(ev["id"]):
        del st.session_state[_RUN_NOTICE_KEY]
        st.warning(_RUN_LATER)
    return origin


def render_ev_inputs(state: dict, ev: dict, now: datetime, *, heading: bool = True) -> None:
    """Draw the inputs and the weekly plan of one EV."""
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
    """Draw the absence input."""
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
    """The inputs for this run; ``None`` after showing the read error and the reset button."""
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
    """Draw all inputs as one block."""
    now = _now()
    state = load_inputs_state()
    if state is None:
        return
    for ev in _ev_consumers():
        render_ev_inputs(state, ev, now)
    render_absence_input(state, now)
