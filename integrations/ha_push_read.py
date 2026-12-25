"""HA push-transport read helpers (inbox + qualified IDs; wire = canonical EHAL units)."""
from __future__ import annotations

from typing import Any

from ehal.ess_fields import ess_field_kind
from ehal.inverter_fields import inv_field_kind
from ehal.pv_fields import pv_field_kind
from ehal.loxone_push_source import is_pushable_kind
from ehal.push_signals import pilot_id
from runtime_store.loxone_push_inbox import (
    STATE_READ_ERROR,
    read_push_counter,
    read_push_value,
)


_BindingEntry = tuple[str, str, str, str, str]

# ``components`` list key → binding entity kind (order = entry order).
_COMPONENT_BINDING_KINDS: tuple[tuple[str, str], ...] = (
    ("batteries", "battery"),
    ("inverters", "inverter"),
    ("pv_systems", "pv_system"),
)


def _bindings_entries(
    kind: str, eid: str, ctype: str, bindings: dict
) -> list[_BindingEntry]:
    return [(kind, eid, ctype, str(field), str(name)) for field, name in bindings.items()]


def _profile_binding_entries(profile: dict) -> list[_BindingEntry]:
    """Consumer bindings of one profile, then its rod entries."""
    entries: list[_BindingEntry] = []
    for consumer in profile.get("consumers", []):
        cid = str(consumer.get("id") or "")
        ctype = str(consumer.get("type") or "")
        entries.extend(
            _bindings_entries("consumer", cid, ctype, consumer.get("ehal_bindings") or {})
        )
    from ehal.push_signals import _rod_entries

    entries.extend(_rod_entries(profile))
    return entries


def binding_entries(house: dict, components: dict) -> list[tuple[str, str, str, str, str]]:
    """``entity_kind, entity_id, consumer_type, field_key, entity_id_or_empty``."""
    entries: list[_BindingEntry] = _bindings_entries(
        "plant", "plant", "", (house.get("plant") or {}).get("ehal_bindings") or {}
    )
    profiles = house.get("profiles") or {}
    for profile in profiles.values() if isinstance(profiles, dict) else profiles:
        entries.extend(_profile_binding_entries(profile))
    # Wallboxes open to dynamic EVs: ``evcs.<Wallbox>.*`` (multi-EV M3).
    from house_config.wallboxes import dynamic_charger_consumers

    for charger in dynamic_charger_consumers(house, components):
        entries.extend(
            _bindings_entries("consumer", charger["id"], "ev", charger["ehal_bindings"])
        )
    for list_key, kind in _COMPONENT_BINDING_KINDS:
        for item in components.get(list_key, []):
            eid = str(item.get("id") or "")
            entries.extend(_bindings_entries(kind, eid, "", item.get("ehal_bindings") or {}))
    return entries


def push_read_qualified_ids(house: dict, components: dict) -> dict[str, str]:
    """``{binding_field_key: qualified_ehal_id}`` for activated pushable reads."""
    out: dict[str, str] = {}
    for kind, eid, ctype, field, _name in binding_entries(house, components):
        if not is_pushable_kind(field):
            continue
        qid = pilot_id(kind, eid, field, ctype)
        if qid:
            out[str(field)] = qid
    return out


def setpoint_qualified_ids(house: dict, components: dict) -> dict[str, str]:
    """``{binding_field_key: qualified_ehal_id}`` for activated ``set_*`` bindings."""
    out: dict[str, str] = {}
    for kind, eid, ctype, field, _name in binding_entries(house, components):
        # Entity-scoped keys (``ess.<id>.set_*``, ``inv.<id>.set_*``) end in the kind.
        if not str(field).rsplit(".", 1)[-1].startswith("set_"):
            continue
        qid = pilot_id(kind, eid, field, ctype)
        if qid:
            # Charger keys are often stored bare (``set_evcs_max_current``): keyed by the
            # qualified ID so that several EV ↔ wallbox pairs do not overwrite each other.
            key = qid if kind == "consumer" and ctype == "ev" else str(field)
            out[key] = qid
    return out


