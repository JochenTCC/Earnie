"""Read/write signals for Loxone VO/VI pilots, derived from the saved bindings.

Shared by the VO/VI template generators and the EHAL-Com push inbox. Storage is
read as saved; qualified IDs come from ``ehal.qualified_ids``. Wire titles are
derived from the qualified ID (not the Merker name).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from ehal.qualified_ids import (
    field_kind,
    is_digital_id,
    qualified_battery_id,
    qualified_consumer_id,
    qualified_inverter_id,
    qualified_plant_id,
    qualified_pv_id,
)

HEARTBEAT_ID = "heartbeat_smarthome"
HEARTBEAT_TITLE = "Push_Earnie_Heartbeat"
HEARTBEAT_WRITE_ID = "heartbeat_earnie"
# HA → Earnie: pushed (value 1) while a setpoint automation could not apply a value.
HUB_WRITE_FAILED_ID = "hub_write_failed"
HEARTBEAT_READ_MEANING = "Link-Nachweis Smarthome → Earnie"
HEARTBEAT_WRITE_MEANING = "Lebenszeichen Earnie → Smarthome (Unix-Zeit)"
# Daemon HTTP control receipt (VO Earnie_Request_Optimize → POST, not telemetry).
REQUEST_OPTIMIZE_ID = "request_optimize"
REQUEST_OPTIMIZE_TITLE = "Earnie_Request_Optimize"
REQUEST_OPTIMIZE_MEANING = "Ad-hoc-Optimierung anfordern"

# Kinds excluded from VO / VI generation (empty = none).
SKIP_KINDS: frozenset[str] = frozenset()
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
_WRITE_ID_RE = re.compile(
    r"^(?:heartbeat_earnie|(?:[a-z0-9_]{1,64}\.){0,2}set_[a-z0-9_]{1,64})$"
)


@dataclass(frozen=True)
class Signal:
    group: str
    ehal_id: str
    old_name: str
    title: str
    digital: bool


def heartbeat_signal() -> Signal:
    """Constant non-zero signal that proves the Miniserver link is alive."""
    return Signal(
        group="Heartbeat",
        ehal_id=HEARTBEAT_ID,
        old_name="(Heartbeat)",
        title=HEARTBEAT_TITLE,
        digital=False,
    )


def heartbeat_write_signal() -> Signal:
    """VI heartbeat from ``status.json`` (``heartbeat_earnie`` Unix seconds)."""
    return Signal(
        group="Heartbeat",
        ehal_id=HEARTBEAT_WRITE_ID,
        old_name="(Heartbeat)",
        title=vi_title_from_qualified_id(HEARTBEAT_WRITE_ID),
        digital=False,
    )


def request_optimize_signal() -> Signal:
    """Loxone → Earnie wake for an out-of-band optimize (control receipt)."""
    return Signal(
        group="Status",
        ehal_id=REQUEST_OPTIMIZE_ID,
        old_name="(Request Optimize)",
        title=REQUEST_OPTIMIZE_TITLE,
        digital=True,
    )


def _is_read(field: str) -> bool:
    return field_kind(field).startswith(("sens_", "get_"))


def _is_write(field: str) -> bool:
    return field_kind(field).startswith("set_")


def _sanitize_id_text(ehal_id: str) -> str:
    text = str(ehal_id).strip().translate(_UMLAUTS).replace(".", "_")
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")


def title_from_qualified_id(ehal_id: str) -> str:
    """VO Cmd Title from the qualified EHAL ID (``Push_`` prefix for parallel push)."""
    text = _sanitize_id_text(ehal_id)
    return f"Push_{text}" if text else "Push_unbenannt"


def vi_title_from_qualified_id(ehal_id: str) -> str:
    """VI Cmd Title from the qualified EHAL ID (no ``Push_`` prefix)."""
    return _sanitize_id_text(ehal_id) or "unbenannt"


def is_valid_write_ehal_id(ehal_id: object) -> bool:
    """Accept bare or qualified ``set_*`` IDs and heartbeat write IDs."""
    return bool(_WRITE_ID_RE.match(str(ehal_id or "")))


def pilot_id(entity_kind: str, entity_id: str, field: str, consumer_type: str = "") -> str | None:
    """Qualified pilot ID for a binding key, or ``None`` if it is not pushed."""
    if field_kind(field) in SKIP_KINDS:
        return None
    if entity_kind == "battery":
        return qualified_battery_id(entity_id, field)
    if entity_kind == "inverter":
        return qualified_inverter_id(entity_id, field)
    if entity_kind == "pv_system":
        return qualified_pv_id(entity_id, field)
    if entity_kind == "consumer":
        return qualified_consumer_id(entity_id, consumer_type, field)
    if entity_kind == "plant":
        return qualified_plant_id(field)
    return field


def _group_for(entity_kind: str, entity_id: str) -> str:
    if entity_kind == "plant":
        return "Plant"
    if entity_kind == "battery":
        return f"Batterie_{entity_id}"
    if entity_kind == "inverter":
        return f"Wechselrichter_{entity_id}"
    if entity_kind == "pv_system":
        return f"PV_{entity_id}"
    if entity_id in ("pool_swimspa", "pool_filter"):
        return "Pool"
    if entity_id == "waermepumpe":
        return "Waermepumpe"
    if entity_id == "e_auto":
        return "EV"
    return "Verbraucher"


def _rod_entries(profile: dict) -> list[tuple[str, str, str, str, str]]:
    from house_config.heating_rod_bindings import rod_binding_entities

    return [
        ("consumer", rod["id"], rod["type"], str(field), str(name))
        for rod in rod_binding_entities(profile.get("consumers", []))
        for field, name in rod["ehal_bindings"].items()
    ]


def _name(name: object) -> str:
    """Bound hub address as text; an unset (``None``) address is empty."""
    return "" if name is None else str(name)


_Entry = tuple[str, str, str, str, str]


def _plant_entries(house: dict) -> list[_Entry]:
    bindings = (house.get("plant") or {}).get("ehal_bindings") or {}
    return [("plant", "plant", "", str(field), _name(name)) for field, name in bindings.items()]


def _consumer_entries(consumer: dict) -> list[_Entry]:
    cid = str(consumer.get("id") or "")
    ctype = str(consumer.get("type") or "")
    return [
        ("consumer", cid, ctype, str(field), _name(name))
        for field, name in (consumer.get("ehal_bindings") or {}).items()
    ]


def _profile_entries(house: dict) -> list[_Entry]:
    entries: list[_Entry] = []
    profiles = house.get("profiles") or {}
    for profile in profiles.values() if isinstance(profiles, dict) else profiles:
        for consumer in profile.get("consumers", []):
            entries.extend(_consumer_entries(consumer))
        entries.extend(_rod_entries(profile))
    return entries


def _charger_entries(house: dict, components: dict) -> list[_Entry]:
    # Wallboxes open to dynamic EVs: ``evcs.<Wallbox>.*`` (multi-EV M3).
    from house_config.wallboxes import dynamic_charger_consumers

    return [
        ("consumer", charger["id"], "ev", str(field), _name(name))
        for charger in dynamic_charger_consumers(house, components)
        for field, name in charger["ehal_bindings"].items()
    ]


def _component_entries(components: dict) -> list[_Entry]:
    entries: list[_Entry] = []
    for kind, key in (("battery", "batteries"), ("inverter", "inverters"), ("pv_system", "pv_systems")):
        for component in components.get(key, []):
            cid = str(component.get("id") or "")
            for field, name in (component.get("ehal_bindings") or {}).items():
                entries.append((kind, cid, "", str(field), _name(name)))
    return entries


def binding_entries(house: dict, components: dict) -> list[tuple[str, str, str, str, str]]:
    """``(kind, id, type, field, name)`` of every EHAL binding in the saved docs.

    Plant, consumers (incl. heating rods), dynamic wallboxes, batteries, inverters and
    PV systems; one list for the Signal list and the push binding index
    (``ehal.loxone_push_source.binding_sources_from_docs``).
    """
    return [
        *_plant_entries(house),
        *_profile_entries(house),
        *_charger_entries(house, components),
        *_component_entries(components),
    ]


def _unique_title(base: str, used_titles: set[str]) -> str:
    """``base``, or ``base_2``, ``base_3`` ... when already used; records the result."""
    title = base
    suffix = 2
    while title in used_titles:
        title, suffix = f"{base}_{suffix}", suffix + 1
    used_titles.add(title)
    return title


def _merge_duplicate(signals: list[Signal], seen: int, ehal_id: str, name: str) -> None:
    """A later binding of an already listed ID names its Merker when the first had none."""
    if name and signals[seen].old_name == ehal_id:
        signals[seen] = replace(signals[seen], old_name=name)


def _signals_from_entries(
    entries: list[tuple[str, str, str, str, str]],
    *,
    accept_field,
    title_fn,
    validate_id,
    reject_msg: str,
) -> list[Signal]:
    signals: list[Signal] = []
    index_by_id: dict[str, int] = {}
    used_titles: set[str] = set()
    for kind, entity_id, ctype, field, name in entries:
        name = str(name or "").strip()
        if not accept_field(field):
            continue
        # Empty Merker = push-only activation (qualified ID is the wire path).
        ehal_id = pilot_id(kind, entity_id, field, ctype)
        if ehal_id is None:
            continue
        if not validate_id(ehal_id):
            raise ValueError(reject_msg.format(ehal_id=ehal_id, kind=kind, entity_id=entity_id))
        # A consumer's flat key (``set_evcs_max_current``) and its qualified twin
        # (``evcs.<id>.set_evcs_max_current``, added by the dm4 migration) are one signal.
        seen = index_by_id.get(ehal_id)
        if seen is not None:
            _merge_duplicate(signals, seen, ehal_id, name)
            continue
        index_by_id[ehal_id] = len(signals)
        signals.append(
            Signal(
                group=_group_for(kind, entity_id),
                ehal_id=ehal_id,
                old_name=name or ehal_id,
                title=_unique_title(title_fn(ehal_id), used_titles),
                digital=is_digital_id(ehal_id),
            )
        )
    return signals


def read_signals_from_docs(house: dict, components: dict) -> list[Signal]:
    """Signals for every bound ``sens_*`` / ``get_*`` field of plant, consumers, batteries."""
    from runtime_store.loxone_push_inbox import is_valid_ehal_id

    return _signals_from_entries(
        binding_entries(house, components),
        accept_field=_is_read,
        title_fn=title_from_qualified_id,
        validate_id=is_valid_ehal_id,
        reject_msg="pilot ID not accepted by the inbox: {ehal_id!r} (from {kind}:{entity_id})",
    )


def write_signals_from_docs(house: dict, components: dict) -> list[Signal]:
    """Signals for every bound ``set_*`` field of plant, consumers, batteries."""
    return _signals_from_entries(
        binding_entries(house, components),
        accept_field=_is_write,
        title_fn=vi_title_from_qualified_id,
        validate_id=is_valid_write_ehal_id,
        reject_msg="write ID not accepted: {ehal_id!r} (from {kind}:{entity_id})",
    )
