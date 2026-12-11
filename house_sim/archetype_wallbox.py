"""Wallbox / EV model of the archetype generator (data model 6, ``components.wallboxes``).

Split out of ``house_sim/archetype_gen.py``; that module re-exports the names it uses.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from house_sim.contract import _ha_state_object


# Wallbox / EV model (data model 6, ``components.wallboxes``): field kind → entity role
# of ``house_params.wallboxes[].entities`` / ``house_params.evs[].entities``.
_WALLBOX_ROLES = {
    "set_evcs_max_current": "max_current",
    "sens_evcs_active_power": "power",
    "sens_evcs_connected": "plugged",
}
_EV_ROLES = {
    "sens_evcs_soc_act": "soc",
    "sens_ev_connected": "plugged",
    "sens_ev_charge_power": "power",
}
# Plug states are text ``on`` / ``off`` in the model: binary sensors, not numbers.
_PLUG_KINDS = frozenset({"sens_evcs_connected", "sens_ev_connected"})
_EV_MODEL_KEYS = ("battery_capacity_kwh", "phases", "min_current_a", "max_current_a")
_WALLBOX_MODEL_KEYS = ("voltage_v", "phases", "min_current_a", "max_current_a")


@dataclass(frozen=True)
class _ModelRole:
    """One activated signal that the wallbox / EV model drives."""

    owner: str  # "wallbox" | "ev"
    owner_id: str
    role: str  # key of the model's ``entities``


def _pack_evs(house: dict[str, Any]) -> list[dict[str, Any]]:
    """EV consumers of all house profiles, once per Kennung.

    The same EV in several profiles must have the same charge data: the simulator has
    one car per Kennung.
    """
    profiles = house.get("profiles") or {}
    items = list(profiles.values()) if isinstance(profiles, dict) else list(profiles)
    by_id: dict[str, dict[str, Any]] = {}
    for profile in items:
        if not isinstance(profile, dict):
            continue
        for consumer in profile.get("consumers") or []:
            if str(consumer.get("type") or "") == "ev":
                _add_pack_ev(by_id, consumer)
    return list(by_id.values())


def _add_pack_ev(by_id: dict[str, dict[str, Any]], consumer: dict[str, Any]) -> None:
    """Register ``consumer`` by Kennung; a second copy must carry the same charge data."""
    ev_id = str(consumer.get("id") or "").strip()
    known = by_id.get(ev_id)
    if known is None:
        by_id[ev_id] = consumer
        return
    if any(known.get(k) != consumer.get(k) for k in _EV_MODEL_KEYS):
        raise ValueError(
            f"EV {ev_id!r} has different charge data in two house profiles "
            f"({', '.join(_EV_MODEL_KEYS)}); the simulator models one car per Kennung"
        )


def _model_value(raw: dict[str, Any], key: str, where: str) -> Any:
    if raw.get(key) in (None, ""):
        raise ValueError(f"{where} has no {key}; the wallbox model needs it")
    return raw[key]


def _wallbox_model(
    house: dict[str, Any],
    components: dict[str, Any],
    activated: set[str],
    ev_initial_soc_pct: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, _ModelRole]]:
    """``house_params`` wallboxes and EVs (entities still keyed by EHAL id) and the roles.

    Every wallbox of ``components.wallboxes`` with an activated ``evcs.<id>.*`` model
    signal is physical; a wallbox without ``set_evcs_max_current`` is read-only (it
    charges at the pair maximum). Every EV of the pack is physical: cars are plugged in
    with the simulator service ``car_arrives``. Missing charge data aborts.
    """
    roles: dict[str, _ModelRole] = {}
    wallboxes: list[dict[str, Any]] = []
    for raw in components.get("wallboxes") or []:
        wb_id = str(raw.get("id") or "").strip()
        where = f"wallbox {wb_id!r}"
        mapped = {
            f"evcs.{wb_id}.{kind}": role
            for kind, role in _WALLBOX_ROLES.items()
            if f"evcs.{wb_id}.{kind}" in activated
        }
        if not mapped:
            continue
        for ehal_id, role in mapped.items():
            roles[ehal_id] = _ModelRole("wallbox", wb_id, role)
        wallboxes.append(
            {
                "id": wb_id,
                **{key: _model_value(raw, key, where) for key in _WALLBOX_MODEL_KEYS},
                "read_only": "max_current" not in mapped.values(),
                "entities": {role: ehal_id for ehal_id, role in mapped.items()},
            }
        )
    evs: list[dict[str, Any]] = []
    if not wallboxes:
        return wallboxes, evs, roles
    for raw in _pack_evs(house):
        ev_id = str(raw.get("id") or "").strip()
        where = f"EV {ev_id!r}"
        mapped = {
            f"ev.{ev_id}.{kind}": role
            for kind, role in _EV_ROLES.items()
            if f"ev.{ev_id}.{kind}" in activated
        }
        for ehal_id, role in mapped.items():
            roles[ehal_id] = _ModelRole("ev", ev_id, role)
        evs.append(
            {
                "id": ev_id,
                "capacity_kwh": _model_value(raw, "battery_capacity_kwh", where),
                "initial_soc_pct": float(ev_initial_soc_pct),
                "min_current_a": _model_value(raw, "min_current_a", where),
                "max_current_a": _model_value(raw, "max_current_a", where),
                "phases": _model_value(raw, "phases", where),
                "vehicle_id": str(raw.get("label") or ev_id),
                "entities": {role: ehal_id for ehal_id, role in mapped.items()},
            }
        )
    if not evs:
        raise ValueError("the pack has wallbox signals but no EV; the wallbox model needs a car")
    return wallboxes, evs, roles


def _plug_state_object(ehal_id: str) -> dict[str, Any]:
    """Plug state as a binary sensor (``on`` / ``off``); the carrier pushes it as 1 / 0."""
    obj = _ha_state_object(ehal_id, write=False)
    obj["entity_id"] = "binary_sensor." + obj["entity_id"].split(".", 1)[1]
    obj["state"] = "off"
    obj["attributes"] = {
        "friendly_name": obj["attributes"]["friendly_name"],
        "device_class": "plug",
    }
    return obj
