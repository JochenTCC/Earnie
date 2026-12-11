"""Place search for the step Haus (design § 5.1, decision D6): Open-Meteo geocoding.

Only the typed search text and the country leave the machine. The service finds places and
many postcodes, not street addresses; the user then corrects the coordinates. No answer from
the service is a ``GeocoderError`` (the page shows it with the manual coordinate fields), never
a default position.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from opendata.http import Session, Transport, requests_transport

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
MAX_RESULTS = 10
TIMEOUT_S = 10.0
_ATTEMPTS = 2

# admin1 name of the geocoder -> holiday region code (house_config.tared_tariffs.holiday_regions).
_REGION_CODES: dict[str, dict[str, str]] = {
    "AT": {
        "Burgenland": "1",
        "Kärnten": "2",
        "Niederösterreich": "3",
        "Oberösterreich": "4",
        "Salzburg": "5",
        "Steiermark": "6",
        "Tirol": "7",
        "Vorarlberg": "8",
        "Wien": "9",
    },
    "DE": {
        "Baden-Württemberg": "BW",
        "Bayern": "BY",
        "Berlin": "BE",
        "Brandenburg": "BB",
        "Bremen": "HB",
        "Hamburg": "HH",
        "Hessen": "HE",
        "Mecklenburg-Vorpommern": "MV",
        "Niedersachsen": "NI",
        "Nordrhein-Westfalen": "NW",
        "Rheinland-Pfalz": "RP",
        "Saarland": "SL",
        "Sachsen": "SN",
        "Sachsen-Anhalt": "ST",
        "Schleswig-Holstein": "SH",
        "Thüringen": "TH",
    },
    "CH": {
        "Aargau": "AG",
        "Appenzell Innerrhoden": "AI",
        "Appenzell Ausserrhoden": "AR",
        "Bern": "BE",
        "Basel-Landschaft": "BL",
        "Basel-Stadt": "BS",
        "Freiburg": "FR",
        "Genf": "GE",
        "Glarus": "GL",
        "Graubünden": "GR",
        "Jura": "JU",
        "Luzern": "LU",
        "Neuenburg": "NE",
        "Nidwalden": "NW",
        "Obwalden": "OW",
        "St. Gallen": "SG",
        "Schaffhausen": "SH",
        "Solothurn": "SO",
        "Schwyz": "SZ",
        "Thurgau": "TG",
        "Tessin": "TI",
        "Uri": "UR",
        "Waadt": "VD",
        "Wallis": "VS",
        "Zug": "ZG",
        "Zürich": "ZH",
    },
}


class GeocoderError(RuntimeError):
    """The place search got no usable answer (German message for the page)."""


@dataclass(frozen=True)
class Place:
    label: str
    latitude: float
    longitude: float
    land: str
    region: str | None
    timezone_name: str


def region_code(land: str, admin1: str | None) -> str | None:
    """Holiday region code for the geocoder's ``admin1`` name; ``None`` when it is not known.

    Swiss names come as „Kanton Zürich“. The region is optional in the house profile; without
    it the grid area is chosen by hand.
    """
    if not admin1:
        return None
    name = admin1.strip()
    if land == "CH" and name.startswith("Kanton "):
        name = name[len("Kanton ") :]
    return _REGION_CODES.get(land, {}).get(name)


def _label(item: dict[str, Any]) -> str:
    parts = [str(item.get("name") or "").strip()]
    postcodes = item.get("postcodes") or []
    if postcodes:
        parts[0] = f"{postcodes[0]} {parts[0]}"
    for key in ("admin2", "admin1"):
        text = str(item.get(key) or "").strip()
        if text and text not in parts:
            parts.append(text)
    return ", ".join(part for part in parts if part)


def _place(item: dict[str, Any], land: str) -> Place | None:
    try:
        latitude = float(item["latitude"])
        longitude = float(item["longitude"])
        timezone_name = str(item["timezone"]).strip()
    except (KeyError, TypeError, ValueError):
        return None
    if item.get("country_code") != land or not timezone_name:
        return None
    return Place(
        label=_label(item),
        latitude=round(latitude, 5),
        longitude=round(longitude, 5),
        land=land,
        region=region_code(land, item.get("admin1")),
        timezone_name=timezone_name,
    )


def search_places(
    query: str, land: str, *, transport: Transport = requests_transport
) -> list[Place]:
    """Places in ``land`` matching ``query``; an empty list when the service knows none.

    Raises ``GeocoderError`` when the service does not answer or answers with an error.
    """
    text = str(query or "").strip()
    if len(text) < 2:
        raise GeocoderError("Bitte mindestens zwei Zeichen für die Ortssuche eingeben.")
    session = Session(timeout_s=TIMEOUT_S, transport=transport, attempts=_ATTEMPTS)
    params = {
        "name": text,
        "count": MAX_RESULTS,
        "language": "de",
        "format": "json",
        "countryCode": land,
    }
    try:
        payload = session.get_json(GEOCODING_URL, params)
    except Exception as exc:  # noqa: BLE001 — every failure is shown on the step
        raise GeocoderError(
            "Die Ortssuche (Open-Meteo) ist nicht erreichbar: "
            f"{exc}. Bitte die Koordinaten von Hand eingeben."
        ) from exc
    if not isinstance(payload, dict):
        raise GeocoderError("Die Ortssuche hat eine unerwartete Antwort geliefert.")
    results = payload.get("results") or []
    places = [_place(item, land) for item in results if isinstance(item, dict)]
    return [place for place in places if place is not None]
