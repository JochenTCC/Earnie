"""Derivation of inverter, PV array and battery from the step PV und Batterie (design § 5.5).

„ja“ gives a component of the reference; „planen“ gives a planned component (own id, label
„… (geplant)“) that only the comparison scenarios use. Its size is the user's value or the
planning rule of thumb (type defaults ``planning``). One inverter serves both.
"""
from __future__ import annotations

import math

from dataclasses import dataclass
from typing import Any

from house_config.pv_losses import DEFAULT_PV_DC_LOSS_FRACTION

from setup_assistant.proposal import (
    ORIGIN_ANSWER,
    ORIGIN_CALCULATED,
    ORIGIN_TYPE_DEFAULT,
    Card,
    Item,
    fmt_number,
)
from setup_assistant.answers import pv_fields
from setup_assistant.questions import (
    CUSTOM_DIRECTION,
    DIRECTIONS,
    PITCHES,
    PLAN,
    STEP_PV_BATTERIE,
)

INVERTER_LABEL = "Wechselrichter"
PV_LABEL = "PV-Feld"
BATTERY_LABEL = "Batterie"
PLANNED_SUFFIX = " (geplant)"


@dataclass(frozen=True)
class PlantProposal:
    inverter: dict[str, Any] | None
    pv_systems: tuple[dict[str, Any], ...]
    battery: dict[str, Any] | None
    card: Card
    pv_planned: tuple[dict[str, Any], ...] = ()
    battery_planned: dict[str, Any] | None = None


def _tilt(values: dict[str, Any], defaults: dict[str, Any]) -> tuple[float, Item]:
    pitch = values["pitch"]
    if pitch == "custom":
        tilt = float(values["tilt_deg"])
        return tilt, Item("Neigung", f"{fmt_number(tilt)}°", ORIGIN_ANSWER)
    tilt = float(defaults["pv"]["tilt_deg"][pitch])
    label = PITCHES[pitch].split(" (")[0]
    return tilt, Item("Neigung", f"{fmt_number(tilt)}° ({label})", ORIGIN_TYPE_DEFAULT)


def _azimuth(values: dict[str, Any]) -> tuple[float, str]:
    """(model azimuth, shown text): a compass point or the user's angle."""
    if values["direction"] == CUSTOM_DIRECTION:
        azimuth = float(values["azimuth_deg"])
        return azimuth, f"{fmt_number(azimuth)}° (0° = Süd, −90° = Ost, 90° = West)"
    label, azimuth = DIRECTIONS[values["direction"]]
    return azimuth, label


def _round_up(value: float, step: float) -> float:
    return round(max(step, math.ceil(value / step - 1e-9) * step), 2)


def planned_kwp(annual_kwh: float, defaults: dict[str, Any]) -> float:
    rules = defaults["planning"]
    return _round_up(annual_kwh / 1000.0 * float(rules["pv_kwp_per_mwh"]), float(rules["pv_round_kwp"]))


def planned_battery_kwh(annual_kwh: float, pv_kwp: float | None, defaults: dict[str, Any]) -> float:
    """Consumption rule, capped by the PV size when there is PV (HTW Berlin bounds)."""
    rules = defaults["planning"]
    step = float(rules["battery_round_kwh"])
    size = annual_kwh / 1000.0 * float(rules["battery_kwh_per_mwh"])
    if pv_kwp is not None:
        size = min(size, pv_kwp * float(rules["battery_max_kwh_per_kwp"]))
    return max(step, math.floor(size / step + 1e-9) * step)


