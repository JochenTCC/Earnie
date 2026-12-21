"""The proposal: objects to create plus, per topic, a card with every value and its origin.

Design § 6. Derivations (``derive_*``) are pure: answers + type defaults → ``Proposal``. The
page shows the cards; ``apply`` writes ``profile``, the components and ``live_settings``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from setup_assistant.comparisons import TariffComparisonSet
from setup_assistant.questions import STEP_HAUS

ORIGIN_ANSWER = "answer"
ORIGIN_TYPE_DEFAULT = "type_default"
ORIGIN_CALCULATED = "calculated"
ORIGIN_LABELS: dict[str, str] = {
    ORIGIN_ANSWER: "Ihre Angabe",
    ORIGIN_TYPE_DEFAULT: "Typ-Vorgabe",
    ORIGIN_CALCULATED: "berechnet",
}


@dataclass(frozen=True)
class Item:
    """One shown value: ``value`` is already formatted for display."""

    label: str
    value: str
    origin: str
    explanation: str = ""

    def __post_init__(self) -> None:
        if self.origin not in ORIGIN_LABELS:
            raise ValueError(f"Unbekannte Herkunft '{self.origin}'.")


@dataclass(frozen=True)
class Card:
    step: str
    title: str
    items: tuple[Item, ...]
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Proposal:
    cards: tuple[Card, ...]
    profile: dict[str, Any]
    inverter: dict[str, Any] | None = None
    battery: dict[str, Any] | None = None
    pv_systems: tuple[dict[str, Any], ...] = ()
    wallbox: dict[str, Any] | None = None
    heating_system: dict[str, Any] | None = None
    pv_planned: tuple[dict[str, Any], ...] = ()
    battery_planned: dict[str, Any] | None = None
    # Comparison scenarios {"id", "label", "settings"} next to the Ist-Szenario.
    scenarios: tuple[dict[str, Any], ...] = ()
    live_settings: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    # Answers that contradict each other: shown, and „Übernehmen“ is refused until fixed.
    conflicts: tuple[str, ...] = ()


class IncompleteAnswersError(ValueError):
    """The interview still has gaps; ``gaps`` maps step id → German items."""

    def __init__(self, gaps: dict[str, list[str]]) -> None:
        self.gaps = gaps
        lines = [f"{step}: {item}" for step, items in gaps.items() for item in items]
        super().__init__("Antworten unvollständig — " + "; ".join(lines))


def fmt_number(value: float, decimals: int = 0) -> str:
    """German number format: thousands dot, decimal comma (``6050`` → ``6.050``)."""
    text = f"{float(value):,.{decimals}f}"
    return text.replace(",", "§").replace(".", ",").replace("§", ".")


HEATING_NOT_MODELLED = (
    "Die Heizung ist nicht berücksichtigt (Antwort „nicht betrachten“). Heizen Sie mit Strom, "
    "steckt dieser Strom im Jahresverbrauch als Grundlast."
)


def baseload_conflicts(annual_kwh: float, consumers_kwh: float) -> list[str]:
    """The modelled consumers must leave the minimum base load (``BASELOAD_MIN_FRACTION``)."""
    from house_config.baseload import BASELOAD_MIN_FRACTION

    if consumers_kwh <= float(annual_kwh) * (1.0 - BASELOAD_MIN_FRACTION):
        return []
    return [
        f"Geräte, E-Auto und Heizung brauchen zusammen {fmt_number(consumers_kwh)} kWh im Jahr, der "
        f"Jahresverbrauch ist {fmt_number(annual_kwh)} kWh. Für den übrigen Verbrauch "
        "(Kühlschrank, Licht, Kochen …) bleibt so nichts. Prüfen Sie den Jahresverbrauch, die "
        "Geräte, die Strecken oder die Heizung."
    ]


def build_proposal(
    answers: dict[str, dict[str, Any]],
    defaults: dict[str, Any],
    *,
    tariff_labels: dict[tuple[str, str], str],
    grid_area_labels: dict[str, str],
    dynamic_import_ids: frozenset[str],
    comparison: TariffComparisonSet | None = None,
) -> Proposal:
    """Proposal for complete ``answers`` (``IncompleteAnswersError`` when a step has gaps).

    ``tariff_labels`` maps ``("import" | "export", tariff_id)`` to the display label of the
    catalog; ``grid_area_labels`` maps area id to label; ``dynamic_import_ids`` are the
    catalog import tariffs with an hourly price (no comparison „mit dynamischem Tarif“ then).
    ``comparison``: fixed comparison tariffs instead of that rule (user test environment).
    """
    from setup_assistant.answers import missing_answers
    from setup_assistant.derive_appliances import derive_appliances
    from setup_assistant.derive_ev import derive_ev
    from setup_assistant.derive_heating import derive_heating
    from setup_assistant.derive_house import derive_house
    from setup_assistant.derive_plant import derive_plant
    from setup_assistant.derive_scenarios import comparison_conflicts, derive_scenarios
    from setup_assistant.derive_tariffs import derive_tariffs

    gaps = missing_answers(answers)
    if gaps:
        raise IncompleteAnswersError(gaps)
    ev = derive_ev(answers, defaults)
    heating = derive_heating(answers, defaults)
    profile, house_cards = derive_house(
        answers,
        grid_area_labels=grid_area_labels,
        ev_annual_kwh=ev.annual_kwh,
        heating_annual_kwh=heating.annual_electric_kwh,
    )
    if heating.thermal is not None:
        profile["heating_enabled"] = True
        profile["thermal"] = dict(heating.thermal)
    appliances = derive_appliances(answers, defaults)
    consumers = [dict(consumer) for consumer in appliances.consumers]
    if ev.consumer is not None:
        consumers.append(dict(ev.consumer))
    if heating.consumer is not None:
        consumers.append(dict(heating.consumer))
    profile["consumers"] = consumers
    conflicts = [
        *ev.conflicts,
        *baseload_conflicts(
            profile["annual_kwh"],
            appliances.annual_kwh + ev.annual_kwh + heating.annual_electric_kwh,
        ),
        *comparison_conflicts(
            comparison,
            grid_area_id=answers[STEP_HAUS]["grid_area_id"],
            grid_area_labels=grid_area_labels,
        ),
    ]
    plant = derive_plant(answers, defaults, annual_kwh=profile["annual_kwh"])
    tariff_settings, tariff_card, planned_export = derive_tariffs(
        answers, tariff_labels=tariff_labels
    )
    live_settings = {
        "house_profile_id": profile["id"],
        "battery_ids": [plant.battery["id"]] if plant.battery else [],
        "pv_system_ids": [field["id"] for field in plant.pv_systems],
        **tariff_settings,
    }
    scenarios, scenario_card = derive_scenarios(
        live_settings,
        pv_planned=plant.pv_planned,
        battery_planned=plant.battery_planned,
        planned_export=planned_export,
        import_is_dynamic=live_settings["import_tariff_id"] in dynamic_import_ids,
        land=profile["land"],
        defaults=defaults,
        tariff_labels=tariff_labels,
        comparison=comparison,
    )
    return Proposal(
        cards=(
            *house_cards,
            appliances.card,
            ev.card,
            heating.card,
            plant.card,
            tariff_card,
            scenario_card,
        ),
        profile=profile,
        inverter=plant.inverter,
        battery=plant.battery,
        pv_systems=plant.pv_systems,
        wallbox=ev.wallbox,
        heating_system=heating.system,
        pv_planned=plant.pv_planned,
        battery_planned=plant.battery_planned,
        scenarios=tuple(scenarios),
        live_settings=live_settings,
        notes=(HEATING_NOT_MODELLED,) if heating.system is None else (),
        conflicts=tuple(conflicts),
    )
