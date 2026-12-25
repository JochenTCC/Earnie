"""Generic / Earnie-role consumer fields for Hausprofil form."""
from __future__ import annotations

from ui.house_config_profile_session import _SESSION_CONSUMERS_KEY, _scoped_key

import os

import streamlit as st

from house_config.earnie_role import (
    DEFAULT_MANUAL_HORIZON_H,
    EARNIE_ROLE_FLEX,
    EARNIE_ROLE_KNOWN,
    EARNIE_ROLE_MANUAL,
    resolve_earnie_role,
)
from house_config.generic_schedule import (
    DEFAULT_START_HOUR,
    MAX_START_SHIFT_H,
    format_start_window_caption,
    generic_annual_kwh,
    reject_legacy_start_flexibility,
)
from house_config.id_slug import slug_id
from house_config.migrate_pool_filter import default_filter_schedule
from house_config.planning_flex_bridge import POOL_FILTER_ID
from house_config.thermal_labels import (
    CONSUMER_TYPE_LABELS,
    building_class_option_label,
)
from runtime_store.persist_paths import resolve_house_profiles_json_path
from ui.house_config_io import (
    apply_csv_path_pending,
    csv_upload_widget_key,
    load_house_profiles,
    preview_baseload,
    queue_csv_path_update,
    save_profile_consumption_csv,
    single_csv_upload,
    upsert_house_profile,
)
from ui.auto_persist import auto_persist
from ui.form_layout import (
    WIDE_LABEL_RATIOS,
    labeled_checkbox,
    labeled_hour_select,
    labeled_number_input,
    labeled_selectbox,
    labeled_text_input,
)


_PASSTHROUGH_CONSUMER_KEYS = (
    "loxone_inputs",
    "loxone_outputs",
    "optimizer_flex",
    "thermal_flex_window",
    "max_on_quarterhours",
    "max_pulses_per_day",
    "min_on_quarterhours",
    "heating_power_threshold_kw",
    "actual_temp_step_c",
    "thermal_control",
    "filter_schedule",
    "daily_target_source",
    "daily_target_kwh",
    "profile_csv",
    "use_profile_csv",
    "ehal_bindings",
)


_EARNIE_ROLE_LABELS = {
    EARNIE_ROLE_KNOWN: "Bekannt (Grundlast)",
    EARNIE_ROLE_FLEX: "Gesteuert (Optimierung)",
    EARNIE_ROLE_MANUAL: "Manuelles Gerät",
}

# Form value of the role select only: saved as consumer ``pool_filter`` without a role.
_POOL_FILTER_LABEL = "Pool-Filter (Laufzeit aus der Poolsteuerung)"

_EARNIE_ROLE_OPTIONS = [EARNIE_ROLE_KNOWN, EARNIE_ROLE_FLEX, EARNIE_ROLE_MANUAL]

def _schedule_defaults(sched: dict) -> dict:
    reject_legacy_start_flexibility(sched)
    raw_shift = sched.get("start_shift_h")
    coerced_shift = 12.0 if raw_shift is None else float(raw_shift)
    return {
        "duration_h": float(sched.get("duration_h", 2.0) or 2.0),
        "start_hour": int(sched.get("start_hour", DEFAULT_START_HOUR)) % 24,
        "start_shift_h": coerced_shift,
    }

def _loxone_inputs_from_consumer(consumer: dict) -> dict:
    inputs = consumer.get("loxone_inputs")
    if isinstance(inputs, dict):
        return dict(inputs)
    rec = consumer.get("appliance_recommendation") or {}
    legacy = str(rec.get("loxone_power_name", "")).strip()
    if legacy:
        return {"power_name": legacy}
    return {}

def _preserved_appliance_power_source(consumer: dict) -> str:
    """power_source from appliance_recommendation when Merker UI is hidden."""
    rec = consumer.get("appliance_recommendation") or {}
    source = str(rec.get("power_source", "") or "").strip().lower()
    if source in ("manual", "loxone"):
        return source
    if _loxone_inputs_from_consumer(consumer).get("power_name"):
        return "loxone"
    bindings = consumer.get("ehal_bindings")
    if isinstance(bindings, dict):
        from ehal.flex_fields import is_flex_sens_power_act_field

        if any(
            is_flex_sens_power_act_field(str(k)) and str(v or "").strip()
            for k, v in bindings.items()
        ):
            return "loxone"
    return "manual"

