"""PV-Tab im Hauskonfigurator."""
from __future__ import annotations

import os
from collections.abc import Sequence

import streamlit as st

from house_config.entity_id_lock import (
    ID_PROVISIONAL_LABEL_KEY,
    is_id_locked,
)
from house_config.id_slug import slug_id
from house_config.label_uniqueness import allocate_unique_label
from runtime_store.persist_paths import resolve_components_json_path
from runtime_store.shadow.errors import ConfigReadOnlyError
from house_config.battery_control import DEFAULT_BATTERY_CONTROL
from house_config.inverter import (
    AC_GRID_TIED,
    DEFAULT_INVERTER_EFFICIENCY,
    INVERTER_TYPE_BATTERY,
    INVERTER_TYPE_HYBRID,
)
from ui.flash import flash
from ui.house_config_io import (
    delete_pv_system,
    get_live_scenario_refs,
    list_inverters,
    list_pv_systems,
    load_house_profiles,
    upsert_inverter,
    upsert_pv_system,
)
from ui.auto_persist import (
    SHADOW_READONLY_CAPTION,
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

_SESSION_SYNC_KEY = "planning_pv_sync_id"
_SESSION_FILE_STAMP_KEY = "planning_pv_file_stamp"
_SESSION_SELECT_PENDING_KEY = "planning_pv_select_pending"
_SESSION_SELECTED_ID_KEY = "planning_pv_selected_id"
_SESSION_SUPPRESS_AUTOPERSIST_KEY = "planning_pv_suppress_autopersist"
_SESSION_TEMPLATE_SOURCE_KEY = "planning_pv_template_source"
_SESSION_PROVISIONAL_LABEL_KEY = "planning_pv_provisional_label"
# Fingerprint of the freshly seeded "— neu —" draft: a new PV field is only created
# after the user changed something (opening the tab must not write components.json).
_NEW_PV_BASELINE_PREFIX = "planning_pv_new_baseline::"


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


def _hidden_battery_inverter_labels() -> list[str]:
    """Labels of battery inverters, which the PV form does not offer (no PV input)."""
    labels: list[str] = []
    for item in list_inverters():
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or "").strip().lower() != INVERTER_TYPE_BATTERY:
            continue
        inv_id = str(item.get("id") or "").strip()
        if inv_id:
            labels.append(str(item.get("label") or inv_id))
    return sorted(labels)


def hidden_battery_inverter_caption(labels: Sequence[str]) -> str | None:
    """Caption under the PV inverter select when battery inverters are left out."""
    if not labels:
        return None
    names = ", ".join(f"„{name}“" for name in labels)
    return (
        f"Nicht zur Auswahl: {names} (Typ Batterie-WR, ohne PV-Eingang). "
        "Hängt das PV-Feld an einem eigenen Wechselrichter, dessen Überschuss die "
        "Batterie lädt, lege diesen als Typ „PV-String“ an."
    )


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


def _config_file_stamp() -> str:
    path = resolve_components_json_path()
    try:
        return f"{os.path.abspath(path)}:{os.path.getmtime(path)}"
    except OSError:
        return os.path.abspath(path)


def _clear_scoped_widget_keys(session_scope: str) -> None:
    prefix = f"{session_scope}__"
    for key in list(st.session_state.keys()):
        if isinstance(key, str) and key.startswith(prefix):
            del st.session_state[key]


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
    else:
        label = allocate_unique_label("Dach Süd", list_pv_systems())
        kwp = 10.0
        tilt = float(default_tilt)
        azimuth = float(default_azimuth)
        inverter_id = _default_pv_inverter_id()
        if profiles:
            profile_ids = sorted(profiles.keys())
            default_profile_id = str(default_profile.get("id", profile_ids[0]))
            st.session_state[_scoped_key(session_scope, "planning_pv_defaults_profile")] = (
                default_profile_id if default_profile_id in profile_ids else profile_ids[0]
            )

    st.session_state[_scoped_key(session_scope, "planning_pv_label")] = label
    if session_scope == "__new__" or (existing and not is_id_locked(existing)):
        if existing:
            seed = str(existing.get(ID_PROVISIONAL_LABEL_KEY) or label).strip()
        else:
            seed = str(label).strip()
        st.session_state[_SESSION_PROVISIONAL_LABEL_KEY] = seed
    st.session_state[_scoped_key(session_scope, "planning_pv_kwp")] = kwp
    st.session_state[_scoped_key(session_scope, "planning_pv_tilt")] = tilt
    st.session_state[_scoped_key(session_scope, "planning_pv_azimuth")] = azimuth
    st.session_state[_scoped_key(session_scope, "planning_pv_inverter_id")] = inverter_id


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


def _pv_by_id() -> dict[str, dict]:
    return {item["id"]: item for item in list_pv_systems()}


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


def _create_inverter_for_pv(select_key: str) -> None:
    """Button: a new hybrid inverter with default values, chosen for this PV field."""
    try:
        inverter_id = upsert_inverter(
            {
                "label": allocate_unique_label("Haupt-Wechselrichter", list_inverters()),
                "type": INVERTER_TYPE_HYBRID,
                "ac_connection": AC_GRID_TIED,
                "control": DEFAULT_BATTERY_CONTROL,
                "efficiency": DEFAULT_INVERTER_EFFICIENCY,
                "ehal_bindings": {},
            }
        )
    except ConfigReadOnlyError:
        st.caption(SHADOW_READONLY_CAPTION)
        return
    except ValueError as exc:
        st.error(str(exc))
        return
    # The inverter write changes components.json: take over the new stamp so the PV draft
    # (label, kWp, ... the user already entered) is not reseeded from the file.
    st.session_state[_SESSION_FILE_STAMP_KEY] = _config_file_stamp()
    st.session_state[f"{select_key}__pending"] = inverter_id
    st.rerun()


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


