"""Hausprofil-Tab im Hauskonfigurator."""
from __future__ import annotations

import os

import streamlit as st

from house_config.baseload import baseload_allocation_message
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
from house_config.thermal_labels import (
    CONSUMER_TYPE_LABELS,
    building_class_option_label,
)
from runtime_store.persist_paths import resolve_house_profiles_json_path
from ui.house_config_io import (
    apply_csv_path_pending,
    csv_upload_widget_key,
    delete_house_profile,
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
    form_group,
    labeled_number_input,
    labeled_selectbox,
    labeled_text_input,
)


def _render_profile_select_row(profile_options: list[str]):
    col_label, col_select, col_delete = st.columns(
        [2.0, 3.0, 1.2], vertical_alignment="center"
    )
    col_label.markdown("Profil")
    kwargs = {
        "label": "Profil",
        "options": profile_options,
        "key": "house_profile_select",
        "label_visibility": "collapsed",
    }
    selected_display = col_select.selectbox(**kwargs)
    return str(selected_display), col_delete


def _handle_house_profile_delete(selected_id: str, profile_ids: list[str]) -> None:
    try:
        delete_house_profile(selected_id)
    except ValueError as exc:
        st.error(str(exc))
        return
    fallback = _profile_select_fallback_after_delete(profile_ids, selected_id)
    st.session_state[_SESSION_SELECT_PENDING_KEY] = fallback
    st.session_state[_SESSION_SYNC_KEY] = None
    st.session_state[_SESSION_FILE_STAMP_KEY] = None
    st.session_state.pop(_SESSION_CONSUMERS_KEY, None)
    st.rerun()


def _render_profile_selector() -> dict:
    _apply_pending_profile_select()
    profiles_doc = load_house_profiles()
    profile_map = profiles_doc.get("profiles", {})
    profile_ids = sorted(profile_map.keys())
    profile_options, id_by_display = _profile_select_choices(profile_map, profile_ids)
    # Preselect through the session state, never through ``index``: an ``index`` that
    # is passed only on the first run changes the widget definition afterwards, and
    # the browser then sends its default (index 0 = "— neu —") with the user's first
    # edit, which created a "Mein Haushalt" profile and dropped the input.
    initial_index = _initial_profile_index(profile_ids)
    if initial_index is not None:
        st.session_state["house_profile_select"] = profile_options[initial_index]
    _align_profile_select_session(profile_map, profile_ids, id_by_display)
    selected_display, delete_col = _render_profile_select_row(profile_options)
    selected_id = id_by_display.get(str(selected_display), str(selected_display))
    is_new = selected_id == _NEW_PROFILE_OPTION
    if not is_new:
        with delete_col:
            if st.button("Entfernen", key="house_profile_delete"):
                _handle_house_profile_delete(selected_id, profile_ids)
        st.session_state[_SESSION_SELECTED_ID_KEY] = selected_id
    existing = profile_map.get(selected_id, {}) if not is_new else {}
    session_scope = _profile_session_scope(selected_id, is_new=is_new)
    _sync_profile_session(
        session_scope,
        existing,
        file_stamp=_house_profiles_file_stamp(),
        siblings=list(profile_map.values()),
    )
    return {
        "profile_ids": profile_ids,
        "is_new": is_new,
        "existing": existing,
        "stable_profile_id": str(existing.get("id", "")).strip(),
        "session_scope": session_scope,
    }


def _hidden_heating_consumer(consumer: dict, heating: dict) -> bool:
    """„Heizung betrachten“ off: the „Haus Wärme“ row stays in the form, not rendered."""
    return not heating["heating_enabled"] and consumer.get("type") == "thermal_annual"


def _preview_consumers(consumers: list[dict], heating: dict) -> list[dict]:
    """Consumers as the planner sees them: building fields from the house, hidden row out."""
    from ui.house_config_profile_house_thermal import thermal_preview_fields

    out: list[dict] = []
    for consumer in consumers:
        if _hidden_heating_consumer(consumer, heating):
            continue
        if consumer.get("type") == "thermal_annual":
            consumer = {**consumer, **thermal_preview_fields(heating)}
        if consumer.get("type") == "ev":
            # The form stores no power on an EV; the charts charge it with the pair power.
            consumer = ev_preview_view(consumer)
        out.append(consumer)
    return out


