"""Derivation of the EV (step E-Auto) → ``ev`` consumer and its wallbox (design § 5.4).

Size class (or own values) gives the usable battery and the consumption; the daily distances
give the rest SoC on arrival; „weg ab“ / „zurück um“ give the weekday charging window; the
connection gives phases, current and charging losses. A distance the usable band cannot cover
is a conflict with the numbers, never trimmed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from house_config.ev_profile import estimate_ev_annual_kwh
from setup_assistant.proposal import (
    ORIGIN_ANSWER,
    ORIGIN_CALCULATED,
    ORIGIN_TYPE_DEFAULT,
    Card,
    Item,
    fmt_number,
)
from setup_assistant.questions import EV_CONNECTIONS, EV_SIZES, OWN_EV, STEP_EAUTO

EV_LABEL = "E-Auto"
WALLBOX_LABEL = "Wallbox"


@dataclass(frozen=True)
class EvProposal:
    consumer: dict[str, Any] | None
    wallbox: dict[str, Any] | None
    card: Card
    annual_kwh: float
    conflicts: tuple[str, ...]


@dataclass(frozen=True)
class _Car:
    capacity_kwh: float
    consumption_kwh_100km: float
    origin: str
    explanation: str


def _car(values: dict[str, Any], ev: dict[str, Any]) -> _Car:
    size = values["size"]
    if size == OWN_EV:
        return _Car(
            float(values["capacity_kwh"]),
            float(values["consumption_kwh_100km"]),
            ORIGIN_ANSWER,
            "eigene Werte",
        )
    rules = ev["sizes"][size]
    # ADAC values include the wallbox losses; the car's own consumption is what leaves the battery.
    consumption = float(rules["adac_kwh_100km"]) * float(ev["adac_wallbox_efficiency"])
    return _Car(
        float(rules["usable_capacity_kwh"]),
        round(consumption, 1),
        ORIGIN_TYPE_DEFAULT,
        f"Median der ADAC-Tests für „{EV_SIZES[size]}“",
    )


def _rest_soc(km: float, car: _Car, target_soc: float) -> float:
    used_percent = km * car.consumption_kwh_100km / 100.0 / car.capacity_kwh * 100.0
    return round(target_soc - used_percent, 1)


def range_conflicts(values: dict[str, Any], defaults: dict[str, Any]) -> list[str]:
    """German messages for distances beyond the usable band (empty when they fit)."""
    if values.get("has_ev") != "yes":
        return []
    ev = defaults["ev"]
    car = _car(values, ev)
    target = float(ev["target_soc_percent"])
    floor = float(ev["min_rest_soc_percent"])
    usable = (target - floor) / 100.0 * car.capacity_kwh
    out: list[str] = []
    for key, label in (("km_workday", "an einem Werktag"), ("km_weekend", "an einem Wochenendtag")):
        km = float(values[key])
        need = km * car.consumption_kwh_100km / 100.0
        if need > usable + 1e-9:
            out.append(
                f"{fmt_number(km)} km {label} brauchen {fmt_number(need, 1)} kWh, das Auto hat "
                f"zwischen Ladeziel {fmt_number(target)} % und Rest {fmt_number(floor)} % nur "
                f"{fmt_number(usable, 1)} kWh nutzbar. Earnie plant nur Laden zu Hause; prüfen "
                "Sie Strecke, Akku und Verbrauch."
            )
    return out


def derive_ev(answers: dict[str, dict[str, Any]], defaults: dict[str, Any]) -> EvProposal:
    values = answers[STEP_EAUTO]
    if values.get("has_ev") != "yes":
        card = Card(STEP_EAUTO, "E-Auto", (), notes=("Kein E-Auto, das zu Hause lädt.",))
        return EvProposal(None, None, card, 0.0, ())
    ev = defaults["ev"]
    car = _car(values, ev)
    target = float(ev["target_soc_percent"])
    connection = ev["connections"][values["connection"]]
    weekend_hours = ev["weekend"]
    km_workday = float(values["km_workday"])
    km_weekend = float(values["km_weekend"])
    leaves = int(values["leaves_hour"])
    back = int(values["back_hour"])
    efficiency = float(connection["charging_efficiency"])
    wallbox = {
        "id": "wallbox",
        "label": WALLBOX_LABEL,
        "voltage_v": float(ev["voltage_v"]),
        "phases": int(connection["phases"]),
        "min_current_a": float(ev["car"]["min_current_a"]),
        "max_current_a": float(connection["max_current_a"]),
    }
    consumer = {
        "id": "e_auto",
        "label": EV_LABEL,
        "type": "ev",
        "battery_capacity_kwh": car.capacity_kwh,
        "phases": int(ev["car"]["phases"]),
        "min_current_a": float(ev["car"]["min_current_a"]),
        "max_current_a": float(ev["car"]["max_current_a"]),
        "charging_schedule": {
            "target_soc_percent": target,
            "charging_efficiency": efficiency,
            "weekday": {
                "car_available_from_hour": back,
                "ready_by_hour": leaves,
                "daily_rest_soc": _rest_soc(km_workday, car, target),
            },
            "weekend": {
                "car_available_from_hour": int(weekend_hours["car_available_from_hour"]),
                "ready_by_hour": int(weekend_hours["ready_by_hour"]),
                "daily_rest_soc": _rest_soc(km_weekend, car, target),
            },
        },
        # ``apply`` points this to the wallbox id it writes.
        "wallbox_assignment": {"mode": "fixed", "wallbox_id": wallbox["id"]},
    }
    annual = float(estimate_ev_annual_kwh(consumer))
    power_kw = wallbox["phases"] * wallbox["max_current_a"] * wallbox["voltage_v"] / 1000.0
    weekday = consumer["charging_schedule"]["weekday"]
    weekend = consumer["charging_schedule"]["weekend"]
    items = (
        Item("Größe", EV_SIZES[values["size"]], ORIGIN_ANSWER),
        Item(
            "Akku (nutzbar)", f"{fmt_number(car.capacity_kwh, 1)} kWh", car.origin, car.explanation
        ),
        Item(
            "Verbrauch",
            f"{fmt_number(car.consumption_kwh_100km, 1)} kWh/100 km",
            car.origin,
            car.explanation + ("" if car.origin == ORIGIN_ANSWER else ", ohne Ladeverluste"),
        ),
        Item(
            "Strecke",
            f"werktags {fmt_number(km_workday)} km · am Wochenende {fmt_number(km_weekend)} km",
            ORIGIN_ANSWER,
        ),
        Item(
            "Laden werktags",
            f"ab {back:02d}:00 bis {leaves:02d}:00 Uhr · Ankunft mit {fmt_number(weekday['daily_rest_soc'], 1)} %",
            ORIGIN_CALCULATED,
            "Zeiten aus Ihren Angaben, Rest aus Strecke und Verbrauch",
        ),
        Item(
            "Laden am Wochenende",
            f"ab {weekend['car_available_from_hour']:02d}:00 bis {weekend['ready_by_hour']:02d}:00 Uhr · "
            f"Ankunft mit {fmt_number(weekend['daily_rest_soc'], 1)} %",
            ORIGIN_TYPE_DEFAULT,
            "Zeiten als Typ-Vorgabe, Rest aus Strecke und Verbrauch",
        ),
        Item("Ladeziel", f"{fmt_number(target)} %", ORIGIN_TYPE_DEFAULT),
        Item(
            "Laden an",
            f"{EV_CONNECTIONS[values['connection']]} · {wallbox['phases']}-phasig "
            f"{fmt_number(wallbox['max_current_a'])} A · bis {fmt_number(power_kw, 1)} kW",
            ORIGIN_ANSWER,
        ),
        Item(
            "Ladeverluste",
            f"{fmt_number((1.0 - efficiency) * 100.0, 1)} %",
            ORIGIN_TYPE_DEFAULT,
            "ADAC-Messung für diese Ladeleistung",
        ),
        Item(
            "Strom im Jahr",
            f"{fmt_number(annual)} kWh",
            ORIGIN_CALCULATED,
            "aus den Strecken, mit Ladeverlusten",
        ),
    )
    notes = (
        "Earnie plant das Laden zu Hause im genannten Fenster; Laden unterwegs ist nicht "
        "abgebildet. Ein zweites Auto legen Sie im Hauskonfigurator an.",
    )
    card = Card(STEP_EAUTO, "E-Auto", items, notes=notes)
    return EvProposal(
        consumer, wallbox, card, annual, tuple(range_conflicts(values, defaults))
    )
