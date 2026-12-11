"""PV-Tab im Hauskonfigurator."""
from __future__ import annotations

from collections.abc import Sequence

import streamlit as st

from house_config.entity_id_lock import (
    ID_PROVISIONAL_LABEL_KEY,
    is_id_locked,
)
from house_config.id_slug import slug_id
from house_config.label_uniqueness import allocate_unique_label
from house_config.inverter import INVERTER_TYPE_BATTERY
from house_config.pv_losses import DEFAULT_PV_DC_LOSS_FRACTION
from house_config.pv_power_plausibility import pv_power_warnings
from ui.house_config_io import (
    get_live_scenario_refs,
    list_inverters,
    list_pv_systems,
    load_house_profiles,
)
from ui.auto_persist import (
    auto_persist,
    payload_fingerprint,
    require_saved,
    warn_not_saved,
)
from ui.form_layout import labeled_number_input, labeled_selectbox, labeled_text_input
from ui.label_select import (
    NEW_OPTION,
    align_label_select_session,
    label_select_choices,
    resolve_label_select,
)
from ui.planning_pv_inverter import (
    _create_inverter_for_pv,
    _hidden_battery_inverter_labels,
    _render_pv_inverter_choice,
    hidden_battery_inverter_caption,
)
from ui.planning_pv_persist import (
    _NEW_PV_BASELINE_PREFIX,
    _SESSION_FILE_STAMP_KEY,
    _SESSION_PROVISIONAL_LABEL_KEY,
    _SESSION_SELECT_PENDING_KEY,
    _SESSION_SELECTED_ID_KEY,
    _SESSION_SUPPRESS_AUTOPERSIST_KEY,
    _SESSION_SYNC_KEY,
    _SESSION_TEMPLATE_SOURCE_KEY,
    _clear_scoped_widget_keys,
    _config_file_stamp,
    _pv_by_id,
    _pv_save_payload,
    _render_pv_delete,
    _render_pv_id_from_label,
    _save_pv,
)


def new_pv_system_template(
    systems: list[dict],
    *,
    source_id: str = "",
    live_pv_ids: Sequence[str] = (),
) -> dict:
    """Defaults for a new PV system — clone last selected (else Live), else {}."""
    by_id = {
        str(item.get("id", "")).strip(): item
        for item in systems
        if isinstance(item, dict) and str(item.get("id", "")).strip()
    }
    source = by_id.get(str(source_id or "").strip())
    if source is None:
        for live_id in live_pv_ids:
            source = by_id.get(str(live_id or "").strip())
            if source is not None:
                break
    if source is None:
        return {}

    source_label = str(source.get("label") or source.get("id") or "PV-Feld").strip()
    return {
        "label": allocate_unique_label(f"{source_label} copy", systems),
        "pv_kwp": float(source.get("pv_kwp", source.get("kwp", 10.0))),
        "pv_tilt": float(source.get("pv_tilt", source.get("tilt", 18.0))),
        "pv_azimuth": float(source.get("pv_azimuth", source.get("azimuth", 0.0))),
        "dc_loss_fraction": float(source["dc_loss_fraction"]),
        "inverter_id": str(source.get("inverter_id") or "").strip()
        or _default_pv_inverter_id(),
    }


def _pv_capable_inverters() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for item in list_inverters():
        if not isinstance(item, dict):
            continue
        inv_id = str(item.get("id") or "").strip()
        if not inv_id:
            continue
        if str(item.get("type") or "").strip().lower() == INVERTER_TYPE_BATTERY:
            continue
        out[inv_id] = item
    return out


def _default_pv_inverter_id() -> str:
    inv_map = _pv_capable_inverters()
    return next(iter(sorted(inv_map.keys())), "")


def _remember_pv_template_source(entity_id: str) -> None:
    sid = str(entity_id or "").strip()
    if sid and sid != NEW_OPTION:
        st.session_state[_SESSION_TEMPLATE_SOURCE_KEY] = sid


