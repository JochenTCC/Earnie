"""Entity construction of the archetype generator: static values and the entity registry.

Split out of ``house_sim/archetype_gen.py``; that module re-exports the names it uses.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ehal.push_signals import Signal
from ehal.qualified_ids import field_kind, parse_qualified_id
from house_sim.archetype_wallbox import _PLUG_KINDS, _ModelRole, _plug_state_object
from house_sim.contract import _ha_state_object
from integrations.ha_carrier_yaml import entity_placeholder
from integrations.ha_units import QUANTITY_BASE_UNIT, field_quantity


STATIC_WRITE_INITIAL = "0.0"


@dataclass(frozen=True)
class StaticSpec:
    value: str
    unit: str | None = None  # only for kinds without an EHAL quantity


# Explicit static values for non-physical reads, by field kind. Unknown kinds
# abort unless ``static_overrides`` supplies a value.
STATIC_READ_VALUES: dict[str, StaticSpec] = {
    "sens_inv_power_ac": StaticSpec("0.0"),
    "sens_power_consumers": StaticSpec("0.0"),
    "sens_power_act": StaticSpec("0.0"),
    "sens_pv_production_active": StaticSpec("0.0"),
    "sens_evcs_active_power": StaticSpec("0.0"),
    "sens_evcs_connected": StaticSpec("0"),
    "sens_evcs_soc_act": StaticSpec("50.0"),
    "sens_evcs_bat_capacity": StaticSpec("60.0"),
    "get_evcs_limit_soc": StaticSpec("80.0"),
    "get_evcs_soc_min_immediate": StaticSpec("20.0"),
    "get_evcs_nominal_current": StaticSpec("16.0"),
    "get_grid_export_power_limit": StaticSpec("10000.0"),
    "get_inv_max_ac_power": StaticSpec("10000.0"),
    "get_inv_max_pv_power": StaticSpec("10000.0"),
    "sens_temperature_outside": StaticSpec("10.0", "°C"),
    "sens_temperature_water": StaticSpec("45.0", "°C"),
    "get_temperature_water_setpoint": StaticSpec("50.0", "°C"),
    "get_temperature_tolerance_c": StaticSpec("2.0", "K"),
    "sens_temperature_heat_storage": StaticSpec("45.0", "°C"),
    "sens_temperature_heat_storage_low": StaticSpec("35.0", "°C"),
    # Level 3 feedback (HeatControl P1): fixed values of an idle plant, no controller model.
    "sens_temperature_heat_storage_top": StaticSpec("50.0", "°C"),
    "get_temperature_heat_storage_setpoint": StaticSpec("50.0", "°C"),
    "get_temperature_heat_storage_tolerance": StaticSpec("5.0", "K"),
    "get_temperature_heat_storage_max": StaticSpec("60.0", "°C"),
    "sens_operating_mode": StaticSpec("0"),
    "sens_sg_ready_state": StaticSpec("2"),
    "sens_heat_power": StaticSpec("0.0"),
    "sens_temperature_source": StaticSpec("8.0", "°C"),
    "sens_temperature_dhw": StaticSpec("50.0", "°C"),
    "get_temperature_dhw_min": StaticSpec("45.0", "°C"),
    "sens_temperature_room": StaticSpec("21.0", "°C"),
    "get_temperature_room_setpoint": StaticSpec("21.0", "°C"),
    "sens_heating_active": StaticSpec("0"),
    "sens_filter_active": StaticSpec("0"),
    "sens_consumer_active": StaticSpec("0"),
    "sens_absent_mode": StaticSpec("0"),
    "sens_energy_total": StaticSpec("0.0", "kWh"),
}

# Battery limits come from the pack (kind → (components key, factor to EHAL unit)).
_BATTERY_DERIVED_STATIC: dict[str, tuple[str, float]] = {
    "get_ess_soc_min": ("battery_min_soc", 1.0),
    "get_ess_soc_max": ("battery_max_soc", 1.0),
    "get_ess_max_charge_power": ("battery_max_charge_power_kw", 1000.0),
    "get_ess_max_discharge_power": ("battery_max_discharge_power_kw", 1000.0),
}


def _positive(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} is not a number: {value!r}") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} must be > 0, got {value!r}")
    return number


def _state(num: float, ndigits: int = 4) -> str:
    return f"{round(float(num), ndigits):g}"


def _device_key(ehal_id: str) -> str:
    parsed = parse_qualified_id(ehal_id)
    if parsed is None or parsed.namespace is None:
        return "plant"
    return f"{parsed.namespace}_{parsed.kennung}"


def _battery_by_id(components: dict[str, Any], bid: str) -> dict[str, Any]:
    for bat in components.get("batteries") or []:
        if str(bat.get("id")) == bid:
            return bat
    raise ValueError(f"battery {bid!r} not found in components.json")


def _static_read(
    ehal_id: str,
    components: dict[str, Any],
    overrides: dict[str, str],
) -> tuple[str, str | None, str]:
    """(state, unit or None, source) for a non-physical read."""
    kind = field_kind(ehal_id)
    parsed = parse_qualified_id(ehal_id)
    if ehal_id in overrides:
        return str(overrides[ehal_id]), STATIC_READ_VALUES.get(kind, StaticSpec("")).unit, "override"
    if kind in overrides:
        return str(overrides[kind]), STATIC_READ_VALUES.get(kind, StaticSpec("")).unit, "override"
    if kind in _BATTERY_DERIVED_STATIC and parsed is not None and parsed.namespace == "ess":
        key, factor = _BATTERY_DERIVED_STATIC[kind]
        bat = _battery_by_id(components, str(parsed.kennung))
        if bat.get(key) in (None, ""):
            raise ValueError(
                f"{ehal_id}: battery {parsed.kennung!r} has no {key} to derive a static value; "
                "pass --static"
            )
        return _state(float(bat[key]) * factor), None, f"components.json {key}"
    spec = STATIC_READ_VALUES.get(kind)
    if spec is None:
        raise ValueError(
            f"{ehal_id}: no static value for kind {kind!r}; pass --static {ehal_id}=<value>"
        )
    return spec.value, spec.unit, "table"


def _unit_check(ehal_id: str, unit: str | None) -> None:
    qty = field_quantity(field_kind(ehal_id))
    if qty is None:
        return
    base = QUANTITY_BASE_UNIT[qty]
    if unit is not None and unit != base:
        raise ValueError(f"{ehal_id}: unit {unit!r} does not match its quantity {qty} ({base})")


def _limit_w(battery: dict[str, Any], key: str, ehal_id: str) -> float:
    if battery.get(key) in (None, ""):
        raise ValueError(f"{ehal_id}: battery {battery.get('id')!r} has no {key}")
    return _positive(battery[key], f"battery {battery.get('id')!r} {key}") * 1000.0


@dataclass
class _EntityRegistry:
    """Generated HA entities, indexed by EHAL id and by device."""

    entities: list[dict[str, Any]] = field(default_factory=list)
    by_ehal: dict[str, str] = field(default_factory=dict)
    device_members: dict[str, list[str]] = field(default_factory=dict)
    static_signals: list[dict[str, str]] = field(default_factory=list)

    def register(self, ehal_id: str, obj: dict[str, Any]) -> None:
        self.by_ehal[ehal_id] = obj["entity_id"]
        self.entities.append(obj)
        self.device_members.setdefault(_device_key(ehal_id), []).append(obj["entity_id"])

    def check_unique(self) -> None:
        ids = [e["entity_id"] for e in self.entities]
        if len(set(ids)) != len(ids):
            dup = sorted({i for i in ids if ids.count(i) > 1})
            raise ValueError(f"entity ids collide (slug clash): {', '.join(dup)}")
        placeholders = [entity_placeholder(i) for i in self.by_ehal]
        if len(set(placeholders)) != len(placeholders):
            raise ValueError("ENTITY_* placeholders collide for distinct EHAL ids")

    def devices(self) -> list[dict[str, Any]]:
        return [
            {
                "key": key,
                "name": f"Earnie sim {key}",
                "manufacturer": "earnie_house_sim",
                "model": "generated",
                "entity_ids": members,
            }
            for key, members in sorted(self.device_members.items())
        ]


def _model_read_object(ehal_id: str, role: _ModelRole, ev_initial_soc_pct: float) -> dict[str, Any]:
    if field_kind(ehal_id) in _PLUG_KINDS:
        return _plug_state_object(ehal_id)
    obj = _ha_state_object(ehal_id, write=False)
    obj["state"] = _state(ev_initial_soc_pct) if role.role == "soc" else "0.0"
    return obj


def _register_static_read(
    reg: _EntityRegistry, ehal_id: str, components: dict[str, Any], overrides: dict[str, str]
) -> None:
    state, unit, source = _static_read(ehal_id, components, overrides)
    _unit_check(ehal_id, unit)
    # S4 serves static values only from number entities (seeded from the fixture state).
    obj = _ha_state_object(ehal_id, write=True)
    obj["state"] = state
    if unit:
        obj["attributes"]["unit_of_measurement"] = unit
    reg.register(ehal_id, obj)
    reg.static_signals.append(
        {"ehal_id": ehal_id, "entity_id": obj["entity_id"], "value": state, "unit": unit or "", "source": source}
    )


def _register_reads(
    reg: _EntityRegistry,
    reads: list[Signal],
    *,
    model_roles: dict[str, _ModelRole],
    physical_ids: set[str],
    initial_soc_pct: float,
    ev_initial_soc_pct: float,
    components: dict[str, Any],
    overrides: dict[str, str],
) -> None:
    for sig in reads:
        ehal_id = sig.ehal_id
        if ehal_id in model_roles:
            reg.register(ehal_id, _model_read_object(ehal_id, model_roles[ehal_id], ev_initial_soc_pct))
        elif ehal_id in physical_ids:
            obj = _ha_state_object(ehal_id, write=False)
            obj["state"] = _state(initial_soc_pct) if field_kind(ehal_id) == "sens_ess_soc" else "0.0"
            reg.register(ehal_id, obj)
        else:
            _register_static_read(reg, ehal_id, components, overrides)


def _register_writes(
    reg: _EntityRegistry,
    writes: list[Signal],
    *,
    model_roles: dict[str, _ModelRole],
    physical_ids: set[str],
    battery: dict[str, Any] | None,
) -> None:
    for sig in writes:
        ehal_id, kind = sig.ehal_id, field_kind(sig.ehal_id)
        obj = _ha_state_object(ehal_id, write=True)
        if ehal_id in model_roles:
            obj["state"] = "0.0"  # wallbox current setpoint (A): no charge until Earnie writes
        elif ehal_id in physical_ids and kind == "set_ess_active_power":
            obj["state"] = "0.0"
        elif ehal_id in physical_ids:
            key = "battery_max_charge_power_kw" if "charge_power_limit" in kind and "discharge" not in kind else "battery_max_discharge_power_kw"
            obj["state"] = _state(_limit_w(battery, key, ehal_id))
        else:
            obj["state"] = STATIC_WRITE_INITIAL
            reg.static_signals.append(
                {"ehal_id": ehal_id, "entity_id": obj["entity_id"], "value": STATIC_WRITE_INITIAL, "unit": "", "source": "write initial"}
            )
        reg.register(ehal_id, obj)


def _with_entity_ids(items: list[dict[str, Any]], entity_by_ehal: dict[str, str]) -> list[dict[str, Any]]:
    """Model wallboxes / EVs with their role entities resolved from EHAL id to entity id."""
    return [
        {**item, "entities": {role: entity_by_ehal[eid] for role, eid in item["entities"].items()}}
        for item in items
    ]
