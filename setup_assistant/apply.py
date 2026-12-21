"""Write a confirmed proposal through the existing stores (design § 6, § 8).

All or nothing: every document is built and checked in memory first; then the files are
written, and when one write fails the files written before are restored. The assistant only
replaces objects it created itself (``created`` in ``setup_assistant.json``); an Ist-Szenario
that already points to other objects is an error, not overwritten.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from typing import Any

from house_config.components_store import (
    load_components_document,
    normalize_components_document,
    save_components_document,
)
from house_config.id_slug import slug_id
from house_config.label_uniqueness import assert_unique_label, assert_unique_labels_in_list
from house_config.own_grid_fee import OWN_AREA, persist_own_grid_fee, stored_own_grid_fee
from house_config.profiles_store import save_house_profiles_document
from house_config.required_signal_activation import (
    activate_required_in_components,
    activate_required_in_house,
)
from house_config.scenario_resolution import get_live_scenario_id
from house_config.tariffs_store import USER_EXPORT_CENT_KEY, USER_IMPORT_CENT_KEY
from runtime_store.ehal_setup import active_ehal_backend
from runtime_store.persist_paths import user_grid_fees_path_for
from settings.json_io import read_json_dict, write_json_dict
from setup_assistant.answers import save_answers_document
from setup_assistant.proposal import Proposal

LIVE_SCENARIO_LABEL = "Live"
_COMPONENT_KINDS: tuple[tuple[str, str, str], ...] = (
    # (proposal attribute, components.json list, created key)
    ("inverter", "inverters", "inverter_id"),
    ("battery", "batteries", "battery_id"),
    ("pv_systems", "pv_systems", "pv_system_id"),
    ("wallbox", "wallboxes", "wallbox_id"),
    ("heating_system", "heating_systems", "heating_system_id"),
    ("pv_planned", "pv_systems", "pv_planned_id"),
    ("battery_planned", "batteries", "battery_planned_id"),
)
_SCENARIO_REF_KEYS: dict[str, str] = {
    "battery_id": "battery_ids",
    "battery_planned_id": "battery_ids",
    "pv_system_id": "pv_system_ids",
    "pv_planned_id": "pv_system_ids",
}


# PV can have several fields: the first id is stored under the created key, the rest here.
_MORE_IDS_KEYS: dict[str, str] = {
    "pv_system_id": "more_pv_system_ids",
    "pv_planned_id": "more_pv_planned_ids",
}


def component_ids(created: dict, created_key: str) -> list[str]:
    """All ids of one kind the assistant owns, in order."""
    first = created.get(created_key)
    more = created.get(_MORE_IDS_KEYS.get(created_key, "")) or []
    return [*([first] if first else []), *more]


def _store_component_ids(created: dict, created_key: str, ids: list[str]) -> None:
    if ids:
        created[created_key] = ids[0]
    if ids[1:]:
        created[_MORE_IDS_KEYS[created_key]] = ids[1:]


class ApplyError(ValueError):
    """The proposal cannot be written; the message is German and names what to do."""


@dataclass(frozen=True)
class ApplyPaths:
    config_json: str
    house_profiles: str
    components: str
    scenarios: str
    answers: str
    grid_fees: str


def default_paths() -> ApplyPaths:
    from runtime_store.persist_paths import (
        resolve_backtesting_scenarios_json_path,
        resolve_components_json_path,
        resolve_config_json_path,
        resolve_grid_fees_json_path,
        resolve_house_profiles_json_path,
        resolve_setup_assistant_json_path,
    )

    return ApplyPaths(
        config_json=resolve_config_json_path(),
        house_profiles=resolve_house_profiles_json_path(),
        components=resolve_components_json_path(),
        scenarios=resolve_backtesting_scenarios_json_path(),
        answers=resolve_setup_assistant_json_path(),
        grid_fees=resolve_grid_fees_json_path(),
    )


def _read(path: str, default: dict) -> dict:
    return read_json_dict(path) if os.path.isfile(path) else copy.deepcopy(default)


def _profile_list(doc: dict) -> list[dict]:
    profiles = doc.get("profiles") or []
    if isinstance(profiles, dict):
        return [{**p, "id": pid} for pid, p in profiles.items() if isinstance(p, dict)]
    return [p for p in profiles if isinstance(p, dict)]


def _own_id(previous: str | None, label: str, existing: set[str]) -> str:
    """The assistant's earlier id while its object still exists, else a new free id."""
    if previous and previous in existing:
        return previous
    return slug_id(label, existing=existing)