def _render_manual_power_source(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
) -> str:
    """Leistungsquelle without Merker text fields (bindings only via EHAL-Com)."""
    from settings.appliances import has_power_binding

    default_source = _preserved_appliance_power_source(consumer)
    # "loxone" saves only with a marker or a sens_power_act binding to read from.
    if not (
        _loxone_inputs_from_consumer(consumer).get("power_name")
        or has_power_binding(consumer)
    ):
        st.caption(
            "Leistungsquelle: Aus Profil (Nennleistung). Für „Smarthome-Binding“ zuerst "
            "unter **Daemon Control → EHAL-Com** das Feld `sens_power_act` binden."
        )
        return "manual"
    power_source = labeled_selectbox(
        "Leistungsquelle",
        options=["manual", "loxone"],
        index=0 if default_source != "loxone" else 1,
        format_func=lambda value: (
            "Aus Profil (Nennleistung)" if value == "manual" else "Smarthome-Binding (EHAL-Com)"
        ),
        key=_scoped_key(session_scope, f"hc_app_src_{index}"),
    )
    if power_source == "loxone":
        st.caption(
            "Binding unter **Daemon Control → EHAL-Com** "
            "(Entity-Mapping, Feld `flex.{id}.sens_power_act`) pflegen."
        )
    return power_source

def _render_manual_appliance_defaults(
    consumer: dict,
    index: int,
    nominal: float,
    *,
    session_scope: str,
) -> dict:
    """Standard power for manual appliances (runtime = schedule.duration_h)."""
    rec = consumer.get("appliance_recommendation") or {}
    stored_power = rec.get("default_power_kw")
    # 0 kW is valid for power_source=manual; only a missing value falls back.
    default_power = float(nominal if stored_power is None else stored_power)
    return {
        "default_power_kw": float(
            labeled_number_input(
                "Standard-Leistung (kW)",
                min_value=0.0,
                value=default_power,
                key=_scoped_key(session_scope, f"hc_app_pwr_{index}"),
            )
        ),
    }

def _render_generic_flex_shift(
    defaults: dict,
    start_hour: int,
    index: int,
    *,
    session_scope: str,
) -> float:
    start_shift_h = labeled_number_input(
        "Verschiebung (± h)",
        min_value=0.5,
        max_value=MAX_START_SHIFT_H,
        value=max(0.5, min(MAX_START_SHIFT_H, defaults["start_shift_h"] or 12.0)),
        step=0.5,
        key=_scoped_key(session_scope, f"hc_shift_{index}"),
    )
    st.caption(format_start_window_caption(int(start_hour), float(start_shift_h)))
    st.caption("Bei 12 h Verschiebung ist der Startzeitpunkt vollständig frei.")
    return float(start_shift_h)


def _render_manual_assist_mode(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
) -> str:
    from house_config.powerstation import MODE_ADVICE, MODE_RESERVE, consumer_assist_mode

    current = consumer_assist_mode(consumer)
    mode = labeled_selectbox(
        "Unterstützung",
        options=[MODE_ADVICE, MODE_RESERVE],
        index=0 if current != MODE_RESERVE else 1,
        format_func=lambda value: (
            "Start-Empfehlung"
            if value == MODE_ADVICE
            else "Energiereserve (Powerstation)"
        ),
        key=_scoped_key(session_scope, f"hc_assist_mode_{index}"),
    )
    st.caption(
        "Entweder Startzeit-Empfehlung (Sterne) **oder** Energiereserve — "
        "nicht beides für dasselbe Gerät."
    )
    return str(mode)


