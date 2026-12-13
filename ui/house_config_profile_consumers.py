"""Consumer expander shell and type dispatch for Hausprofil form."""
from __future__ import annotations

from ui.house_config_profile_session import (
    _SESSION_CONSUMERS_KEY,
    _bump_consumer_widget_gen,
    _clear_consumer_widget_keys,
    _consumer_type_options,
    _scoped_key,
    _type_index,
)
from ui.house_config_profile_generic import _render_generic_fields
from ui.house_config_profile_ev import _render_ev_fields, _seed_ev_defaults_on_type_switch
from ui.house_config_profile_thermal import (
    _consumer_expander_title,
    _render_thermal_annual_fields,
    _render_thermal_rc_fields,
)
from ui.house_config_profile_csv import _render_consumer_profile_csv_fields
from ui.house_config_profile_points import _render_points_fields

import streamlit as st

from data.solar_horizon import stored_horizon_fields

from house_config.entity_id_lock import ID_PROVISIONAL_LABEL_KEY, is_id_locked
from house_config.house_gains import INTERNAL_GAIN_FACTOR_KEY, default_consumer_gain_factor
from house_config.profiles_consumers import NOMINAL_POWER_DEFAULT_KEY
from house_config.thermal_labels import CONSUMER_TYPE_LABELS
from ui.form_layout import (
    labeled_checkbox,
    labeled_number_input,
    labeled_selectbox,
    labeled_text_input,
)


def _render_consumer_form(
    consumer: dict,
    index: int,
    *,
    latitude: float,
    longitude: float,
    session_scope: str,
    internal_gain_shown: bool,
    horizon_fields: dict | None = None,
) -> dict:
    expander_title, annual, c_type = _consumer_expander_title(
        consumer, index, session_scope=session_scope
    )
    # Expand first consumer only when it has no saved id yet (new/empty form).
    has_saved_data = bool(str(consumer.get("id") or "").strip())
    default_expanded = index == 0 and not has_saved_data
    # Stable open-state across label/annual/type remounts; suffix forces label refresh.
    open_key = _scoped_key(session_scope, f"hc_consumer_exp_open_{index}")
    exp_key = _scoped_key(
        session_scope,
        f"hc_consumer_expander_{index}_{int(round(annual))}_{c_type}",
    )
    if exp_key not in st.session_state and open_key in st.session_state:
        st.session_state[exp_key] = bool(st.session_state[open_key])
    exp_col, remove_col = st.columns([4, 1], vertical_alignment="top")
    with remove_col:
        if st.button(
            "Entfernen",
            key=_scoped_key(session_scope, f"hc_remove_{index}"),
        ):
            session_consumers = list(st.session_state[_SESSION_CONSUMERS_KEY])
            del session_consumers[index]
            st.session_state[_SESSION_CONSUMERS_KEY] = session_consumers
            _bump_consumer_widget_gen(session_scope)
            _clear_consumer_widget_keys(session_scope)
            st.rerun()
    with exp_col:
        exp = st.expander(
            expander_title,
            expanded=bool(st.session_state.get(exp_key, default_expanded)),
            key=exp_key,
            on_change="rerun",
        )
        if exp.open is not None:
            st.session_state[open_key] = bool(exp.open)
        with exp:
            return _render_consumer_form_body(
                consumer,
                index,
                latitude=latitude,
                longitude=longitude,
                session_scope=session_scope,
                internal_gain_shown=internal_gain_shown,
                horizon_fields=horizon_fields,
            )
    # Unreachable when expander runs; keep type-checkers happy if body returns.
    return dict(consumer)