def _scoped_key(session_scope: str, base: str) -> str:
    return f"{session_scope}__{base}"


def _pv_session_scope(selected_id: str, *, is_new: bool) -> str:
    return "__new__" if is_new else selected_id


def _profile_pv_defaults(profile: dict) -> tuple[float, float]:
    return (
        float(profile.get("default_pv_tilt", 18.0)),
        float(profile.get("default_pv_azimuth", 0.0)),
    )


def _apply_profile_pv_defaults(session_scope: str, profiles: dict[str, dict]) -> None:
    raw = st.session_state.get(_scoped_key(session_scope, "planning_pv_defaults_profile"))
    profile_id = str(raw or "").strip()
    if profile_id not in profiles:
        # Bezeichnung option → id
        for pid, profile in profiles.items():
            if str(profile.get("label") or pid) == profile_id:
                profile_id = pid
                break
    if profile_id not in profiles:
        return
    tilt, azimuth = _profile_pv_defaults(profiles[profile_id])
    st.session_state[_scoped_key(session_scope, "planning_pv_tilt")] = float(tilt)
    st.session_state[_scoped_key(session_scope, "planning_pv_azimuth")] = float(azimuth)


def _default_profile_for_pv(profiles: dict[str, dict]) -> dict:
    refs = get_live_scenario_refs()
    profile_id = str(refs.get("house_profile_id", "") or "").strip()
    if profile_id and profile_id in profiles:
        return profiles[profile_id]
    if profiles:
        return next(iter(profiles.values()))
    return {}


def _seed_pv_defaults_profile(
    session_scope: str, profiles: dict[str, dict], default_profile: dict
) -> None:
    """Preselect the profile whose PV defaults a new PV field starts from."""
    if profiles:
        profile_ids = sorted(profiles.keys())
        default_profile_id = str(default_profile.get("id", profile_ids[0]))
        st.session_state[_scoped_key(session_scope, "planning_pv_defaults_profile")] = (
            default_profile_id if default_profile_id in profile_ids else profile_ids[0]
        )


def _seed_pv_provisional_label(session_scope: str, existing: dict, label: str) -> None:
    """Bezeichnung seed for the deferred id lock (new / unlocked PV fields)."""
    if session_scope == "__new__" or (existing and not is_id_locked(existing)):
        if existing:
            seed = str(existing.get(ID_PROVISIONAL_LABEL_KEY) or label).strip()
        else:
            seed = str(label).strip()
        st.session_state[_SESSION_PROVISIONAL_LABEL_KEY] = seed


def _seed_pv_widget_state(
    session_scope: str,
    existing: dict,
    *,
    profiles: dict[str, dict],
    default_profile: dict,
) -> None:
    default_tilt, default_azimuth = _profile_pv_defaults(default_profile)
    if existing:
        label = str(existing.get("label", "Dach Süd"))
        kwp = float(existing.get("pv_kwp", existing.get("kwp", 10.0)))
        tilt = float(existing.get("pv_tilt", existing.get("tilt", default_tilt)))
        azimuth = float(
            existing.get("pv_azimuth", existing.get("azimuth", default_azimuth))
        )
        inverter_id = str(existing.get("inverter_id") or "").strip() or _default_pv_inverter_id()
        dc_loss = float(existing["dc_loss_fraction"])
    else:
        label = allocate_unique_label("Dach Süd", list_pv_systems())
        kwp = 10.0
        tilt = float(default_tilt)
        azimuth = float(default_azimuth)
        inverter_id = _default_pv_inverter_id()
        dc_loss = DEFAULT_PV_DC_LOSS_FRACTION
        _seed_pv_defaults_profile(session_scope, profiles, default_profile)

    st.session_state[_scoped_key(session_scope, "planning_pv_label")] = label
    _seed_pv_provisional_label(session_scope, existing, label)
    st.session_state[_scoped_key(session_scope, "planning_pv_kwp")] = kwp
    st.session_state[_scoped_key(session_scope, "planning_pv_tilt")] = tilt
    st.session_state[_scoped_key(session_scope, "planning_pv_azimuth")] = azimuth
    st.session_state[_scoped_key(session_scope, "planning_pv_inverter_id")] = inverter_id
    st.session_state[_scoped_key(session_scope, "planning_pv_dc_loss_percent")] = round(
        dc_loss * 100.0, 2
    )


