"""Derivation of the house profile from the steps Haus and Haushalt (design § 5.1, § 5.2)."""
from __future__ import annotations

from typing import Any

from house_config.household_reference import DEVIATION_WARN_FRACTION, household_reference_kwh
from house_config.id_slug import slug_id
from house_config.netznutzung import default_netznutzung_config
from house_config.own_grid_fee import OWN_AREA, OWN_BASE_KEY
from house_config.tared_tariffs import region_label
from setup_assistant.proposal import (
    ORIGIN_ANSWER,
    ORIGIN_CALCULATED,
    Card,
    Item,
    fmt_number,
)
from setup_assistant.questions import AT_HOME, LANDS, OWN_GRID_AREA, STEP_HAUS, STEP_HAUSHALT

DEFAULT_HOUSE_LABEL = "Mein Haus"


def house_label(haus: dict[str, Any]) -> str:
    """„Haus <Ort>“ from the chosen place; „Mein Haus“ when the coordinates were typed in."""
    place = str(haus.get("place_label") or "").split(",")[0].strip()
    # „6850 Dornbirn“ → „Dornbirn“
    words = place.split()
    if len(words) > 1 and words[0].isdigit():
        place = " ".join(words[1:])
    return f"Haus {place}" if place else DEFAULT_HOUSE_LABEL


def _annual_kwh(
    haushalt: dict[str, Any], ev_kwh: float, heating_kwh: float
) -> tuple[float, Item, str | None]:
    """Bill value, or the household reference plus the EV and the electric heating."""
    persons = int(haushalt["persons"])
    household = household_reference_kwh(persons)
    reference = household + ev_kwh + heating_kwh
    bill = haushalt.get("annual_kwh")
    if bill is None:
        explanation = (
            f"Richtwert für {persons} Person{'en' if persons != 1 else ''} "
            "(Haushaltsstrom ohne Heizung)"
        )
        extras = [
            f"{fmt_number(kwh)} kWh {name}"
            for name, kwh in (("E-Auto", ev_kwh), ("Heizung", heating_kwh))
            if kwh > 0
        ]
        if extras:
            explanation = f"{fmt_number(household)} kWh {explanation} + " + " + ".join(extras)
        item = Item("Jahresverbrauch", f"{fmt_number(reference)} kWh", ORIGIN_CALCULATED, explanation)
        return reference, item, None
    annual = float(bill)
    item = Item("Jahresverbrauch", f"{fmt_number(annual)} kWh", ORIGIN_ANSWER, "Stromrechnung")
    deviation = (annual - reference) / reference
    note = None
    if abs(deviation) > DEVIATION_WARN_FRACTION:
        direction = "über" if deviation > 0 else "unter"
        parts = [name for name, kwh in (("E-Auto", ev_kwh), ("Heizung", heating_kwh)) if kwh > 0]
        with_ev = (" mit " + " und ".join(parts)) if parts else ""
        note = (
            f"Der Jahresverbrauch liegt {fmt_number(abs(deviation) * 100)} % {direction} dem "
            f"Richtwert für {persons} Personen{with_ev} ({fmt_number(reference)} kWh). Das ist "
            "möglich; prüfen Sie den Wert."
        )
    return annual, item, note


def derive_house(
    answers: dict[str, dict[str, Any]],
    *,
    grid_area_labels: dict[str, str],
    ev_annual_kwh: float = 0.0,
    heating_annual_kwh: float = 0.0,
) -> tuple[dict[str, Any], tuple[Card, Card]]:
    """House profile (stored format, without consumers) and the cards Haus and Haushalt.

    ``ev_annual_kwh`` (EV charged at home) and ``heating_annual_kwh`` (electric heating) are
    added to the household reference when no bill value is given; a bill value contains them.
    """
    haus = answers[STEP_HAUS]
    haushalt = answers[STEP_HAUSHALT]
    label = house_label(haus)
    annual, annual_item, annual_note = _annual_kwh(haushalt, ev_annual_kwh, heating_annual_kwh)
    land = str(haus["land"])
    netznutzung = default_netznutzung_config()
    own_grid = haus["grid_area_id"] == OWN_GRID_AREA
    if own_grid:
        # Resolved to the user grid area ``user_<profile id>`` by ``apply`` (id known there).
        netznutzung["area_id"] = OWN_AREA
        netznutzung[OWN_BASE_KEY] = float(haus["grid_own_cent_kwh"])
    else:
        netznutzung["area_id"] = str(haus["grid_area_id"])
    profile: dict[str, Any] = {
        "id": slug_id(label),
        "label": label,
        "annual_kwh": annual,
        "persons": int(haushalt["persons"]),
        "land": land,
        "latitude": float(haus["latitude"]),
        "longitude": float(haus["longitude"]),
        "netznutzung": netznutzung,
        "heating_enabled": False,
        "cooling_enabled": False,
        "vat_deductible": False,
        "consumers": [],
    }
    if haus.get("region"):
        profile["region"] = str(haus["region"])
    if haus.get("timezone_name"):
        profile["timezone_name"] = str(haus["timezone_name"])
    area_id = netznutzung["area_id"]
    place = str(haus.get("place_label") or "").strip()
    haus_items = [
        Item("Bezeichnung", label, ORIGIN_CALCULATED, "aus dem Ort"),
        Item("Ort", place or "Koordinaten von Hand", ORIGIN_ANSWER),
        Item(
            "Koordinaten",
            f"{fmt_number(profile['latitude'], 4)}, {fmt_number(profile['longitude'], 4)}",
            ORIGIN_ANSWER,
        ),
        Item("Land", LANDS[land], ORIGIN_ANSWER),
    ]
    if profile.get("region"):
        haus_items.append(
            Item(
                "Region (Feiertage)",
                region_label(land, profile["region"]),
                ORIGIN_CALCULATED,
                "aus dem Ort",
            )
        )
    if own_grid:
        haus_items.append(
            Item(
                "Netzentgelt",
                f"eigener Arbeitspreis {fmt_number(netznutzung[OWN_BASE_KEY], 2)} Cent/kWh",
                ORIGIN_ANSWER,
            )
        )
    else:
        haus_items.append(
            Item("Netzbereich", grid_area_labels.get(area_id, area_id), ORIGIN_ANSWER)
        )
    persons = int(haushalt["persons"])
    haushalt_items: tuple[Item, ...] = (
        Item("Personen", str(persons), ORIGIN_ANSWER),
        annual_item,
    )
    if haushalt.get("at_home"):
        haushalt_items += (
            Item("Tagsüber zu Hause", AT_HOME[haushalt["at_home"]], ORIGIN_ANSWER),
        )
    haus_card = Card(STEP_HAUS, "Haus", tuple(haus_items))
    haushalt_card = Card(
        STEP_HAUSHALT,
        "Haushalt",
        haushalt_items,
        notes=(annual_note,) if annual_note else (),
    )
    return profile, (haus_card, haushalt_card)