def _live_entry(scenarios: list[dict], live_id: str) -> dict | None:
    return next((s for s in scenarios if str(s.get("id", "")).strip() == live_id), None)


def _check_live_refs(settings: dict, created: dict[str, str]) -> None:
    """The Ist-Szenario may only point to nothing or to the assistant's own objects."""
    foreign: list[str] = []
    profile_id = str(settings.get("house_profile_id") or "").strip()
    if profile_id and profile_id != created.get("house_profile_id"):
        foreign.append(f"Hausprofil '{profile_id}'")
    for key, created_key, label in (
        ("battery_ids", "battery_id", "Batterie"),
        ("pv_system_ids", "pv_system_id", "PV-Feld"),
    ):
        for item in settings.get(key) or []:
            if str(item).strip() and str(item).strip() not in component_ids(created, created_key):
                foreign.append(f"{label} '{item}'")
    if foreign:
        raise ApplyError(
            "Das Ist-Szenario verwendet schon " + ", ".join(foreign) + ", die nicht vom "
            "Einrichtungsassistenten stammen. Der Assistent überschreibt sie nicht; ändern Sie "
            "das Ist-Szenario im Szenarienkonfigurator."
        )


def _place_components(
    proposal: Proposal,
    components: dict,
    created: dict[str, str],
    new_created: dict[str, str],
    id_map: dict[str, str],
) -> dict:
    """Components with the assistant's objects placed; ``id_map``: proposal id → written id."""
    out = {key: list(value) if isinstance(value, list) else value for key, value in components.items()}
    own_ids: set[str] = set()
    for attr, list_key, created_key in _COMPONENT_KINDS:
        value = getattr(proposal, attr)
        specs = list(value) if isinstance(value, tuple) else [value] if value is not None else []
        previous = component_ids(created, created_key)
        # The answer changed to „nein“ or a PV field was removed: the assistant's own object goes.
        gone = set(previous[len(specs) :])
        items = [dict(item) for item in out.get(list_key) or [] if item.get("id") not in gone]
        placed: list[str] = []
        for index, spec in enumerate(specs):
            existing = {str(item.get("id")) for item in items}
            own = _own_id(
                previous[index] if index < len(previous) else None, spec["label"], existing
            )
            id_map[spec["id"]] = own
            placed.append(own)
            items = _with_placed(items, spec, own)
        out[list_key] = items
        own_ids.update(placed)
        _store_component_ids(new_created, created_key, placed)
    _link_own_inverter(out, new_created.get("inverter_id"), own_ids)
    return out


def _with_placed(items: list[dict], spec: dict, own: str) -> list[dict]:
    """``items`` with ``spec`` stored under ``own`` (replacing the entry with that id)."""
    assert_unique_label(spec["label"], [item for item in items if item.get("id") != own])
    placed = {**spec, "id": own}
    index = next((i for i, item in enumerate(items) if item.get("id") == own), None)
    if index is None:
        return [*items, placed]
    return [placed if i == index else item for i, item in enumerate(items)]


def _link_own_inverter(components: dict, inverter_id: str | None, own_ids: set[str]) -> None:
    """The assistant's batteries and PV arrays hang on the assistant's inverter."""
    if not inverter_id:
        return
    for list_key in ("batteries", "pv_systems"):
        for item in components.get(list_key) or []:
            if item.get("id") in own_ids:
                item["inverter_id"] = inverter_id


