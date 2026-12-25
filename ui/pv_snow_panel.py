"""Monitor panel of the PV snow switch (``docs/dev/pv-snow-switch.md``).

One checkbox per markable plane, side by side (``_COLUMNS_PER_ROW`` per row): tick =
mark as snow-covered, untick = end. Without a marked plane the panel shows only when the
forecast has frost today or tomorrow (:func:`data.pv_snow.frost_today_or_tomorrow`). The state
file is the truth: each run sets the checkbox values from it before the widgets render,
so an automatic release shows up unticked on the next rerun; writes run only in the
``on_change`` callback (rule ``streamlit-ui-state.md``).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import config
from data import pv_snow
from runtime_store import pv_snow_state
from ui.frontend import st

_ERROR_KEY = "pv_snow_panel_error"
_CHECKBOX_PREFIX = "pv_snow_cb::"

_REASON_DE = {
    pv_snow_state.REASON_MEASURED_SHARE: "PV liefert wieder",
    pv_snow_state.REASON_FROST_FREE_DAY: "frostfreier Tag",
    pv_snow_state.REASON_TIME_LIMIT: "Sicherheitsgrenze 14 Tage erreicht",
    pv_snow_state.REASON_MANUAL: "von Hand beendet",
    pv_snow_state.REASON_PLANE_REMOVED: "PV-Feld entfernt",
}
_END_REASON_DE = {
    pv_snow.END_FORECAST_FROST_FREE: "erster frostfreier Tag laut Prognose",
    pv_snow.END_NO_FROST_FREE_DAY: "kein frostfreier Tag in der Prognose, Sicherheitsgrenze",
    pv_snow.END_NO_FORECAST: "Temperaturprognose nicht verfügbar, Sicherheitsgrenze",
}
_COLUMNS_PER_ROW = 3
_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def _now() -> datetime:
    return datetime.now(ZoneInfo(config.get_planning_timezone()))


def plane_options(pv_systems: list[dict]) -> dict[str, str]:
    """Plane id → unique label of the markable planes (``label (id)`` on equal labels)."""
    planes = pv_snow.markable_planes(pv_systems)
    labels = [str(p.get("label") or p["id"]) for p in planes]
    out: dict[str, str] = {}
    for plane, label in zip(planes, labels):
        pid = str(plane["id"])
        out[pid] = label if labels.count(label) == 1 else f"{label} ({pid})"
    return out


def _day_word(day, now: datetime) -> str:
    delta = (day - now.date()).days
    if delta == 0:
        return "heute"
    if delta == 1:
        return "morgen"
    if delta == -1:
        return "gestern"
    return f"{_WEEKDAYS[day.weekday()]} {day.strftime('%d.%m.')}"


def fmt_moment(when: datetime, now: datetime, *, is_end: bool = False) -> str:
    """``heute 08:10``; an end at midnight (``is_end``) shows as ``Mi 24:00`` of the day before."""
    when = when.astimezone(now.tzinfo)
    if is_end and when.hour == 0 and when.minute == 0:
        return f"{_day_word((when - timedelta(days=1)).date(), now)} 24:00"
    return f"{_day_word(when.date(), now)} {when.strftime('%H:%M')}"


def _checkbox_key(plane: str) -> str:
    return f"{_CHECKBOX_PREFIX}{plane}"


def _on_toggle(plane: str) -> None:
    ticked = bool(st.session_state.get(_checkbox_key(plane)))
    try:
        state = pv_snow_state.load_state()
        now = _now()
        if ticked:
            state = pv_snow_state.activate(state, [plane], now=now, set_by="ui")
        else:
            state = pv_snow_state.release(
                state, [plane], now=now, reason=pv_snow_state.REASON_MANUAL
            )
        pv_snow_state.save_state(state)
    except (ValueError, OSError) as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _on_reset_broken_file() -> None:
    try:
        pv_snow_state.save_state(pv_snow_state.empty_state())
    except OSError as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _planned_ends(state: dict, now: datetime) -> dict[str, tuple[datetime, str]]:
    """Ends stored by the daemon; computed here only for planes it has not seen yet."""
    active = pv_snow_state.active_factors(state, now=now)
    stored = {
        p: (datetime.fromisoformat(state["planes"][p]["planned_end"]),
            state["planes"][p]["planned_end_reason"])
        for p in active
        if state["planes"][p]["planned_end"] and state["planes"][p]["planned_end_reason"]
    }
    if len(stored) == len(active):
        return stored
    return pv_snow.planned_ends(state, now=now)


def _planes_without_own_measurement(planes: list[str]) -> list[str] | None:
    """Marked planes without an activated ``pv.{id}.sens_pv_production_active``.

    None when components.json cannot be read: then no hint at all (it would name every
    plane). The daemon decides by the live value; this hint only reflects the activation.
    """
    from ehal.pv_fields import pv_field
    from house_config.components_store import load_components_document
    from integrations.pv_attribution import binding_mapped
    from runtime_store.persist_paths import resolve_components_json_path

    try:
        doc = load_components_document(resolve_components_json_path())
    except Exception:  # noqa: BLE001 — hint only; no misleading text on a load error
        return None
    by_id = {
        str(p.get("id")): p
        for p in (doc or {}).get("pv_systems") or []
        if isinstance(p, dict)
    }
    return [
        p
        for p in planes
        if not binding_mapped(
            (by_id.get(p) or {}).get("ehal_bindings"),
            pv_field(p, "sens_pv_production_active"),
        )
    ]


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


def _visible_without_marked_plane(now: datetime) -> tuple[bool, str | None]:
    """(show, hint) when no plane is marked: only with frost today or tomorrow.

    A forecast that cannot be fetched shows the panel with a hint, so the switch stays
    usable (decided 2026-12-10).
    """
    try:
        return pv_snow.frost_today_or_tomorrow(now), None
    except Exception as exc:  # noqa: BLE001 — visibility only; the switch stays usable
        return True, (
            f"Temperaturprognose nicht verfügbar ({exc}): Der Schnee-Schalter wird "
            "deshalb auch ohne Frost angezeigt."
        )


def _render_plane(
    plane: str,
    label: str,
    state: dict,
    active: set[str],
    ends: dict[str, tuple[datetime, str]],
    now: datetime,
) -> None:
    key = _checkbox_key(plane)
    # The file is the truth (automatic release, other browser tab, daemon).
    st.session_state[key] = plane in active
    st.checkbox(
        f"❄️ {label} verschneit",
        key=key,
        on_change=_on_toggle,
        args=(plane,),
        help=(
            "Earnie plant dieses PV-Feld ohne Ertrag, bis die PV wieder liefert, ein "
            "Tag ohne Frost war oder spätestens 14 Tage."
        ),
    )
    if plane in active:
        since = datetime.fromisoformat(state["planes"][plane]["since"])
        end, reason = ends[plane]
        st.caption(
            f"seit {fmt_moment(since, now)} · Planung ohne PV bis "
            f"{fmt_moment(end, now, is_end=True)} – {_END_REASON_DE.get(reason, reason)}"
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
    active = set(pv_snow_state.active_factors(state, now=now))
    if not active:
        visible, hint = _visible_without_marked_plane(now)
        if not visible:
            # The checkboxes are not needed, but today's end stays readable.
            _render_recent(state, names, now)
            return
        if hint:
            st.caption(hint)
    ends = _planned_ends(state, now) if active else {}
    items = list(options.items())
    per_row = min(len(items), _COLUMNS_PER_ROW)
    for row_start in range(0, len(items), per_row):
        row = items[row_start : row_start + per_row]
        for column, (plane, label) in zip(st.columns(per_row), row):
            with column:
                _render_plane(plane, label, state, active, ends, now)
    unmeasured = _planes_without_own_measurement(sorted(active))
    if unmeasured:
        st.caption(
            "Ohne eigene Leistungsmessung ("
            + ", ".join(names.get(p, p) for p in unmeasured)
            + ") prüft Earnie die Freigabe über die Summe des Wechselrichters. Für eine "
            "Freigabe je Feld in der Signalliste das Signal "
            "`pv.<Kennung>.sens_pv_production_active` aktivieren."
        )
    _render_recent(state, names, now)
