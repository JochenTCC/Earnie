"""Derivation of the heating (step Heizung) → heating system, ``thermal_annual`` consumer and
the building fields of the house profile (SetupAssistant P5).

Heat demand per year = living area × specific demand of the building class (Earnie's model
values) + hot water (2 kWh per person and day, same model). The proposal shows this as an
estimate without weather; the Szenario-Explorer later uses the weather at the place.
Heating power = the user's value, else space heating per year / full-load hours of the class
(type defaults ``heating``, sourced in P5a). Electricity per year = heat / JAZ for heat
pumps and direct heating; other sources use no electricity. A heat pump gets the
heating-surface power suggested for the building class (``house_config.heating_surface``,
SUSI P7), which sets the flow temperature of its COP curve.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from data.heating_need import specific_heating_kwh_m2, warm_water_kwh_week
from house_config.heat_source import heat_source_efficiency, heat_source_is_electric
from house_config.heating_surface import SURFACE_BY_BUILDING_CLASS
from house_config.heating_systems import HEATING_SURFACE_KEY
from house_config.thermal_labels import BUILDING_CLASS_LABELS
from setup_assistant.proposal import (
    ORIGIN_ANSWER,
    ORIGIN_CALCULATED,
    ORIGIN_TYPE_DEFAULT,
    Card,
    Item,
    fmt_number,
)
from setup_assistant.questions import (
    BUILDING_AGES,
    HEAT_SOURCES,
    NO_HEATING,
    STEP_HAUSHALT,
    STEP_HEIZUNG,
)

HEATING_LABEL = "Heizung"
WEEKS_PER_YEAR = 52


@dataclass(frozen=True)
class HeatingProposal:
    system: dict[str, Any] | None
    consumer: dict[str, Any] | None
    # House-profile building fields („thermal“ block) the assistant sets.
    thermal: dict[str, Any] | None
    card: Card
    annual_electric_kwh: float


def _round_up(value: float, step: float) -> float:
    return round(max(step, math.ceil(value / step - 1e-9) * step), 2)


def derive_heating(answers: dict[str, dict[str, Any]], defaults: dict[str, Any]) -> HeatingProposal:
    values = answers[STEP_HEIZUNG]
    source_key = values["heat_source"]
    if source_key == NO_HEATING:
        card = Card(
            STEP_HEIZUNG,
            "Heizung",
            (),
            notes=(
                "Heizung nicht betrachtet: Heizen Sie mit Strom, steckt dieser Strom im "
                "Jahresverbrauch als Grundlast.",
            ),
        )
        return HeatingProposal(None, None, None, card, 0.0)
    rules = defaults["heating"]
    source_label, heat_source = HEAT_SOURCES[source_key]
    assert heat_source is not None
    area = float(values["living_area_m2"])
    building_class = int(rules["building_class_by_age"][values["building_age"]])
    persons = int(answers[STEP_HAUSHALT]["persons"])
    specific = specific_heating_kwh_m2(building_class)
    space_heat = area * specific
    hot_water = warm_water_kwh_week(persons) * WEEKS_PER_YEAR
    heat = space_heat + hot_water
    efficiency = heat_source_efficiency(heat_source)
    electric = heat_source_is_electric(heat_source)
    annual_electric = heat / efficiency if electric else 0.0
    if values.get("heating_power_kw") is not None:
        power = float(values["heating_power_kw"])
        power_item = Item("Heizleistung", f"{fmt_number(power, 1)} kW", ORIGIN_ANSWER)
    else:
        hours = float(rules["full_load_hours_by_class"][str(building_class)])
        power = _round_up(space_heat / hours, float(rules["power_round_kw"]))
        power_item = Item(
            "Heizleistung",
            f"{fmt_number(power, 1)} kW",
            ORIGIN_CALCULATED,
            f"{fmt_number(space_heat)} kWh Heizwärme ÷ {fmt_number(hours)} Vollbenutzungsstunden "
            "(Typ-Vorgabe)",
        )
    system = {
        "id": "heizsystem",
        "label": f"{HEATING_LABEL} ({source_label})",
        "heat_source": dict(heat_source),
        "heating_power_kw": power,
    }
    if heat_source["type"] == "heat_pump":
        system[HEATING_SURFACE_KEY] = SURFACE_BY_BUILDING_CLASS[building_class]
    consumer = {
        "id": "heizung",
        "label": HEATING_LABEL,
        "type": "thermal_annual",
        # ``apply`` points this to the heating system id it writes.
        "heating_system_id": system["id"],
    }
    thermal = {"living_area_m2": area, "building_class": building_class}
    class_name = BUILDING_CLASS_LABELS[building_class]
    items = [
        Item("Heizung", source_label, ORIGIN_ANSWER),
        Item("Wohnfläche", f"{fmt_number(area)} m²", ORIGIN_ANSWER),
        Item(
            "Gebäude",
            f"{BUILDING_AGES[values['building_age']]} → Klasse {building_class} {class_name}",
            ORIGIN_TYPE_DEFAULT,
            f"{fmt_number(specific)} kWh/m² im Jahr Heizwärme",
        ),
        Item(
            "Wärmebedarf im Jahr",
            f"{fmt_number(heat)} kWh",
            ORIGIN_CALCULATED,
            f"{fmt_number(space_heat)} kWh Heizen + {fmt_number(hot_water)} kWh Warmwasser "
            f"({persons} Person{'en' if persons != 1 else ''}); Schätzung ohne Wetter",
        ),
        power_item,
    ]
    if HEATING_SURFACE_KEY in system:
        from optimizer.heat_pump_default_cop import flow_temperature_c

        surface = float(system[HEATING_SURFACE_KEY])
        items.append(
            Item(
                "Heizflächenleistung",
                f"{fmt_number(surface)} W/m² (Vorlauf ≈ {fmt_number(flow_temperature_c(surface))} °C)",
                ORIGIN_TYPE_DEFAULT,
                f"Richtwert für Klasse {building_class}; im Hauskonfigurator änderbar",
            )
        )
    efficiency_label = "Jahresarbeitszahl" if heat_source["type"] == "heat_pump" else "Nutzungsgrad"
    items.append(
        Item(efficiency_label, fmt_number(efficiency, 2), ORIGIN_TYPE_DEFAULT, "Typ-Vorgabe der Wärmequelle")
    )
    if electric:
        items.append(
            Item(
                "Strom für die Heizung",
                f"{fmt_number(annual_electric)} kWh im Jahr",
                ORIGIN_CALCULATED,
                f"Wärmebedarf ÷ {fmt_number(efficiency, 2)}; Schätzung ohne Wetter",
            )
        )
    notes = [
        "Der Szenario-Explorer rechnet den Wärmebedarf mit dem Wetter am Ort; er kann von der "
        "Schätzung abweichen."
    ]
    if not electric:
        notes.append(
            f"{source_label} braucht keinen Strom: Die Heizung zählt nicht zum Stromverbrauch, "
            "und Earnie plant sie nicht."
        )
    card = Card(STEP_HEIZUNG, "Heizung", tuple(items), notes=tuple(notes))
    return HeatingProposal(system, consumer, thermal, card, annual_electric)