def _referenced_elsewhere(
    scenarios: list[dict], skip_ids: set[str], removed: list[tuple[str, str]]
) -> list[str]:
    """Labels of foreign scenarios that still use a component the assistant removes."""
    hits: list[str] = []
    for scenario in scenarios:
        if str(scenario.get("id", "")).strip() in skip_ids:
            continue
        settings = scenario.get("settings") or {}
        for key, item_id in removed:
            if item_id in (settings.get(_SCENARIO_REF_KEYS[key]) or []):
                hits.append(f"{scenario.get('label') or scenario.get('id')}")
    return hits


def _mapped_settings(settings: dict, id_map: dict[str, str]) -> dict:
    out = dict(settings)
    for key in ("battery_ids", "pv_system_ids"):
        if key in out:
            out[key] = [id_map.get(item, item) for item in out[key]]
    return out


def _place_scenarios(
    scenarios: list[dict],
    proposal: Proposal,
    *,
    live_id: str,
    previous_ids: list[str],
    id_map: dict[str, str],
    new_created: dict,
) -> list[dict]:
    """Replace the assistant's comparison scenarios; foreign scenarios stay untouched."""
    kept = [s for s in scenarios if str(s.get("id")) not in previous_ids]
    taken = {str(s.get("id")) for s in kept} | {live_id}
    own_ids: list[str] = []
    placed: list[dict] = []
    for entry in proposal.scenarios:
        wanted = str(entry["id"])
        own = wanted if wanted not in taken else slug_id(entry["label"], existing=taken)
        taken.add(own)
        assert_unique_label(entry["label"], [*kept, *placed])
        settings = _mapped_settings(entry["settings"], id_map)
        settings["house_profile_id"] = new_created["house_profile_id"]
        placed.append({"id": own, "label": entry["label"], "settings": settings})
        own_ids.append(own)
    if own_ids:
        new_created["scenario_ids"] = own_ids
    return [*kept, *placed]


def _live_settings(current: dict, proposal: Proposal, ids: dict[str, str]) -> dict:
    settings = dict(current)
    for key in (USER_IMPORT_CENT_KEY, USER_EXPORT_CENT_KEY):
        settings.pop(key, None)
    settings.update(proposal.live_settings)
    settings["house_profile_id"] = ids["house_profile_id"]
    settings["battery_ids"] = [ids["battery_id"]] if "battery_id" in ids else []
    settings["pv_system_ids"] = component_ids(ids, "pv_system_id")
    settings.pop("battery_id", None)
    return settings


# Profile fields the assistant owns; on re-apply everything else (heating, CSVs, consumers the
# user added in the forms …) stays as the forms left it.
_ASSISTANT_PROFILE_KEYS: tuple[str, ...] = (
    "label",
    "annual_kwh",
    "persons",
    "land",
    "latitude",
    "longitude",
    "region",
    "timezone_name",
    "netznutzung",
)


def _merged_profile(
    proposed: dict,
    existing: dict | None,
    *,
    profile_id: str,
    previous_consumer_ids: list[str],
    new_created: dict,
) -> dict:
    """The profile to write: new, or the existing own profile with the assistant's fields."""
    assistant_consumers = [dict(c) for c in proposed.get("consumers") or []]
    if existing is None:
        profile = {**proposed, "id": profile_id}
        kept: list[dict] = []
    else:
        profile = dict(existing)
        for key in _ASSISTANT_PROFILE_KEYS:
            if key in proposed:
                profile[key] = proposed[key]
            else:
                profile.pop(key, None)
        kept = [
            c for c in existing.get("consumers") or [] if c.get("id") not in previous_consumer_ids
        ]
        _merge_heating(profile, proposed, existing, kept)
    taken = {str(c.get("id")) for c in kept}
    own_ids: list[str] = []
    for consumer in assistant_consumers:
        consumer["id"] = slug_id(consumer["label"], existing=taken)
        taken.add(consumer["id"])
        own_ids.append(consumer["id"])
    try:
        assert_unique_labels_in_list([*kept, *assistant_consumers])
    except ValueError as exc:
        raise ApplyError(
            f"{exc} Im Hausprofil gibt es schon einen Verbraucher mit diesem Namen; benennen Sie "
            "ihn im Hauskonfigurator um oder wählen Sie das Gerät hier ab."
        ) from exc
    profile["consumers"] = [*kept, *assistant_consumers]
    if own_ids:
        new_created["consumer_ids"] = own_ids
    return profile


