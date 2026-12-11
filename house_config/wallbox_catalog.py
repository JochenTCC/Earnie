"""Wallbox catalog and EV current fields: keys, normalization and storage shape (multi-EV M1).

Constants of ``components.wallboxes[]`` and of the EV ↔ wallbox model (D1–D3), the
normalization of a wallbox, its assignment on the EV and the EV's own phases and current
range. The pair view and the save routing build on it in :mod:`house_config.wallboxes`,
which re-exports every public name here.
"""
from __future__ import annotations

import math
import os
from typing import Any

from ehal.qualified_ids import EVCS_KINDS, NS_EVCS, field_kind


WALLBOXES_KEY = "wallboxes"
WALLBOX_ASSIGNMENT_KEY = "wallbox_assignment"
ASSIGNMENT_FIXED = "fixed"
ASSIGNMENT_DYNAMIC = "dynamic"

# Wallbox policy for a car Earnie has not identified (D6, M3).
UNKNOWN_VEHICLE_KEY = "unknown_vehicle"
UNKNOWN_VEHICLE_OFF = "off"
UNKNOWN_VEHICLE_PV_ONLY = "pv_only"
UNKNOWN_VEHICLE_IMMEDIATE = "immediate"
UNKNOWN_VEHICLE_POLICIES = (UNKNOWN_VEHICLE_OFF, UNKNOWN_VEHICLE_PV_ONLY, UNKNOWN_VEHICLE_IMMEDIATE)

# EV consumer fields of the current model (D2).
EV_PHASES_KEY = "phases"
EV_MIN_CURRENT_KEY = "min_current_a"
EV_MAX_CURRENT_KEY = "max_current_a"

# Fields of the pre-dm6 EV consumer; a pack that still has them must be migrated.
LEGACY_EV_POWER_KEYS = ("nominal_power_kw", "min_power_kw")
LEGACY_SCHEDULE_CONVERSION_KEYS = ("nominal_power_voltage_v", "nominal_power_phases")

# Resolved view keys (runtime only, never stored on the EV).
VIEW_SCHEDULE_VOLTAGE = "nominal_power_voltage_v"
VIEW_SCHEDULE_PHASES = "nominal_power_phases"
VIEW_WALLBOX_KEY = "wallbox"
# Dynamic EV view: the wallboxes it may use (normalized), runtime only.
VIEW_DYNAMIC_KEY = "dynamic_wallboxes"
# Charger Kennung of the view (``evcs.<charger_id>.*``): the wallbox of the pair (M4: fixed
# pairs too; migrated packs have wallbox Kennung = EV Kennung).
VIEW_CHARGER_ID_KEY = "charger_id"
# Live view of a dynamic EV that is not assigned (multi-EV M4, D8): the wallboxes it may use
# that are free at the start of the horizon. The MILP plans these EVs as one pool per slot.
VIEW_POOL_KEY = "pool_wallbox_ids"

_MIGRATE_HINT = (
    "Konfiguration migrieren (Streamlit-Seite „Konfigurations-Migration“ oder "
    "python -m scripts.migrate_config --config-dir <config>)"
)


def is_charger_binding_key(key: str) -> bool:
    """Binding key of a charger field: bare ``<kind>`` or ``evcs.<Kennung>.<kind>``."""
    name = str(key or "").strip()
    if field_kind(name) not in EVCS_KINDS:
        return False
    return "." not in name or name.startswith(f"{NS_EVCS}.")


def _positive_float(raw: Any, *, label: str, field: str, allow_zero: bool = False) -> float:
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"{label}: {field} fehlt.")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label}: {field} muss eine Zahl sein (ist {raw!r}).") from None
    if not math.isfinite(value) or value < 0.0 or (not value and not allow_zero):
        raise ValueError(
            f"{label}: {field} muss {'>= 0' if allow_zero else '> 0'} sein (ist {raw!r})."
        )
    return value


def _phases(raw: Any, *, label: str) -> int:
    if isinstance(raw, bool) or raw not in (1, 2, 3, 1.0, 2.0, 3.0):
        raise ValueError(f"{label}: phases muss 1, 2 oder 3 sein (ist {raw!r}).")
    return int(raw)