def _render_powerstation_choice_hint(powerstations: list[dict], selected: object) -> None:
    """Warning / error / virtual hint below the Powerstation select."""
    if not powerstations:
        st.warning(
            "Keine Powerstation in components.json — unter "
            "**Hauskonfigurator → Batterien** Typ „Powerstation“ wählen und "
            "speichern (Verbraucher-Zuordnung kann danach hier erfolgen)."
        )
    elif not selected:
        st.error("Modus Energiereserve erfordert eine Powerstation.")
    else:
        chosen = next(
            (b for b in powerstations if str(b.get("id")) == selected),
            None,
        )
        if (
            chosen is not None
            and str(chosen.get("backing") or "virtual").strip().lower()
            == "virtual"
        ):
            st.caption(
                "Virtuelle Powerstation: mehrere manuelle Geräte können dieselbe "
                "Energiereserve (Carve-out) nutzen."
            )


def _render_manual_powerstation_id(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
) -> str:
    from ui.house_config_io import list_batteries

    rec = consumer.get("appliance_recommendation") or {}
    current = str(rec.get("powerstation_id") or "").strip()
    powerstations = [
        b
        for b in list_batteries()
        if str(b.get("type") or "house") == "powerstation"
    ]
    options = [""] + [str(b["id"]) for b in powerstations]
    labels = {
        "": "— Powerstation wählen —",
        **{
            str(b["id"]): f"{b.get('label') or b['id']} ({b['id']})"
            for b in powerstations
        },
    }
    if current and current not in options:
        options.append(current)
        labels[current] = f"{current} (fehlt in components.json)"
    index_default = options.index(current) if current in options else 0
    selected = labeled_selectbox(
        "Powerstation",
        options=options,
        index=index_default,
        format_func=lambda value: labels.get(value, value or "—"),
        key=_scoped_key(session_scope, f"hc_powerstation_{index}"),
    )
    _render_powerstation_choice_hint(powerstations, selected)
    return str(selected or "").strip()


def _render_generic_manual_fields(
    consumer: dict,
    index: int,
    nominal: float,
    duration_h: float,
    defaults: dict,
    *,
    session_scope: str,
) -> tuple[float, dict]:
    from house_config.powerstation import MODE_ADVICE, MODE_RESERVE

    mode = _render_manual_assist_mode(
        consumer, index, session_scope=session_scope
    )
    start_shift_h = float(
        defaults["start_shift_h"]
        if defaults["start_shift_h"] >= 1
        else DEFAULT_MANUAL_HORIZON_H
    )
    if mode == MODE_ADVICE:
        start_shift_h = labeled_number_input(
            "Empfehlungshorizont (h)",
            min_value=1.0,
            max_value=MAX_START_SHIFT_H,
            value=min(MAX_START_SHIFT_H, float(start_shift_h)),
            step=0.5,
            key=_scoped_key(session_scope, f"hc_horizon_{index}"),
        )
        st.caption(
            "Maximaler Vorschau-Horizont auf der Seite „Manuelle Geräte“ "
            "für die Startzeit-Empfehlung."
        )
    appliance_defaults = _render_manual_appliance_defaults(
        consumer,
        index,
        nominal,
        session_scope=session_scope,
    )
    recommendation: dict = {
        "mode": mode,
        "power_source": _render_manual_power_source(
            consumer, index, session_scope=session_scope
        ),
        **appliance_defaults,
    }
    if mode == MODE_RESERVE:
        ps_id = _render_manual_powerstation_id(
            consumer, index, session_scope=session_scope
        )
        if ps_id:
            recommendation["powerstation_id"] = ps_id
    return float(start_shift_h), recommendation


