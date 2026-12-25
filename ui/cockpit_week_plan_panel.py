"""Weekly charging plan of an EV in the Cockpit (Cockpit P4).

Two rows, „Werktage (Mo–Fr)“ and „Wochenende (Sa–So)“, the house profile's
``charging_schedule.weekday`` / ``weekend``: charging on / off and „Fertig um“ (full hour).
The arrival hour and ``daily_rest_soc`` (the expected charge on arrival, an assumption and not
a wish) are shown, and set in the house configurator only. A day type switched off and on
again gets its last plan back; the browser session remembers it, a new session starts from
the defaults. A change is permanent and goes to the house
profile (``house_config.ev_week_plan``), unlike the inputs above it, which are exceptions until
the next ready-by time (P3). The house file is the truth: each run seeds the widgets from it,
writes run in ``on_change`` callbacks (rule ``streamlit-ui-state.md``). In demo mode (P7)
the plan of the example EV lives in the browser session (``ui/cockpit_demo.py``).
"""
from __future__ import annotations

import config
from house_config import ev_week_plan as plan
from ui import cockpit_demo as demo
from ui.frontend import st

_ERROR_KEY = "cockpit_week_plan_error"
_KEY = "cockpit_week::"
_HOURS = list(range(24))
INTRO = (
    "Dauerhafte Einstellung: gilt jede Woche, bis du sie wieder änderst. "
    "Für eine einmalige Ausnahme die Eingaben oben nutzen."
)
NO_REST_SOC = (
    "Kein tägliches Laden an diesem Tagtyp: Im Hauskonfigurator fehlt der Rest-SOC "
    "(E-Auto → Ladeplan)."
)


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


def save_to_profile(ev_id: str, day_key: str, **change) -> None:
    """Change one day type in the house profile (raises on failure)."""
    plan.save_day_plan(_house_path(), _active_profile_id(), ev_id, day_key, **change)


def _save(ev_id: str, day_key: str, **change) -> None:
    from runtime_store.shadow.errors import ConfigReadOnlyError

    try:
        if demo.active():
            demo.save_week_day_plan(ev_id, day_key, **change)
        else:
            save_to_profile(ev_id, day_key, **change)
            config.reload_config()
        st.session_state.pop(_ERROR_KEY, None)
    except (ValueError, KeyError, OSError, ConfigReadOnlyError) as exc:
        st.session_state[_ERROR_KEY] = str(exc)


def _on_toggle(ev_id: str, day_key: str, last: dict | None) -> None:
    on = bool(st.session_state.get(_key(ev_id, day_key, "on")))
    _save(ev_id, day_key, enabled=on, restore=last)


def _on_ready(ev_id: str, day_key: str) -> None:
    _save(ev_id, day_key, ready_by_hour=int(st.session_state[_key(ev_id, day_key, "ready")]))


def _last_plan(ev_id: str, day_key: str, block: dict | None) -> dict | None:
    """The plan last seen in this session, for switching the day type on again."""
    profile = "demo" if demo.active() else _active_profile_id()
    key = _key(f"{profile}::{ev_id}", day_key, "last")
    if block is not None:
        st.session_state[key] = dict(block)
    return st.session_state.get(key)


def _assumptions(block: dict) -> str:
    """Arrival hour and expected charge on arrival in force, e.g. „Ankunft 18:00 mit 40 %“."""
    hour = block.get("car_available_from_hour")
    arrival = "Ankunft" if hour is None else f"Ankunft ab {int(hour):02d}:00"
    soc = f"{round(float(block['daily_rest_soc']), 1):g}".replace(".", ",")
    return f"Angenommen: {arrival} mit {soc} % Ladestand (Rest-SOC im Hauskonfigurator)"


def day_caption(block: dict | None) -> str | None:
    if block is None:
        return None
    return NO_REST_SOC if block.get("daily_rest_soc") is None else _assumptions(block)


def ready_hour(shown: dict) -> int:
    return int(shown.get("ready_by_hour", 0)) % 24


def _render_day(ev_id: str, day_key: str, block: dict | None) -> None:
    on_key = _key(ev_id, day_key, "on")
    ready_key = _key(ev_id, day_key, "ready")
    st.session_state[on_key] = block is not None
    last = _last_plan(ev_id, day_key, block)
    shown = block or last or plan.DEFAULT_DAY_PLANS[day_key]
    st.session_state[ready_key] = ready_hour(shown)
    col_day, col_ready = st.columns([2, 1])
    with col_day:
        st.toggle(
            plan.DAY_LABELS[day_key],
            key=on_key,
            on_change=_on_toggle,
            args=(ev_id, day_key, last),
            help=(
                "Nach dem Wiedereinschalten gilt der letzte Plan, nach einem Neuladen der Seite "
                "die Vorgabe. Ankunft und Rest-SOC (Ladestand bei Ankunft) lassen sich im "
                "Hauskonfigurator ändern (E-Auto → Ladeplan)."
            ),
        )
    with col_ready:
        st.selectbox(
            "Fertig um",
            options=_HOURS,
            format_func=lambda h: f"{h:02d}:00",
            key=ready_key,
            disabled=block is None,
            on_change=_on_ready,
            args=(ev_id, day_key),
        )
    if caption := day_caption(block):
        st.caption(caption)


def read_blocks(ev_id: str) -> dict[str, dict | None]:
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
        st.caption(INTRO)
        error = st.session_state.get(_ERROR_KEY)
        if error:
            st.error(error)
        try:
            blocks = read_blocks(ev_id)
        except (ValueError, KeyError, OSError) as exc:
            st.error(f"Wochenplan nicht lesbar: {exc}")
            return
        for day_key in plan.DAY_KEYS:
            _render_day(ev_id, day_key, blocks[day_key])
