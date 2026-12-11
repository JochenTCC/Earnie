"""Laden und Validieren von config/components.json (Batterien, PV, Wechselrichter)."""
from __future__ import annotations

import copy
import json
import os
import re

from house_config.entity_resolution import normalize_battery, normalize_pv_system
from house_config.wallboxes import WALLBOXES_KEY, normalize_wallboxes, serialize_wallbox
from house_config.heating_systems import (
    HEATING_SYSTEMS_KEY,
    normalize_heating_systems,
    serialize_heating_system,
)
from house_config.inverter import (
    normalize_inverter,
    reject_if_needs_conversion_efficiency_migration,
    reject_if_needs_inverter_migration,
    validate_inverter_topology,
)
from house_config.migrate_topology import reject_if_needs_topology_migration
from house_config.powerstation import apply_virtual_powerstation_inheritance


_EHAL_SLUG_RE = re.compile(r"[a-z0-9_]{1,64}")
_EHAL_ID_SECTIONS: tuple[str, ...] = ("inverters", "batteries", "pv_systems", WALLBOXES_KEY)


def reject_ids_outside_ehal_slug(doc: dict, *, path: str | None = None) -> None:
    """Raise when an inverter, battery, PV or wallbox id is no EHAL Kennung.

    The id is the Kennung of the qualified EHAL IDs (``ess.<id>.…``); the inbox refuses
    every push of an ID outside ``[a-z0-9_]{1,64}``, so such a signal would never arrive.
    """
    where = f" in '{path}'" if path else ""
    for section in _EHAL_ID_SECTIONS:
        items = doc.get(section)
        if not isinstance(items, list):
            continue
        for index, item in enumerate(items):
            if not isinstance(item, dict) or "id" not in item:
                continue
            item_id = str(item.get("id") or "").strip()
            if item_id and not _EHAL_SLUG_RE.fullmatch(item_id):
                raise ValueError(
                    f"components.json{where}: {section}[{index}] id '{item_id}' ist als "
                    "EHAL-Kennung nicht erlaubt (nur a–z, 0–9 und _, höchstens 64 Zeichen). "
                    "Die ID im Hauskonfigurator oder in der Datei umbenennen."
                )


def _read_json(path: str) -> dict:
    if not os.path.isfile(path):
        return {"inverters": [], "batteries": [], "pv_systems": []}
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            with open(path, "r", encoding=encoding) as handle:
                return json.load(handle)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"components.json '{path}' ist weder UTF-8 noch cp1252 lesbar.")


def normalize_components_document(doc: dict) -> dict:
    if not isinstance(doc, dict):
        raise ValueError("components.json muss ein Objekt sein.")
    reject_if_needs_inverter_migration(doc)
    reject_if_needs_conversion_efficiency_migration(doc)
    reject_if_needs_topology_migration(doc)
    reject_ids_outside_ehal_slug(doc)
    inverters_raw = doc.get("inverters", [])
    batteries_raw = doc.get("batteries", [])
    pv_raw = doc.get("pv_systems", [])
    if not isinstance(inverters_raw, list):
        raise ValueError("inverters muss ein Array sein.")
    if not isinstance(batteries_raw, list):
        raise ValueError("batteries muss ein Array sein.")
    if not isinstance(pv_raw, list):
        raise ValueError("pv_systems muss ein Array sein.")
    inverters: list[dict] = []
    seen_inv: set[str] = set()
    for index, item in enumerate(inverters_raw):
        spec = normalize_inverter(item, index)
        if spec["id"] in seen_inv:
            raise ValueError(f"inverters: doppelte id '{spec['id']}'.")
        seen_inv.add(spec["id"])
        inverters.append(spec)
    batteries: list[dict] = []
    seen_battery_ids: set[str] = set()
    for index, item in enumerate(batteries_raw):
        if not isinstance(item, dict):
            raise ValueError(f"batteries[{index}] muss ein Objekt sein.")
        inherited = apply_virtual_powerstation_inheritance(item, batteries_raw)
        spec = normalize_battery(inherited, index)
        if spec["id"] in seen_battery_ids:
            raise ValueError(f"batteries: doppelte id '{spec['id']}'.")
        seen_battery_ids.add(spec["id"])
        batteries.append(spec)
    pv_systems: list[dict] = []
    seen_pv_ids: set[str] = set()
    for index, item in enumerate(pv_raw):
        spec = normalize_pv_system(item, index)
        if spec["id"] in seen_pv_ids:
            raise ValueError(f"pv_systems: doppelte id '{spec['id']}'.")
        seen_pv_ids.add(spec["id"])
        pv_systems.append(spec)
    validate_inverter_topology(
        inverters={i["id"]: i for i in inverters},
        batteries={b["id"]: b for b in batteries},
        pv_systems={p["id"]: p for p in pv_systems},
    )
    return {
        "inverters": inverters,
        "batteries": batteries,
        "pv_systems": pv_systems,
        HEATING_SYSTEMS_KEY: normalize_heating_systems(doc.get(HEATING_SYSTEMS_KEY)),
        WALLBOXES_KEY: normalize_wallboxes(doc.get(WALLBOXES_KEY)),
    }


