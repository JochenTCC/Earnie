"""Derivation of the appliances (step Geräte) → ``generic`` consumers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from house_config.generic_schedule import WEEKS_PER_YEAR
from house_config.id_slug import slug_id
from setup_assistant.answers import present_appliances
from setup_assistant.proposal import ORIGIN_CALCULATED, Card, Item, absence_item, fmt_number
from setup_assistant.questions import (
    AGE_BANDS,
    APPLIANCES,
    AT_HOME,
    STEP_GERAETE,
    STEP_HAUSHALT,
    UNKNOWN_CLASS,
)

MAX_PERSONS_KEY = 5


@dataclass(frozen=True)
class AppliancesProposal:
    consumers: tuple[dict[str, Any], ...]
    card: Card
    annual_kwh: float


def _energy_class(values: dict[str, Any], appliance: str, defaults: dict) -> tuple[str, str]:
    energy_class = values[f"{appliance}_class"]
    if energy_class != UNKNOWN_CLASS:
        return energy_class, f"Klasse {energy_class}"
    age = values[f"{appliance}_age"]
    mapped = defaults["appliances"]["age_class"][age]
    return mapped, f"Klasse {mapped} aus dem Alter „{AGE_BANDS[age]}“"


def _consumer(
    appliance: str, values: dict[str, Any], persons: int, at_home: str, defaults: dict
) -> tuple[dict[str, Any], Item, float]:
    rules = defaults["appliances"]["types"][appliance]
    energy_class, class_text = _energy_class(values, appliance, defaults)
    kwh_per_run = float(rules["kwh_per_run"][energy_class])
    duration = float(rules["duration_h"])
    runs = int(rules["runs_per_week_by_persons"][str(min(persons, MAX_PERSONS_KEY))])
    start = rules["start_by_at_home"][at_home]
    annual = kwh_per_run * runs * WEEKS_PER_YEAR
    label = APPLIANCES[appliance]
    consumer = {
        "id": slug_id(label),
        "label": label,
        "type": "generic",
        "earnie_role": "flex",
        "nominal_power_kw": round(kwh_per_run / duration, 4),
        "schedule": {
            "runs_per_week": runs,
            "duration_h": duration,
            "start_hour": int(start["start_hour"]),
            "start_shift_h": float(start["start_shift_h"]),
        },
        "absent_mode_enabled": bool(rules["pauses_when_absent"]),
    }
    item = Item(
        f"{label} ({class_text})",
        f"{fmt_number(kwh_per_run, 2)} kWh je Lauf · {runs} Läufe/Woche · "
        f"{fmt_number(annual)} kWh/Jahr · Start {int(start['start_hour'])} Uhr "
        f"± {fmt_number(float(start['start_shift_h']))} h",
        ORIGIN_CALCULATED,
        f"Typ-Vorgaben für {class_text}, {persons} Person{'en' if persons != 1 else ''}, "
        f"tagsüber zu Hause: {AT_HOME[at_home]}",
    )
    return consumer, item, annual


def derive_appliances(answers: dict[str, dict[str, Any]], defaults: dict) -> AppliancesProposal:
    """``AppliancesProposal``: consumers, card and their energy per year [kWh]."""
    values = answers[STEP_GERAETE]
    haushalt = answers[STEP_HAUSHALT]
    present = present_appliances(values)
    if not present:
        card = Card(STEP_GERAETE, "Geräte", (), notes=("Keine verschiebbaren Geräte angegeben.",))
        return AppliancesProposal(consumers=(), card=card, annual_kwh=0.0)
    persons = int(haushalt["persons"])
    at_home = str(haushalt["at_home"])
    consumers: list[dict[str, Any]] = []
    items: list[Item] = []
    total = 0.0
    for appliance in present:
        consumer, item, annual = _consumer(appliance, values, persons, at_home, defaults)
        consumers.append(consumer)
        items += [
            item,
            absence_item(consumer["absent_mode_enabled"], f"{consumer['label']} bei Abwesenheit"),
        ]
        total += annual
    notes = [
        "Earnie darf den Start jedes Geräts im genannten Fenster verschieben; die Leistung ist "
        "die mittlere Leistung eines Laufs."
    ]
    card = Card(STEP_GERAETE, "Geräte", tuple(items), notes=tuple(notes))
    return AppliancesProposal(consumers=tuple(consumers), card=card, annual_kwh=total)