def _render_consumer_forms(ctx: dict, location: dict) -> list[dict | None]:
    """Forms of the group „Verbraucher“; ``None`` for the „Haus Wärme“ rows.

    The heating system renders in the group „Heizung“ (layout doc, Variant 1); its row keeps
    its place in the list, so its index-keyed widgets and the save order stay as they were.
    """
    session_scope = ctx["session_scope"]
    st.caption(
        "Optional — ohne Verbraucher gilt der gesamte Jahresverbrauch als Grundlast. Das "
        "Heizsystem steht in der Gruppe „Heizung“."
    )
    consumers = list(st.session_state.get(_SESSION_CONSUMERS_KEY, []))
    if st.button("Verbraucher hinzufügen", key=_scoped_key(session_scope, "house_consumer_add")):
        st.session_state[_SESSION_CONSUMERS_KEY].append(_default_additional_consumer())
        st.rerun()
    gain_shown = internal_gain_shown(ctx)
    return [
        None
        if consumer.get("type") == "thermal_annual"
        else _render_consumer_form(
            consumer,
            index,
            latitude=location["latitude"],
            longitude=location["longitude"],
            session_scope=session_scope,
            internal_gain_shown=gain_shown,
            horizon_fields=location,
        )
        for index, consumer in enumerate(consumers)
    ]


def _sync_consumers(
    session_scope: str,
    location: dict,
    heating: dict,
    forms: list[dict | None],
    system: tuple[int | None, dict | None],
) -> tuple[list, list]:
    """Merge the consumer forms and the heating system; ids, geo, session, preview rows.

    A „Haus Wärme“ row that did not render (heating off, or a second row) passes unchanged.
    """
    consumers = list(st.session_state.get(_SESSION_CONSUMERS_KEY, []))
    if len(forms) != len(consumers):
        raise RuntimeError(
            f"Hausprofil: {len(forms)} Verbraucher-Formulare für {len(consumers)} Verbraucher."
        )
    system_index, system_item = system
    edited = []
    for index, (consumer, form) in enumerate(zip(consumers, forms)):
        if form is not None:
            edited.append(form)
        elif index == system_index and system_item is not None:
            edited.append(system_item)
        else:
            edited.append(dict(consumer))
    # Form fields omit thermal_rc lat/lon; keep session geo so expander kWh/a
    # does not fall back to 0 on the next rerun.
    # Pre-merge session rows as `existing` so unlock/rename sees the prior label.
    resolved = _resolve_consumer_ids(consumers, edited)
    resolved_for_preview = _inject_profile_geo(
        resolved,
        location["latitude"],
        location["longitude"],
        timezone_name=str(location.get("timezone_name") or ""),
        horizon_fields=location,
    )
    st.session_state[_SESSION_CONSUMERS_KEY] = resolved_for_preview
    try:
        preview_consumers = _preview_consumers(resolved_for_preview, heating)
    except ValueError as exc:
        st.error(f"Verbraucher nicht berechenbar: {exc}")
        st.stop()
    return resolved, preview_consumers