# Process-wide mtime memo: abs_path → (file_mtime_ns, shadow, overlay_mtime_ns, doc).
_components_doc_cache: dict[str, tuple[int, bool, int, dict]] = {}


def clear_components_doc_cache() -> None:
    """Reset components document memo (tests / forced reload)."""
    _components_doc_cache.clear()


def _file_mtime_ns(path: str) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return -1


def _components_stamp(path: str, *, shadow: bool) -> tuple[int, bool, int]:
    overlay_mtime = -1
    if shadow:
        try:
            from runtime_store.shadow.hooks import overlay_path

            overlay_mtime = _file_mtime_ns(overlay_path())
        except Exception:  # noqa: BLE001 — overlay optional on load path
            overlay_mtime = -1
    return (_file_mtime_ns(path), shadow, overlay_mtime)


def load_components_document(path: str) -> dict:
    """The document as a fresh copy: callers edit it before validation, and a
    rejected save must not leave their edit in the process-wide memo."""
    return copy.deepcopy(_load_components_document_cached(path))


def _load_components_document_cached(path: str) -> dict:
    try:
        from runtime_store.shadow.mode import is_shadow_config_readonly

        shadow = is_shadow_config_readonly()
    except Exception:  # noqa: BLE001 — shadow optional
        shadow = False
    abs_path = os.path.abspath(path)
    stamp = _components_stamp(abs_path, shadow=shadow)
    cached = _components_doc_cache.get(abs_path)
    if cached is not None and cached[0] == stamp[0] and cached[1] == stamp[1] and cached[2] == stamp[2]:
        return cached[3]
    doc = _read_json(path)
    if not isinstance(doc, dict):
        raise ValueError("components.json muss ein Objekt sein.")
    reject_if_needs_inverter_migration(doc, path=path)
    reject_if_needs_conversion_efficiency_migration(doc, path=path)
    reject_if_needs_topology_migration(doc, path=path)
    reject_ids_outside_ehal_slug(doc, path=path)
    inverters = doc.get("inverters", [])
    batteries = doc.get("batteries", [])
    pv_systems = doc.get("pv_systems", [])
    if not isinstance(inverters, list):
        raise ValueError("inverters muss ein Array sein.")
    if not isinstance(batteries, list):
        raise ValueError("batteries muss ein Array sein.")
    if not isinstance(pv_systems, list):
        raise ValueError("pv_systems muss ein Array sein.")
    heating_systems = doc.get(HEATING_SYSTEMS_KEY, [])
    if not isinstance(heating_systems, list):
        raise ValueError("heating_systems muss ein Array sein.")
    wallboxes = doc.get(WALLBOXES_KEY, [])
    if not isinstance(wallboxes, list):
        raise ValueError("wallboxes muss ein Array sein.")
    out = {
        "inverters": inverters,
        "batteries": batteries,
        "pv_systems": pv_systems,
        HEATING_SYSTEMS_KEY: heating_systems,
        WALLBOXES_KEY: wallboxes,
    }
    if shadow:
        # No fallback to the plain document: a broken overlay must not pass as "no overlay".
        from runtime_store.shadow.hooks import apply_overlay_to_components

        out = apply_overlay_to_components(out)
    _components_doc_cache[abs_path] = (*stamp, out)
    return out