def _merge_heating(profile: dict, proposed: dict, existing: dict, kept: list[dict]) -> None:
    """Heating switch and building fields on a re-apply.

    With a heating answer the assistant sets the switch and its building fields (other
    ``thermal`` fields from the forms stay); a heating consumer from the forms next to it is an
    error. With „nicht betrachten“ the forms' heating stays as it is; only when no heating
    consumer is left does the switch go off.
    """
    foreign_heating = [c for c in kept if c.get("type") == "thermal_annual"]
    if "thermal" in proposed:
        if foreign_heating:
            raise ApplyError(
                f"Im Hausprofil gibt es schon die Heizung „{foreign_heating[0].get('label')}“ "
                "aus dem Hauskonfigurator. Wählen Sie im Schritt Heizung „nicht betrachten“ "
                "oder entfernen Sie sie im Hauskonfigurator."
            )
        profile["heating_enabled"] = True
        profile["thermal"] = {**(existing.get("thermal") or {}), **proposed["thermal"]}
    elif not foreign_heating:
        profile["heating_enabled"] = False


def _check_profiles(path: str, doc: dict, components: dict, profile_id: str) -> None:
    """The profiles as the save will normalize them, against the components about to be
    written (a new wallbox is not on disk yet); Σ consumers must leave the base load."""
    from house_config.baseload import ensure_baseload_not_over_allocated
    from house_config.heating_systems import assert_reference_systems_unshared
    from house_config.heating_systems import heating_systems_by_id
    from house_config.profiles_store import normalize_house_profiles_document
    from house_config.wallbox_catalog import wallboxes_by_id

    del path  # the catalogs come from the components about to be written, not from disk
    normalized = normalize_house_profiles_document(
        copy.deepcopy(doc),
        heating_systems=heating_systems_by_id(components),
        wallboxes=wallboxes_by_id(components),
    )
    assert_reference_systems_unshared(normalized)
    ensure_baseload_not_over_allocated(normalized["profiles"][profile_id])


def _assign_own_components(profile: dict, new_created: dict) -> dict:
    """The assistant's EV charges at its wallbox and its heating uses its heating system
    (ids as written)."""
    wallbox_id = new_created.get("wallbox_id")
    heating_system_id = new_created.get("heating_system_id")
    consumers = []
    for consumer in profile.get("consumers") or []:
        if consumer.get("type") == "ev" and wallbox_id is not None:
            consumer = {
                **consumer,
                "wallbox_assignment": {"mode": "fixed", "wallbox_id": wallbox_id},
            }
        if consumer.get("type") == "thermal_annual" and heating_system_id is not None:
            consumer = {**consumer, "heating_system_id": heating_system_id}
        consumers.append(consumer)
    return {**profile, "consumers": consumers}


def _snapshot(paths: list[str]) -> dict[str, bytes | None]:
    snap: dict[str, bytes | None] = {}
    for path in paths:
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                snap[path] = handle.read()
        else:
            snap[path] = None
    return snap


def _restore(snapshot: dict[str, bytes | None]) -> None:
    for path, data in snapshot.items():
        if data is None:
            if os.path.isfile(path):
                os.remove(path)
            continue
        with open(path, "wb") as handle:
            handle.write(data)


