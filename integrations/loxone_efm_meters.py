"""Loxone Energieflussmonitor / Zähler → Hausprofil consumer proposals (2.4.l)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from house_config.id_slug import slug_id
from house_config.planning_flex_bridge import POOL_FILTER_ID

ROLE_GRID = "grid"
ROLE_PV = "pv"
ROLE_BATTERY = "battery"
ROLE_CONSUMER = "consumer"
ROLE_RESIDUAL = "residual"
ROLE_GROUP = "group"
ROLE_UNKNOWN = "unknown"

_PLANT_FIELDS = {
    ROLE_GRID: "sens_grid_power_active",
    ROLE_PV: "sens_pv_production_active",
    ROLE_BATTERY: "sens_ess_power",
}

_NODE_TO_ROLE = {
    "grid": ROLE_GRID,
    "production": ROLE_PV,
    "storage": ROLE_BATTERY,
    "load": ROLE_CONSUMER,
    "group": ROLE_GROUP,
}

# Leading meter Bezeichnung noise → strip for HK label / id defaults.
_ZAEHLER_PREFIX = re.compile(r"^(?:zaehler|zähler)[\s_\-]*", re.IGNORECASE)
# EFM Load titles often look like "Verbraucher 2: E-Auto" / "Verbraucher 8:smart".
_VERBRAUCHER_N_PREFIX = re.compile(r"^verbraucher\s*\d+\s*:\s*", re.IGNORECASE)
_SPLIT_NAME = re.compile(r"[/,|+]+")

# Same physical device under different Loxone names (Merker vs Zähler).
_MERGE_ALIASES: tuple[frozenset[str], ...] = (
    frozenset({"pool", "swimspa", "swim_spa", "pool_swimspa", "pool_swim_spa"}),
    frozenset({"e_auto", "eauto", "wallbox", "ev", "elektroauto", "smart"}),
    frozenset({"waermepumpe", "wp"}),
)

# Recipe / generic EV labels — lose to a concrete EFM Bezeichnung (e.g. "smart").
_GENERIC_EV_LABEL_SLUGS = frozenset(
    {"e_auto", "eauto", "wallbox", "ev", "elektroauto", "e-auto"}
)


class HeatingPowerRequiredError(ValueError):
    """The import would create a heat pump and nobody named its heating power."""


def heat_pump_stub_fields(label: str, heating_power_kw: float | None) -> dict[str, Any]:
    """Heat generation of an imported heat pump; its heating power comes from the user.

    Loxone does not know the heating power (kW thermal) and there is no default: without it
    the import stops (decided 2026-12-25).
    """
    if heating_power_kw is None:
        raise HeatingPowerRequiredError(
            f"Heizleistung (kW, thermisch) für die neue Wärmepumpe '{label}' fehlt — "
            "bitte vor dem Import eintragen."
        )
    return {
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "heating_power_kw": float(heating_power_kw),
        # SUSI P7: flow temperature of the COP curve; low-temperature radiators (house
        # default class 3), to be checked in the Hauskonfigurator like the other stub values.
        "heating_surface_w_per_m2": 70.0,
    }


@dataclass(frozen=True)
class EfmMeterCandidate:
    name: str
    uuid: str
    role: str
    node_type: str = ""
    details_type: str = ""
    power_address: str = ""
    csv_stem: str = ""
    plant_field: str = ""
    room: str = ""
    category: str = ""

    def as_dict(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}


@dataclass(frozen=True)
class ConsumerImportProposal:
    action: str  # create | match | skip_residual | skip_plant | skip_group
    name: str
    uuid: str
    consumer_id: str
    label: str
    power_address: str
    csv_stem: str
    matched_id: str = ""
    plant_field: str = ""

    def as_dict(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}


def meter_display_name(name: str) -> str:
    """Strip leading Zähler/Zaehler and EFM 'Verbraucher N:' for HK label/id."""
    text = str(name or "").strip()
    cleaned = _ZAEHLER_PREFIX.sub("", text).strip()
    cleaned = _VERBRAUCHER_N_PREFIX.sub("", cleaned).strip()
    return cleaned or text


def preferred_merge_label(existing_label: str, incoming_name: str) -> str:
    """Keep concrete device names over recipe defaults (E-Auto/Wallbox)."""
    existing = str(existing_label or "").strip()
    incoming = meter_display_name(incoming_name)
    if not existing:
        return incoming
    if not incoming:
        return existing
    ex_generic = slug_id(existing) in _GENERIC_EV_LABEL_SLUGS
    inc_generic = slug_id(incoming) in _GENERIC_EV_LABEL_SLUGS
    if ex_generic and not inc_generic:
        return incoming
    return existing


def csv_stem_from_name(name: str) -> str:
    return slug_id(meter_display_name(name) or "zaehler")


def identity_tokens(name: str) -> set[str]:
    """Casefold + slug tokens for duplicate matching (Merker ↔ Zähler)."""
    raw = str(name or "").strip()
    if not raw:
        return set()
    display = meter_display_name(raw)
    tokens = {raw.casefold(), display.casefold(), slug_id(display), slug_id(raw)}
    for part in _SPLIT_NAME.split(display):
        part = part.strip()
        if part:
            tokens.add(part.casefold())
            tokens.add(slug_id(part))
    return {t for t in tokens if t}


def tokens_match(left: set[str], right: set[str]) -> bool:
    if left & right:
        return True
    for aliases in _MERGE_ALIASES:
        if (left & aliases) and (right & aliases):
            return True
    return False


def _room_cat_maps(doc: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    rooms: dict[str, str] = {}
    cats: dict[str, str] = {}
    for uid, meta in (doc.get("rooms") or {}).items():
        if isinstance(meta, dict):
            rooms[str(uid)] = str(meta.get("name") or "")
    for uid, meta in (doc.get("cats") or {}).items():
        if isinstance(meta, dict):
            cats[str(uid)] = str(meta.get("name") or "")
    return rooms, cats


def _role_from_node_type(node_type: str) -> str:
    return _NODE_TO_ROLE.get(str(node_type or "").strip().lower(), ROLE_UNKNOWN)


def _role_from_meter_meta(name: str, details_type: str) -> str:
    low = str(name or "").casefold()
    dtype = str(details_type or "").strip().lower()
    # EFM "Rest" may appear as Load in nodes — never treat as a consumer.
    if low in {"rest", "restlast"} or low.endswith(" rest"):
        return ROLE_RESIDUAL
    if dtype == "storage" or "batter" in low:
        return ROLE_BATTERY
    # "Netzwerkschrank", "Netzteil Server" are devices, not the grid.
    grid_name = low.replace("netzwerk", "").replace("netzteil", "")
    if "netz" in grid_name or "grid" in low or dtype == "bidirectional":
        return ROLE_GRID
    if "pv" in low or "solar" in low or "produktion" in low or "erzeug" in low:
        return ROLE_PV
    return ROLE_CONSUMER


def _candidate_from_meter(
    *,
    name: str,
    uuid: str,
    role: str,
    node_type: str,
    details_type: str,
    room: str,
    category: str,
) -> EfmMeterCandidate:
    power = str(name or "").strip()
    plant = _PLANT_FIELDS.get(role, "")
    return EfmMeterCandidate(
        name=power,
        uuid=str(uuid or ""),
        role=role,
        node_type=str(node_type or ""),
        details_type=str(details_type or ""),
        power_address=power,
        csv_stem=csv_stem_from_name(power),
        plant_field=plant,
        room=room,
        category=category,
    )


def _resolve_node_role(
    *,
    node_type: str,
    name: str,
    details_type: str,
) -> str:
    role = _role_from_node_type(node_type)
    if role == ROLE_GROUP:
        return ROLE_GROUP
    meta_role = _role_from_meter_meta(name, details_type)
    if meta_role == ROLE_RESIDUAL:
        return ROLE_RESIDUAL
    if role == ROLE_UNKNOWN:
        return meta_role
    return role


def _walk_efm_nodes(
    nodes: list[Any],
    *,
    controls: dict[str, Any],
    rooms: dict[str, str],
    cats: dict[str, str],
    out: list[EfmMeterCandidate],
    seen: set[str],
) -> None:
    for node in nodes:
        if not isinstance(node, dict):
            continue
        children = node.get("nodes")
        if isinstance(children, list) and children:
            _walk_efm_nodes(
                children,
                controls=controls,
                rooms=rooms,
                cats=cats,
                out=out,
                seen=seen,
            )
        candidate = _efm_node_candidate(
            node, controls=controls, rooms=rooms, cats=cats, seen=seen
        )
        if candidate is not None:
            out.append(candidate)


def _meter_details_type(meta: dict[str, Any]) -> str:
    details = meta.get("details") if isinstance(meta.get("details"), dict) else {}
    return str(details.get("type") or "")


def _meter_room_category(
    meta: dict[str, Any], rooms: dict[str, str], cats: dict[str, str]
) -> tuple[str, str]:
    return (
        rooms.get(str(meta.get("room") or ""), ""),
        cats.get(str(meta.get("cat") or ""), ""),
    )


def _efm_node_meta(
    meta: Any, title: str, rooms: dict[str, str], cats: dict[str, str]
) -> tuple[str, str, str, str]:
    """``(name, details_type, room, category)`` of a node's control (title if none)."""
    if not isinstance(meta, dict):
        return title, "", "", ""
    name = str(meta.get("name") or title).strip() or title
    room, category = _meter_room_category(meta, rooms, cats)
    return name, _meter_details_type(meta), room, category