def _render_baseload_preview(
    annual_kwh: float,
    resolved_for_preview: list,
    existing: dict,
    session_scope: str,
    *,
    cooling_kwh: float = 0.0,
) -> dict:
    from ui.house_config_historical_csv import session_keys

    try:
        preview = preview_baseload(annual_kwh, resolved_for_preview, cooling_kwh=cooling_kwh)
    except (ValueError, OSError) as exc:
        # e.g. a consumer CSV that does not span 12 whole months, or an unreadable file
        st.error(f"Grundlast nicht berechenbar: {exc}")
        st.stop()
    csv_session_key = session_keys(session_scope)["verbrauch"]
    preview["total_profile_csv"] = str(
        st.session_state.get(
            csv_session_key,
            existing.get("total_profile_csv", ""),
        )
        or ""
    ).strip()
    st.metric("Verbraucher-Summe (kWh/a)", f"{preview['consumer_kwh']:.0f}")
    st.metric("Grundlast (kWh/a)", f"{preview['baseload_kwh']:.0f}")
    st.caption(
        f"Roh-Differenz {preview['raw_baseload_kwh']:.0f} kWh/a; "
        f"Untergrenze 2 % = {preview['baseload_min_kwh']:.0f} kWh/a"
    )
    message = baseload_allocation_message(
        annual_kwh,
        preview["consumer_kwh"],
        floor_fraction=float(preview["floor_fraction"]),
    )
    if message is not None:
        if preview["over_allocated"]:
            st.error(message)
        else:
            st.warning(message)
    return preview


def _render_profile_label(ctx: dict) -> tuple[str, str]:
    """Bezeichnung above the groups; returns the label and the id a save would use."""
    label = labeled_text_input(
        "Bezeichnung",
        key=_scoped_key(ctx["session_scope"], "house_profile_label"),
    )
    preview_id = _resolve_profile_id(
        is_new=ctx["is_new"],
        existing_id=ctx["stable_profile_id"],
        label=label,
        profile_ids=set(ctx["profile_ids"]),
    )
    return label, preview_id


def _consumption_status(session_scope: str) -> str:
    annual = _session_value(session_scope, "house_annual_kwh")
    persons = _session_value(session_scope, "house_persons")
    parts = []
    if annual is not None:
        parts.append(f"{float(annual):.0f} kWh/a")
    if persons is not None:
        parts.append(f"{int(persons)} Person" if int(persons) == 1 else f"{int(persons)} Personen")
    return " · ".join(parts)


def _render_consumption_group(ctx: dict) -> tuple[float, dict]:
    """Group „Verbrauch & Haushalt“: Jahresverbrauch and Personen (+ reference slot)."""
    session_scope = ctx["session_scope"]
    with form_group(
        "Verbrauch & Haushalt",
        key=GROUP_KEYS["consumption"],
        expanded=True,
        required=True,
        status=_consumption_status(session_scope),
    ):
        annual_kwh = labeled_number_input(
            "Jahresverbrauch (kWh/a)",
            min_value=0.0,
            step=100.0,
            key=_scoped_key(session_scope, "house_annual_kwh"),
        )
        household = _render_household_size(ctx["existing"], session_scope=session_scope)
    return float(annual_kwh), household


def _consumers_status() -> str:
    shown = [
        c
        for c in st.session_state.get(_SESSION_CONSUMERS_KEY, [])
        if c.get("type") != "thermal_annual"
    ]
    return "keine" if not shown else f"{len(shown)}"


def _render_consumers_group(ctx: dict, location: dict) -> tuple[list[dict | None], object]:
    """Group „Verbraucher“: the consumer forms and a slot for the balance (Grundlast).

    The balance needs the heating and cooling, which render after the consumers; it is
    filled by ``_render_consumer_balance``.
    """
    with form_group(
        "Verbraucher",
        key=GROUP_KEYS["consumers"],
        expanded=True,
        status=_consumers_status(),
    ):
        forms = _render_consumer_forms(ctx, location)
        balance_slot = st.container()
    return forms, balance_slot