def _pv_field(
    number: int,
    values: dict[str, Any],
    defaults: dict[str, Any],
    *,
    planned: bool,
    annual_kwh: float,
) -> tuple[dict[str, Any], list[Item]]:
    """PV field ``number`` (from 1) from its answers."""
    azimuth, direction_text = _azimuth(values)
    tilt, tilt_item = _tilt(values, defaults)
    if values.get("kwp") is not None:
        kwp = float(values["kwp"])
        kwp_item = Item("Leistung", f"{fmt_number(kwp, 1)} kWp", ORIGIN_ANSWER)
    else:
        kwp = planned_kwp(annual_kwh, defaults)
        rule = float(defaults["planning"]["pv_kwp_per_mwh"])
        kwp_item = Item(
            "Leistung",
            f"{fmt_number(kwp, 1)} kWp",
            ORIGIN_CALCULATED,
            f"{fmt_number(rule, 1)} kWp je 1.000 kWh Jahresverbrauch (Typ-Vorgabe)",
        )
    name = f"{PV_LABEL} {number}"
    pv = {
        "id": f"pv_feld_{number}" + ("_geplant" if planned else ""),
        "label": name + (PLANNED_SUFFIX if planned else ""),
        "kwp": kwp,
        "pv_tilt": tilt,
        "pv_azimuth": azimuth,
        "dc_loss_fraction": DEFAULT_PV_DC_LOSS_FRACTION,
    }
    prefix = ("Geplant: " if planned else "") + f"{name}: "
    items = [
        Item(prefix + kwp_item.label, kwp_item.value, kwp_item.origin, kwp_item.explanation),
        Item(prefix + "Ausrichtung", direction_text, ORIGIN_ANSWER),
        Item(prefix + tilt_item.label, tilt_item.value, tilt_item.origin, tilt_item.explanation),
    ]
    return pv, items


def _battery(
    values: dict[str, Any],
    defaults: dict[str, Any],
    *,
    annual_kwh: float,
    pv_kwp: float | None,
) -> tuple[dict[str, Any], list[Item]]:
    rules = defaults["battery"]
    planned = values["has_battery"] == PLAN
    if values.get("capacity_kwh") is not None:
        capacity = float(values["capacity_kwh"])
        capacity_item = Item("Batterie nutzbar", f"{fmt_number(capacity, 1)} kWh", ORIGIN_ANSWER)
    else:
        capacity = planned_battery_kwh(annual_kwh, pv_kwp, defaults)
        planning = defaults["planning"]
        why = f"{fmt_number(float(planning['battery_kwh_per_mwh']), 1)} kWh je 1.000 kWh Jahresverbrauch"
        if pv_kwp is not None:
            why += (
                f", höchstens {fmt_number(float(planning['battery_max_kwh_per_kwp']), 1)} kWh je "
                "kWp PV"
            )
        capacity_item = Item(
            "Batterie nutzbar", f"{fmt_number(capacity, 1)} kWh", ORIGIN_CALCULATED, why
        )
    power = round(capacity * float(rules["c_rate"]), 2)
    prefix = "Geplant: " if planned else ""
    battery = {
        "id": "batterie_geplant" if planned else "batterie",
        "label": BATTERY_LABEL + (PLANNED_SUFFIX if planned else ""),
        "battery_capacity_kwh": capacity,
        "battery_max_charge_power_kw": power,
        "battery_max_discharge_power_kw": power,
        "battery_efficiency": float(rules["efficiency"]),
        "battery_min_soc": float(rules["min_soc_percent"]),
        "battery_max_soc": float(rules["max_soc_percent"]),
        "regulates_on": "grid",
        "battery_wear": dict(rules["wear"]),
    }
    items = [
        Item(prefix + capacity_item.label, capacity_item.value, capacity_item.origin, capacity_item.explanation),
        Item(
            prefix + "Lade- und Entladeleistung",
            f"{fmt_number(power, 1)} kW",
            ORIGIN_CALCULATED,
            f"{fmt_number(capacity, 1)} kWh × {fmt_number(float(rules['c_rate']), 1)} C "
            "(Typ-Vorgabe)",
        ),
        Item(
            "Ladebereich",
            f"{fmt_number(rules['min_soc_percent'])}–{fmt_number(rules['max_soc_percent'])} %",
            ORIGIN_TYPE_DEFAULT,
        ),
        Item(
            "Wirkungsgrad Batterie",
            f"{fmt_number(float(rules['efficiency']) * 100)} %",
            ORIGIN_TYPE_DEFAULT,
        ),
        Item(
            "Batterieverschleiß",
            "eingerechnet" if rules["wear"]["enabled"] else "nicht eingerechnet",
            ORIGIN_TYPE_DEFAULT,
        ),
    ]
    return battery, items