def _serialize_battery(spec: dict) -> dict:
    """Persist split charge/discharge limits (2.7.j); drop legacy single max."""
    bat_type = str(spec.get("type") or "house").strip().lower() or "house"
    out: dict = {
        "id": spec["id"],
        "label": spec["label"],
        "type": bat_type,
        "battery_capacity_kwh": spec["battery_capacity_kwh"],
        "battery_max_charge_power_kw": float(spec["battery_max_charge_power_kw"]),
        "battery_max_discharge_power_kw": float(spec["battery_max_discharge_power_kw"]),
        "battery_efficiency": spec["battery_efficiency"],
        "battery_min_soc": spec["battery_min_soc"],
        "battery_max_soc": spec["battery_max_soc"],
        "threshold_power": spec["threshold_power"],
        "limits_from_live": bool(spec.get("limits_from_live", False)),
        "control": str(spec.get("control") or "full"),
    }
    if bat_type == "house" and spec.get("regulates_on") is not None:
        out["regulates_on"] = str(spec["regulates_on"]).strip().lower()
    inv_id = str(spec.get("inverter_id") or "").strip()
    if inv_id:
        out["inverter_id"] = inv_id
    if bat_type == "powerstation":
        _add_powerstation_fields(spec, out)
    _add_battery_optional_fields(spec, out)
    _add_battery_id_lock_fields(spec, out)
    return out


def _powerstation_attached_ids(spec: dict) -> list[str]:
    """``attached_consumer_ids``; the legacy singular ``attached_consumer_id`` when empty."""
    attached_ids = [
        str(cid).strip()
        for cid in (spec.get("attached_consumer_ids") or [])
        if str(cid or "").strip()
    ]
    if attached_ids:
        return attached_ids
    singular = str(spec.get("attached_consumer_id") or "").strip()
    return [singular] if singular else []


def _add_powerstation_fields(spec: dict, out: dict) -> None:
    out["backing"] = str(spec.get("backing") or "virtual").strip().lower()
    out["role"] = str(spec.get("role") or "single_use").strip().lower()
    attached_ids = _powerstation_attached_ids(spec)
    out["attached_consumer_ids"] = attached_ids
    out["attached_consumer_id"] = attached_ids[0] if attached_ids else ""


def _add_battery_optional_fields(spec: dict, out: dict) -> None:
    """Standby, idle drain, EHAL bindings and wear, each only when set."""
    standby = float(spec.get("standby_power_kw", 0.0) or 0.0)
    if standby > 0.0:
        out["standby_power_kw"] = standby
    if "idle_drain_kw" in spec:
        out["idle_drain_kw"] = float(spec["idle_drain_kw"])
    bindings = spec.get("ehal_bindings")
    if isinstance(bindings, dict) and bindings:
        out["ehal_bindings"] = {
            str(k): str(v).strip()
            for k, v in bindings.items()
            if str(k or "").strip()
        }
    wear = spec.get("battery_wear")
    if wear is not None:
        out["battery_wear"] = wear


def _add_battery_id_lock_fields(spec: dict, out: dict) -> None:
    if "id_locked" in spec:
        out["id_locked"] = bool(spec.get("id_locked"))
    provisional = str(spec.get("id_provisional_label") or "").strip()
    if provisional and not out.get("id_locked", True):
        out["id_provisional_label"] = provisional


def _serialize_pv_system(spec: dict) -> dict:
    out = {
        "id": spec["id"],
        "label": spec["label"],
        "kwp": spec["pv_kwp"],
        "pv_tilt": spec["pv_tilt"],
        "pv_azimuth": spec["pv_azimuth"],
        "dc_loss_fraction": spec["dc_loss_fraction"],
        "inverter_id": str(spec.get("inverter_id") or "").strip(),
    }
    bindings = spec.get("ehal_bindings")
    if isinstance(bindings, dict) and bindings:
        out["ehal_bindings"] = {
            str(k): str(v).strip()
            for k, v in bindings.items()
            if str(k or "").strip()
        }
    if "id_locked" in spec:
        out["id_locked"] = bool(spec.get("id_locked"))
    provisional = str(spec.get("id_provisional_label") or "").strip()
    if provisional and not out.get("id_locked", True):
        out["id_provisional_label"] = provisional
    return out