def _efm_node_candidate(
    node: dict[str, Any],
    *,
    controls: dict[str, Any],
    rooms: dict[str, str],
    cats: dict[str, str],
    seen: set[str],
) -> EfmMeterCandidate | None:
    """Candidate of one EFM node (not its children); ``None`` for groups / duplicates."""
    node_type = str(node.get("nodeType") or "")
    if _role_from_node_type(node_type) == ROLE_GROUP:
        return None
    title = str(node.get("title") or "").strip()
    ctrl_uuid = str(node.get("ctrlUuid") or "").strip()
    meta = controls.get(ctrl_uuid) if ctrl_uuid else None
    name, details_type, room, category = _efm_node_meta(meta, title, rooms, cats)
    role = _resolve_node_role(
        node_type=node_type, name=name, details_type=details_type
    )
    key = ctrl_uuid or name
    if not name or key in seen:
        return None
    seen.add(key)
    return _candidate_from_meter(
        name=name,
        uuid=ctrl_uuid,
        role=role,
        node_type=node_type,
        details_type=details_type,
        room=room,
        category=category,
    )


def _is_meter_control(meta: Any) -> bool:
    return isinstance(meta, dict) and str(meta.get("type") or "") == "Meter"


def _append_rest_subcontrols(
    efm: dict[str, Any],
    *,
    rooms: dict[str, str],
    cats: dict[str, str],
    out: list[EfmMeterCandidate],
    seen: set[str],
) -> None:
    sub = efm.get("subControls")
    if not isinstance(sub, dict):
        return
    for uid, meta in sub.items():
        if not _is_meter_control(meta):
            continue
        name = str(meta.get("name") or "").strip() or "Rest"
        if uid in seen or name in seen:
            continue
        seen.add(str(uid))
        room, category = _meter_room_category(meta, rooms, cats)
        out.append(
            _candidate_from_meter(
                name=name,
                uuid=str(uid),
                role=ROLE_RESIDUAL,
                node_type="Rest",
                details_type=_meter_details_type(meta),
                room=room,
                category=category,
            )
        )


