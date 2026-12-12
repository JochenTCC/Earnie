"""Weekly charging plan of an EV in the Cockpit (Cockpit P4).

Two rows, „Werktage (Mo–Fr)“ and „Wochenende (Sa–So)“, the house profile's
``charging_schedule.weekday`` / ``weekend``: charging on / off, „Fertig um“ (full hour) and
the daily target (rest SoC). A change is permanent and goes to the house profile
(``house_config.ev_week_plan``), unlike the inputs above it, which are exceptions until the
next ready-by time (P3). The house file is the truth: each run seeds the widgets from it,
writes run in ``on_change`` callbacks (rule ``streamlit-ui-state.mdc``). In demo mode (P7)
the plan of the example EV lives in the browser session (``ui/cockpit_demo.py``).
"""
from __future__ import annotations

import streamlit as st

import config
from house_config import ev_week_plan as plan
from ui import cockpit_demo as demo

_ERROR_KEY = "cockpit_week_plan_error"
_KEY = "cockpit_week::"
_HOURS = list(range(24))


def _key(ev_id: str, day_key: str, field: str) -> str:
    return f"{_KEY}{ev_id}::{day_key}::{field}"


def _house_path() -> str:
    from runtime_store.persist_paths import resolve_house_profiles_json_path

    return resolve_house_profiles_json_path()


def _active_profile_id() -> str:
    profile = config.get_resolved_runtime_settings().get("_house_profile")
    profile_id = str((profile or {}).get("id", "")).strip()
    if not profile_id:
        raise ValueError("Kein Hausprofil geladen: Der Wochenplan steht im Hausprofil.")
    return profile_id


def _save(ev_id: str, day_key: str, **change) -> None:
    from runtime_store.shadow.errors import ConfigReadOnlyError

    try:
        if demo.active():
            demo.save_week_day_plan(ev_id, day_key, **change)
        else:
            plan.save_day_plan(_house_path(), _active_profile_id(), ev_id, day_key, **change)
            config.reload_config()
        st.session_state.pop(_ERROR_KEY, None)
    except (ValueError, KeyError, OSError, ConfigReadOnlyError) as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _on_toggle(ev_id: str, day_key: str) -> None:
    _save(ev_id, day_key, enabled=bool(st.session_state.get(_key(ev_id, day_key, "on"))))


def _on_ready(ev_id: str, day_key: str) -> None:
    _save(ev_id, day_key, ready_by_hour=int(st.session_state[_key(ev_id, day_key, "ready")]))


def _on_soc(ev_id: str, day_key: str) -> None:
    """Only the target: a cleared field changes nothing (no target means no daily charging)."""
    soc = st.session_state.get(_key(ev_id, day_key, "soc"))
    if soc is not None:
        _save(ev_id, day_key, daily_rest_soc=float(soc))


def _render_day(ev_id: str, day_key: str, block: dict | None) -> None:
    on_key = _key(ev_id, day_key, "on")
    ready_key = _key(ev_id, day_key, "ready")
    soc_key = _key(ev_id, day_key, "soc")
    st.session_state[on_key] = block is not None
    shown = block or plan.DEFAULT_DAY_PLANS[day_key]
    st.session_state[ready_key] = int(shown.get("ready_by_hour", 0)) % 24
    if block is None:
        st.session_state[soc_key] = float(plan.DEFAULT_DAY_PLANS[day_key]["daily_rest_soc"])
    else:  # a stored block without target shows an empty field, not a default
        target = block.get("daily_rest_soc")
        st.session_state[soc_key] = None if target is None else float(target)
    col_day, col_ready, col_soc = st.columns([2, 1, 1])
    with col_day:
        st.toggle(plan.DAY_LABELS[day_key], key=on_key, on_change=_on_toggle, args=(ev_id, day_key))
    disabled = block is None
    with col_ready:
        st.selectbox(
            "Fertig um",
            options=_HOURS,
            format_func=lambda h: f"{h:02d}:00",
            key=ready_key,
            disabled=disabled,
            on_change=_on_ready,
            args=(ev_id, day_key),
        )
    with col_soc:
        st.number_input(
            "Tagesziel (%)",
            min_value=0.0,
            max_value=100.0,
            step=1.0,
            format="%.0f",
            key=soc_key,
            disabled=disabled,
            on_change=_on_soc,
            args=(ev_id, day_key),
            help="Ladestand, den das Auto an diesem Tagtyp zur Fertig-Zeit mindestens hat.",
        )
    if block is not None and block.get("daily_rest_soc") is None:
        st.caption("Ohne Tagesziel gespeichert: kein tägliches Laden an diesem Tagtyp.")


def _read_blocks(ev_id: str) -> dict[str, dict | None]:
    if demo.active():
        return {d: demo.week_day_plan(ev_id, d) for d in plan.DAY_KEYS}
    from house_config.profiles_store import _read_json

    raw = _read_json(_house_path())
    profile_id = _active_profile_id()
    return {d: plan.day_plan(raw, profile_id, ev_id, d) for d in plan.DAY_KEYS}


def render_week_plan(ev: dict) -> None:
    """The weekly plan of one EV (house profile), below its exceptions."""
    ev_id = str(ev["id"])
    with st.expander("📅 Jede Woche (Hausprofil)"):
        st.caption(
            "Dauerhafte Einstellung: gilt jede Woche, bis du sie wieder änderst. "
            "Für eine einmalige Ausnahme die Eingaben oben nutzen."
        )
        error = st.session_state.get(_ERROR_KEY)
        if error:
            st.error(error)
        try:
            blocks = _read_blocks(ev_id)
        except (ValueError, KeyError, OSError) as exc:
            st.error(f"Wochenplan nicht lesbar: {exc}")
            return
        for day_key in plan.DAY_KEYS:
            _render_day(ev_id, day_key, blocks[day_key])