def _pv_widget_state_missing(session_scope: str) -> bool:
    """True when sync metadata exists but scoped widget keys were dropped (e.g. page navigation)."""
    return _scoped_key(session_scope, "planning_pv_label") not in st.session_state


def _sync_pv_session(
    session_scope: str,
    existing: dict,
    *,
    file_stamp: str,
    profiles: dict[str, dict],
    default_profile: dict,
) -> None:
    scope_changed = st.session_state.get(_SESSION_SYNC_KEY) != session_scope
    file_changed = st.session_state.get(_SESSION_FILE_STAMP_KEY) != file_stamp
    widget_state_missing = _pv_widget_state_missing(session_scope)
    if scope_changed or file_changed or widget_state_missing:
        _clear_scoped_widget_keys(session_scope)
        _seed_pv_widget_state(
            session_scope,
            existing,
            profiles=profiles,
            default_profile=default_profile,
        )
        st.session_state.pop(_NEW_PV_BASELINE_PREFIX + session_scope, None)
        st.session_state[_SESSION_SYNC_KEY] = session_scope
        st.session_state[_SESSION_FILE_STAMP_KEY] = file_stamp


def _apply_pending_pv_select() -> None:
    pending = st.session_state.pop(_SESSION_SELECT_PENDING_KEY, None)
    if pending is not None:
        st.session_state["planning_pv_select"] = pending


def _initial_pv_index(system_ids: list[str]) -> int | None:
    if "planning_pv_select" in st.session_state:
        return None
    refs = get_live_scenario_refs().get("pv_system_ids") or []
    for pv_id in refs:
        if pv_id in system_ids:
            return system_ids.index(pv_id) + 1
    return None


def _pv_selectbox(options: list[str], initial_index: int | None) -> str:
    if initial_index is not None:
        return labeled_selectbox(
            "PV-Feld",
            options=options,
            index=initial_index,
            key="planning_pv_select",
        )
    return labeled_selectbox(
        "PV-Feld",
        options=options,
        key="planning_pv_select",
    )


def _resolve_pv_existing(
    selected: str,
    system_map: dict[str, dict],
    *,
    is_new: bool,
) -> dict:
    if is_new:
        source_id = str(st.session_state.get(_SESSION_TEMPLATE_SOURCE_KEY) or "")
        return new_pv_system_template(
            list_pv_systems(),
            source_id=source_id,
            live_pv_ids=get_live_scenario_refs().get("pv_system_ids") or [],
        )
    _remember_pv_template_source(selected)
    st.session_state[_SESSION_SELECTED_ID_KEY] = selected
    return system_map.get(selected, {})


def _render_pv_select() -> dict:
    """PV selectbox plus session reseed; returns the editor context."""
    _apply_pending_pv_select()
    system_map = _pv_by_id()
    system_ids = sorted(system_map.keys())
    options, id_by_display = label_select_choices(system_map, system_ids)
    align_label_select_session(
        select_key="planning_pv_select",
        selected_id_key=_SESSION_SELECTED_ID_KEY,
        entity_map=system_map,
        entity_ids=system_ids,
        id_by_display=id_by_display,
    )
    initial_index = _initial_pv_index(system_ids)
    selected_display = _pv_selectbox(options, initial_index)
    selected = resolve_label_select(selected_display, id_by_display)
    is_new = selected == NEW_OPTION
    existing = _resolve_pv_existing(selected, system_map, is_new=is_new)
    profiles = load_house_profiles().get("profiles", {})
    default_profile = _default_profile_for_pv(profiles)
    session_scope = _pv_session_scope(selected, is_new=is_new)
    file_stamp = _config_file_stamp()
    _sync_pv_session(
        session_scope,
        existing,
        file_stamp=file_stamp,
        profiles=profiles,
        default_profile=default_profile,
    )
    return {
        "system_ids": system_ids,
        "is_new": is_new,
        "existing": existing,
        "session_scope": session_scope,
        "profiles": profiles,
    }