def _render_consumer_balance(
    ctx: dict,
    balance_slot,
    *,
    resolved: list,
    resolved_for_preview: list,
    heating: dict,
    cooling: dict,
    annual_kwh: float,
) -> tuple[list, list, dict, float]:
    """Fill the balance below the consumer forms: cooling kWh, consumer sum, Grundlast.

    Returns ``resolved`` and ``resolved_for_preview`` with the cooling block, the baseload
    ``preview`` and the cooling kWh.
    """
    from ui.house_config_profile_cooling import (
        cooling_preview_kwh,
        cooling_profile_fields,
        render_cooling_metric,
        with_cooling,
    )
    from ui.house_config_profile_house_thermal import thermal_preview_fields

    resolved = with_cooling(resolved, cooling)
    resolved_for_preview = with_cooling(resolved_for_preview, cooling)
    session_consumers = list(st.session_state.get(_SESSION_CONSUMERS_KEY, []))
    with balance_slot:
        try:
            cooling_kwh = cooling_preview_kwh(
                with_cooling(session_consumers, cooling),
                heating=heating,
                cooling=cooling,
                preview_carrier=lambda c: {**c, **thermal_preview_fields(heating)},
            )
        except (ValueError, RuntimeError, OSError) as exc:
            st.error(f"Klimaanlage nicht berechenbar: {exc}")
            st.stop()
        render_cooling_metric(cooling_kwh)
        preview = _render_baseload_preview(
            annual_kwh,
            resolved_for_preview,
            ctx["existing"],
            ctx["session_scope"],
            cooling_kwh=cooling_kwh,
        )
    # The charts (Gesamt-Lastverhalten) model the cooling from these keys; the preview
    # Grundlast above already has it taken out.
    preview["cooling_profile"] = cooling_profile_fields(
        session_consumers,
        heating=heating,
        cooling=cooling,
        preview_carrier=lambda c: {**c, **thermal_preview_fields(heating)},
    )
    return resolved, resolved_for_preview, preview, cooling_kwh


def render_house_profile_tab() -> None:
    """Hausprofil tab: header, then the groups (layout doc, stage 2).

    Order: Verbrauch, Standort, Netz, Sonne & Horizont (the consumers read the horizon),
    Verbraucher, Heizung (incl. the heating system), Kühlung, Abwesenheit, CSV and charts.
    The consumer forms need only „Heizung betrachten“ (read before the switch renders); the
    balance below them and the household reference are slots filled once heating and cooling
    are known. One auto-save at the end of the tab.
    """
    ctx = _render_profile_selector()
    session_scope = ctx["session_scope"]
    label, preview_id = _render_profile_label(ctx)
    annual_kwh, household = _render_consumption_group(ctx)
    location = _render_location_group(session_scope)
    _render_grid_group(session_scope, location)
    _render_sun_group(ctx, location)
    forms, balance_slot = _render_consumers_group(ctx, location)
    heating, system = _render_heating_group(
        ctx, persons=household["persons"], annual_kwh=annual_kwh, location=location
    )
    cooling = _render_cooling_group(ctx, heating)
    _render_absence_group(ctx, heating)
    resolved, resolved_for_preview = _sync_consumers(
        session_scope, location, heating, forms, system
    )
    resolved, resolved_for_preview, preview, cooling_kwh = _render_consumer_balance(
        ctx,
        balance_slot,
        resolved=resolved,
        resolved_for_preview=resolved_for_preview,
        heating=heating,
        cooling=cooling,
        annual_kwh=annual_kwh,
    )
    _render_household_reference(
        household, annual_kwh, resolved_for_preview, heating, cooling_kwh=cooling_kwh
    )
    from ui.house_config_heating_change import render_reference_change_gate
    from ui.house_config_historical_csv import historical_csv_save_fields

    # Switch off: the heating is not planned, its consumption stays in the baseload, so a
    # changed heating system cannot contradict the measured data.
    held = bool(heating["heating_enabled"]) and render_reference_change_gate(
        session_scope=ctx["session_scope"],
        is_new=ctx["is_new"],
        profile_id=ctx["stable_profile_id"],
        annual_kwh=annual_kwh,
        resolved=resolved,
        hist=historical_csv_save_fields(ctx["session_scope"], ctx["existing"]),
    )
    _render_consumption_csv_section(
        existing=ctx["existing"],
        session_scope=ctx["session_scope"],
        preview_id=preview_id,
        annual_kwh=annual_kwh,
        resolved=resolved_for_preview,
        preview=preview,
    )
    _render_house_profile_save(
        held=held,
        session_scope=ctx["session_scope"],
        is_new=ctx["is_new"],
        stable_profile_id=ctx["stable_profile_id"],
        label=label,
        profile_ids=ctx["profile_ids"],
        annual_kwh=annual_kwh,
        heating=heating,
        location=location,
        resolved=resolved,
        existing=ctx["existing"],
        preview_id=preview_id,
    )