def _total_kwp(pv: list[dict[str, Any]]) -> float:
    return round(sum(float(field["kwp"]) for field in pv), 3)


def _inverter(
    pv: list[dict[str, Any]], battery: dict[str, Any] | None, defaults: dict[str, Any]
) -> tuple[dict[str, Any], list[Item]]:
    """One inverter for all PV fields and the battery; its AC power follows the summed kWp."""
    rules = defaults["inverter"]
    ratio = float(rules["dc_ac_ratio"])
    candidates: list[tuple[float, str]] = []
    if pv:
        kwp = _total_kwp(pv)
        candidates.append((kwp / ratio, f"{fmt_number(kwp, 1)} kWp / {fmt_number(ratio, 1)}"))
    if battery is not None:
        candidates.append(
            (battery["battery_max_discharge_power_kw"], "Entladeleistung der Batterie")
        )
    ac_kw, why = max(candidates, key=lambda item: item[0])
    kind = "hybrid" if pv and battery is not None else (
        "pv_string" if pv else "battery"
    )
    inverter = {
        "id": "wechselrichter",
        "label": INVERTER_LABEL,
        "type": kind,
        "efficiency": float(rules["efficiency"]),
        "max_ac_power_kw": round(ac_kw, 2),
    }
    items = [
        Item(
            "Wechselrichter AC-Leistung",
            f"{fmt_number(ac_kw, 1)} kW",
            ORIGIN_CALCULATED,
            why if len(candidates) == 1 else f"größerer Wert aus PV und Batterie: {why}",
        ),
        Item(
            "Wirkungsgrad Wechselrichter",
            f"{fmt_number(float(rules['efficiency']) * 100)} %",
            ORIGIN_TYPE_DEFAULT,
        ),
    ]
    return inverter, items


def _hang_on_inverter(inverter: dict, *parts: dict | None) -> None:
    for part in parts:
        if part is not None:
            part["inverter_id"] = inverter["id"]


def _planned_note(values: dict[str, Any]) -> list[str]:
    planned = [
        label
        for key, label in (("has_pv", "PV-Anlage"), ("has_battery", "Batterie"))
        if values[key] == PLAN
    ]
    if not planned:
        return []
    return [
        " und ".join(planned) + " geplant: Earnie rechnet sie nur in den Vergleichsszenarien, "
        "nicht im Ist-Szenario. Ohne Ihre Angabe kommt die Größe aus einer Faustformel "
        "innerhalb der Empfehlungen der HTW Berlin."
    ]


def derive_plant(
    answers: dict[str, dict[str, Any]], defaults: dict[str, Any], *, annual_kwh: float
) -> PlantProposal:
    values = answers[STEP_PV_BATTERIE]
    items: list[Item] = []
    notes: list[str] = []
    pv: list[dict[str, Any]] = []
    battery = inverter = None
    planned = values["has_pv"] == PLAN
    if values["has_pv"] == "yes" or planned:
        for number, field in enumerate(pv_fields(values), start=1):
            spec, pv_items = _pv_field(
                number, field, defaults, planned=planned, annual_kwh=annual_kwh
            )
            pv.append(spec)
            items += pv_items
    else:
        notes.append("Keine PV-Anlage.")
    if values["has_battery"] in ("yes", PLAN):
        battery, battery_items = _battery(
            values, defaults, annual_kwh=annual_kwh, pv_kwp=_total_kwp(pv) if pv else None
        )
        items += battery_items
    else:
        notes.append("Keine Batterie.")
    if pv or battery is not None:
        inverter, inverter_items = _inverter(pv, battery, defaults)
        items += inverter_items
        _hang_on_inverter(inverter, *pv, battery)
    notes += _planned_note(values)
    battery_planned = battery if values["has_battery"] == PLAN else None
    card = Card(STEP_PV_BATTERIE, "PV und Batterie", tuple(items), notes=tuple(notes))
    return PlantProposal(
        inverter=inverter,
        pv_systems=() if planned else tuple(pv),
        battery=None if battery_planned else battery,
        card=card,
        pv_planned=tuple(pv) if planned else (),
        battery_planned=battery_planned,
    )