def _append_orphan_meters(
    controls: dict[str, Any],
    *,
    rooms: dict[str, str],
    cats: dict[str, str],
    out: list[EfmMeterCandidate],
    seen: set[str],
) -> None:
    for uid, meta in controls.items():
        if not _is_meter_control(meta) or str(uid) in seen:
            continue
        name = str(meta.get("name") or "").strip()
        if not name or name in seen:
            continue
        details_type = _meter_details_type(meta)
        role = _role_from_meter_meta(name, details_type)
        seen.add(str(uid))
        room, category = _meter_room_category(meta, rooms, cats)
        out.append(
            _candidate_from_meter(
                name=name,
                uuid=str(uid),
                role=role,
                node_type="",
                details_type=details_type,
                room=room,
                category=category,
            )
        )


def extract_efm_meters(doc: dict[str, Any]) -> list[EfmMeterCandidate]:
    """Extract Zähler/EFM meter candidates from a LoxAPP3 document."""
    if not isinstance(doc, dict):
        return []
    controls = doc.get("controls")
    if not isinstance(controls, dict):
        return []
    rooms, cats = _room_cat_maps(doc)
    out: list[EfmMeterCandidate] = []
    seen: set[str] = set()
    for meta in controls.values():
        if not isinstance(meta, dict) or str(meta.get("type") or "") != "EFM":
            continue
        details = meta.get("details") if isinstance(meta.get("details"), dict) else {}
        nodes = details.get("nodes")
        if isinstance(nodes, list):
            _walk_efm_nodes(
                nodes,
                controls=controls,
                rooms=rooms,
                cats=cats,
                out=out,
                seen=seen,
            )
        _append_rest_subcontrols(
            meta, rooms=rooms, cats=cats, out=out, seen=seen
        )
    _append_orphan_meters(controls, rooms=rooms, cats=cats, out=out, seen=seen)
    out.sort(key=lambda row: row.name.casefold())
    return out