def _render_generic_role_schedule(
    consumer: dict,
    index: int,
    nominal: float,
    item: dict,
    *,
    runs: int,
    earnie_role: str,
    defaults: dict,
    session_scope: str,
) -> dict:
    duration_kwargs: dict = {
        "min_value": 0.1,
        "value": defaults["duration_h"],
        "step": 0.25,
        "key": _scoped_key(session_scope, f"hc_duration_{index}"),
    }
    if earnie_role == EARNIE_ROLE_MANUAL:
        duration_kwargs["help"] = (
            "Auch Laufzeit für Start-Empfehlung und Energiereserve "
            "(Manuelle Geräte)."
        )
    duration_h = labeled_number_input("Nenndauer pro Lauf (h)", **duration_kwargs)
    start_hour = labeled_hour_select(
        "Referenz-Startzeit (Uhrzeit)",
        value=defaults["start_hour"],
        required=True,
        ratios=WIDE_LABEL_RATIOS,
        key=_scoped_key(session_scope, f"hc_start_{index}"),
    )
    start_shift_h = 0.0
    if earnie_role == EARNIE_ROLE_FLEX:
        start_shift_h = _render_generic_flex_shift(
            defaults, int(start_hour), index, session_scope=session_scope
        )
    elif earnie_role == EARNIE_ROLE_MANUAL:
        start_shift_h, recommendation = _render_generic_manual_fields(
            consumer,
            index,
            nominal,
            float(duration_h),
            defaults,
            session_scope=session_scope,
        )
        item["appliance_recommendation"] = recommendation
    item["schedule"] = {
        "runs_per_week": runs,
        "duration_h": float(duration_h),
        "start_hour": int(start_hour) % 24,
        "start_shift_h": float(start_shift_h),
    }
    preview_consumer = {
        "type": "generic",
        "nominal_power_kw": nominal,
        "schedule": item["schedule"],
    }
    item["annual_kwh"] = generic_annual_kwh(preview_consumer)
    st.metric("Jahresenergie (kWh/a)", f"{item['annual_kwh']:.0f}")
    return item


def _pool_filter_offered(consumer: dict, index: int) -> bool:
    """One pool filter per house profile: not offered while another row is the filter."""
    rows = st.session_state.get(_SESSION_CONSUMERS_KEY) or []
    return all(
        str(row.get("id") or "") != POOL_FILTER_ID
        for i, row in enumerate(rows)
        if i != index and isinstance(row, dict)
    )


def _render_pool_filter_fields(
    consumer: dict, index: int, nominal: float, *, session_scope: str
) -> dict:
    """Window of the pool controller: ``filter_schedule.config_fallback``."""
    st.info(
        "Die Laufzeit pro Tag kommt aus der Poolsteuerung: Signal „Filter-Sollstunden“ "
        "(`get_filter_remaining_hours`) unter **EHAL-Com** zuordnen. Ohne dieses Signal "
        "plant Earnie den Filter nicht. Zum Ändern der Art den Verbraucher entfernen und "
        "neu anlegen."
    )
    if nominal <= 0:
        st.warning("Pool-Filter: Nennleistung über 0 kW eintragen, sonst plant Earnie nicht.")
    stored = consumer.get("filter_schedule")
    stored = dict(stored) if isinstance(stored, dict) else {}
    default = default_filter_schedule(consumer)["config_fallback"]
    fallback = {**default, **(stored.get("config_fallback") or {})}
    start = labeled_hour_select(
        "Eigenes Filterfenster der Poolsteuerung: Start (Uhrzeit)",
        value=int(fallback["native_start_hour"]) % 24,
        required=True,
        ratios=WIDE_LABEL_RATIOS,
        key=_scoped_key(session_scope, f"hc_filter_start_{index}"),
    )
    duration = labeled_number_input(
        "Eigenes Filterfenster der Poolsteuerung: Dauer (h)",
        min_value=0.0,
        max_value=24.0,
        value=float(fallback["native_duration_hours"]),
        step=0.25,
        key=_scoped_key(session_scope, f"hc_filter_duration_{index}"),
        help=(
            "In diesem Fenster läuft der Filter von selbst. Der Szenario-Explorer rechnet "
            "immer damit, der Live-Betrieb nur, wenn die Poolsteuerung das Fenster nicht meldet."
        ),
    )
    return {
        "filter_schedule": {
            "enabled": True,
            **stored,
            "config_fallback": {
                **fallback,
                "native_start_hour": int(start) % 24,
                "native_duration_hours": float(duration),
            },
        }
    }


