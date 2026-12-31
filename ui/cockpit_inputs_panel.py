"""Cockpit inputs: ready-by time, charge limit, charge now, absence; see internal docs ``cockpit-inputs``, ``cockpit-trips``."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

import config
from optimizer import cockpit_inputs_resolve as rule
from runtime_store import cockpit_inputs as store
from ui import cockpit_demo as demo
from ui import cockpit_run_request as run_request
from ui.pv_snow_panel import fmt_moment

_ERROR_KEY = "cockpit_inputs_error"
_ABSENCE_ERROR_KEY = "cockpit_absence_error"
_KEY = "cockpit_input::"
_LIMIT_STEPS = list(range(20, 101, 5))
_CLOCK_STEP = timedelta(minutes=15)
_DEPARTURE = time(10, 0)
_RETURN = time(16, 0)
_SPONTANEOUS_DAYS = 7
_SPONTANEOUS_TRIP = "Reise"
TRIP_TEMPLATES = {"Sommerurlaub": 14, "Osterurlaub": 14, "Skiurlaub": 7, "Andere Reise": 7}
_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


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


def _write(change, *, card: str | None, error_key: str = _ERROR_KEY) -> bool:
    try:
        _save_state(change(read_state(), _now()))
        st.session_state.pop(error_key, None)
    except (ValueError, OSError) as exc:
        st.session_state[error_key] = str(exc)
        return False
    if card is not None:
        run_request.request_run(card)
    return True


def _write_ev(change, ev: dict) -> None:
    _write(change, card=run_request.ev_card(str(ev["id"])))


def _cycle_deadline(state: dict, ev: dict, now: datetime) -> datetime:
    deadline, _origin = active_input(state, ev, store.KIND_READY_BY, now)
    if not isinstance(deadline, datetime) or deadline <= now:
        raise ValueError("Für diese Änderung braucht das Auto zuerst eine Zeit bei „Fertig um“.")
    return deadline


def _on_ready(ev: dict) -> None:
    clock = st.session_state.get(_key(ev["id"], "ready"))
    if not isinstance(clock, time):
        return

    def change(state, now):
        deadline = next_deadline(clock, now)
        qid = store.ev_qid(str(ev["id"]), store.KIND_READY_BY)
        state = store.set_cockpit(state, qid, deadline, now=now, expires_at=deadline)
        return rule.follow_ready_by(state, str(ev["id"]), now, default=None)[0]

    _write_ev(change, ev)


def _on_limit(ev: dict) -> None:
    value = int(st.session_state.get(_key(ev["id"], "limit")))

    def change(state, now):
        deadline = _cycle_deadline(state, ev, now)
        floor, origin = active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
        if origin.origin == rule.ORIGIN_COCKPIT and floor:
            floor_qid = store.ev_qid(str(ev["id"]), store.KIND_SOC_MIN_IMMEDIATE)
            state = store.set_cockpit(state, floor_qid, value, now=now, expires_at=deadline)
        qid = store.ev_qid(str(ev["id"]), store.KIND_LIMIT_SOC)
        return store.set_cockpit(state, qid, value, now=now, expires_at=deadline)

    _write_ev(change, ev)


def _charge_now_on(floor, origin: rule.Origin, limit) -> bool:
    if floor is None or float(floor) <= 0:
        return False
    if origin.origin == rule.ORIGIN_COCKPIT or limit is None:
        return True
    return float(floor) >= float(limit)


def _on_charge_now(ev: dict) -> None:
    on = bool(st.session_state.get(_key(ev["id"], "now")))

    def change(state, now):
        limit, _origin = active_input(state, ev, store.KIND_LIMIT_SOC, now)
        if on and limit is None:
            raise ValueError("„Jetzt laden“ braucht ein bekanntes Ladeziel.")
        qid = store.ev_qid(str(ev["id"]), store.KIND_SOC_MIN_IMMEDIATE)
        if not on:
            cleared = store.clear_cockpit(state, qid)
            own, own_origin = active_input(cleared, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
            if not _charge_now_on(own, own_origin, limit):
                return cleared
        floor = int(limit) if on else 0
        return store.set_cockpit(
            state, qid, floor, now=now, expires_at=_cycle_deadline(state, ev, now)
        )

    _write_ev(change, ev)


def _on_reset_ev(ev: dict) -> None:
    def change(state, _now):
        for kind in store.EV_INPUT_KINDS:
            state = store.clear_cockpit(state, store.ev_qid(str(ev["id"]), kind))
        return state

    _write_ev(change, ev)


def _moment(name: str, *, day_key: str, clock_key: str, now: datetime) -> datetime:
    day = st.session_state.get(_key(day_key))
    clock = st.session_state.get(_key(clock_key))
    if not isinstance(day, date) or not isinstance(clock, time):
        raise ValueError(f"{name} braucht Datum und Uhrzeit.")
    return datetime.combine(day, clock, tzinfo=now.tzinfo)


def _write_absence(change, *, run: bool) -> bool:
    card = run_request.ABSENCE_CARD if run else None
    return _write(change, card=card, error_key=_ABSENCE_ERROR_KEY)


def _on_absence(shown_trip: str | None, shown_end: str | None) -> None:
    on = bool(st.session_state.get(_key("absent")))

    def change(state, now):
        trip = store.active_trip(state, now)
        running = None if trip is None else trip["id"]
        moved = on and trip is not None and trip["end"] != shown_end
        if moved or (running != shown_trip and (on or running is not None)):
            raise ValueError(
                "Die Abwesenheit hat sich inzwischen geändert, die Karte zeigt jetzt den "
                "aktuellen Stand. Die Eingabe wurde nicht übernommen."
            )
        if not on:
            return state if trip is None else store.remove_trip(state, trip["id"])
        end = _moment("Die Rückkehr", day_key="absent_until", clock_key="absent_until_time", now=now)
        if trip is not None:
            return store.move_trip_end(state, trip["id"], end, now=now)
        return store.add_trip(state, _SPONTANEOUS_TRIP, start=now, end=end, now=now)

    _write_absence(change, run=True)


def _on_trip_dates() -> None:
    start = st.session_state.get(_key("trip_from"))
    if isinstance(start, date):
        days = TRIP_TEMPLATES[st.session_state[_key("trip_template")]]
        st.session_state[_key("trip_until")] = start + timedelta(days=days)


def _on_trip_save() -> None:
    def change(state, now):
        return store.add_trip(
            state,
            st.session_state[_key("trip_template")],
            start=_moment("Die Abreise", day_key="trip_from", clock_key="trip_from_time", now=now),
            end=_moment("Die Rückkehr", day_key="trip_until", clock_key="trip_until_time", now=now),
            now=now,
        )

    if _write_absence(change, run=False):
        for name in ("template", "from", "from_time", "until", "until_time"):
            st.session_state.pop(_key(f"trip_{name}"), None)


def _on_trip_delete(trip_id: str) -> None:
    running: list[bool] = []

    def change(state, now):
        trip = store.active_trip(state, now)
        running.append(trip is not None and trip["id"] == trip_id)
        return store.remove_trip(state, trip_id)

    if _write_absence(change, run=False) and running[0]:
        run_request.request_run(run_request.ABSENCE_CARD)


def _on_trip_start(trip_id: str) -> None:
    _write_absence(lambda state, now: store.start_trip_now(state, trip_id, now=now), run=True)


def _on_reset_file() -> None:
    try:
        store.reset_file()
        st.session_state.pop(_ERROR_KEY, None)
    except OSError as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _render_ready(state: dict, ev: dict, now: datetime) -> rule.Origin:
    key = _key(str(ev["id"]), "ready")
    deadline, origin = active_input(state, ev, store.KIND_READY_BY, now)
    known = isinstance(deadline, datetime)
    st.session_state[key] = deadline.astimezone(now.tzinfo).time() if known else None
    st.time_input(
        "Fertig um", key=key, step=timedelta(minutes=15), on_change=_on_ready, args=(ev,)
    )
    if not known and origin.origin == rule.ORIGIN_HOUSE_PROFILE:
        st.caption("Heute kein Ladeplan im Hausprofil")
    else:
        st.caption(origin_label(origin, now))
    return origin


def _limit_options(limit: int, origin: rule.Origin) -> list[int]:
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
        options=_limit_options(int(limit), origin),
        key=key,
        on_change=_on_limit,
        args=(ev,),
    )
    st.caption(origin_label(origin, now))


def _render_charge_now(state: dict, ev: dict, now: datetime, *, limit) -> rule.Origin:
    key = _key(str(ev["id"]), "now")
    floor, origin = active_input(state, ev, store.KIND_SOC_MIN_IMMEDIATE, now)
    on = _charge_now_on(floor, origin, limit)
    st.session_state[key] = on
    st.toggle(
        "⚡ Jetzt laden (bis zum Ladeziel, ohne auf günstigen Strom zu warten)",
        key=key,
        disabled=limit is None and not on,
        on_change=_on_charge_now,
        args=(ev,),
    )
    label = origin_label(origin, now)
    if floor and not on:
        label = f"Bis mindestens {int(floor)} % lädt Earnie immer sofort · {label}"
    st.caption(label)
    return origin


def render_ev_inputs(state: dict, ev: dict, now: datetime, *, heading: bool = True) -> None:
    """Draw the inputs and the weekly plan of one EV."""
    cid = str(ev["id"])
    if heading:
        st.subheader(f"🚗 {_ev_label(ev)}")
    run_request.render_notice(run_request.ev_card(cid))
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


def _shown(trip: dict | None) -> tuple[str | None, str | None]:
    return (None, None) if trip is None else (trip["id"], trip["end"])


def _render_return(trip: dict | None, now: datetime) -> None:
    day_key, clock_key, running_key = (
        _key("absent_until"), _key("absent_until_time"), _key("absent_running")
    )
    today = now.date()
    if trip is None and st.session_state.pop(running_key, False):
        st.session_state.pop(day_key, None)
        st.session_state.pop(clock_key, None)
    if trip is not None:
        st.session_state[running_key] = True
        end = store.trip_period(trip)[1].astimezone(now.tzinfo)
        earliest, day, clock = today, end.date(), end.time()
    else:
        earliest = today + timedelta(days=1)
        day = st.session_state.get(day_key)
        if not isinstance(day, date) or day < earliest:
            day = today + timedelta(days=_SPONTANEOUS_DAYS)
        clock = st.session_state.get(clock_key, _RETURN)
    st.session_state[day_key] = day
    st.session_state[clock_key] = clock
    on_change = None if trip is None else _on_absence
    args = _shown(trip)
    left, right = st.columns([2, 1])
    left.date_input(
        "Zurück am",
        key=day_key,
        min_value=earliest,
        format="DD.MM.YYYY",
        on_change=on_change,
        args=args,
    )
    right.time_input("um", key=clock_key, step=_CLOCK_STEP, on_change=on_change, args=args)


def _trip_moment(when: datetime, now: datetime) -> str:
    local = when.astimezone(now.tzinfo)
    return f"{_WEEKDAYS[local.weekday()]} {local:%d.%m.%Y %H:%M}"


def trip_label(trip: dict, now: datetime) -> str:
    start, end = store.trip_period(trip)
    return f"{trip['label']}: {_trip_moment(start, now)} bis {_trip_moment(end, now)}"


def _render_planned_trips(state: dict, now: datetime) -> None:
    trips = store.upcoming_trips(state, now)
    if not trips:
        return
    st.markdown("**Geplante Reisen**")
    for trip in trips:
        st.write(trip_label(trip, now))
        with st.container(horizontal=True):
            departure = store.trip_period(trip)[0].astimezone(now.tzinfo).date()
            if departure <= now.date() + timedelta(days=1):
                st.button(
                    "Jetzt abreisen",
                    key=_key("trip_start", trip["id"]),
                    on_click=_on_trip_start,
                    args=(trip["id"],),
                )
            st.button(
                "Löschen",
                key=_key("trip_delete", trip["id"]),
                on_click=_on_trip_delete,
                args=(trip["id"],),
            )


def _render_trip_form(now: datetime) -> None:
    first = now.date() + timedelta(days=1)
    template = st.session_state.setdefault(_key("trip_template"), next(iter(TRIP_TEMPLATES)))
    start = st.session_state.get(_key("trip_from"))
    if not isinstance(start, date) or start < now.date():
        start = st.session_state[_key("trip_from")] = first
        st.session_state[_key("trip_until")] = start + timedelta(days=TRIP_TEMPLATES[template])
    until = st.session_state.get(_key("trip_until"))
    if not isinstance(until, date) or until < start:
        st.session_state[_key("trip_until")] = start + timedelta(days=TRIP_TEMPLATES[template])
    st.session_state.setdefault(_key("trip_from_time"), _DEPARTURE)
    st.session_state.setdefault(_key("trip_until_time"), _RETURN)
    st.selectbox(
        "Vorlage", list(TRIP_TEMPLATES), key=_key("trip_template"), on_change=_on_trip_dates
    )
    for label, day_key, clock_key, earliest, on_change in (
        ("Abreise am", "trip_from", "trip_from_time", now.date(), _on_trip_dates),
        ("Rückkehr am", "trip_until", "trip_until_time", start, None),
    ):
        left, right = st.columns([2, 1])
        left.date_input(
            label, key=_key(day_key), min_value=earliest, format="DD.MM.YYYY", on_change=on_change
        )
        right.time_input("um", key=_key(clock_key), step=_CLOCK_STEP)
    st.button("Reise speichern", key=_key("trip_save"), on_click=_on_trip_save)


def render_absence_input(state: dict, now: datetime, *, heading: bool = True) -> None:
    """Draw the absence input: the running absence, the planned trips and the form for a new one."""
    from optimizer.absent_mode import resolve_absent_status

    if heading:
        st.subheader("🏖️ Abwesenheit")
    run_request.render_notice(run_request.ABSENCE_CARD)
    error = st.session_state.pop(_ABSENCE_ERROR_KEY, None)
    if error:
        st.error(error)
    trip = store.active_trip(state, now)
    st.session_state[_key("absent")] = trip is not None
    st.toggle(
        "Ich bin verreist",
        key=_key("absent"),
        on_change=_on_absence,
        args=_shown(trip),
    )
    _render_return(trip, now)
    if trip is not None:
        until = store.trip_period(trip)[1]
        st.caption(f"{trip['label']} · gilt bis {fmt_moment(until, now, is_end=False)}")
    if not demo.active():
        status = resolve_absent_status()
        if status.get("ehal_live"):
            st.caption(
                "Auch im Smarthome als abwesend gesetzt: Das Cockpit kann das nicht aufheben, "
                "das geht nur im Smarthome."
            )
    _render_planned_trips(state, now)
    with st.expander("Reise planen", key=_key("trip_form")):
        _render_trip_form(now)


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