def adapter_key_for_kind(
    entities: dict[str, str],
    kind: str,
) -> str | None:
    """Resolve a flat telemetry kind to an adapter entities key (incl. entity-scoped)."""
    target = str(kind or "").strip()
    if not target:
        return None
    if target in entities:
        return target
    for key in entities:
        if (
            ess_field_kind(key) == target
            or inv_field_kind(key) == target
            or pv_field_kind(key) == target
        ):
            return key
    return None


def read_push_ehal_value(
    qualified_id: str,
    *,
    sign: dict[str, str],
    adapter_field: str,
) -> float:
    """Read one push inbox value; apply ``sign`` only (wire is already EHAL units)."""
    value, state = read_push_value(qualified_id)
    if value is None:
        raise PushReadError(
            f"HA push read failed for {qualified_id!r} (field={adapter_field!r}, state={state})"
        )
    return apply_push_sign(float(value), sign=sign, adapter_field=adapter_field)


def push_sign_mode(sign: dict[str, str], adapter_field: str) -> str | None:
    """``ehal.ha.sign`` mode for a push field (entity-scoped key or bare kind); SoC never."""
    kind = (
        ess_field_kind(adapter_field)
        or inv_field_kind(adapter_field)
        or pv_field_kind(adapter_field)
        or adapter_field
    )
    if kind == "sens_ess_soc" or adapter_field == "sens_ess_soc":
        return None
    return sign.get(adapter_field) or sign.get(kind)


def apply_push_sign(value: float, *, sign: dict[str, str], adapter_field: str) -> float:
    """Apply ``ehal.ha.sign`` to one pushed value (same rule as the live read path)."""
    from integrations.ha_adapter import apply_sign

    return apply_sign(float(value), push_sign_mode(sign, adapter_field))


def read_push_energy_kwh(qualified_id: str) -> float | None:
    """Fresh cumulative kWh from inbox (no REST); ``None`` when missing/stale."""
    return read_push_counter(qualified_id)


class PushReadError(RuntimeError):
    """Required push missing/stale beyond last-known hold."""


def push_states_for_fields(
    field_to_qid: dict[str, str],
) -> dict[str, str]:
    """Best-effort push state labels for Live-Lesen (field key → inbox state)."""
    out: dict[str, str] = {}
    for field, qid in field_to_qid.items():
        _value, state = read_push_value(qid)
        if state:
            out[field] = state
    return out


def load_house_components_for_ha() -> tuple[dict, dict]:
    house: dict = {}
    components: dict = {}
    try:
        from house_config.ha_ehal_bindings import load_house_profiles_for_ha

        loaded = load_house_profiles_for_ha()
        if isinstance(loaded, dict):
            house = loaded
    except Exception:  # noqa: BLE001
        pass
    try:
        from house_config.components_store import load_components_document
        from runtime_store.persist_paths import resolve_components_json_path

        path = resolve_components_json_path()
        if path:
            doc = load_components_document(path)
            if isinstance(doc, dict):
                components = doc
    except Exception:  # noqa: BLE001
        pass
    return house, components


def resolve_setpoint_qid(field: str, index: dict[str, str]) -> str:
    """Map adapter field / qualified id to publish key."""
    key = str(field or "").strip()
    if not key:
        return ""
    if key in index:
        return index[key]
    kind = ess_field_kind(key) or inv_field_kind(key) or pv_field_kind(key)
    if kind == key:  # a qualified key names its device, never another one of the same kind
        for bind_key, qid in index.items():
            if (
                ess_field_kind(bind_key) == kind
                or inv_field_kind(bind_key) == kind
                or pv_field_kind(bind_key) == kind
            ):
                return qid
    return key if key.count(".") >= 2 else ""