def _render_consumer_identity_fields(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
) -> tuple[str, str, float]:
    """Typ, Bezeichnung, Nennleistung. „Haus Wärme“ (block „Heizsystem“ of the group
    „Heizung“) has no type select: it is not one of the addable consumer types."""
    current_type = str(consumer.get("type", "generic"))
    if current_type == "thermal_annual":
        c_type = current_type
    else:
        type_options = _consumer_type_options()
        c_type = labeled_selectbox(
            "Typ",
            options=type_options,
            index=_type_index(current_type, type_options),
            format_func=lambda value: CONSUMER_TYPE_LABELS.get(value, value),
            key=_scoped_key(session_scope, f"hc_type_{index}"),
        )
    c_label = labeled_text_input(
        "Bezeichnung",
        value=consumer.get("label", ""),
        key=_scoped_key(session_scope, f"hc_label_{index}"),
    )
    if c_type == "thermal_annual":
        # Generation field: rendered in the „Heizsystem“ section (same widget key).
        return c_type, c_label, float(consumer.get("nominal_power_kw", 0.0))
    if c_type == "ev":
        # Data model 6: the EV's power follows from its charge currents (EV fields).
        return c_type, c_label, 0.0
    nominal = labeled_number_input(
        "Nennleistung (kW)",
        min_value=0.0,
        value=float(consumer.get("nominal_power_kw", 0.0)),
        key=_scoped_key(session_scope, f"hc_nom_{index}"),
    )
    return c_type, c_label, float(nominal)


def _dispatch_consumer_type_fields(
    consumer: dict,
    index: int,
    c_type: str,
    nominal: float,
    *,
    session_scope: str,
    location: dict,
) -> dict:
    if c_type == "generic":
        return _render_generic_fields(
            consumer, index, nominal, session_scope=session_scope
        )
    if c_type == "ev":
        return _render_ev_fields(consumer, index, session_scope=session_scope)
    if c_type == "thermal_rc":
        return _render_thermal_rc_fields(consumer, index, session_scope=session_scope)
    return _render_thermal_annual_fields(
        consumer,
        index,
        session_scope=session_scope,
        location=location,
    )


def _render_internal_gain_factor(
    consumer: dict, c_type: str, index: int, *, session_scope: str
) -> float:
    """Share of the consumer's electric energy that heats the house (SUSI P2)."""
    value = _internal_gain_start_value(consumer, c_type)
    return float(
        labeled_number_input(
            "Interner Gewinn (Wärme)",
            min_value=0.0,
            max_value=1.0,
            value=value,
            step=0.1,
            # Type in the key: a type switch starts from the new type's default.
            key=_scoped_key(session_scope, f"hc_gain_{c_type}_{index}"),
            help=(
                "Anteil (0–1) der elektrischen Energie, der als Wärme im beheizten Haus landet "
                "und den Heizbedarf senkt. Haushaltsgeräte 0,8; E-Auto, Pool und Geräte außen 0."
            ),
        )
    )


def _internal_gain_start_value(consumer: dict, c_type: str) -> float:
    """Stored share for the same type, else the new type's default (field start value)."""
    stored = consumer.get(INTERNAL_GAIN_FACTOR_KEY)
    same_type = str(consumer.get("type") or "generic") == c_type
    if same_type and stored not in (None, ""):
        return float(stored)
    return float(default_consumer_gain_factor(c_type, consumer.get("id")))