def _render_pv_profile_defaults(session_scope: str, profiles: dict[str, dict]) -> None:
    profile_ids = sorted(profiles.keys())
    profile_options, profile_id_by_display = label_select_choices(
        profiles, profile_ids, new_option=None
    )
    profile_key = _scoped_key(session_scope, "planning_pv_defaults_profile")
    # Legacy session may hold a profile id — map to Bezeichnung option.
    raw_profile = st.session_state.get(profile_key)
    if raw_profile in profiles and raw_profile not in profile_id_by_display:
        st.session_state[profile_key] = str(
            profiles[raw_profile].get("label") or raw_profile
        )
    profile_pick_display = labeled_selectbox(
        "Defaults aus Hausprofil",
        options=profile_options,
        key=profile_key,
        on_change=_apply_profile_pv_defaults,
        args=(session_scope, profiles),
    )
    profile_pick = resolve_label_select(profile_pick_display, profile_id_by_display)
    picked = profiles[profile_pick]
    st.caption(
        f"Vorschlag Neigung/Azimut aus Profil "
        f"({_profile_pv_defaults(picked)[0]:.0f}° / {_profile_pv_defaults(picked)[1]:.0f}°) "
        f"— im Formular überschreibbar."
    )


def _render_pv_inverter_select(session_scope: str, *, current_id: str) -> str:
    inv_map = _pv_capable_inverters()
    inv_ids = sorted(inv_map.keys())
    key = _scoped_key(session_scope, "planning_pv_inverter_select")
    picked_id = _render_pv_inverter_choice(key, inv_map, inv_ids, current_id=current_id)
    hidden_caption = hidden_battery_inverter_caption(_hidden_battery_inverter_labels())
    if hidden_caption:
        st.caption(hidden_caption)
    if st.button(
        "Neuen Wechselrichter für dieses PV-Feld anlegen",
        key=_scoped_key(session_scope, "planning_pv_new_inverter"),
        help="Hybrid-WR mit Standardwerten; im Tab „Wechselrichter“ anpassen.",
    ):
        _create_inverter_for_pv(key)
    return picked_id


def _render_pv_fields(ctx: dict) -> dict:
    session_scope = ctx["session_scope"]
    label = labeled_text_input(
        "Bezeichnung",
        key=_scoped_key(session_scope, "planning_pv_label"),
    )
    profiles = ctx["profiles"]
    if ctx["is_new"] and profiles and not ctx["existing"]:
        _render_pv_profile_defaults(session_scope, profiles)
    kwp = labeled_number_input(
        "Leistung (kWp)",
        min_value=0.1,
        step=0.1,
        key=_scoped_key(session_scope, "planning_pv_kwp"),
    )
    tilt = labeled_number_input(
        "Dachneigung (°)",
        min_value=0.0,
        max_value=90.0,
        step=1.0,
        format="%g",
        key=_scoped_key(session_scope, "planning_pv_tilt"),
    )
    azimuth = labeled_number_input(
        "Ausrichtung Azimut (°)",
        min_value=-180.0,
        max_value=180.0,
        step=1.0,
        format="%g",
        help="0 = Süd, -90 = Ost, 90 = West",
        key=_scoped_key(session_scope, "planning_pv_azimuth"),
    )
    dc_loss_percent = labeled_number_input(
        "DC-Verluste (%)",
        min_value=0.0,
        max_value=50.0,
        step=1.0,
        format="%g",
        help=(
            "Verschmutzung, Mismatch, DC-Kabel und Alterung. Die Modultemperatur rechnet "
            "Earnie aus der Lufttemperatur, die Wechselrichterverluste stehen beim "
            "Wechselrichter. Standard 10 %."
        ),
        key=_scoped_key(session_scope, "planning_pv_dc_loss_percent"),
    )
    current_inv = str(
        ctx["existing"].get("inverter_id")
        or st.session_state.get(_scoped_key(session_scope, "planning_pv_inverter_id"))
        or _default_pv_inverter_id()
    ).strip()
    inverter_id = _render_pv_inverter_select(session_scope, current_id=current_inv)
    return {
        "label": label,
        "kwp": kwp,
        "tilt": tilt,
        "azimuth": azimuth,
        "dc_loss_percent": dc_loss_percent,
        "inverter_id": inverter_id,
    }


