"""PV-Tab im Hauskonfigurator: Wechselrichter-Auswahl des PV-Felds."""
from __future__ import annotations

from collections.abc import Sequence

import streamlit as st

from house_config.battery_control import DEFAULT_BATTERY_CONTROL
from house_config.inverter import (
    AC_GRID_TIED,
    DEFAULT_INVERTER_EFFICIENCY,
    INVERTER_TYPE_BATTERY,
    INVERTER_TYPE_HYBRID,
)
from house_config.label_uniqueness import allocate_unique_label
from runtime_store.shadow.errors import ConfigReadOnlyError
from ui.auto_persist import SHADOW_READONLY_CAPTION
from ui.form_layout import labeled_selectbox
from ui.house_config_io import list_inverters, upsert_inverter
from ui.label_select import label_select_choices, resolve_label_select
from ui.planning_pv_persist import _SESSION_FILE_STAMP_KEY, _config_file_stamp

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
