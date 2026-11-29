"""Monitor panel of the PV snow switch (``docs/dev/pv-snow-switch.md``).

All writes run in button callbacks (``on_click``): the state file is the truth, widgets
never get written after they rendered (rule ``streamlit-ui-state.mdc``).
"""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

import streamlit as st

import config
from data.pv_snow import RELEASE_SHARE, markable_planes
from runtime_store import pv_snow_state

_ERROR_KEY = "pv_snow_panel_error"
_PLANES_KEY = "pv_snow_planes"
_END_DATE_KEY = "pv_snow_end_date"
_END_TIME_KEY = "pv_snow_end_time"

_REASON_DE = {
    pv_snow_state.REASON_MEASURED_SHARE: "PV liefert wieder",
    pv_snow_state.REASON_TIME_LIMIT: "Ende erreicht",
    pv_snow_state.REASON_MANUAL: "von Hand beendet",
    pv_snow_state.REASON_PLANE_REMOVED: "PV-Feld entfernt",
}


def _now() -> datetime:
    return datetime.now(ZoneInfo(config.get_planning_timezone()))


def plane_options(pv_systems: list[dict]) -> dict[str, str]:
    """Plane id → unique option text of the markable planes.

    The label alone when it is unique, otherwise ``label (id)``, so two planes with the
    same label never collapse into one option.
    """
    planes = markable_planes(pv_systems)
    labels = [str(p.get("label") or p["id"]) for p in planes]
    out: dict[str, str] = {}
    for plane, label in zip(planes, labels):
        pid = str(plane["id"])
        out[pid] = label if labels.count(label) == 1 else f"{label} ({pid})"
    return out


def _fmt(ts: str, now: datetime) -> str:
    when = datetime.fromisoformat(ts).astimezone(now.tzinfo)
    delta = (when.date() - now.date()).days
    day = {0: "heute", 1: "morgen", -1: "gestern"}.get(delta, when.strftime("%d.%m."))
    return f"{day} {when.strftime('%H:%M')}"


def _store(update) -> None:
    try:
        state = update(pv_snow_state.load_state(), _now())
        pv_snow_state.save_state(state)
    except (ValueError, OSError) as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _on_activate(planes: list[str]) -> None:
    _store(
        lambda s, now: pv_snow_state.activate(
            s, planes, now=now, until=pv_snow_state.default_until(now), set_by="ui"
        )
    )


def _on_activate_selected(options: dict[str, str]) -> None:
    by_option = {text: pid for pid, text in options.items()}
    chosen = [by_option[t] for t in st.session_state.get(_PLANES_KEY) or [] if t in by_option]
    end_date = st.session_state.get(_END_DATE_KEY)
    end_time = st.session_state.get(_END_TIME_KEY)

    def _update(state, now):
        until = datetime.combine(end_date, end_time, tzinfo=now.tzinfo)
        return pv_snow_state.activate(state, chosen, now=now, until=until, set_by="ui")

    _store(_update)


def _on_release(planes: list[str]) -> None:
    _store(
        lambda s, now: pv_snow_state.release(
            s, planes, now=now, reason=pv_snow_state.REASON_MANUAL
        )
    )


def _on_reset_broken_file() -> None:
    try:
        pv_snow_state.save_state(pv_snow_state.empty_state())
    except OSError as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _render_active(state: dict, active: list[str], names: dict[str, str], now) -> None:
    listed = ", ".join(names.get(p, p) for p in active)
    since = min(state["planes"][p]["since"] for p in active)
    until = max(state["planes"][p]["until"] for p in active)
    st.info(
        f"❄️ **Schnee-Schalter aktiv:** {listed} — seit {_fmt(since, now)}, "
        f"endet spätestens {_fmt(until, now)} oder sobald die PV wieder mindestens "
        f"{int(RELEASE_SHARE * 100)} % der Prognose liefert."
    )
    st.button(
        "Schnee-Schalter beenden",
        key="pv_snow_release_all",
        on_click=_on_release,
        args=(active,),
    )
    if len(active) > 1:
        cols = st.columns(len(active))
        for col, plane in zip(cols, active):
            col.button(
                f"{names.get(plane, plane)} beenden",
                key=f"pv_snow_release::{plane}",
                on_click=_on_release,
                args=([plane],),
            )


def _render_choose(options: dict[str, str], now: datetime, *, title: str) -> None:
    with st.expander(title, expanded=False):
        default_end = pv_snow_state.default_until(now)
        st.multiselect("Verschneite PV-Felder", options=list(options.values()), key=_PLANES_KEY)
        c1, c2 = st.columns(2)
        c1.date_input(
            "Ende (Datum)",
            value=default_end.date(),
            min_value=now.date(),
            max_value=(now + pv_snow_state.MAX_DURATION).date(),
            key=_END_DATE_KEY,
        )
        c2.time_input("Ende (Uhrzeit)", value=time(default_end.hour, 0), key=_END_TIME_KEY)
        st.button(
            "Schnee-Schalter setzen",
            key="pv_snow_activate_selected",
            on_click=_on_activate_selected,
            args=(options,),
        )


def _render_recent(state: dict, names: dict[str, str], now: datetime) -> None:
    today = [
        h
        for h in state["history"]
        if datetime.fromisoformat(h["ended"]).astimezone(now.tzinfo).date() == now.date()
    ]
    if not today:
        return
    last = today[-1]
    ended = datetime.fromisoformat(last["ended"]).astimezone(now.tzinfo)
    st.caption(
        f"Schnee-Schalter für {names.get(last['plane'], last['plane'])} um "
        f"{ended.strftime('%H:%M')} beendet: {_REASON_DE.get(last['reason'], last['reason'])}."
    )


def render_pv_snow_panel() -> None:
    pv_systems = list(config.get_planning_pv_systems())
    options = plane_options(pv_systems)
    if not options:
        return
    names = {str(p["id"]): str(p.get("label") or p["id"]) for p in pv_systems}
    error = st.session_state.pop(_ERROR_KEY, None)
    if error:
        st.error(error)
    now = _now()
    try:
        state = pv_snow_state.load_state()
    except (ValueError, OSError) as exc:
        st.error(
            f"Schnee-Schalter: Zustand nicht lesbar ({exc}). Earnie plant ohne "
            "Schnee-Schalter, bis die Datei repariert oder zurückgesetzt ist."
        )
        st.button(
            "Schnee-Schalter-Zustand zurücksetzen",
            key="pv_snow_reset_broken",
            on_click=_on_reset_broken_file,
        )
        return
    active = sorted(pv_snow_state.active_factors(state, now=now))
    free = {pid: text for pid, text in options.items() if pid not in active}
    if active:
        _render_active(state, active, names, now)
        if free:
            _render_choose(free, now, title="Weitere PV-Felder als verschneit markieren")
        return
    st.button(
        "❄️ Schnee auf den Modulen",
        key="pv_snow_activate_all",
        help=(
            "Alle PV-Felder als verschneit markieren: Earnie plant ohne ihren PV-Ertrag bis "
            f"{_fmt(pv_snow_state.default_until(now).isoformat(), now)}."
        ),
        on_click=_on_activate,
        args=(sorted(free),),
    )
    _render_choose(free, now, title="Einzelne PV-Felder / Ende wählen")
    _render_recent(state, names, now)