def _render_pv_power_warnings(fields: dict, *, stable_id: str) -> None:
    """Warn about implausible kWp (likely Wp): the array in the form and all stored arrays.

    Warning only; saving stays possible and the value is never corrected.
    """
    current = {
        "id": stable_id,
        "label": str(fields["label"] or "").strip(),
        "pv_kwp": float(fields["kwp"] or 0),
        "inverter_id": str(fields.get("inverter_id") or "").strip(),
    }
    stored = [pv for pv in list_pv_systems() if not stable_id or pv["id"] != stable_id]
    for message in pv_power_warnings([*stored, current], list_inverters()):
        st.warning(message)


def _persist_pv_form(
    fields: dict,
    *,
    stable_id: str,
    entity_id: str,
    is_new: bool,
    ready: bool,
) -> None:
    payload = {"id": entity_id, **_pv_save_payload(fields)}
    persist_key = f"planning_pv::{stable_id or entity_id}"
    suppress = bool(st.session_state.pop(_SESSION_SUPPRESS_AUTOPERSIST_KEY, False))
    if is_new:
        baseline = st.session_state.setdefault(
            _NEW_PV_BASELINE_PREFIX + "__new__", payload_fingerprint(payload)
        )
        if baseline == payload_fingerprint(payload):
            return
    if suppress and ready:
        # Mark draft as clean without writing so delete-of-last is not undone.
        st.session_state[f"_auto_persist_fp::{persist_key}"] = payload_fingerprint(
            payload
        )
        wrote = False
    else:
        wrote = auto_persist(
            state_key=persist_key,
            payload=payload,
            save=lambda: require_saved(
                _save_pv(fields, stable_id=stable_id, is_new=is_new)
            ),
            ready=ready,
        )
    if wrote:
        st.rerun()


def render_pv_planning_tab() -> None:
    st.caption(
        "Optional — ohne PV-Feld bleibt die Prognose bei 0 kW (z. B. reine Batterie-Arbitrage)."
    )
    ctx = _render_pv_select()
    is_new = ctx["is_new"]
    fields = _render_pv_fields(ctx)
    stable_id = "" if is_new else str(ctx["existing"].get("id", ""))
    label = fields["label"]
    blockers: list[str] = []
    if not str(label or "").strip():
        blockers.append("Bezeichnung")
    if float(fields["kwp"] or 0) <= 0:
        blockers.append("kWp > 0")
    if not str(fields.get("inverter_id") or "").strip():
        blockers.append("Wechselrichter wählen oder neu anlegen")
    ready = not blockers
    if not ready:
        warn_not_saved("PV-Feld", blockers)
    _render_pv_power_warnings(fields, stable_id=stable_id)
    taken = {sid for sid in ctx["system_ids"] if sid != stable_id}
    entity_id = stable_id.strip() or slug_id(label or "pv_anlage", existing=taken)
    _persist_pv_form(
        fields,
        stable_id=stable_id,
        entity_id=entity_id,
        is_new=is_new,
        ready=ready,
    )
    if not is_new and stable_id:
        _render_pv_id_from_label(stable_id, fields)
        _render_pv_delete(stable_id)