def _match_existing(name: str, consumers: list[dict]) -> dict | None:
    name_tokens = identity_tokens(name)
    if not name_tokens:
        return None
    for consumer in consumers:
        if not isinstance(consumer, dict):
            continue
        label = str(consumer.get("label") or "").strip()
        cid = str(consumer.get("id") or "").strip()
        cons_tokens = identity_tokens(label) | identity_tokens(cid)
        if tokens_match(name_tokens, cons_tokens):
            return consumer
    return None


def propose_consumer_imports(
    candidates: list[EfmMeterCandidate],
    existing_consumers: list[dict],
) -> list[ConsumerImportProposal]:
    """Build HITL proposals: create/match consumers; plant/residual/group skipped."""
    taken = {
        str(c.get("id") or "").strip()
        for c in existing_consumers
        if isinstance(c, dict) and str(c.get("id") or "").strip()
    }
    proposals: list[ConsumerImportProposal] = []
    # Grow with creates so later EFM meters in the same batch can merge.
    known: list[dict] = [
        dict(c) for c in existing_consumers if isinstance(c, dict)
    ]
    for cand in candidates:
        action = _proposal_action(cand.role)
        matched = None
        if action == "create":
            matched = _match_existing(cand.name, known) or _match_heating_consumer(
                cand.name, known
            )
        if matched is not None:
            action = "match"
            cid, label = _merge_matched_label(matched, cand.name)
        else:
            cid, label = _claim_new_consumer(
                cand.name, create=action == "create", taken=taken, known=known
            )
        proposals.append(
            ConsumerImportProposal(
                action=action,
                name=cand.name,
                uuid=cand.uuid,
                consumer_id=cid,
                label=label,
                power_address=cand.power_address,
                csv_stem=cand.csv_stem,
                matched_id=str(matched.get("id") or "") if matched else "",
                plant_field=cand.plant_field,
            )
        )
    return proposals


def _match_heating_consumer(name: str, known: list[dict]) -> dict | None:
    """The house's heating consumer for a heat-pump meter whose name fits no consumer.

    A house has at most one ``thermal_annual`` consumer, so the meter belongs to it whatever
    it is called (like the Merker signals, ``loxone_greenfield_import._find_merge_target``).
    """
    label = meter_display_name(name)
    if _efm_create_hk_type(label, slug_id(label)) != "thermal_annual":
        return None
    return next((c for c in known if str(c.get("type") or "") == "thermal_annual"), None)


def _proposal_action(role: str) -> str:
    """Initial HITL action of a meter role (``create`` may still become ``match``)."""
    if role == ROLE_RESIDUAL:
        return "skip_residual"
    if role in _PLANT_FIELDS:
        return "skip_plant"
    if role == ROLE_GROUP:
        return "skip_group"
    return "create"


def _merge_matched_label(matched: dict, name: str) -> tuple[str, str]:
    """``(consumer_id, label)`` of a match; updates the known consumer's label in place."""
    cid = str(matched.get("id") or "").strip()
    prior = str(matched.get("label") or cid).strip()
    label = preferred_merge_label(prior, name)
    if label != prior:
        matched["label"] = label
    return cid, label


def _claim_new_consumer(
    name: str, *, create: bool, taken: set[str], known: list[dict]
) -> tuple[str, str]:
    """``(consumer_id, label)``; a create reserves a fresh id and joins ``known``."""
    label = meter_display_name(name)
    # A meter named "Pool Filter" is a measured device: only the filter signals or the
    # choice in the form make a consumer the planned pool filter.
    cid = slug_id(label, existing=taken | {POOL_FILTER_ID}) if create else ""
    if cid:
        taken.add(cid)
        known.append({"id": cid, "label": label, "type": _efm_create_hk_type(label, cid)})
    return cid, label