def _current_range(raw: dict, *, label: str) -> tuple[float, float]:
    low = _positive_float(raw.get(EV_MIN_CURRENT_KEY), label=label, field=EV_MIN_CURRENT_KEY,
                          allow_zero=True)
    high = _positive_float(raw.get(EV_MAX_CURRENT_KEY), label=label, field=EV_MAX_CURRENT_KEY)
    if low > high:
        raise ValueError(
            f"{label}: {EV_MIN_CURRENT_KEY} ({low}) darf nicht größer als "
            f"{EV_MAX_CURRENT_KEY} ({high}) sein."
        )
    return low, high


def normalize_wallbox(raw: Any, *, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"wallboxes[{index}] muss ein Objekt sein.")
    wallbox_id = str(raw.get("id") or "").strip()
    if not wallbox_id:
        raise ValueError(f"wallboxes[{index}]: id fehlt.")
    label = f"wallboxes '{wallbox_id}'"
    low, high = _current_range(raw, label=label)
    bindings = raw.get("ehal_bindings") or {}
    if not isinstance(bindings, dict):
        raise ValueError(f"{label}: ehal_bindings muss ein Objekt sein.")
    foreign = sorted(k for k in bindings if not is_charger_binding_key(k))
    if foreign:
        raise ValueError(
            f"{label}: ehal_bindings enthält Felder, die nicht zur Wallbox gehören: {foreign}."
        )
    _refuse_two_keys_of_one_kind(bindings, label=label)
    out = {
        "id": wallbox_id,
        "label": str(raw.get("label") or wallbox_id).strip() or wallbox_id,
        "voltage_v": _positive_float(raw.get("voltage_v"), label=label, field="voltage_v"),
        "phases": _phases(raw.get("phases"), label=label),
        EV_MIN_CURRENT_KEY: low,
        EV_MAX_CURRENT_KEY: high,
        "ehal_bindings": {str(k).strip(): str(v or "").strip() for k, v in bindings.items()},
    }
    if raw.get(UNKNOWN_VEHICLE_KEY) is not None:
        out[UNKNOWN_VEHICLE_KEY] = _unknown_vehicle_policy(raw, out, label=label)
    return out


def _refuse_two_keys_of_one_kind(bindings: dict, *, label: str) -> None:
    """One binding key per charger kind: ``set_evcs_max_current`` next to
    ``evcs.<Wallbox>.set_evcs_max_current`` left it to dict order which one the readers
    took (review 2026-11-28 house_config A1). The migration merges them."""
    by_kind: dict[str, list[str]] = {}
    for key in bindings:
        by_kind.setdefault(field_kind(str(key).strip()), []).append(str(key))
    doubled = {kind: keys for kind, keys in by_kind.items() if len(keys) > 1}
    if doubled:
        detail = "; ".join(f"{kind}: {', '.join(keys)}" for kind, keys in sorted(doubled.items()))
        raise ValueError(
            f"{label}: ein Wallbox-Signal ist unter zwei Schlüsseln eingetragen ({detail}). "
            f"{_MIGRATE_HINT}."
        )


def _unknown_vehicle_policy(raw: dict, wallbox: dict[str, Any], *, label: str) -> str:
    policy = str(raw.get(UNKNOWN_VEHICLE_KEY) or "").strip()
    if policy not in UNKNOWN_VEHICLE_POLICIES:
        raise ValueError(
            f"{label}: {UNKNOWN_VEHICLE_KEY} muss {', '.join(UNKNOWN_VEHICLE_POLICIES)} sein "
            f"(ist {policy!r})."
        )
    if policy == UNKNOWN_VEHICLE_PV_ONLY and not wallbox_binding_key(wallbox, "set_evcs_mode"):
        raise ValueError(
            f"{label}: {UNKNOWN_VEHICLE_KEY} 'pv_only' braucht ein Binding set_evcs_mode an "
            "der Wallbox (PV-Modus des Herstellers)."
        )
    return policy


def wallbox_binding_key(wallbox: dict[str, Any], kind: str) -> str:
    """The wallbox's binding key of ``kind`` (bare or qualified), or ``""``."""
    for key in wallbox.get("ehal_bindings") or {}:
        if field_kind(key) == kind:
            return str(key)
    return ""