@dataclass(frozen=True)
class ApplyPlan:
    """Everything ``apply_proposal`` would write, built and checked in memory (no write)."""

    proposal: Proposal
    old_profiles: list[dict]
    old_components: dict
    old_scenarios: list[dict]
    profiles_doc: dict
    components: dict
    scenarios_doc: dict
    profile: dict
    live_id: str
    own_grid: bool
    new_created: dict


def _refuse_removal_in_use(
    scenarios: list[dict], skip_ids: set[str], created: dict, new_created: dict
) -> None:
    """``ApplyError`` when a foreign scenario still uses a component the assistant removes."""
    removed = [
        (key, item_id)
        for key in _SCENARIO_REF_KEYS
        for item_id in component_ids(created, key)[len(component_ids(new_created, key)) :]
    ]
    users = _referenced_elsewhere(scenarios, skip_ids, removed)
    if users:
        raise ApplyError(
            "Die vom Assistenten angelegte Batterie bzw. PV-Anlage wird noch in den Szenarien "
            + ", ".join(users)
            + " verwendet. Entfernen Sie sie dort zuerst im Szenarienkonfigurator."
        )


def _with_profile(profiles_doc: dict, profiles: list[dict], profile: dict, index: int | None) -> dict:
    new_profiles = list(profiles)
    if index is None:
        new_profiles.append(profile)
    else:
        new_profiles[index] = profile
    out = {k: v for k, v in profiles_doc.items() if k != "profiles"}
    out["profiles"] = new_profiles
    return out


def _with_live_settings(
    scenarios: list[dict], live: dict | None, live_id: str, settings: dict
) -> list[dict]:
    if live is None:
        return [*scenarios, {"id": live_id, "label": LIVE_SCENARIO_LABEL, "settings": settings}]
    updated = {**live, "settings": settings}
    return [updated if s.get("id") == live.get("id") else s for s in scenarios]


def _check_documents(
    paths: ApplyPaths, profiles_doc: dict, components: dict, profile_id: str
) -> None:
    """Validate what would be written (``ApplyError`` otherwise; nothing is written yet)."""
    from opendata.http import ApiUnreachableError

    try:
        normalize_components_document(copy.deepcopy(components))
        _check_profiles(paths.house_profiles, profiles_doc, components, profile_id)
    except ValueError as exc:
        raise ApplyError(f"Vorschlag ist ungültig, nichts gespeichert: {exc}") from exc
    except ApiUnreachableError as exc:
        # The heating's electricity per year needs the weather at the place (Open-Meteo).
        raise ApplyError(
            "Die Wetterdaten für die Heizung sind gerade nicht erreichbar, nichts gespeichert. "
            f"Versuchen Sie es später noch einmal ({exc})."
        ) from exc