def _bind_meter_power(
    consumer: dict,
    *,
    consumer_id: str,
    power: str,
    meter_meta: dict[str, Any] | None = None,
) -> None:
    """Attach Zähler power; prefer EFM address for sens_* power fields."""
    from ehal.flex_fields import (
        KIND_SENS_POWER_ACT,
        canonicalize_consumer_bindings,
        consumer_storage_field,
    )
    from integrations.loxone_meter_energy import (
        activate_consumer_energy_bindings,
        meter_has_energy_states,
    )

    bindings = (
        dict(consumer["ehal_bindings"])
        if isinstance(consumer.get("ehal_bindings"), dict)
        else {}
    )
    ctype = str(consumer.get("type") or "").strip()
    # Q8: activate fields; do not store Zähler Merker names in bindings.
    bindings[consumer_storage_field(consumer_id, ctype, KIND_SENS_POWER_ACT)] = ""
    if ctype == "ev":
        bindings["sens_evcs_active_power"] = ""
    consumer["ehal_bindings"] = canonicalize_consumer_bindings(
        bindings, consumer_id, ctype
    )
    _ = power
    if meter_has_energy_states(meter_meta) or power:
        # EFM Zähler name: assume Meter energy states exist (LoxAPP3 optional).
        # Consumers are mono only (sens_energy_total).
        activate_consumer_energy_bindings(consumer)


def _efm_create_hk_type(label: str, consumer_id: str) -> str:
    """Infer HK type for EFM-only creates (typed Earnie_* path wins when present)."""
    tokens = identity_tokens(label) | identity_tokens(consumer_id)
    # Heatpump alias set from _MERGE_ALIASES (not "smart" — that is EV/brand noise).
    if tokens_match(tokens, frozenset({"waermepumpe", "wp"})):
        return "thermal_annual"
    return "generic"


def _new_efm_consumer(
    *, consumer_id: str, label: str, heating_power_kw: float | None
) -> dict[str, Any]:
    from house_config.entity_id_lock import ID_LOCKED_KEY, ID_PROVISIONAL_LABEL_KEY

    label_s = str(label or "").strip() or consumer_id
    hk_type = _efm_create_hk_type(label_s, consumer_id)
    consumer: dict[str, Any] = {
        "id": consumer_id,
        "label": label_s,
        "type": hk_type,
        ID_LOCKED_KEY: False,
        ID_PROVISIONAL_LABEL_KEY: label_s,
        "nominal_power_kw": 1.0,
        "use_profile_csv": False,
    }
    if hk_type == "generic":
        consumer["earnie_role"] = "known"
    elif hk_type == "thermal_annual":
        # Building fields live at the house (see apply_consumer_imports).
        consumer.pop("nominal_power_kw")
        consumer.update(heat_pump_stub_fields(label_s, heating_power_kw))
    return consumer


def _consumer_import_target(row: Any) -> tuple[str, str, str] | None:
    """``(action, consumer_id, label)`` of one HITL selection, or ``None`` to skip it."""
    if not isinstance(row, dict):
        return None
    action = str(row.get("action") or "")
    if action not in {"create", "match"}:
        return None
    cid = str(row.get("consumer_id") or "").strip()
    label = meter_display_name(
        str(row.get("label") or row.get("name") or cid).strip()
    )
    if not cid or not label:
        return None
    return action, cid, label


def _imported_consumer(
    row: dict[str, Any],
    *,
    action: str,
    cid: str,
    label: str,
    by_id: dict[str, dict[str, Any]],
    profile: dict[str, Any],
    heating_power_kw: float | None,
) -> dict[str, Any]:
    """Matched consumer with merged label, or a new one (may enable heating on ``profile``)."""
    if action == "match" and cid in by_id:
        consumer = dict(by_id[cid])
        # Prefer concrete EFM Bezeichnung over recipe defaults (E-Auto/Wallbox).
        consumer["label"] = preferred_merge_label(
            str(consumer.get("label") or ""),
            str(row.get("name") or row.get("label") or label),
        )
        return consumer
    consumer = _new_efm_consumer(
        consumer_id=cid, label=label, heating_power_kw=heating_power_kw
    )
    if consumer["type"] == "thermal_annual":
        # A heat-pump meter: „Heizung betrachten“ on, building data to fill in.
        profile["heating_enabled"] = True
        profile.setdefault("thermal", {"living_area_m2": 0.0, "building_class": 3})
    return consumer


