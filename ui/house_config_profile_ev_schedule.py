"""EV charging schedule fields (day plans, MILP fine-tuning) of the Hausprofil form."""
from __future__ import annotations

import streamlit as st

from house_config.profile_schema_defaults import ev_schedule_default
from ui.form_layout import WIDE_LABEL_RATIOS, labeled_checkbox, labeled_number_input
from ui.house_config_profile_session import _scoped_key


# Day plan of a new EV, and of a day type switched on in the form. A day type without a
# block (or without ``daily_rest_soc``) has no daily charging target: the form shows it as
# "kein Laden an diesem Tagtyp" and never fills these values in on its own.
DEFAULT_DAY_PLANS: dict[str, dict] = {
    "weekday": {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0},
    "weekend": {"car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 30.0},
}
_DAY_PREFIX = {"weekday": "Werktag", "weekend": "Wochenende"}
_DAY_FIELD_SUFFIX = {
    "car_available_from_hour": "from",
    "ready_by_hour": "ready",
    "daily_rest_soc": "soc",
}


def _day_widget_suffixes(day_key: str, index: int) -> tuple[str, dict[str, str]]:
    """(switch suffix, field -> widget suffix) of one day type's plan."""
    prefix = _DAY_PREFIX[day_key]
    return (
        f"hc_ev_{prefix}_on_{index}",
        {
            field: f"hc_ev_{prefix}_{suffix}_{index}"
            for field, suffix in _DAY_FIELD_SUFFIX.items()
        },
    )


def _day_field_value(field: str, raw) -> int | float:
    return float(raw) if field == "daily_rest_soc" else int(raw)


def _day_widget_values(day_key: str, block: dict, index: int) -> dict:
    """Widget values of one day type: switch on for a stored block, its fields as stored."""
    on_suffix, field_suffixes = _day_widget_suffixes(day_key, index)
    values: dict = {on_suffix: bool(block)}
    for field, suffix in field_suffixes.items():
        if block.get(field) is not None:
            values[suffix] = _day_field_value(field, block[field])
    return values


def _seed_switched_on_day_plan(day_key: str, on_key: str, field_keys: dict[str, str]) -> None:
    """Switch turned on: empty fields get the default plan of this day type."""
    if not st.session_state.get(on_key):
        return
    for field, key in field_keys.items():
        if st.session_state.get(key) is None:
            st.session_state[key] = DEFAULT_DAY_PLANS[day_key][field]


def _render_day_schedule(
    day_key: str,
    block: dict,
    *,
    index: int,
    session_scope: str,
) -> dict | None:
    """One day type's plan; ``None`` when the day type has no plan (no charging target)."""
    prefix = _DAY_PREFIX[day_key]
    on_suffix, field_suffixes = _day_widget_suffixes(day_key, index)
    on_key = _scoped_key(session_scope, on_suffix)
    field_keys = {
        field: _scoped_key(session_scope, suffix) for field, suffix in field_suffixes.items()
    }
    on_opts: dict = {} if on_key in st.session_state else {"value": bool(block)}
    enabled = labeled_checkbox(
        f"Ladeplan {prefix}",
        key=on_key,
        on_change=_seed_switched_on_day_plan,
        args=(day_key, on_key, field_keys),
        help=(
            "Aus: an diesem Tagtyp plant Earnie kein tägliches Laden (kein Rest-SOC, "
            "kein Ladeziel). Ein: Ankunft, Fertig-Zeit und Rest-SOC dieses Tagtyps."
        ),
        **on_opts,
    )
    if not enabled:
        st.caption(f"{prefix}: kein Laden an diesem Tagtyp.")
        return None

    def _stored(field: str):
        raw = block.get(field)
        return None if raw is None else _day_field_value(field, raw)

    values = {
        "car_available_from_hour": labeled_number_input(
            f"{prefix}: Ankunft ab (Stunde)",
            min_value=0,
            max_value=23,
            value=_stored("car_available_from_hour"),
            ratios=WIDE_LABEL_RATIOS,
            key=field_keys["car_available_from_hour"],
        ),
        "ready_by_hour": labeled_number_input(
            f"{prefix}: Fertig bis (Stunde)",
            min_value=0,
            max_value=23,
            value=_stored("ready_by_hour"),
            ratios=WIDE_LABEL_RATIOS,
            key=field_keys["ready_by_hour"],
        ),
        "daily_rest_soc": labeled_number_input(
            f"{prefix}: Rest-SOC (%)",
            min_value=0.0,
            max_value=100.0,
            value=_stored("daily_rest_soc"),
            step=1.0,
            ratios=WIDE_LABEL_RATIOS,
            key=field_keys["daily_rest_soc"],
        ),
    }
    if values["daily_rest_soc"] is None:
        st.caption(f"{prefix}: ohne Rest-SOC kein tägliches Ladeziel an diesem Tagtyp.")
    return {
        field: _day_field_value(field, value)
        for field, value in values.items()
        if value is not None
    }


def _render_ev_charging_schedule(
    sched: dict, index: int, *, session_scope: str, dynamic: bool = False
) -> dict:
    forecast_key = _scoped_key(session_scope, f"hc_ev_forecast_{index}")
    forecast_opts: dict = {}
    if forecast_key not in st.session_state:
        forecast_opts["value"] = bool(
            sched.get("forecast_when_absent", ev_schedule_default("forecast_when_absent"))
        )
    return {
        "target_soc_percent": labeled_number_input(
            "Ziel-SOC (%)",
            min_value=0.0,
            max_value=100.0,
            value=float(sched.get("target_soc_percent", ev_schedule_default("target_soc_percent"))),
            key=_scoped_key(session_scope, f"hc_ev_target_soc_{index}"),
        ),
        "charging_efficiency": labeled_number_input(
            "Lade-Wirkungsgrad",
            min_value=0.01,
            max_value=1.0,
            value=float(sched.get("charging_efficiency", ev_schedule_default("charging_efficiency"))),
            step=0.01,
            key=_scoped_key(session_scope, f"hc_ev_eff_{index}"),
        ),
        "forecast_when_absent": labeled_checkbox(
            "Prognose, wenn nicht angeschlossen",
            **forecast_opts,
            key=forecast_key,
            help=(
                "Lade-Prognose ohne Wallbox-Anschluss (charging_schedule). Bei dynamischer "
                "Wallbox-Zuordnung plant Earnie das Auto an den Wallboxen, die gerade frei sind."
                if dynamic
                else "Lade-Prognose ohne Wallbox-Anschluss (charging_schedule). "
                "Unabhängig vom Haus-Abwesenheitsmodus."
            ),
        ),
        **_render_day_plans(sched, index, session_scope=session_scope),
    }


def _render_day_plans(sched: dict, index: int, *, session_scope: str) -> dict:
    """``weekday`` / ``weekend`` blocks of the form; a day type without a plan is left out."""
    plans: dict = {}
    for day_key in DEFAULT_DAY_PLANS:
        block = _render_day_schedule(
            day_key,
            sched.get(day_key) or {},
            index=index,
            session_scope=session_scope,
        )
        if block is not None:
            plans[day_key] = block
    if not any(plans.values()):
        st.error(
            "Ladeplan fehlt: Werktag und/oder Wochenende braucht einen Ladeplan "
            "(Ankunft, Fertig-Zeit oder Rest-SOC)."
        )
    return plans


def _suggested_ev_milp(min_power_kw: float) -> dict:
    from optimizer.eauto_milp import (
        SUGGESTED_TIE_BREAK_ON_EPSILON,
        SUGGESTED_TIE_BREAK_TIME_EPSILON,
        suggested_min_remaining_kwh,
    )

    return {
        "live_modus_a_min_remaining_kwh": suggested_min_remaining_kwh(min_power_kw),
        "tie_break_on_epsilon": SUGGESTED_TIE_BREAK_ON_EPSILON,
        "tie_break_time_epsilon": SUGGESTED_TIE_BREAK_TIME_EPSILON,
    }


def _render_ev_milp_fields(
    milp: dict, min_power_kw: float, index: int, *, session_scope: str
) -> dict:
    """``charging_schedule.milp`` — required for live charging with a current setpoint."""
    suggested = _suggested_ev_milp(min_power_kw)
    st.markdown("**MILP-Feintuning**")
    st.caption(
        "Pflicht für die Live-Optimierung, wenn Earnie den Ladestrom vorgibt. "
        "Ohne gespeicherte Werte trägt das Formular die Vorschläge ein "
        "(Restmenge 2 × Mindestleistung) und speichert sie automatisch mit dem Hausprofil."
    )
    return {
        "live_modus_a_min_remaining_kwh": labeled_number_input(
            "Kontinuierlich laden ab Restmenge (kWh)",
            min_value=0.001,
            value=float(
                milp.get(
                    "live_modus_a_min_remaining_kwh",
                    suggested["live_modus_a_min_remaining_kwh"],
                )
            ),
            step=0.1,
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_ev_milp_rem_{index}"),
            help=(
                "Liegt die noch zu ladende Energie darüber, gibt Earnie eine stetige "
                "Ladeleistung vor; darunter schaltet es in ganzen Viertelstunden "
                "(live_modus_a_min_remaining_kwh)."
            ),
        ),
        "tie_break_on_epsilon": labeled_number_input(
            "Tie-Break Einschalten (ε₁)",
            min_value=0.0,
            value=float(milp.get("tie_break_on_epsilon", suggested["tie_break_on_epsilon"])),
            step=0.0001,
            format="%.5f",
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_ev_milp_eps_on_{index}"),
            help="Kleine Strafe je Lade-Viertelstunde; soll weit unter dem kleinsten Bezugspreis liegen.",
        ),
        "tie_break_time_epsilon": labeled_number_input(
            "Tie-Break Zeitpunkt (ε₂)",
            min_value=0.0,
            value=float(
                milp.get("tie_break_time_epsilon", suggested["tie_break_time_epsilon"])
            ),
            step=0.0001,
            format="%.5f",
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_ev_milp_eps_time_{index}"),
            help="Kleine Strafe für spätes Laden; bei gleichen Kosten lädt Earnie früher.",
        ),
    }