def _render_generic_role_select(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
) -> str:
    if str(consumer.get("id") or "") == POOL_FILTER_ID:
        options, current_role = [POOL_FILTER_ID], POOL_FILTER_ID
    else:
        current_role = resolve_earnie_role(consumer)
        if current_role not in _EARNIE_ROLE_OPTIONS:
            current_role = EARNIE_ROLE_KNOWN
        options = list(_EARNIE_ROLE_OPTIONS)
        if _pool_filter_offered(consumer, index):
            options.append(POOL_FILTER_ID)
    labels = {**_EARNIE_ROLE_LABELS, POOL_FILTER_ID: _POOL_FILTER_LABEL}
    return labeled_selectbox(
        "Earnie-Berücksichtigung",
        options=options,
        index=options.index(current_role),
        format_func=lambda value: labels[value],
        key=_scoped_key(session_scope, f"hc_earnie_role_{index}"),
    )


def _render_pool_filter_counter(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
) -> dict | None:
    """What the smarthome's remaining-hours counter holds; the ``filter_schedule`` to store.

    ``None`` for other consumers and while the stored value is unchanged (opening the page
    must not write the default into the file).
    """
    from house_config.planning_flex_converters import is_milp_pool_filter
    from optimizer.filter_context import counter_includes_native

    schedule = consumer.get("filter_schedule")
    if not is_milp_pool_filter(consumer) or not isinstance(schedule, dict):
        return None
    current = counter_includes_native(consumer)
    includes_native = labeled_checkbox(
        "Restlaufzeit-Zähler enthält die festen Filterläufe",
        value=current,
        key=_scoped_key(session_scope, f"hc_filter_counter_native_{index}"),
        help=(
            "An: Der Zähler aus dem Smarthome zählt die gesamte offene Filterzeit. Earnie "
            "zieht den festen Filterlauf ab und plant nur den Rest. "
            "Aus: Der Zähler enthält nur die Stunden, die Earnie zusätzlich laufen lassen "
            "soll. Earnie plant sie vollständig."
        ),
    )
    if bool(includes_native) == current:
        return None
    return {**schedule, "counter_includes_native": bool(includes_native)}


def _generic_zero_runs_item(item: dict, earnie_role: str) -> dict:
    if earnie_role in (EARNIE_ROLE_FLEX, EARNIE_ROLE_MANUAL):
        st.warning(
            "Gesteuert / Manuelles Gerät: bitte Läufe pro Woche ≥ 1 setzen "
            "(oder Rolle Bekannt wählen und CSV nutzen)."
        )
    item["annual_kwh"] = 0.0
    return item


def _render_generic_fields(
    consumer: dict,
    index: int,
    nominal: float,
    *,
    session_scope: str,
) -> dict:
    sched = consumer.get("schedule") or {}
    defaults = _schedule_defaults(sched)
    # The role decides which fields follow, so it comes first.
    earnie_role = _render_generic_role_select(
        consumer, index, session_scope=session_scope
    )
    st.caption(
        "**Läufe pro Woche = 0:** kein synthetisches Wochenmuster — nur sinnvoll für "
        "**Bekannt** mit aktivem CSV („Von Basis-Last abziehen“). "
        "Gesteuert / Manuelles Gerät brauchen mindestens 1 Lauf."
    )
    runs = labeled_number_input(
        "Läufe pro Woche",
        min_value=0,
        value=int(sched.get("runs_per_week", 0)),
        key=_scoped_key(session_scope, f"hc_runs_{index}"),
        help=(
            "0 = inaktiv / kein Wochenmuster. "
            "Nur bei Bekannt+CSV erlaubt; sonst ≥ 1."
        ),
    )
    item: dict = {
        "nominal_power_kw": nominal,
        "schedule": None,
        "earnie_role": earnie_role,
    }
    if earnie_role == POOL_FILTER_ID:
        item.update(
            _render_pool_filter_fields(consumer, index, nominal, session_scope=session_scope)
        )
    # On top of a window changed above, not of the stored one.
    filter_schedule = _render_pool_filter_counter(
        {**consumer, "filter_schedule": item.get("filter_schedule", consumer.get("filter_schedule"))},
        index,
        session_scope=session_scope,
    )
    if filter_schedule is not None:
        item["filter_schedule"] = filter_schedule
    if runs <= 0:
        return _generic_zero_runs_item(item, earnie_role)
    return _render_generic_role_schedule(
        consumer,
        index,
        nominal,
        item,
        runs=runs,
        earnie_role=earnie_role,
        defaults=defaults,
        session_scope=session_scope,
    )