def _render_consumer_form_body(
    consumer: dict,
    index: int,
    *,
    latitude: float,
    longitude: float,
    session_scope: str,
    internal_gain_shown: bool,
    horizon_fields: dict | None = None,
) -> dict:
    """Fields of one consumer. ``internal_gain_shown``: „Interner Gewinn“ is an input only
    with heating or cooling on; otherwise the start value is passed through unchanged."""
    consumer = _seed_ev_defaults_on_type_switch(
        consumer, index, session_scope=session_scope
    )
    _seed_consumer_provisional_label(consumer)
    c_type, c_label, nominal = _render_consumer_identity_fields(
        consumer, index, session_scope=session_scope
    )
    item: dict = {
        "label": c_label,
        "type": c_type,
    }
    if c_type != "ev":
        item["nominal_power_kw"] = nominal
        # Keeps an unchanged documented default out of the file (decision 2026-11-30).
        if consumer.get(NOMINAL_POWER_DEFAULT_KEY) is not None:
            item[NOMINAL_POWER_DEFAULT_KEY] = consumer[NOMINAL_POWER_DEFAULT_KEY]
    # „Haus Wärme“: the absent-mode setback is a house setting (group „Heizung“).
    if c_type != "thermal_annual":
        # Rendered in „Betrieb“ at the end of the form; the slot keeps the key order.
        item["absent_mode_enabled"] = None
    provisional = str(consumer.get(ID_PROVISIONAL_LABEL_KEY) or "").strip()
    has_id = bool(str(consumer.get("id") or "").strip())
    if provisional and (not has_id or not is_id_locked(consumer)):
        item[ID_PROVISIONAL_LABEL_KEY] = provisional
    item.update(
        _dispatch_consumer_type_fields(
            consumer,
            index,
            c_type,
            nominal,
            session_scope=session_scope,
            location={
                "latitude": latitude,
                "longitude": longitude,
                **stored_horizon_fields(horizon_fields),
            },
        )
    )
    item.update(_render_points_fields(consumer, index, c_type, session_scope=session_scope))
    item.update(
        _render_consumer_profile_csv_fields(
            consumer,
            index,
            session_scope=session_scope,
            nominal_power_kw=_form_power_kw(item),
        )
    )
    if c_type != "thermal_annual":
        _render_consumer_operation_fields(
            consumer,
            item,
            c_type,
            index,
            session_scope=session_scope,
            internal_gain_shown=internal_gain_shown,
        )
    return item


def _seed_consumer_provisional_label(consumer: dict) -> None:
    """Seed Bezeichnung for deferred id lock (new / unlocked entities)."""
    if str(consumer.get("id") or "").strip() and is_id_locked(consumer):
        return
    seed = str(
        consumer.get(ID_PROVISIONAL_LABEL_KEY) or consumer.get("label") or ""
    ).strip()
    if seed and not str(consumer.get(ID_PROVISIONAL_LABEL_KEY) or "").strip():
        consumer[ID_PROVISIONAL_LABEL_KEY] = seed


def _render_consumer_operation_fields(
    consumer: dict,
    item: dict,
    c_type: str,
    index: int,
    *,
    session_scope: str,
    internal_gain_shown: bool,
) -> None:
    """Group „Betrieb“: absent-mode opt-in and internal gain (all types but „Haus Wärme“).

    The internal gain only acts on the house model (heating or cooling on); without both it is
    not shown and the stored value (or the type's default) is written unchanged.
    """
    st.markdown("**Betrieb**")
    item["absent_mode_enabled"] = labeled_checkbox(
        "Inaktiv wenn abwesend",
        value=bool(consumer.get("absent_mode_enabled", False)),
        key=_scoped_key(session_scope, f"hc_absent_opt_in_{index}"),
        help=(
            "Bei wirksamem Abwesenheitsmodus (Live): Verbraucher ohne "
            "Live-Optimierung. Die Heizungs-Absenkung steht in der Gruppe "
            "„Abwesenheit“."
        ),
    )
    # Last field of every consumer form (all types except „Haus Wärme“).
    if not internal_gain_shown:
        item[INTERNAL_GAIN_FACTOR_KEY] = _internal_gain_start_value(consumer, c_type)
        return
    item[INTERNAL_GAIN_FACTOR_KEY] = _render_internal_gain_factor(
        consumer, c_type, index, session_scope=session_scope
    )


def _form_power_kw(item: dict) -> float:
    """kW of the form item; an EV's is its pair maximum, 0 without a usable wallbox."""
    if item.get("type") == "ev":
        from ui.house_config_profile_ev import ev_form_pair

        pair = ev_form_pair(item)
        return float(pair["max_power_kw"]) if pair is not None else 0.0
    return float(item["nominal_power_kw"])