from ui.house_config_profile_session import (  # noqa: E402
    CONSUMER_TYPE_OPTIONS,
    _NEW_PROFILE_OPTION,
    _SESSION_CONSUMERS_KEY,
    _SESSION_FILE_STAMP_KEY,
    _SESSION_SELECT_PENDING_KEY,
    _SESSION_SELECTED_ID_KEY,
    _SESSION_SYNC_KEY,
    _align_profile_select_session,
    _apply_pending_profile_select,
    _clear_consumer_widget_keys,
    _clear_scoped_widget_keys,
    _consumer_type_options,
    _consumers_from_existing,
    _default_additional_consumer,
    _default_consumer,
    _flatten_consumer_for_edit,
    _house_profiles_file_stamp,
    _initial_profile_index,
    _profile_display_label,
    _profile_select_choices,
    _profile_select_fallback_after_delete,
    _profile_session_scope,
    _profile_widget_state_missing,
    _resolve_profile_id,
    _scoped_key,
    _seed_profile_widget_state,
    _sync_profile_session,
    _type_index,
)
from ui.house_config_profile_generic import (  # noqa: E402
    _EARNIE_ROLE_LABELS,
    _EARNIE_ROLE_OPTIONS,
    _loxone_inputs_from_consumer,
    _preserved_appliance_power_source,
    _render_generic_fields,
    _render_manual_appliance_defaults,
    _render_manual_power_source,
    _schedule_defaults,
)
from ui.house_config_profile_ev import (  # noqa: E402
    _apply_ev_default_widget_keys,
    _default_ev_consumer,
    _render_day_schedule,
    _render_ev_fields,
    _seed_ev_defaults_on_type_switch,
    ev_preview_view,
)
from ui.house_config_profile_thermal import (  # noqa: E402
    _consumer_expander_title,
    _inject_profile_geo,
    _live_consumer_for_annual,
    _render_location_core,
    _render_nne_arbeitspreis,
    _render_pv_default_row,
    _render_thermal_annual_fields,
    _render_thermal_rc_fields,
    _render_thermal_solar_fields,
)
from ui.house_config_profile_csv import (  # noqa: E402
    _digital_csv_decision_key,
    _ensure_consumer_csv_normalized,
    _render_consumption_csv_section,
    _render_consumer_profile_csv_fields,
    _render_digital_csv_scale_prompt,
)
from ui.house_config_profile_save import (  # noqa: E402
    _PASSTHROUGH_CONSUMER_KEYS,
    _merge_passthrough_consumer_fields,
    _perform_house_profile_save,
    _render_house_profile_save,
    _resolve_consumer_ids,
)
from ui.house_config_profile_groups import (  # noqa: E402
    GROUP_KEYS,
    _on_off,
    _render_absence_group,
    _render_absent_mode_status,
    internal_gain_shown,
    _render_cooling_group,
    _render_grid_group,
    _render_heating_group,
    _render_household_reference,
    _render_household_size,
    _render_location_group,
    _render_sun_group,
    _session_value,
)
from ui.house_config_profile_consumers import (  # noqa: E402
    _render_consumer_form,
    _render_consumer_form_body,
)

# Re-Exports für API-Stabilität (from ui.house_config_profile_form import ...)
__all__ = [
    "CONSUMER_TYPE_OPTIONS",
    "_PASSTHROUGH_CONSUMER_KEYS",
    "_consumer_expander_title",
    "_consumer_type_options",
    "_default_additional_consumer",
    "_default_consumer",
    "_default_ev_consumer",
    "_flatten_consumer_for_edit",
    "_inject_profile_geo",
    "_merge_passthrough_consumer_fields",
    "_preserved_appliance_power_source",
    "_profile_session_scope",
    "_schedule_defaults",
    "_seed_ev_defaults_on_type_switch",
    "_seed_profile_widget_state",
    "_sync_profile_session",
    "render_house_profile_tab",
]
