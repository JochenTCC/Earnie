"""Suggested heating-surface power of heat pump heating systems (SUSI P7).

The migration step ``dm6.heating_surface`` writes ``heating_surface_w_per_m2`` into every
heat pump entry of ``components.json heating_systems[]`` that lacks it. The value follows the
building class of the houses (design internal doc ``susi-p7-cop`` § 6): a house of class 1–2
usually has floor heating, class 3 low-temperature radiators, class 4 radiators of an old
building.

Which building class: the houses that use the entry as their reference system; an entry
used by no house as reference (a scenario variant) takes the houses of the file. Several
classes → the highest (the higher flow temperature, the lower COP: the plan does not
promise savings the plant cannot reach). No house at all → the house default class. The
manual todo names every entry with its value, so the user corrects it in the
Hauskonfigurator.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from house_config.heating_systems import (
    HEATING_SURFACE_KEY,
    HEATING_SURFACE_SUGGESTIONS_W_PER_M2,
    HEATING_SYSTEMS_KEY,
    reference_ids_by_profile,
)
from house_config.house_thermal import HOUSE_THERMAL_KEY
from house_config.profile_schema_defaults import house_thermal_default

SURFACE_BY_BUILDING_CLASS: dict[int, float] = {
    1: HEATING_SURFACE_SUGGESTIONS_W_PER_M2["fussbodenheizung"],
    2: HEATING_SURFACE_SUGGESTIONS_W_PER_M2["fussbodenheizung"],
    3: HEATING_SURFACE_SUGGESTIONS_W_PER_M2["niedertemperatur_heizkoerper"],
    4: HEATING_SURFACE_SUGGESTIONS_W_PER_M2["heizkoerper_bestand"],
}


@dataclass(frozen=True)
class SurfaceSuggestion:
    system_id: str
    w_per_m2: float
    building_class: int
    # "reference" (houses that use it), "all_houses" or "default" (no house in the file).
    basis: str


def _profiles(house_doc: Any) -> list[dict[str, Any]]:
    profiles = house_doc.get("profiles") if isinstance(house_doc, dict) else None
    items = list(profiles.values()) if isinstance(profiles, dict) else profiles
    return [p for p in items or [] if isinstance(p, dict)]


def _building_class(profile: dict[str, Any]) -> int:
    thermal = profile.get(HOUSE_THERMAL_KEY)
    raw = thermal.get("building_class") if isinstance(thermal, dict) else None
    value = house_thermal_default("building_class") if raw in (None, "") else raw
    return int(value)


def heat_pump_systems_missing_surface(components: dict[str, Any] | None) -> list[str]:
    """Ids of heat pump entries without ``heating_surface_w_per_m2`` (raw document)."""
    out: list[str] = []
    for entry in (components or {}).get(HEATING_SYSTEMS_KEY) or []:
        if not isinstance(entry, dict):
            continue
        source = entry.get("heat_source")
        if isinstance(source, dict) and source.get("type") == "heat_pump":
            if HEATING_SURFACE_KEY not in entry:
                out.append(str(entry.get("id") or ""))
    return out


def suggest_heating_surfaces(
    components: dict[str, Any] | None, house_doc: Any
) -> list[SurfaceSuggestion]:
    """One suggestion per heat pump entry that lacks the field."""
    missing = heat_pump_systems_missing_surface(components)
    if not missing:
        return []
    profiles = _profiles(house_doc)
    class_by_profile = {str(p.get("id") or ""): _building_class(p) for p in profiles}
    classes_by_system: dict[str, set[int]] = {}
    for profile_id, refs in reference_ids_by_profile(house_doc).items():
        for system_id in refs.values():
            classes_by_system.setdefault(system_id, set()).add(class_by_profile[profile_id])
    all_classes = set(class_by_profile.values())
    out: list[SurfaceSuggestion] = []
    for system_id in missing:
        if system_id in classes_by_system:
            building_class, basis = max(classes_by_system[system_id]), "reference"
        elif all_classes:
            building_class, basis = max(all_classes), "all_houses"
        else:
            building_class = int(house_thermal_default("building_class"))
            basis = "default"
        out.append(
            SurfaceSuggestion(
                system_id=system_id,
                w_per_m2=SURFACE_BY_BUILDING_CLASS[building_class],
                building_class=building_class,
                basis=basis,
            )
        )
    return out


def add_suggested_heating_surfaces(
    components: dict[str, Any], house_doc: Any
) -> tuple[dict[str, Any], list[SurfaceSuggestion]]:
    """Copy of ``components`` with the suggested value written into every entry that lacks it."""
    suggestions = suggest_heating_surfaces(components, house_doc)
    out = copy.deepcopy(components)
    by_id = {s.system_id: s for s in suggestions}
    for entry in out.get(HEATING_SYSTEMS_KEY) or []:
        if isinstance(entry, dict) and str(entry.get("id") or "") in by_id:
            entry[HEATING_SURFACE_KEY] = by_id[str(entry["id"])].w_per_m2
    return out, suggestions
