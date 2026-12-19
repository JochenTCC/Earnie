"""Steps and questions of the interview as data (design § 4).

Until the epic ParamRelevance ranks the inputs, the questions are chosen by judgement; they live
here so that a change is one edit. The page renders the steps in this order; the answer keys
are the ones of ``setup_assistant.answers``.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    intro: str


@dataclass(frozen=True)
class Question:
    id: str
    step: str
    text: str
    required: bool
    help: str = ""


STEP_HAUS = "haus"
STEP_HAUSHALT = "haushalt"
STEP_GERAETE = "geraete"
STEP_EAUTO = "eauto"
STEP_HEIZUNG = "heizung"
STEP_PV_BATTERIE = "pv_batterie"
STEP_STROM = "strom"
STEP_VORSCHLAG = "vorschlag"

STEPS: tuple[Step, ...] = (
    Step(
        STEP_HAUS,
        "Haus",
        "Wo steht das Haus? Earnie braucht den Ort für Sonnenstand, Wetter, Feiertage und "
        "das Netzentgelt.",
    ),
    Step(
        STEP_HAUSHALT,
        "Haushalt",
        "Wie viele Personen wohnen im Haus, und wie viel Strom braucht es im Jahr?",
    ),
    Step(
        STEP_GERAETE,
        "Geräte",
        "Welche dieser Geräte gibt es im Haus? Earnie kann ihren Start in günstige Stunden "
        "verschieben. Kühlschrank, Herd und Licht stecken im Grundverbrauch und werden nicht "
        "abgefragt.",
    ),
    Step(
        STEP_EAUTO,
        "E-Auto",
        "Wird zu Hause ein E-Auto geladen? Aus den Strecken und den Zeiten, zu denen das Auto "
        "zu Hause steht, berechnet Earnie, wie viel es laden muss und wann es darf.",
    ),
    Step(
        STEP_HEIZUNG,
        "Heizung",
        "Womit wird das Haus geheizt? Earnie rechnet den Wärmebedarf aus Wohnfläche, "
        "Gebäudezustand und Personen (Warmwasser); eine Wärmepumpe plant es mit.",
    ),
    Step(
        STEP_PV_BATTERIE,
        "PV und Batterie",
        "Hat das Haus eine PV-Anlage oder eine Batterie? Mit „planen“ rechnet Earnie zum "
        "Vergleich ein Szenario mit einer geplanten Anlage.",
    ),
    Step(
        STEP_STROM,
        "Strom",
        "Was kostet der Strom aus dem Netz, und was bekommen Sie für eingespeisten Strom?",
    ),
    Step(
        STEP_VORSCHLAG,
        "Vorschlag",
        "Das leitet Earnie aus Ihren Antworten ab. Prüfen Sie die Werte und übernehmen Sie "
        "sie; danach können Sie alles in den Formularen des Hauskonfigurators ändern.",
    ),
)
STEP_IDS: tuple[str, ...] = tuple(step.id for step in STEPS)

QUESTIONS: tuple[Question, ...] = (
    Question("land", STEP_HAUS, "Land", True),
    Question(
        "place",
        STEP_HAUS,
        "Ort",
        True,
        "Ortsname eingeben und einen Treffer wählen. Straßenadressen findet die Suche nicht; "
        "Ihr Haus markieren Sie danach auf der Karte oder über die Koordinaten.",
    ),
    Question("grid_area_id", STEP_HAUS, "Netzbetreiber (Netzbereich)", True),
    Question("persons", STEP_HAUSHALT, "Personen im Haushalt", True),
    Question(
        "annual_kwh",
        STEP_HAUSHALT,
        "Jahresverbrauch laut Stromrechnung (kWh)",
        False,
        "Leer lassen, wenn Sie ihn nicht wissen: Earnie nimmt dann einen Richtwert für die "
        "Haushaltsgröße.",
    ),
    Question(
        "at_home",
        STEP_HAUSHALT,
        "Ist werktags tagsüber jemand zu Hause?",
        False,
        "Bestimmt, wann Waschmaschine, Trockner und Geschirrspüler typischerweise laufen.",
    ),
    Question("appliances", STEP_GERAETE, "Vorhandene Geräte", False),
    Question("has_ev", STEP_EAUTO, "E-Auto vorhanden?", True),
    Question("size", STEP_EAUTO, "Größe des Autos", True),
    Question("km_workday", STEP_EAUTO, "Strecke an einem Werktag (km)", True),
    Question("km_weekend", STEP_EAUTO, "Strecke an einem Wochenendtag (km)", True),
    Question("leaves_hour", STEP_EAUTO, "Werktags weg ab (Uhrzeit)", True),
    Question("back_hour", STEP_EAUTO, "Werktags zurück um (Uhrzeit)", True),
    Question("connection", STEP_EAUTO, "Laden an", True),
    Question("heat_source", STEP_HEIZUNG, "Heizung", True),
    Question("living_area_m2", STEP_HEIZUNG, "Beheizte Wohnfläche (m²)", True),
    Question("building_age", STEP_HEIZUNG, "Zustand des Gebäudes", True),
    Question(
        "heating_power_kw",
        STEP_HEIZUNG,
        "Heizleistung (kW, thermisch)",
        False,
        "Steht auf dem Typenschild oder in der Heizlastberechnung. Leer lassen: Earnie schätzt "
        "sie aus dem Wärmebedarf.",
    ),
    Question("has_pv", STEP_PV_BATTERIE, "PV-Anlage vorhanden?", True),
    Question("kwp", STEP_PV_BATTERIE, "Leistung (kWp)", True),
    Question("direction", STEP_PV_BATTERIE, "Ausrichtung der Module", True),
    Question("pitch", STEP_PV_BATTERIE, "Dachneigung", True),
    Question("has_battery", STEP_PV_BATTERIE, "Batterie vorhanden?", True),
    Question("capacity_kwh", STEP_PV_BATTERIE, "Nutzbare Kapazität der Batterie (kWh)", True),
    Question("import_tariff_id", STEP_STROM, "Stromtarif (Bezug)", True),
    Question("export_tariff_id", STEP_STROM, "Einspeisetarif", True),
)

# Choices: answer value -> German label.
LANDS: dict[str, str] = {"AT": "Österreich", "DE": "Deutschland", "CH": "Schweiz"}
YES_NO: dict[str, str] = {"yes": "ja", "no": "nein"}
# PV and battery: „planen“ = not there, compare a planned one in an extra scenario (design § 5.5).
PLAN = "plan"
YES_NO_PLAN: dict[str, str] = {**YES_NO, PLAN: "planen"}
AT_HOME: dict[str, str] = {"yes": "ja", "partly": "teilweise", "no": "nein"}
# Appliances Earnie can shift (step Geräte): id -> German label (also the consumer label).
APPLIANCES: dict[str, str] = {
    "washing_machine": "Waschmaschine",
    "dryer": "Wäschetrockner",
    "dishwasher": "Geschirrspüler",
}
ENERGY_CLASSES: tuple[str, ...] = ("A", "B", "C", "D", "E", "F", "G")
UNKNOWN_CLASS = "unknown"
AGE_BANDS: dict[str, str] = {
    "new": "neu (bis 2 Jahre)",
    "up_to_10_years": "bis 10 Jahre",
    "older": "älter",
}

# EV size class (type defaults ev.sizes) or own values -> German label.
OWN_EV = "own"
EV_SIZES: dict[str, str] = {
    "small": "Kleinwagen",
    "compact": "Kompaktklasse",
    "suv": "SUV / Mittelklasse",
    "van": "Van / Bus",
    OWN_EV: "eigene Werte (Akku und Verbrauch)",
}
# Charging connection (type defaults ev.connections) -> German label.
EV_CONNECTIONS: dict[str, str] = {
    "socket": "Haushaltssteckdose (2,3 kW)",
    "wallbox_3_7": "Wallbox 3,7 kW (einphasig)",
    "wallbox_11": "Wallbox 11 kW",
    "wallbox_22": "Wallbox 22 kW",
}

# Heat source answer -> (German label, stored heat_source). „none“ = heating not considered.
NO_HEATING = "none"
HEAT_SOURCES: dict[str, tuple[str, dict[str, str] | None]] = {
    "heat_pump_luft": ("Wärmepumpe Luft", {"type": "heat_pump", "heat_pump_type": "luft"}),
    "heat_pump_erde": ("Wärmepumpe Erdreich (Sole)", {"type": "heat_pump", "heat_pump_type": "erde"}),
    "heat_pump_grundwasser": (
        "Wärmepumpe Grundwasser",
        {"type": "heat_pump", "heat_pump_type": "grundwasser"},
    ),
    "electric_direct": ("Stromdirektheizung", {"type": "electric_direct"}),
    "gas": ("Gas", {"type": "gas"}),
    "oil": ("Öl", {"type": "oil"}),
    "pellets": ("Pellets", {"type": "pellets"}),
    "wood": ("Stückholz", {"type": "wood"}),
    "district_heat": ("Fernwärme", {"type": "district_heat"}),
    NO_HEATING: ("nicht betrachten", None),
}
# Building state -> label; the building class comes from the type defaults (heating).
BUILDING_AGES: dict[str, str] = {
    "passive": "Passivhaus",
    "new": "Neubau oder umfassend saniert",
    "existing": "Bestand, teilweise saniert",
    "old": "Altbau, unsaniert",
}

# Compass point -> (label, pv_azimuth in degrees: 0 = south, -90 = east, 90 = west).
DIRECTIONS: dict[str, tuple[str, float]] = {
    "N": ("Nord", 180.0),
    "NO": ("Nordost", -135.0),
    "O": ("Ost", -90.0),
    "SO": ("Südost", -45.0),
    "S": ("Süd", 0.0),
    "SW": ("Südwest", 45.0),
    "W": ("West", 90.0),
    "NW": ("Nordwest", 135.0),
}
# Direction as an angle instead of a compass point (``azimuth_deg``, same convention).
CUSTOM_DIRECTION = "custom"
DIRECTION_CHOICES: dict[str, str] = {
    **{key: label for key, (label, _azimuth) in DIRECTIONS.items()},
    CUSTOM_DIRECTION: "eigener Winkel",
}
# Roof pitch band -> label; the degrees come from the type defaults (pv.tilt_deg).
PITCHES: dict[str, str] = {
    "flat": "flach (Flachdach mit Aufständerung)",
    "normal": "normal",
    "steep": "steil",
    "custom": "eigener Winkel",
}

# Own fixed price (``__user_fixed__``) in the tariff choice.
OWN_PRICE = "own_price"
# Own grid fee (work price) instead of a catalog grid area; the house profile then refers to
# its user grid area ``user_<profile id>`` (``house_config.own_grid_fee``).
OWN_GRID_AREA = "own_grid_area"


def step_index(step_id: str) -> int:
    """Position of ``step_id`` in ``STEPS`` (``ValueError`` for an unknown step)."""
    try:
        return STEP_IDS.index(step_id)
    except ValueError:
        raise ValueError(f"Unbekannter Schritt '{step_id}'.") from None


def questions_of(step_id: str) -> tuple[Question, ...]:
    step_index(step_id)
    return tuple(q for q in QUESTIONS if q.step == step_id)