def _serialize_inverter(spec: dict) -> dict:
    out: dict = {
        "id": spec["id"],
        "label": spec["label"],
        "type": spec["type"],
        "ac_connection": spec["ac_connection"],
        "control": str(spec.get("control") or "full"),
        "efficiency": float(spec["efficiency"]),
    }
    for field in (
        "max_ac_power_kw",
        "max_pv_input_kw",
        "max_ac_charge_kw",
        "owned_by",
        "regulates_on",
    ):
        if field in spec and spec[field] is not None and spec[field] != "":
            out[field] = spec[field]
    bindings = spec.get("ehal_bindings")
    if isinstance(bindings, dict) and bindings:
        out["ehal_bindings"] = {
            str(k): str(v).strip()
            for k, v in bindings.items()
            if str(k or "").strip()
        }
    if "id_locked" in spec:
        out["id_locked"] = bool(spec.get("id_locked"))
    provisional = str(spec.get("id_provisional_label") or "").strip()
    if provisional and not out.get("id_locked", True):
        out["id_provisional_label"] = provisional
    return out


def save_components_document(path: str, doc: dict) -> None:
    from runtime_store.data_model import stamp_data_model

    try:
        from runtime_store.shadow.mode import is_shadow_config_readonly

        if is_shadow_config_readonly():
            from runtime_store.shadow.errors import ConfigReadOnlyError

            raise ConfigReadOnlyError(
                f"Shadow mode: refusing write to components.json ({path})"
            )
    except ImportError:
        pass

    _reject_dropping_heating_systems(path, doc)
    _reject_dropping_wallboxes(path, doc)
    normalized = normalize_components_document(doc)
    serializable = {
        "inverters": [_serialize_inverter(item) for item in normalized["inverters"]],
        "batteries": [_serialize_battery(item) for item in normalized["batteries"]],
        "pv_systems": [_serialize_pv_system(item) for item in normalized["pv_systems"]],
    }
    if normalized[HEATING_SYSTEMS_KEY]:
        serializable[HEATING_SYSTEMS_KEY] = [
            serialize_heating_system(item) for item in normalized[HEATING_SYSTEMS_KEY]
        ]
    if normalized[WALLBOXES_KEY]:
        serializable[WALLBOXES_KEY] = [
            serialize_wallbox(item) for item in normalized[WALLBOXES_KEY]
        ]
    stamp_data_model(serializable)
    target = os.path.abspath(path)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(serializable, handle, indent=4, ensure_ascii=False)
        handle.write("\n")
    from settings.json_io import replace_with_retry

    replace_with_retry(tmp, target)
    clear_components_doc_cache()


def _reject_dropping_wallboxes(path: str, doc: dict) -> None:
    """A writer that never loaded the wallboxes must not wipe them (no silent data loss)."""
    if WALLBOXES_KEY in doc or not os.path.isfile(path):
        return
    if _read_json(path).get(WALLBOXES_KEY):
        raise ValueError(
            "components.json: Speichern ohne wallboxes würde die Wallboxen löschen — "
            "Dokument über load_components_document laden und ändern."
        )


def _reject_dropping_heating_systems(path: str, doc: dict) -> None:
    """A writer that never loaded the catalog must not wipe it (no silent data loss)."""
    if HEATING_SYSTEMS_KEY in doc or not os.path.isfile(path):
        return
    on_disk = _read_json(path).get(HEATING_SYSTEMS_KEY)
    if on_disk:
        raise ValueError(
            "components.json: Speichern ohne heating_systems würde den Heizsystem-Katalog "
            "löschen — Dokument über load_components_document laden und ändern."
        )
