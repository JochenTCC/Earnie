"""Unit, sign, allowed values and safe value of every EHAL field in the MQTT topic contract."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ehal.field_registry import loxone_spec
from ehal.heat_fields import SG_READY_CHARGE, SG_READY_FORCED_CHARGE, SG_READY_NORMAL
from ehal.push_signals import (
    HEARTBEAT_ID,
    HEARTBEAT_WRITE_ID,
    HUB_WRITE_FAILED_ID,
    REQUEST_OPTIMIZE_ID,
)
from ehal.qualified_ids import DIGITAL_KINDS, field_kind
from integrations.ha_carrier_common import ESS_MODE_KIND, MODE_FAIL_SAFE_VALUES
from integrations.ha_units import QUANTITY_BASE_UNIT, field_quantity
from integrations.mqtt_contract import format_setpoint
from runtime_store.ehal_push_inbox import READY_BY_KIND

MIN_SOC_KIND = "set_ess_min_soc"

_UNITS: dict[str, str] = {
    HEARTBEAT_WRITE_ID: "s",
    "get_filter_native_duration_hours": "h",
    "get_filter_remaining_hours": "h",
    "get_filter_native_start_hour": "h",
    "get_temperature_heat_storage_tolerance": "K",
    "set_temperature_room_offset": "K",
}

VALUE_TEXTS: dict[str, dict[int, str]] = {
    ESS_MODE_KIND: {0: "Automatik", 1: "Laden oder Entladesperre", 2: "Entladen"},
    "set_ess_source_select": {0: "Netz", 1: "Batterie"},
    "set_evcs_mode": {0: "aus", 1: "PV-Überschuss", 2: "sofort laden"},
    "set_enable": {0: "gesperrt", 1: "frei"},
    "set_sg_ready_state": {
        SG_READY_NORMAL: "Normalbetrieb",
        SG_READY_CHARGE: "Speicher laden",
        SG_READY_FORCED_CHARGE: "verstärkt laden",
    },
    "sens_sg_ready_state": {
        1: "gesperrt",
        2: "Normalbetrieb",
        3: "Einschaltempfehlung",
        4: "Einschaltbefehl",
    },
    "sens_operating_mode": {
        0: "aus",
        1: "Heizen",
        2: "Warmwasser",
        3: "Abtauen",
        4: "gesperrt",
        5: "Kühlen",
        6: "Störung",
    },
    REQUEST_OPTIMIZE_ID: {0: "nichts", 1: "Lauf anfordern"},
}

_GRID_SIGN = "Bezug +, Einspeisung −"
_BATTERY_SIGN = "Entladen +, Laden −"
_METER_SIGN = "wie vom Zähler geliefert"
SIGN_TEXTS: dict[str, str] = {
    "sens_grid_power_active": _GRID_SIGN,
    "sens_grid_power_active_l1": _GRID_SIGN,
    "sens_grid_power_active_l2": _GRID_SIGN,
    "sens_grid_power_active_l3": _GRID_SIGN,
    "sens_grid_current_l1": _METER_SIGN,
    "sens_grid_current_l2": _METER_SIGN,
    "sens_grid_current_l3": _METER_SIGN,
    "sens_grid_power_reactive": _METER_SIGN,
    "sens_grid_power_factor": _METER_SIGN,
    "sens_ess_power": _BATTERY_SIGN,
    "set_ess_active_power": _BATTERY_SIGN,
    "sens_inv_power_ac": "Abgabe ins Haus +, Aufnahme −",
    "set_temperature_room_offset": "wärmer +, kälter −",
}

_OTHER_VALUES: dict[str, str] = {
    HEARTBEAT_ID: "1",
    HEARTBEAT_WRITE_ID: "Unix-Zeit",
    HUB_WRITE_FAILED_ID: "1, nur solange ein Sollwert nicht übernommen ist; sonst nichts senden, auch keine 0",
    READY_BY_KIND: "Text wie „Morgen, 07:00“ oder Unix-Zeit; leer, 0 oder - = keine Fertig-Zeit",
    "get_filter_native_start_hour": "Uhrzeit als Zahl von 0 bis 24",
    "set_temperature_heat_storage_target": "Zahl ab 0; 0 = keine Vorgabe",
}

_SITE_CHOICE = "je nach Anlage"
_SAFE_TEXTS: dict[str, str] = {
    ESS_MODE_KIND: "0",
    "set_ess_active_power": "0",
    "set_ess_target_soc": "99",
    MIN_SOC_KIND: "letzter Wert bleibt im Gerät",
    "set_grid_export_power_limit": "keine Begrenzung",
    "set_evcs_mode": f"{_SITE_CHOICE}, z. B. 1",
    "set_evcs_max_current": _SITE_CHOICE,
    "set_enable": f"{_SITE_CHOICE}, z. B. 1",
    **{kind: str(value) for kind, value in MODE_FAIL_SAFE_VALUES.items()},
}


@dataclass(frozen=True)
class FieldContract:
    """Texts of one field; empty ``unit`` and ``sign`` mean: has none."""

    unit: str
    sign: str
    values: str


def _unit(kind: str) -> str | None:
    if kind in _UNITS:
        return _UNITS[kind]
    quantity = field_quantity(kind)
    if quantity is not None:
        return QUANTITY_BASE_UNIT[quantity]
    spec = loxone_spec(kind)
    if spec is not None:
        return "" if spec.ehal_unit == "-" else spec.ehal_unit
    if "_temperature_" in kind:
        return "°C"
    if kind in DIGITAL_KINDS or kind in VALUE_TEXTS or kind in _OTHER_VALUES:
        return ""
    return None


def _values(kind: str, unit: str) -> str:
    if kind in _OTHER_VALUES:
        return _OTHER_VALUES[kind]
    if kind in VALUE_TEXTS:
        return ", ".join(f"{value} = {text}" for value, text in VALUE_TEXTS[kind].items())
    if kind in DIGITAL_KINDS:
        return "0 = nein, 1 = ja"
    if unit == "%":
        return "Zahl von 0 bis 100"
    if kind in SIGN_TEXTS or unit == "°C":
        return "Zahl"
    return "Zahl ab 0"


def field_contract(ehal_id: str) -> FieldContract:
    """Unit, sign and allowed values of a signal; a field without a known unit raises."""
    kind = field_kind(ehal_id)
    unit = _unit(kind)
    if unit is None:
        raise ValueError(f"Keine EHAL-Einheit für {ehal_id!r} hinterlegt.")
    return FieldContract(unit=unit, sign=SIGN_TEXTS.get(kind, ""), values=_values(kind, unit))


def _component(components: dict[str, Any], key: str, entity_id: str) -> dict[str, Any]:
    for item in components.get(key) or []:
        if str(item.get("id") or "").strip() == entity_id:
            return item
    raise ValueError(f"{key}: {entity_id!r} fehlt in components.json.")


def safe_value(ehal_id: str, components: dict[str, Any]) -> str:
    """What the smarthome writes for this setpoint during the fallback."""
    from house_config.battery_normalize import split_battery_max_power_kw
    from house_config.powerstation import is_powerstation

    kind = field_kind(ehal_id)
    if kind in _SAFE_TEXTS:
        return _SAFE_TEXTS[kind]
    entity_id = ehal_id.split(".")[1]
    if kind in ("set_ess_charge_power_limit", "set_ess_discharge_power_limit"):
        battery = _component(components, "batteries", entity_id)
        if kind == "set_ess_charge_power_limit" and is_powerstation(battery):
            return "0 (Powerstation lädt nicht)"
        charge_kw, discharge_kw = split_battery_max_power_kw(battery, battery_id=entity_id)
        power_kw = charge_kw if kind == "set_ess_charge_power_limit" else discharge_kw
        return f"{format_setpoint(power_kw * 1000.0)} (Höchstleistung der Batterie)"
    if kind == "set_inv_ac_power_limit":
        rated_kw = _component(components, "inverters", entity_id).get("max_ac_power_kw")
        rated = f", z. B. Nennleistung {format_setpoint(float(rated_kw) * 1000.0)}" if rated_kw else ""
        return f"keine Begrenzung{rated}"
    raise ValueError(f"Kein sicherer Wert für {ehal_id!r} hinterlegt.")
