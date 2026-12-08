"""Battery form helpers: inverter select, built-in section, EcoFlow preset."""
from __future__ import annotations

import streamlit as st

from house_config.battery_control import (
    BATTERY_CONTROL_VALUES,
    CONTROL_LABELS_DE,
    DEFAULT_BATTERY_CONTROL,
)
from house_config.inverter import (
    AC_ISLAND,
    DEFAULT_INVERTER_EFFICIENCY,
    INVERTER_TYPE_HYBRID,
)
from house_config.inverter_presets import ecoflow_delta_3_seeds
from ui.flash import flash
from ui.form_layout import labeled_number_input, labeled_selectbox, labeled_text_input
from ui.house_config_io import list_inverters, upsert_battery, upsert_inverter
from ui.label_select import label_select_choices, resolve_label_select


def selectable_inverters_for_battery(
    *,
    battery_id: str = "",
) -> dict[str, dict]:
    """Inverters without owned_by, or owned by this battery."""
    bat = str(battery_id or "").strip()
    out: dict[str, dict] = {}
    for item in list_inverters():
        if not isinstance(item, dict):
            continue
        inv_id = str(item.get("id") or "").strip()
        if not inv_id:
            continue
        owned = str(item.get("owned_by") or "").strip()
        if owned and owned != bat:
            continue
        out[inv_id] = item
    return out


def owned_inverter_for_battery(battery_id: str) -> dict | None:
    bat = str(battery_id or "").strip()
    if not bat:
        return None
    for item in list_inverters():
        if not isinstance(item, dict):
            continue
        if str(item.get("owned_by") or "").strip() == bat:
            return item
    return None


def default_inverter_id_for_new_house() -> str:
    for item in list_inverters():
        if not isinstance(item, dict):
            continue
        if str(item.get("owned_by") or "").strip():
            continue
        return str(item.get("id") or "").strip()
    return ""


def render_inverter_select(
    session_scope: str,
    *,
    battery_id: str,
    current_id: str,
    widget_base: str = "planning_battery_inverter",
) -> str:
    """Return selected inverter_id (may be empty if catalog empty)."""
    inv_map = selectable_inverters_for_battery(battery_id=battery_id)
    inv_ids = sorted(inv_map.keys())
    if not inv_ids:
        st.warning(
            "Kein freier Wechselrichter vorhanden. Bitte zuerst unter "
            "Hauskonfigurator → Wechselrichter einen anlegen."
        )
        return ""
    options, id_by_display = label_select_choices(
        inv_map, inv_ids, new_option=None
    )
    key = f"{session_scope}__{widget_base}"
    current = str(current_id or "").strip()
    # A stored inverter that is not offered (removed or owned by another battery) is not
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
            "(gelöscht oder schon vergeben). Bitte einen Wechselrichter wählen — bis dahin "
            "wird die Batterie nicht gespeichert."
        )
    picked_display = labeled_selectbox(
        "Wechselrichter",
        options=options,
        index=None,
        placeholder="Wechselrichter wählen …",
        key=key,
        help="PV und Batterie teilen sich denselben Wechselrichter über inverter_id.",
    )
    if picked_display is None:
        return ""
    return resolve_label_select(picked_display, id_by_display)


def render_builtin_inverter_section(
    session_scope: str,
    *,
    battery_id: str,
    inverter: dict | None,
) -> dict | None:
    """Edit owned island inverter fields; return payload or None if missing."""
    st.subheader("Integrierter Wechselrichter")
    if not inverter:
        st.caption(
            "Wird beim Speichern einer physischen Powerstation automatisch angelegt."
        )
        return None
    inv_id = str(inverter.get("id") or "").strip()
    st.caption(
        f"Kennung `{inv_id}` · owned_by `{battery_id}` · "
        "AC = Insel (nur angeschlossene Verbraucher; AC-Eingang am Netz)"
    )
    # The inverter may be newer than the session seed (created by the save that made
    # the Powerstation physical), or its widgets were hidden: fill from the stored entry.
    seed_builtin_inverter_widgets(session_scope, inverter, only_missing=True)
    label = labeled_text_input(
        "WR-Bezeichnung",
        key=f"{session_scope}__planning_bat_inv_label",
    )
    control_labels = [CONTROL_LABELS_DE[v] for v in sorted(BATTERY_CONTROL_VALUES)]
    control_label = labeled_selectbox(
        "WR-Steuerbarkeit",
        options=control_labels,
        key=f"{session_scope}__planning_bat_inv_control",
    )
    label_to_control = {v: k for k, v in CONTROL_LABELS_DE.items()}
    control = label_to_control.get(str(control_label), DEFAULT_BATTERY_CONTROL)
    efficiency = labeled_number_input(
        "Wirkungsgrad DC↔AC (η_inv)",
        min_value=0.5,
        max_value=1.0,
        step=0.01,
        key=f"{session_scope}__planning_bat_inv_efficiency",
        help="Einweg-Faktor Wechselrichter (Teil des Speicher-Pfads η_inv · η_batt).",
    )
    max_ac = labeled_number_input(
        "Max. AC-Leistung (kW, 0 = kein Cap)",
        min_value=0.0,
        step=0.1,
        key=f"{session_scope}__planning_bat_inv_max_ac",
    )
    max_pv = labeled_number_input(
        "Max. PV-Eingang (kW, 0 = kein Cap)",
        min_value=0.0,
        step=0.1,
        key=f"{session_scope}__planning_bat_inv_max_pv",
    )
    payload: dict = {
        "id": inv_id,
        "label": label,
        "type": INVERTER_TYPE_HYBRID,
        "ac_connection": AC_ISLAND,
        "control": control,
        "efficiency": float(efficiency),
        "owned_by": battery_id,
        "ehal_bindings": dict(inverter.get("ehal_bindings") or {}),
    }
    if float(max_ac or 0.0) > 0.0:
        payload["max_ac_power_kw"] = float(max_ac)
    if float(max_pv or 0.0) > 0.0:
        payload["max_pv_input_kw"] = float(max_pv)
    return payload