def normalize_wallboxes(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("wallboxes muss ein Array sein.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        spec = normalize_wallbox(item, index=index)
        if spec["id"] in seen:
            raise ValueError(f"wallboxes: doppelte id '{spec['id']}'.")
        seen.add(spec["id"])
        out.append(spec)
    return out


def serialize_wallbox(spec: dict[str, Any]) -> dict[str, Any]:
    out = {
        "id": spec["id"],
        "label": spec["label"],
        "voltage_v": float(spec["voltage_v"]),
        "phases": int(spec["phases"]),
        EV_MIN_CURRENT_KEY: float(spec[EV_MIN_CURRENT_KEY]),
        EV_MAX_CURRENT_KEY: float(spec[EV_MAX_CURRENT_KEY]),
        "ehal_bindings": dict(spec.get("ehal_bindings") or {}),
    }
    if spec.get(UNKNOWN_VEHICLE_KEY):
        out[UNKNOWN_VEHICLE_KEY] = str(spec[UNKNOWN_VEHICLE_KEY])
    return out


def wallboxes_by_id(components: dict | None) -> dict[str, dict[str, Any]]:
    """Catalog id → normalized wallbox from a ``components.json`` document."""
    if not isinstance(components, dict):
        return {}
    return {w["id"]: w for w in normalize_wallboxes(components.get(WALLBOXES_KEY))}


def load_wallboxes_for_house(house_profiles_path: str) -> dict[str, dict[str, Any]]:
    """Wallboxes from ``components.json`` in the same config directory as the house file."""
    from house_config.components_store import load_components_document
    from house_config.heating_systems import components_path_for_house

    path = components_path_for_house(house_profiles_path)
    if not os.path.isfile(path):
        return {}
    return wallboxes_by_id(load_components_document(path))


def normalize_wallbox_assignment(raw: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{label}: {WALLBOX_ASSIGNMENT_KEY} fehlt — {_MIGRATE_HINT}.")
    mode = str(raw.get("mode") or "").strip()
    if mode == ASSIGNMENT_FIXED:
        wallbox_id = str(raw.get("wallbox_id") or "").strip()
        if not wallbox_id:
            raise ValueError(f"{label}: {WALLBOX_ASSIGNMENT_KEY}.wallbox_id fehlt.")
        return {"mode": ASSIGNMENT_FIXED, "wallbox_id": wallbox_id}
    if mode == ASSIGNMENT_DYNAMIC:
        raw_ids = raw.get("wallbox_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError(
                f"{label}: {WALLBOX_ASSIGNMENT_KEY}.wallbox_ids muss mindestens eine Wallbox "
                "nennen."
            )
        ids = [str(i or "").strip() for i in raw_ids]
        if any(not i for i in ids) or len(set(ids)) != len(ids):
            raise ValueError(
                f"{label}: {WALLBOX_ASSIGNMENT_KEY}.wallbox_ids enthält leere oder doppelte "
                f"Einträge ({raw_ids!r})."
            )
        return {"mode": ASSIGNMENT_DYNAMIC, "wallbox_ids": ids}
    raise ValueError(
        f"{label}: {WALLBOX_ASSIGNMENT_KEY}.mode muss 'fixed' oder 'dynamic' sein (ist {mode!r})."
    )


def reject_legacy_ev_fields(raw: dict, *, label: str) -> None:
    """A pre-dm6 EV consumer (kW limits, conversion fields, charger bindings) fails loud."""
    legacy = [k for k in LEGACY_EV_POWER_KEYS if k in raw]
    sched = raw.get("charging_schedule")
    if isinstance(sched, dict):
        legacy += [f"charging_schedule.{k}" for k in LEGACY_SCHEDULE_CONVERSION_KEYS if k in sched]
        lox = sched.get("loxone")
        if isinstance(lox, dict):
            legacy += [
                f"charging_schedule.loxone.{k}"
                for k in LEGACY_SCHEDULE_CONVERSION_KEYS
                if k in lox
            ]
    bindings = raw.get("ehal_bindings")
    if isinstance(bindings, dict):
        legacy += [f"ehal_bindings.{k}" for k in bindings if is_charger_binding_key(k)]
    if legacy:
        raise ValueError(
            f"{label}: Felder aus Datenmodell 5 ({', '.join(sorted(legacy))}) gehören jetzt "
            f"an die Wallbox — {_MIGRATE_HINT}."
        )


def normalize_ev_current_fields(raw: dict, *, label: str) -> dict[str, Any]:
    low, high = _current_range(raw, label=label)
    return {
        EV_PHASES_KEY: _phases(raw.get(EV_PHASES_KEY), label=label),
        EV_MIN_CURRENT_KEY: low,
        EV_MAX_CURRENT_KEY: high,
        WALLBOX_ASSIGNMENT_KEY: normalize_wallbox_assignment(
            raw.get(WALLBOX_ASSIGNMENT_KEY), label=label
        ),
    }
