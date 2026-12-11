"""What a re-apply would change against the current configuration (design § 6).

The user may have edited the assistant's objects in the forms since the last „Übernehmen“. Before
writing again, the page lists per object what would be new, changed or removed; objects the
assistant did not create never appear, because ``apply`` does not touch them.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from setup_assistant.apply import _ASSISTANT_PROFILE_KEYS, _COMPONENT_KINDS, ApplyPlan

NEW = "neu"
CHANGED = "geändert"
REMOVED = "entfernt"

_KIND_LABELS: dict[str, str] = {
    "inverter_id": "Wechselrichter",
    "battery_id": "Batterie",
    "pv_system_id": "PV-Feld",
    "wallbox_id": "Wallbox",
    "heating_system_id": "Heizsystem",
    "pv_planned_id": "PV-Feld (geplant)",
    "battery_planned_id": "Batterie (geplant)",
}


@dataclass(frozen=True)
class Change:
    kind: str
    label: str
    action: str
    details: tuple[str, ...] = ()


def _text(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _field_changes(old: dict, new: dict, keys: list[str] | None = None) -> tuple[str, ...]:
    names = keys if keys is not None else sorted(set(old) | set(new))
    return tuple(
        f"{key}: {_text(old.get(key))} → {_text(new.get(key))}"
        for key in names
        if old.get(key) != new.get(key)
    )


def _by_id(items: list[dict]) -> dict[str, dict]:
    return {str(item.get("id")): item for item in items if isinstance(item, dict)}


def _profile_changes(plan: ApplyPlan, created: dict) -> list[Change]:
    profile_id = plan.new_created["house_profile_id"]
    old = _by_id(plan.old_profiles).get(profile_id)
    new = plan.profile
    if old is None:
        return [Change("Hausprofil", new["label"], NEW)]
    details = list(
        _field_changes(old, new, [*_ASSISTANT_PROFILE_KEYS, "heating_enabled", "thermal"])
    )
    own_old = set(created.get("consumer_ids") or [])
    old_consumers = {c["id"]: c for c in old.get("consumers") or [] if c.get("id") in own_old}
    new_consumers = {
        c["id"]: c
        for c in new.get("consumers") or []
        if c.get("id") in set(plan.new_created.get("consumer_ids") or [])
    }
    for cid, consumer in new_consumers.items():
        if cid not in old_consumers:
            details.append(f"Verbraucher {consumer['label']}: neu")
        elif old_consumers[cid] != consumer:
            fields = _field_changes(old_consumers[cid], consumer)
            details.append(f"Verbraucher {consumer['label']}: " + "; ".join(fields))
    for cid, consumer in old_consumers.items():
        if cid not in new_consumers:
            details.append(f"Verbraucher {consumer.get('label', cid)}: entfernt")
    if not details:
        return []
    return [Change("Hausprofil", new["label"], CHANGED, tuple(details))]


def _component_changes(plan: ApplyPlan, created: dict) -> list[Change]:
    changes: list[Change] = []
    for _attr, list_key, created_key in _COMPONENT_KINDS:
        kind = _KIND_LABELS[created_key]
        old_items = _by_id(plan.old_components.get(list_key) or [])
        new_items = _by_id(plan.components.get(list_key) or [])
        old_id, new_id = created.get(created_key), plan.new_created.get(created_key)
        if new_id is not None and new_id not in old_items:
            changes.append(Change(kind, new_items[new_id]["label"], NEW))
        elif new_id is not None:
            details = _field_changes(old_items[new_id], new_items[new_id])
            if details:
                changes.append(Change(kind, new_items[new_id]["label"], CHANGED, details))
        if old_id is not None and old_id != new_id and old_id in old_items:
            changes.append(Change(kind, old_items[old_id].get("label", old_id), REMOVED))
    return changes


def _scenario_changes(plan: ApplyPlan, created: dict) -> list[Change]:
    old = _by_id(plan.old_scenarios)
    new = _by_id(plan.scenarios_doc["scenarios"])
    changes: list[Change] = []
    live_old, live_new = old.get(plan.live_id), new[plan.live_id]
    if live_old is None:
        changes.append(Change("Ist-Szenario", live_new["label"], NEW))
    else:
        details = _field_changes(live_old.get("settings") or {}, live_new["settings"])
        if details:
            changes.append(Change("Ist-Szenario", live_new["label"], CHANGED, details))
    old_own = list(created.get("scenario_ids") or [])
    new_own = list(plan.new_created.get("scenario_ids") or [])
    for sid in new_own:
        if sid not in old_own or sid not in old:
            changes.append(Change("Vergleichsszenario", new[sid]["label"], NEW))
            continue
        details = _field_changes(
            {"label": old[sid].get("label"), **(old[sid].get("settings") or {})},
            {"label": new[sid]["label"], **new[sid]["settings"]},
        )
        if details:
            changes.append(Change("Vergleichsszenario", new[sid]["label"], CHANGED, details))
    for sid in old_own:
        if sid not in new_own and sid in old:
            changes.append(Change("Vergleichsszenario", old[sid].get("label", sid), REMOVED))
    return changes


def preview_changes(plan: ApplyPlan, created: dict) -> list[Change]:
    """Per own object: new, changed (with the fields) or removed; unchanged objects are left out."""
    return [
        *_profile_changes(plan, created),
        *_component_changes(plan, created),
        *_scenario_changes(plan, created),
    ]

