"""PV-Tab im Hauskonfigurator: Session-Schlüssel, Speichern, ID-Übernahme und Löschen."""
from __future__ import annotations

import os

import streamlit as st

from house_config.entity_id_lock import ID_PROVISIONAL_LABEL_KEY
from house_config.id_slug import slug_id
from runtime_store.persist_paths import resolve_components_json_path
from runtime_store.shadow.errors import ConfigReadOnlyError
from ui.auto_persist import SHADOW_READONLY_CAPTION
from ui.flash import flash
from ui.house_config_io import delete_pv_system, list_pv_systems, upsert_pv_system
from ui.label_select import NEW_OPTION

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


def _pv_by_id() -> dict[str, dict]:
    return {item["id"]: item for item in list_pv_systems()}


def _pv_save_payload(fields: dict) -> dict:
    payload = {
        "label": fields["label"],
        "kwp": fields["kwp"],
        "pv_tilt": float(fields["tilt"]),
        "pv_azimuth": float(fields["azimuth"]),
        "dc_loss_fraction": round(float(fields["dc_loss_percent"]) / 100.0, 4),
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
