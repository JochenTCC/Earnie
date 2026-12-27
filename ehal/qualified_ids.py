"""Qualified EHAL IDs ``<namespace>.<Kennung>.<field>`` (exchange and display form).

Legacy ``flex.{slug}.*`` is accepted on parse.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ehal.flex_fields import flex_ehal_slug

NS_ESS = "ess"
NS_EVCS = "evcs"  # wallbox (charger)
NS_EV = "ev"  # vehicle
NS_INV = "inv"  # inverter
NS_PV = "pv"  # PV system
NS_GRID = "grid"
NS_HEATPUMP = "heatpump"
NS_POOL = "pool"
NS_CONSUMER = "consumer"  # every other consumer

# Grid meter Kennung.
GRID_METER_ID = "meter"

NAMESPACES: tuple[str, ...] = (
    NS_ESS,
    NS_EVCS,
    NS_EV,
    NS_INV,
    NS_PV,
    NS_GRID,
    NS_HEATPUMP,
    NS_POOL,
    NS_CONSUMER,
)
LEGACY_NAMESPACES: tuple[str, ...] = ("flex",)

# Plant binding keys that exchange as ``grid.meter.<kind>``.
GRID_KINDS: frozenset[str] = frozenset(
    {
        "sens_grid_power_active",
        "sens_grid_energy_import",
        "sens_grid_energy_export",
        "get_grid_export_power_limit",
        "set_grid_export_power_limit",
        "sens_grid_voltage_l1",
        "sens_grid_voltage_l2",
        "sens_grid_voltage_l3",
        "sens_grid_current_l1",
        "sens_grid_current_l2",
        "sens_grid_current_l3",
        "sens_grid_power_active_l1",
        "sens_grid_power_active_l2",
        "sens_grid_power_active_l3",
        "sens_grid_power_reactive",
        "sens_grid_power_factor",
    }
)

EVCS_KINDS = frozenset(
    {
        "sens_evcs_active_power",
        "sens_evcs_connected",
        "get_evcs_nominal_current",
        "set_evcs_max_current",
        "set_evcs_mode",
    }
)
EV_KINDS = frozenset(
    {
        "sens_evcs_soc_act",
        "sens_evcs_bat_capacity",
        "get_evcs_limit_soc",
        "get_evcs_soc_min_immediate",
        "get_evcs_ready_by_time",
        "sens_ev_connected",
        "sens_ev_charge_power",
    }
)

POOL_FILTER_ID = "pool_filter"


def field_kind(key: str) -> str:
    """Last dotted segment of a binding key (``flex.x.sens_power_act`` → ``sens_power_act``)."""
    return str(key or "").rsplit(".", 1)[-1]


def consumer_namespace(consumer_id: str, consumer_type: str = "", kind: str = "") -> str:
    """Namespace for a consumer entity; EV consumers split by field ``kind``."""
    ctype = str(consumer_type or "").strip()
    if ctype == "ev":
        return NS_EVCS if kind in EVCS_KINDS else NS_EV
    if ctype in ("thermal_annual", "heating_rod"):
        return NS_HEATPUMP
    if ctype == "thermal_rc" or str(consumer_id or "").strip() == POOL_FILTER_ID:
        return NS_POOL
    return NS_CONSUMER


def qualified_consumer_id(consumer_id: str, consumer_type: str, key: str) -> str:
    """``<namespace>.<Kennung>.<kind>``; an EV key ``evcs.<Wallbox>.<kind>`` is returned as is."""
    if consumer_type == "ev" and evcs_field_kind(key):
        return str(key).strip()
    kind = field_kind(key)
    slug = flex_ehal_slug(consumer_id)
    return f"{consumer_namespace(consumer_id, consumer_type, kind)}.{slug}.{kind}"


def charger_id_of_ev(consumer: dict) -> str:
    """Charger Kennung of an EV view or charger entry; an EV without wallbox raises ``ValueError``."""
    explicit = str(consumer.get("charger_id") or "").strip()
    if explicit:
        return flex_ehal_slug(explicit)
    if consumer.get("wallbox_assignment") is None and consumer.get("wallbox"):
        return flex_ehal_slug(str(consumer.get("id") or ""))
    raise ValueError(
        f"E-Auto '{consumer.get('id')}': keine Wallbox zugeordnet — kein Ladepunkt "
        "(evcs.<Wallbox>.*) zum Lesen oder Schreiben."
    )


def qualified_charger_id(charger_id: str, key: str) -> str:
    """``evcs.<Kennung>.<kind>`` for a charger binding key (any stored spelling)."""
    return f"{NS_EVCS}.{str(charger_id).strip()}.{field_kind(key)}"


def evcs_field_kind(key: str) -> str | None:
    """Charger kind of an entity-scoped ``evcs.<Kennung>.<kind>`` key, else ``None``."""
    parts = str(key or "").split(".")
    if len(parts) == 3 and parts[0] == NS_EVCS and parts[1] and parts[2] in EVCS_KINDS:
        return parts[2]
    return None


def qualified_battery_id(battery_id: str, key: str) -> str:
    """``ess.<Kennung>.<kind>`` for a battery binding key (entity-scoped or flat)."""
    return f"{NS_ESS}.{str(battery_id).strip()}.{field_kind(key)}"


def qualified_inverter_id(inverter_id: str, key: str) -> str:
    """``inv.<Kennung>.<kind>`` for an inverter binding key (entity-scoped or flat)."""
    return f"{NS_INV}.{str(inverter_id).strip()}.{field_kind(key)}"


def qualified_pv_id(pv_system_id: str, key: str) -> str:
    """``pv.<Kennung>.<kind>`` for a PV-system binding key (entity-scoped or flat)."""
    return f"{NS_PV}.{str(pv_system_id).strip()}.{field_kind(key)}"


def qualified_grid_id(key: str, *, meter_id: str = GRID_METER_ID) -> str:
    """``grid.<meter>.<kind>`` for a plant grid field (binding key or kind)."""
    mid = str(meter_id or GRID_METER_ID).strip() or GRID_METER_ID
    return f"{NS_GRID}.{mid}.{field_kind(key)}"


def qualified_plant_id(key: str) -> str:
    """Exchange ID for a plant binding key: ``grid.meter.*`` or bare house-wide."""
    kind = field_kind(key)
    if kind in GRID_KINDS:
        return qualified_grid_id(kind)
    return kind


def id_namespace_alternation(*, include_legacy: bool = True) -> str:
    names = NAMESPACES + (LEGACY_NAMESPACES if include_legacy else ())
    return "|".join(names)


# Field kinds that are 0/1 states.
DIGITAL_KINDS = frozenset(
    {
        "sens_absent_mode",
        "sens_evcs_connected",
        "sens_ev_connected",
        "sens_heating_active",
        "sens_filter_active",
        "sens_consumer_active",
    }
)


def is_digital_id(ehal_id: str) -> bool:
    return field_kind(ehal_id) in DIGITAL_KINDS


_KNOWN_NS = frozenset(NAMESPACES + LEGACY_NAMESPACES)
_KIND_RE_PART = r"(?:sens|get|set|supports)_[a-z0-9_]+"
_SLUG_RE_PART = r"[a-z0-9_]{1,64}"


@dataclass(frozen=True)
class ParsedQualifiedId:
    """Parsed exchange ID; ``namespace`` / ``kennung`` are ``None`` for plant and control IDs."""

    namespace: str | None
    kennung: str | None
    kind: str
    raw: str

    @property
    def is_legacy_flex(self) -> bool:
        return self.namespace == "flex"

    @property
    def is_plant_bare(self) -> bool:
        return self.namespace is None


def parse_qualified_id(ehal_id: object) -> ParsedQualifiedId | None:
    """Parsed bare or ``<ns>.<Kennung>.<kind>`` ID (legacy ``flex`` too); ``None`` when invalid."""
    raw = str(ehal_id or "").strip()
    if not raw:
        return None
    if raw == "heartbeat_smarthome":
        return ParsedQualifiedId(None, None, "heartbeat_smarthome", raw)
    if raw == "heartbeat_earnie":
        return ParsedQualifiedId(None, None, "heartbeat_earnie", raw)
    if raw == "request_optimize":
        return ParsedQualifiedId(None, None, "request_optimize", raw)
    if "." not in raw:
        if not _looks_like_kind(raw):
            return None
        return ParsedQualifiedId(None, None, raw, raw)
    parts = raw.split(".")
    if len(parts) != 3:
        return None
    ns, kennung, kind = parts
    if ns not in _KNOWN_NS:
        return None
    if not kennung or not _looks_like_slug(kennung):
        return None
    if not _looks_like_kind(kind):
        return None
    return ParsedQualifiedId(ns, kennung, kind, raw)


def _looks_like_kind(kind: str) -> bool:
    return bool(re.fullmatch(_KIND_RE_PART, kind))


def _looks_like_slug(slug: str) -> bool:
    return bool(re.fullmatch(_SLUG_RE_PART, slug))


def format_qualified_id(parsed: ParsedQualifiedId) -> str:
    """Rebuild the exchange string (legacy ``flex`` kept as-is when present)."""
    if parsed.namespace is None:
        return parsed.kind
    return f"{parsed.namespace}.{parsed.kennung}.{parsed.kind}"