def apply_consumer_imports(
    house_doc: dict,
    *,
    profile_id: str,
    selected: list[dict[str, Any]],
    loxapp3_doc: dict[str, Any] | None = None,
    heating_power_kw: float | None = None,
) -> dict:
    """Create/update generic consumers from HITL selections; return new house doc.

    A new heat pump needs ``heating_power_kw`` (``HeatingPowerRequiredError`` without it).
    """
    from integrations.loxone_meter_energy import controls_by_name

    house = dict(house_doc)
    by_name = controls_by_name(loxapp3_doc) if isinstance(loxapp3_doc, dict) else {}
    profiles = house.get("profiles")
    if not isinstance(profiles, dict) or not profile_id:
        raise ValueError("house profiles must be a dict with a live profile_id")
    profile = dict(profiles.get(profile_id) or {})
    consumers = [dict(c) for c in (profile.get("consumers") or []) if isinstance(c, dict)]
    by_id = {str(c.get("id") or ""): c for c in consumers if str(c.get("id") or "")}
    for row in selected:
        target = _consumer_import_target(row)
        if target is None:
            continue
        action, cid, label = target
        bind_power = bool(row.get("bind_power", True))
        power = str(row.get("power_address") or "").strip()
        consumer = _imported_consumer(
            row,
            action=action,
            cid=cid,
            label=label,
            by_id=by_id,
            profile=profile,
            heating_power_kw=heating_power_kw,
        )
        if bind_power and power:
            _bind_meter_power(
                consumer,
                consumer_id=cid,
                power=power,
                meter_meta=by_name.get(power.casefold()),
            )
            # Do not invent enable / setpoint from Zähler.
        by_id[cid] = consumer
    profile["consumers"] = list(by_id.values())
    house["profiles"] = {**profiles, profile_id: profile}
    return house


def apply_plant_power_suggestions(
    house_doc: dict,
    *,
    selected: list[dict[str, Any]],
    loxapp3_doc: dict[str, Any] | None = None,
) -> dict:
    """Optionally set plant sens_* from grid/pv/battery Zähler names."""
    from integrations.loxone_meter_energy import controls_by_name

    house = dict(house_doc)
    plant = dict(house.get("plant") or {}) if isinstance(house.get("plant"), dict) else {}
    bindings = dict(plant.get("ehal_bindings") or {})
    if not isinstance(plant.get("ehal_bindings"), dict):
        bindings = {}
    by_name = controls_by_name(loxapp3_doc) if isinstance(loxapp3_doc, dict) else {}
    changed = False
    for row in selected:
        target = _plant_power_target(row)
        if target is None:
            continue
        field, power = target
        bindings[field] = ""
        changed = True
        bindings = _activate_plant_meter_energy(
            plant, bindings, field=field, meta=by_name.get(power.casefold())
        )
    if changed:
        plant["ehal_bindings"] = bindings
        house["plant"] = plant
    from house_config.required_signal_activation import activate_required_in_house

    return activate_required_in_house(house)


def _plant_power_target(row: Any) -> tuple[str, str] | None:
    """``(plant_field, power_address)`` of a selected ``skip_plant`` row, else ``None``."""
    if not isinstance(row, dict):
        return None
    if str(row.get("action") or "") != "skip_plant":
        return None
    if not bool(row.get("bind_plant", False)):
        return None
    field = str(row.get("plant_field") or "").strip()
    power = str(row.get("power_address") or "").strip()
    if not (field and power):
        return None
    return field, power


def _activate_plant_meter_energy(
    plant: dict,
    bindings: dict,
    *,
    field: str,
    meta: Any,
) -> dict:
    """Activate plant energy bindings for a meter with energy states; return the bindings."""
    from integrations.loxone_meter_energy import (
        activate_plant_energy_bindings,
        meter_has_energy_states,
        meter_is_bidirectional,
    )

    has_energy = meter_has_energy_states(meta) or field in (
        "sens_pv_production_active",
        "sens_grid_power_active",
    )
    if not has_energy:
        return bindings
    plant["ehal_bindings"] = bindings
    activate_plant_energy_bindings(
        plant,
        pv=field == "sens_pv_production_active",
        grid=field == "sens_grid_power_active",
        bidirectional=(
            meter_is_bidirectional(meta)
            if meter_has_energy_states(meta)
            else field == "sens_grid_power_active"
        ),
    )
    return dict(plant.get("ehal_bindings") or {})