def _render_pv_inverter_choice(
    key: str, inv_map: dict[str, dict], inv_ids: list[str], *, current_id: str
) -> str:
    if not inv_ids:
        st.warning(
            "Kein PV-fähiger Wechselrichter vorhanden — das PV-Feld wird erst mit einem "
            "Wechselrichter gespeichert."
        )
        return ""
    options, id_by_display = label_select_choices(
        inv_map, inv_ids, new_option=None
    )
    pending = st.session_state.pop(f"{key}__pending", None)
    if pending is not None:
        display_by_id = {inv_id: display for display, inv_id in id_by_display.items()}
        if pending not in display_by_id:
            raise ValueError(f"Neu angelegter Wechselrichter `{pending}` fehlt in der Auswahl.")
        st.session_state[key] = display_by_id[pending]
    current = str(current_id or "").strip()
    # A stored inverter that is not offered (removed or no longer PV-capable) is not
    # silently replaced by the first option: the select stays empty until the user picks.
    missing = bool(current) and current not in inv_map
    if key not in st.session_state:
        if current in inv_map:
            st.session_state[key] = str(inv_map[current].get("label") or current)
        elif not missing:
            st.session_state[key] = options[0]
    if missing and st.session_state.get(key) is None:
        st.warning(
            f"Der gespeicherte Wechselrichter `{current}` steht nicht zur Auswahl "
            "(gelöscht oder nicht PV-fähig). Bitte einen Wechselrichter wählen — bis dahin "
            "wird das PV-Feld nicht gespeichert."
        )
    picked = labeled_selectbox(
        "Wechselrichter",
        options=options,
        index=None,
        placeholder="Wechselrichter wählen …",
        key=key,
        help="PV-String hängt am Wechselrichter (`inverter_id`).",
    )
    if picked is None:
        return ""
    return resolve_label_select(picked, id_by_display)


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
        "inverter_id": inverter_id,
    }


def _pv_save_payload(fields: dict) -> dict:
    payload = {
        "label": fields["label"],
        "kwp": fields["kwp"],
        "pv_tilt": float(fields["tilt"]),
        "pv_azimuth": float(fields["azimuth"]),
        "inverter_id": str(fields.get("inverter_id") or "").strip(),
    }
    provisional = str(
        fields.get(ID_PROVISIONAL_LABEL_KEY)
        or st.session_state.get(_SESSION_PROVISIONAL_LABEL_KEY)
        or ""
    ).strip()
    if provisional:
        payload[ID_PROVISIONAL_LABEL_KEY] = provisional
    return payload


def _save_pv(
    fields: dict,
    *,
    stable_id: str,
    is_new: bool,
    force_id_from_label: bool = False,
) -> str | None:
    try:
        persisted_id = upsert_pv_system(
            _pv_save_payload(fields),
            stable_id=stable_id,
            force_id_from_label=force_id_from_label,
        )
    except ValueError as exc:
        st.error(str(exc))
        return None
    st.session_state[_SESSION_FILE_STAMP_KEY] = _config_file_stamp()
    if is_new or (stable_id and persisted_id != stable_id):
        st.session_state[_SESSION_SELECT_PENDING_KEY] = persisted_id
        st.session_state[_SESSION_SYNC_KEY] = None
        st.session_state.pop(_SESSION_PROVISIONAL_LABEL_KEY, None)
    return persisted_id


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


def _render_pv_id_from_label(stable_id: str, fields: dict) -> None:
    label = str(fields.get("label") or "").strip()
    if not label or not stable_id:
        return
    desired = slug_id(label)
    if desired == stable_id:
        return
    help_txt = (
        f"Aktuelle ID `{stable_id}` → aus Bezeichnung `{desired}` (danach fest)."
    )
    if st.button(
        "ID aus Bezeichnung übernehmen",
        key="planning_pv_id_from_label",
        help=help_txt,
    ):
        try:
            persisted = _save_pv(
                fields,
                stable_id=stable_id,
                is_new=False,
                force_id_from_label=True,
            )
        except ConfigReadOnlyError:
            st.caption(SHADOW_READONLY_CAPTION)
            return
        if persisted:
            flash("success", f"ID gesetzt: `{persisted}`")
            st.rerun()


def _render_pv_delete(stable_id: str) -> None:
    if not st.button("PV-Feld entfernen", key="planning_pv_delete"):
        return
    try:
        delete_pv_system(stable_id)
    except ConfigReadOnlyError:
        st.caption(SHADOW_READONLY_CAPTION)
        return
    except ValueError as exc:
        st.error(str(exc))
        return
    remaining_ids = sorted(_pv_by_id().keys())
    fallback = remaining_ids[0] if remaining_ids else NEW_OPTION
    _clear_scoped_widget_keys(stable_id)
    _clear_scoped_widget_keys("__new__")
    st.session_state.pop(_SESSION_SELECTED_ID_KEY, None)
    st.session_state.pop(f"_auto_persist_fp::planning_pv::{stable_id}", None)
    st.session_state[_SESSION_SELECT_PENDING_KEY] = fallback
    st.session_state[_SESSION_FILE_STAMP_KEY] = _config_file_stamp()
    st.session_state[_SESSION_SYNC_KEY] = None
    if fallback == NEW_OPTION:
        st.session_state[_SESSION_SUPPRESS_AUTOPERSIST_KEY] = True
    flash("success", "PV-Feld entfernt.")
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
