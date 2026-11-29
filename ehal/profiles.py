"""Load and validate device-role, hardware-profile, and Loxone recipe templates (2.4.g).

No network I/O. Does not change Live wire schemas (telemetry/setpoint/capabilities).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema

from ehal.heat_fields import HEAT_FIELD_LABELS_DE
from ehal.validate import EhalValidationError

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ROLES_DIR = _REPO_ROOT / "share" / "ehal" / "roles"
_ROLES_SCHEMA = _REPO_ROOT / "share" / "ehal" / "device_roles.schema.json"
_HW_DIR = _REPO_ROOT / "share" / "hardware_profiles"
_HW_SCHEMA = _HW_DIR / "hardware_profile.schema.json"
_HW_EXAMPLES = _HW_DIR / "examples"
_RECIPES_DIR = _REPO_ROOT / "share" / "loxone" / "recipes"
_RECIPE_SCHEMA = _RECIPES_DIR / "recipe.schema.json"

# M1 EHAL field surface (telemetry + setpoint + capabilities; schema_version 4 / §C).
M1_EHAL_FIELDS: frozenset[str] = frozenset(
    {
        "sens_grid_power_active",
        "sens_pv_production_active",
        "sens_ess_soc",
        "sens_ess_power",
        "sens_ess_energy_charge",
        "sens_ess_energy_discharge",
        "sens_evcs_active_power",
        "sens_power_consumers",
        "sens_evcs_connected",
        "sens_evcs_soc_act",
        "sens_ev_connected",
        "sens_ev_charge_power",
        "sens_evcs_bat_capacity",
        "get_evcs_nominal_current",
        "get_evcs_ready_by_time",
        "get_evcs_limit_soc",
        "get_evcs_soc_min_immediate",
        "get_grid_export_power_limit",
        "get_ess_soc_min",
        "get_ess_soc_max",
        "get_ess_max_charge_power",
        "get_ess_max_discharge_power",
        "set_ess_active_power",
        "set_ess_charge_power_limit",
        "set_ess_discharge_power_limit",
        "set_ess_mode",
        "set_ess_source_select",
        "set_ess_target_soc",
        "set_ess_min_soc",
        "set_evcs_max_current",
        "set_evcs_mode",
        "set_grid_export_power_limit",
        "sens_inv_power_ac",
        "sens_inv_power_pv",
        "get_inv_max_ac_power",
        "get_inv_max_pv_power",
        "set_inv_ac_power_limit",
        "supports_ess_write",
        "supports_evcs_current",
        "supports_ess_source_select",
        "supports_inv_power_limit",
    }
)

# HITL display labels (German) for M1 mapping fields — single source for UI.
_FIELD_LABELS_DE: dict[str, str] = {
    "sens_grid_power_active": "Netzleistung (W, +Bezug)",
    "sens_pv_production_active": "PV-String Leistung (W, optional)",
    "sens_ess_soc": "Batterie-SoC (%)",
    "sens_ess_power": "Batterieleistung (W, +Entladung)",
    "sens_ess_energy_charge": "Batterie-Ladeenergie (kWh, kumulativ)",
    "sens_ess_energy_discharge": "Batterie-Entladeenergie (kWh, kumulativ)",
    "sens_evcs_active_power": "Wallbox-Leistung (W)",
    "sens_power_consumers": "Hauslast (W)",
    "sens_pv_energy": "PV-Energiezähler (kWh, total_increasing)",
    "sens_grid_energy_import": "Netz-Bezug Energie (kWh)",
    "sens_grid_energy_export": "Netz-Einspeisung Energie (kWh)",
    "sens_energy_total": "Verbraucher-Energiezähler (kWh)",
    "sens_evcs_connected": "EV angeschlossen",
    "sens_evcs_soc_act": "EV Ist-SOC (%)",
    "sens_ev_connected": "Auto meldet angesteckt",
    "sens_ev_charge_power": "Auto-Ladeleistung (W)",
    "sens_evcs_bat_capacity": "EV Batteriekapazität (kWh)",
    "get_evcs_nominal_current": "EV Nennstrom (A)",
    "get_evcs_ready_by_time": "EV FertigUm",
    "get_evcs_limit_soc": "EV Ladeziel-SOC (%)",
    "get_evcs_soc_min_immediate": "EV SOC-Min Sofort (%)",
    "get_grid_export_power_limit": "Netz Einspeisegrenze inbound (W)",
    "get_ess_soc_min": "Batterie SOC-Min / Entladeabschaltung (%)",
    "get_ess_soc_max": "Batterie SOC-Max / Ladeabschaltung (%)",
    "get_ess_max_charge_power": "Batterie Max. Ladeleistung inbound (W)",
    "get_ess_max_discharge_power": "Batterie Max. Entladeleistung inbound (W)",
    "set_ess_active_power": "Setpoint ESS-Sollleistung (W, +Entladung)",
    "set_ess_charge_power_limit": "Setpoint Ladegrenze (W)",
    "set_ess_discharge_power_limit": "Setpoint Entladegrenze (W)",
    "set_ess_mode": "Setpoint ESS-Modus / Steuerbefehl (Hinweis)",
    "set_ess_source_select": "Setpoint Quellenwahl (0=Netz / 1=Batterie-Insel)",
    "set_ess_target_soc": "Setpoint Ziel-SoC (%)",
    "set_ess_min_soc": "Setpoint Min-SoC / Entladeschluss (%)",
    "set_evcs_max_current": "Setpoint Wallbox-Sollstrom (A)",
    "set_evcs_mode": "Setpoint Wallbox-Modus (off|pv|now)",
    "set_grid_export_power_limit": "Setpoint Einspeisegrenze (W; ≥ 0, frei = PV + Entladeleistung)",
    "sens_inv_power_ac": "Wechselrichter AC-Leistung (W, +Einspeisung ins Haus)",
    "sens_inv_power_pv": "Wechselrichter PV-Eingangsleistung (W)",
    "get_inv_max_ac_power": "Wechselrichter Max. AC-Leistung inbound (W)",
    "get_inv_max_pv_power": "Wechselrichter Max. PV-Eingang inbound (W)",
    "set_inv_ac_power_limit": "Setpoint WR AC-Limit (W; ≥ 0)",
    "supports_inv_power_limit": "WR-Limit schreiben möglich",
    "flex.power_name": "Flex Leistung / Zustand",
    "flex.enable_name": "Flex Freigabe",
    "flex.sens_power_act": "Flex Leistung / Zustand",
    "flex.sens_consumer_active": "Gerät läuft (Binär)",
    "flex.set_enable": "Flex Freigabe",
    "get_filter_remaining_hours": "Filter Sollstunden (h)",
    "sens_filter_active": "Filter läuft (Binär)",
    "get_filter_native_start_hour": "Native Filter-Startstunde",
    "get_filter_native_duration_hours": "Native Filter-Dauer (h)",
    "sens_temperature_outside": "Außentemperatur (°C)",
    "sens_absent_mode": "Abwesend / Urlaub (0/1)",
    "sens_temperature_water": "Pool Ist-Temperatur (°C)",
    "get_temperature_water_setpoint": "Pool Soll-Temperatur (°C)",
    "get_temperature_tolerance_c": "Temperatur-Toleranz (°C)",
    "sens_heating_active": "Heizung aktiv",
    **HEAT_FIELD_LABELS_DE,
}

# Field → device role_id for HITL grouping (M1 plant roles only).
_FIELD_ROLE: dict[str, str] = {
    "sens_grid_power_active": "grid",
    "sens_power_consumers": "grid",
    "sens_grid_energy_import": "grid",
    "sens_grid_energy_export": "grid",
    "get_grid_export_power_limit": "grid",
    "set_grid_export_power_limit": "grid",
    "sens_pv_production_active": "pv",
    "sens_pv_energy": "pv",
    "sens_ess_soc": "ess",
    "sens_ess_power": "ess",
    "sens_ess_energy_charge": "ess",
    "sens_ess_energy_discharge": "ess",
    "get_ess_soc_min": "ess",
    "get_ess_soc_max": "ess",
    "get_ess_max_charge_power": "ess",
    "get_ess_max_discharge_power": "ess",
    "set_ess_active_power": "ess",
    "set_ess_charge_power_limit": "ess",
    "set_ess_discharge_power_limit": "ess",
    "set_ess_mode": "ess",
    "set_ess_source_select": "ess",
    "set_ess_target_soc": "ess",
    "set_ess_min_soc": "ess",
    "sens_inv_power_ac": "inverter",
    "sens_inv_power_pv": "inverter",
    "get_inv_max_ac_power": "inverter",
    "get_inv_max_pv_power": "inverter",
    "set_inv_ac_power_limit": "inverter",
    "supports_inv_power_limit": "inverter",
    "sens_evcs_active_power": "evcs",
    "set_evcs_max_current": "evcs",
    "set_evcs_mode": "evcs",
}

_ROLE_ORDER = ("grid", "pv", "ess", "inverter", "evcs", "consumer", "heatpump")


def roles_dir() -> Path:
    return _ROLES_DIR


def hardware_profiles_dir() -> Path:
    return _HW_DIR


def recipes_dir() -> Path:
    return _RECIPES_DIR


@lru_cache(maxsize=8)
def _load_schema(path_str: str) -> dict[str, Any]:
    path = Path(path_str)
    with path.open(encoding="utf-8") as handle:
        doc = json.load(handle)
    if not isinstance(doc, dict):
        raise ValueError(f"Schema must be an object: {path}")
    return doc


def _read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        doc = json.load(handle)
    if not isinstance(doc, dict):
        raise EhalValidationError(f"Profile document must be an object: {path}")
    return doc


def _validate_against(schema_path: Path, document: dict[str, Any], kind: str) -> dict[str, Any]:
    schema = _load_schema(str(schema_path))
    try:
        jsonschema.validate(instance=document, schema=schema)
    except jsonschema.ValidationError as exc:
        raise EhalValidationError(
            f"{kind} failed schema validation: {exc.message}"
        ) from exc
    return document


def list_device_roles() -> list[str]:
    """Return role_id values for JSON files in share/ehal/roles/."""
    if not _ROLES_DIR.is_dir():
        return []
    ids = sorted(p.stem for p in _ROLES_DIR.glob("*.json"))
    return [rid for rid in _ROLE_ORDER if rid in ids] + [
        rid for rid in ids if rid not in _ROLE_ORDER
    ]


def load_device_role(role_id: str) -> dict[str, Any]:
    """Load and validate one device-role template."""
    path = _ROLES_DIR / f"{role_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Device role not found: {path}")
    doc = _validate_against(_ROLES_SCHEMA, _read_json(path), f"device role {role_id!r}")
    if doc.get("role_id") != role_id:
        raise EhalValidationError(
            f"Device role file {path.name} has role_id={doc.get('role_id')!r}, expected {role_id!r}"
        )
    return doc


def list_hardware_profiles() -> list[str]:
    """Return stem names of outline/example JSON under share/hardware_profiles/examples/."""
    if not _HW_EXAMPLES.is_dir():
        return []
    return sorted(p.stem for p in _HW_EXAMPLES.glob("*.json"))


def load_hardware_profile(stem: str) -> dict[str, Any]:
    """Load and validate one hardware-profile outline by file stem."""
    path = _HW_EXAMPLES / f"{stem}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Hardware profile not found: {path}")
    return _validate_against(
        _HW_SCHEMA, _read_json(path), f"hardware profile {stem!r}"
    )


def list_loxone_recipes() -> list[str]:
    """Return role_id values for Loxone recipe JSON (excludes recipe.schema.json)."""
    if not _RECIPES_DIR.is_dir():
        return []
    ids = sorted(
        p.stem
        for p in _RECIPES_DIR.glob("*.json")
        if p.name != "recipe.schema.json"
    )
    return [rid for rid in _ROLE_ORDER if rid in ids] + [
        rid for rid in ids if rid not in _ROLE_ORDER
    ]


def load_loxone_recipe(role_id: str) -> dict[str, Any]:
    """Load and validate one Loxone Merker recipe."""
    path = _RECIPES_DIR / f"{role_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Loxone recipe not found: {path}")
    doc = _validate_against(_RECIPE_SCHEMA, _read_json(path), f"loxone recipe {role_id!r}")
    if doc.get("role_id") != role_id:
        raise EhalValidationError(
            f"Loxone recipe file {path.name} has role_id={doc.get('role_id')!r}, expected {role_id!r}"
        )
    return doc


def role_field_labels() -> dict[str, str]:
    """German HITL labels for EHAL mapping fields (and Loxone extras)."""
    return dict(_FIELD_LABELS_DE)


def field_role_id(field: str) -> str | None:
    """Return device role_id for an M1 mapping field, or None."""
    from ehal.ess_fields import ess_field_kind
    from ehal.inverter_fields import inv_field_kind
    from ehal.pv_fields import pv_field_kind

    name = str(field or "").strip()
    role = _FIELD_ROLE.get(name)
    if role:
        return role
    kind = ess_field_kind(name) or inv_field_kind(name) or pv_field_kind(name)
    return _FIELD_ROLE.get(kind) if kind else None


def role_group_label(role_id: str) -> str:
    """Short German section caption for HITL grouping."""
    try:
        return str(load_device_role(role_id).get("label") or role_id)
    except (OSError, EhalValidationError, FileNotFoundError):
        return role_id


def m1_fields_for_role(role_id: str) -> list[str]:
    """M1 EHAL field names listed on a role template (excludes kind=stub)."""
    role = load_device_role(role_id)
    out: list[str] = []
    for item in role.get("ehal_fields") or []:
        if not isinstance(item, dict):
            continue
        if item.get("kind") == "stub":
            continue
        field = str(item.get("field") or "")
        if field in M1_EHAL_FIELDS:
            out.append(field)
    return out


def group_fields_by_role(fields: tuple[str, ...] | list[str]) -> list[tuple[str, list[str]]]:
    """Order fields into (role_id, fields) groups for HITL sections.

    Unknown fields are collected under role_id ``other``.
    entity-scoped ``ess.{slug}.*`` / ``inv.{slug}.*`` / ``pv.{slug}.*`` group under
    ``ess`` / ``inverter`` / ``pv``.
    """
    role_ids = ("grid", "pv", "ess", "inverter", "evcs")
    buckets: dict[str, list[str]] = {rid: [] for rid in role_ids}
    other: list[str] = []
    for field in fields:
        role = field_role_id(field)
        if role and role in buckets:
            buckets[role].append(field)
        else:
            other.append(field)
    groups: list[tuple[str, list[str]]] = []
    for role_id in role_ids:
        if buckets[role_id]:
            groups.append((role_id, buckets[role_id]))
    if other:
        groups.append(("other", other))
    return groups