def _builtin_inverter_seed(inverter: dict) -> dict[str, object]:
    """Widget values (key suffix → value) of a stored built-in inverter."""
    control = str(inverter.get("control") or DEFAULT_BATTERY_CONTROL).strip().lower()
    if control not in BATTERY_CONTROL_VALUES:
        control = DEFAULT_BATTERY_CONTROL
    efficiency = inverter.get("efficiency")
    max_ac = inverter.get("max_ac_power_kw")
    max_pv = inverter.get("max_pv_input_kw")
    return {
        "planning_bat_inv_label": str(inverter.get("label") or inverter.get("id") or ""),
        "planning_bat_inv_control": CONTROL_LABELS_DE[control],
        "planning_bat_inv_efficiency": (
            float(efficiency)
            if efficiency not in (None, "")
            else DEFAULT_INVERTER_EFFICIENCY
        ),
        "planning_bat_inv_max_ac": float(max_ac) if max_ac not in (None, "") else 0.0,
        "planning_bat_inv_max_pv": float(max_pv) if max_pv not in (None, "") else 0.0,
    }


def seed_builtin_inverter_widgets(
    session_scope: str, inverter: dict | None, *, only_missing: bool = False
) -> None:
    if not inverter:
        return
    for suffix, value in _builtin_inverter_seed(inverter).items():
        key = f"{session_scope}__{suffix}"
        if only_missing and key in st.session_state:
            continue
        st.session_state[key] = value


# Inverter fields the built-in section does not edit; they stay as stored.
_BUILTIN_KEPT_FIELDS = ("max_ac_charge_kw", "regulates_on")


def persist_builtin_inverter(payload: dict | None, *, battery_id: str) -> None:
    """Write the form's built-in inverter fields onto the battery's stored inverter.

    The id and bindings come from the stored entry (a rename moved it to ``wr_<new>``),
    fields the section does not show are kept.
    """
    from ui.house_config_entities_io import _load_components_document

    if not payload or not battery_id:
        return
    # From the file just written by upsert_battery, not from the loaded config.
    stored = next(
        (
            item
            for item in _load_components_document().get("inverters") or []
            if isinstance(item, dict)
            and str(item.get("owned_by") or "").strip() == battery_id
        ),
        None,
    )
    if stored is None:
        raise ValueError(
            f"Powerstation '{battery_id}': eingebauter Wechselrichter fehlt in components.json."
        )
    merged = dict(payload)
    merged["id"] = str(stored.get("id") or "").strip()
    merged["owned_by"] = battery_id
    merged["ehal_bindings"] = dict(stored.get("ehal_bindings") or {})
    for field in _BUILTIN_KEPT_FIELDS:
        if field in stored:
            merged[field] = stored[field]
    upsert_inverter(merged, stable_id=merged["id"])


def render_ecoflow_preset_button(*, is_new: bool) -> bool:
    """Create EcoFlow Delta 3 battery + owned island inverter. Returns True if ran."""
    if not is_new:
        return False
    if not st.button(
        "Vorlage: EcoFlow Delta 3",
        key="planning_battery_ecoflow_preset",
        help="Legt physische Powerstation + integrierten Powerstation-Hybrid-WR an.",
    ):
        return False
    from house_config.inverter_lifecycle import owned_island_inverter_id
    from runtime_store.shadow.errors import ConfigReadOnlyError
    from ui.auto_persist import SHADOW_READONLY_CAPTION
    from ui.house_config_io import delete_battery

    battery, inverter = ecoflow_delta_3_seeds()
    try:
        # Battery first so owned_by topology validates; it creates the owned inverter.
        bat_id = upsert_battery(battery, stable_id="")
    except ConfigReadOnlyError:
        st.caption(SHADOW_READONLY_CAPTION)
        return False
    except ValueError as exc:
        st.error(str(exc))
        return False
    # The battery id may differ from the preset's (id taken): enrich the inverter the
    # battery owns, never the preset's fixed id (that one may belong to another battery).
    inv_id = owned_island_inverter_id(bat_id)
    inv_payload = {**inverter, "id": inv_id, "owned_by": bat_id}
    try:
        upsert_inverter(inv_payload, stable_id=inv_id)
    except ValueError as exc:
        # No half-created preset: remove the battery (and its owned inverter) again.
        delete_battery(bat_id)
        st.error(f"EcoFlow-Vorlage nicht angelegt: {exc}")
        return False
    st.session_state["planning_battery_select_pending"] = bat_id
    st.session_state["planning_battery_sync_id"] = None
    flash("success", f"EcoFlow Delta 3 angelegt (`{bat_id}`).")
    st.rerun()
    return True