def plan_apply(proposal: Proposal, *, created: dict, paths: ApplyPaths) -> ApplyPlan:
    """Build and check the documents for ``proposal`` (``ApplyError`` when it cannot be written)."""
    if proposal.conflicts:
        raise ApplyError(" ".join(proposal.conflicts))
    profiles_doc = _read(paths.house_profiles, {"profiles": []})
    profiles = _profile_list(profiles_doc)
    components = load_components_document(paths.components)
    scenarios_doc = _read(paths.scenarios, {"scenarios": []})
    scenarios = [dict(s) for s in scenarios_doc.get("scenarios") or [] if isinstance(s, dict)]
    old_scenarios = copy.deepcopy(scenarios)
    config_doc = _read(paths.config_json, {})
    live_id = get_live_scenario_id(config_doc)
    live = _live_entry(scenarios, live_id)
    _check_live_refs((live or {}).get("settings") or {}, created)

    new_created: dict = {}
    profile_ids = {str(p.get("id")) for p in profiles}
    profile_id = _own_id(created.get("house_profile_id"), proposal.profile["label"], profile_ids)
    new_created["house_profile_id"] = profile_id
    others = [p for p in profiles if p.get("id") != profile_id]
    id_map: dict[str, str] = {}
    try:
        assert_unique_label(proposal.profile["label"], others)
        new_components = _place_components(proposal, components, created, new_created, id_map)
    except ValueError as exc:
        raise ApplyError(str(exc)) from exc
    previous_scenarios = list(created.get("scenario_ids") or [])
    _refuse_removal_in_use(scenarios, {live_id, *previous_scenarios}, created, new_created)
    index = next((i for i, p in enumerate(profiles) if p.get("id") == profile_id), None)
    profile = _merged_profile(
        _assign_own_components(proposal.profile, new_created),
        profiles[index] if index is not None else None,
        profile_id=profile_id,
        previous_consumer_ids=list(created.get("consumer_ids") or []),
        new_created=new_created,
    )
    own_grid = profile["netznutzung"].get("area_id") == OWN_AREA
    if own_grid:
        profile["netznutzung"] = stored_own_grid_fee(profile["netznutzung"], profile_id=profile_id)
    # Required signal keys (empty = not bound yet), as every save of the forms writes them:
    # without them the configuration counts as not migrated and the app stops at the migration page.
    new_components = activate_required_in_components(
        new_components, backend=active_ehal_backend(config_doc)
    )
    new_profiles_doc = activate_required_in_house(
        _with_profile(profiles_doc, profiles, profile, index)
    )
    settings = _live_settings((live or {}).get("settings") or {}, proposal, new_created)
    scenarios = _with_live_settings(scenarios, live, live_id, settings)
    try:
        scenarios = _place_scenarios(
            scenarios,
            proposal,
            live_id=live_id,
            previous_ids=previous_scenarios,
            id_map=id_map,
            new_created=new_created,
        )
    except ValueError as exc:
        raise ApplyError(str(exc)) from exc
    new_scenarios_doc = {**scenarios_doc, "scenarios": scenarios}
    _check_documents(paths, new_profiles_doc, new_components, profile_id)
    return ApplyPlan(
        proposal=proposal,
        old_profiles=profiles,
        old_components=components,
        old_scenarios=old_scenarios,
        profiles_doc=new_profiles_doc,
        components=new_components,
        scenarios_doc=new_scenarios_doc,
        profile=profile,
        live_id=live_id,
        own_grid=own_grid,
        new_created=new_created,
    )


def apply_proposal(
    proposal: Proposal,
    *,
    answers: dict,
    created: dict,
    paths: ApplyPaths,
) -> dict:
    """Write ``proposal``; returns the ids the assistant now owns (stored as ``created``)."""
    plan = plan_apply(proposal, created=created, paths=paths)
    profile = plan.profile
    user_grid_fees = user_grid_fees_path_for(paths.grid_fees)
    snapshot = _snapshot(
        [paths.components, paths.house_profiles, paths.scenarios, paths.answers, user_grid_fees]
    )
    try:
        if plan.own_grid:
            persist_own_grid_fee(
                proposal.profile["netznutzung"],
                profile_id=profile["id"],
                profile_label=profile["label"],
                land=profile.get("land"),
                grid_fees_path=paths.grid_fees,
            )
        save_components_document(paths.components, plan.components)
        save_house_profiles_document(paths.house_profiles, plan.profiles_doc)
        write_json_dict(paths.scenarios, plan.scenarios_doc)
        save_answers_document(paths.answers, answers, plan.new_created)
    except Exception as exc:
        _restore(snapshot)
        _clear_store_caches()
        raise ApplyError(f"Speichern fehlgeschlagen, nichts geändert: {exc}") from exc
    return plan.new_created


def _clear_store_caches() -> None:
    from house_config.components_store import clear_components_doc_cache
    from house_config.profiles_store import clear_house_profiles_doc_cache

    clear_components_doc_cache()
    clear_house_profiles_doc_cache()

