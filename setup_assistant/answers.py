"""Answers of the interview: ``setup_assistant.json`` in the config folder (design § 8).

The file holds what the user answered, not model values, plus the ids of the objects the
assistant created (``created``), so that a later apply replaces only its own objects. Answers
may be incomplete while the interview runs; ``missing_answers`` says what a step still needs.
An unknown key or a value of the wrong kind is an error, not dropped.
"""
from __future__ import annotations

import json
import math
import os
from typing import Any

from setup_assistant.questions import (
    AGE_BANDS,
    APPLIANCES,
    AT_HOME,
    CUSTOM_DIRECTION,
    DIRECTION_CHOICES,
    ENERGY_CLASSES,
    EV_CONNECTIONS,
    EV_SIZES,
    OWN_EV,
    STEP_EAUTO,
    BUILDING_AGES,
    HEAT_SOURCES,
    NO_HEATING,
    STEP_HEIZUNG,
    STEP_GERAETE,
    UNKNOWN_CLASS,
    LANDS,
    OWN_GRID_AREA,
    OWN_PRICE,
    PITCHES,
    PLAN,
    YES_NO_PLAN,
    STEP_HAUS,
    STEP_HAUSHALT,
    STEP_PV_BATTERIE,
    STEP_STROM,
    YES_NO,
)

FORMAT_VERSION = 1
FILE_NAME = "setup_assistant.json"

_TEXT = "text"
_NUMBER = "number"
_INTEGER = "integer"
_PV_FIELDS = "pv_fields"

# One PV field. The first field lies flat in the section ``pv_batterie``, the further ones are
# the list ``more_pv_fields`` (files with one field stay valid); read both with ``pv_fields``.
_PV_FIELD: dict[str, tuple[str, Any]] = {
    "kwp": (_NUMBER, None),
    "direction": (_TEXT, tuple(DIRECTION_CHOICES)),
    "azimuth_deg": (_NUMBER, None),
    "pitch": (_TEXT, tuple(PITCHES)),
    "tilt_deg": (_NUMBER, None),
}
MORE_PV_FIELDS = "more_pv_fields"

# section -> key -> (kind, allowed values or None)
_FIELDS: dict[str, dict[str, tuple[str, Any]]] = {
    STEP_HAUS: {
        "land": (_TEXT, tuple(LANDS)),
        "place_query": (_TEXT, None),
        "place_label": (_TEXT, None),
        "latitude": (_NUMBER, None),
        "longitude": (_NUMBER, None),
        "region": (_TEXT, None),
        "timezone_name": (_TEXT, None),
        "grid_area_id": (_TEXT, None),
        "grid_own_cent_kwh": (_NUMBER, None),
    },
    STEP_HAUSHALT: {
        "persons": (_INTEGER, None),
        "annual_kwh": (_NUMBER, None),
        "at_home": (_TEXT, tuple(AT_HOME)),
    },
    STEP_GERAETE: {
        field: spec
        for appliance in APPLIANCES
        for field, spec in (
            (appliance, (_TEXT, tuple(YES_NO))),
            (f"{appliance}_class", (_TEXT, (*ENERGY_CLASSES, UNKNOWN_CLASS))),
            (f"{appliance}_age", (_TEXT, tuple(AGE_BANDS))),
        )
    },
    STEP_EAUTO: {
        "has_ev": (_TEXT, tuple(YES_NO)),
        "size": (_TEXT, tuple(EV_SIZES)),
        "capacity_kwh": (_NUMBER, None),
        "consumption_kwh_100km": (_NUMBER, None),
        "km_workday": (_NUMBER, None),
        "km_weekend": (_NUMBER, None),
        "leaves_hour": (_INTEGER, None),
        "back_hour": (_INTEGER, None),
        "connection": (_TEXT, tuple(EV_CONNECTIONS)),
    },
    STEP_HEIZUNG: {
        "heat_source": (_TEXT, tuple(HEAT_SOURCES)),
        "living_area_m2": (_NUMBER, None),
        "building_age": (_TEXT, tuple(BUILDING_AGES)),
        "heating_power_kw": (_NUMBER, None),
    },
    STEP_PV_BATTERIE: {
        "has_pv": (_TEXT, tuple(YES_NO_PLAN)),
        **_PV_FIELD,
        MORE_PV_FIELDS: (_PV_FIELDS, None),
        "has_battery": (_TEXT, tuple(YES_NO_PLAN)),
        "capacity_kwh": (_NUMBER, None),
    },
    STEP_STROM: {
        "import_tariff_id": (_TEXT, None),
        "import_cent_kwh": (_NUMBER, None),
        "export_tariff_id": (_TEXT, None),
        "export_cent_kwh": (_NUMBER, None),
    },
}
CREATED_KEYS: tuple[str, ...] = (
    "house_profile_id",
    "inverter_id",
    "battery_id",
    "pv_system_id",
    "wallbox_id",
    "heating_system_id",
    "pv_planned_id",
    "battery_planned_id",
    "consumer_ids",
    "scenario_ids",
    "more_pv_system_ids",
    "more_pv_planned_ids",
)
_CREATED_LISTS = ("consumer_ids", "scenario_ids", "more_pv_system_ids", "more_pv_planned_ids")


def empty_answers() -> dict[str, dict[str, Any]]:
    return {section: {} for section in _FIELDS}


def pv_fields(values: dict[str, Any]) -> list[dict[str, Any]]:
    """The PV fields of the section ``pv_batterie`` in order (at least the first one)."""
    first = {key: values.get(key) for key in _PV_FIELD}
    return [first, *(dict(field) for field in values.get(MORE_PV_FIELDS) or [])]


def set_pv_fields(values: dict[str, Any], fields: list[dict[str, Any]]) -> None:
    """Store ``fields`` (at least one) in the section ``pv_batterie``."""
    if not fields:
        raise ValueError("Mindestens ein PV-Feld erwartet.")
    for key in _PV_FIELD:
        values[key] = fields[0].get(key)
    values[MORE_PV_FIELDS] = [{key: f.get(key) for key in _PV_FIELD} for f in fields[1:]]


def _check_pv_fields(where: str, value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{where} muss eine Liste von PV-Feldern sein.")
    out: list[dict[str, Any]] = []
    for number, item in enumerate(value, start=2):
        unknown = sorted(set(item) - set(_PV_FIELD))
        if unknown:
            raise ValueError(f"{where}: unbekanntes Feld '{unknown[0]}' in PV-Feld {number}.")
        out.append(
            {
                key: _checked(f"{where} (PV-Feld {number}).{key}", _PV_FIELD[key], item.get(key))
                for key in _PV_FIELD
            }
        )
    return out


def _check_value(section: str, key: str, value: Any) -> Any:
    return _checked(f"{FILE_NAME}: {section}.{key}", _FIELDS[section][key], value)


def _checked(where: str, spec: tuple[str, Any], value: Any) -> Any:
    kind, allowed = spec
    if value is None:
        return None
    if kind == _PV_FIELDS:
        return _check_pv_fields(where, value)
    if kind == _TEXT:
        if not isinstance(value, str):
            raise ValueError(f"{where} muss Text sein (ist {value!r}).")
        if allowed is not None and value not in allowed:
            raise ValueError(f"{where} '{value}' ungültig. Erlaubt: {', '.join(allowed)}.")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where} muss eine Zahl sein (ist {value!r}).")
    if not math.isfinite(float(value)):
        raise ValueError(f"{where} muss endlich sein (ist {value!r}).")
    if kind == _INTEGER:
        if float(value) != int(value):
            raise ValueError(f"{where} muss eine ganze Zahl sein (ist {value!r}).")
        return int(value)
    return float(value)


def normalize_answers(raw: Any) -> dict[str, dict[str, Any]]:
    """Checked copy of the ``answers`` object (sections may be partial)."""
    if not isinstance(raw, dict):
        raise ValueError(f"{FILE_NAME}: answers muss ein Objekt sein.")
    unknown = sorted(set(raw) - set(_FIELDS))
    if unknown:
        raise ValueError(f"{FILE_NAME}: unbekannter Abschnitt '{unknown[0]}' in answers.")
    out = empty_answers()
    for section, values in raw.items():
        if not isinstance(values, dict):
            raise ValueError(f"{FILE_NAME}: answers.{section} muss ein Objekt sein.")
        for key, value in values.items():
            if key not in _FIELDS[section]:
                raise ValueError(f"{FILE_NAME}: unbekanntes Feld '{section}.{key}'.")
            out[section][key] = _check_value(section, key, value)
    return out


def _created_value(key: str, value: Any) -> str | list[str]:
    if key in _CREATED_LISTS:
        if not isinstance(value, list) or not all(
            isinstance(item, str) and item.strip() for item in value
        ):
            raise ValueError(f"{FILE_NAME}: created.{key} muss eine Liste von Kennungen sein.")
        return [item.strip() for item in value]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{FILE_NAME}: created.{key} muss eine Kennung sein.")
    return value.strip()


def normalize_created(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{FILE_NAME}: created muss ein Objekt sein.")
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in CREATED_KEYS:
            raise ValueError(f"{FILE_NAME}: unbekanntes Feld 'created.{key}'.")
        if value is not None:
            out[key] = _created_value(key, value)
    return out


def load_answers_document(path: str) -> dict[str, Any]:
    """``{"answers": …, "created": …}`` from ``path``; a missing file is an empty interview."""
    if not os.path.isfile(path):
        return {"answers": empty_answers(), "created": {}}
    with open(path, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    if not isinstance(doc, dict):
        raise ValueError(f"{FILE_NAME} enthält kein JSON-Objekt.")
    version = doc.get("format_version")
    if version != FORMAT_VERSION:
        raise ValueError(
            f"{FILE_NAME}: format_version {version!r} wird nicht unterstützt "
            f"(erwartet {FORMAT_VERSION})."
        )
    unknown = sorted(set(doc) - {"format_version", "answers", "created", "earnie_data_model"})
    if unknown:
        raise ValueError(f"{FILE_NAME}: unbekanntes Feld '{unknown[0]}'.")
    return {
        "answers": normalize_answers(doc.get("answers", {})),
        "created": normalize_created(doc.get("created", {})),
    }


def save_answers_document(path: str, answers: dict, created: dict) -> None:
    """Write answers and created ids (checked first; same atomic writer as the config files)."""
    from settings.json_io import write_json_dict

    doc = {
        "format_version": FORMAT_VERSION,
        "answers": normalize_answers(answers),
        "created": normalize_created(created),
    }
    write_json_dict(path, doc)


def _positive(value: Any) -> bool:
    return value is not None and float(value) > 0.0


def _missing_haus(values: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not values.get("land"):
        missing.append("Land wählen")
    if values.get("latitude") is None or values.get("longitude") is None:
        missing.append("Ort suchen und wählen oder Koordinaten eingeben")
    area = values.get("grid_area_id")
    if not area:
        missing.append("Netzbetreiber (Netzbereich) wählen")
    elif area == OWN_GRID_AREA:
        cent = values.get("grid_own_cent_kwh")
        if cent is None or float(cent) < 0.0:
            missing.append("Eigenes Netzentgelt (Cent/kWh, 0 oder mehr) eingeben")
    return missing


def present_appliances(geraete: dict[str, Any]) -> list[str]:
    """Appliance ids answered with „ja“ (an unanswered appliance is not there)."""
    return [appliance for appliance in APPLIANCES if geraete.get(appliance) == "yes"]


def _missing_haushalt(values: dict[str, Any], *, has_appliances: bool) -> list[str]:
    missing: list[str] = []
    persons = values.get("persons")
    if persons is None or int(persons) < 1:
        missing.append("Personen im Haushalt angeben (mindestens 1)")
    annual = values.get("annual_kwh")
    if annual is not None and float(annual) <= 0.0:
        missing.append("Jahresverbrauch muss größer als 0 sein oder leer bleiben")
    if has_appliances and not values.get("at_home"):
        missing.append("Angeben, ob werktags tagsüber jemand zu Hause ist")
    return missing


def _missing_geraete(values: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for appliance in present_appliances(values):
        label = APPLIANCES[appliance]
        energy_class = values.get(f"{appliance}_class")
        if not energy_class:
            missing.append(f"{label}: Effizienzklasse wählen (oder „weiß ich nicht“)")
        elif energy_class == UNKNOWN_CLASS and not values.get(f"{appliance}_age"):
            missing.append(f"{label}: Alter wählen")
    return missing


def _valid_hour(value: Any) -> bool:
    return value is not None and 0 <= int(value) <= 23


def _missing_ev_size(values: dict[str, Any]) -> list[str]:
    size = values.get("size")
    if not size:
        return ["Größe des Autos wählen (oder eigene Werte)"]
    if size != OWN_EV:
        return []
    missing: list[str] = []
    if not _positive(values.get("capacity_kwh")):
        missing.append("Nutzbare Akkukapazität in kWh angeben")
    if not _positive(values.get("consumption_kwh_100km")):
        missing.append("Verbrauch in kWh/100 km angeben")
    return missing


def _missing_eauto(values: dict[str, Any]) -> list[str]:
    has_ev = values.get("has_ev")
    if has_ev is None:
        return ["Angeben, ob zu Hause ein E-Auto geladen wird"]
    if has_ev != "yes":
        return []
    missing = _missing_ev_size(values)
    for key, label in (("km_workday", "einem Werktag"), ("km_weekend", "einem Wochenendtag")):
        km = values.get(key)
        if km is None or float(km) < 0.0:
            missing.append(f"Strecke an {label} in km angeben (0 oder mehr)")
    leaves, back = values.get("leaves_hour"), values.get("back_hour")
    if not _valid_hour(leaves) or not _valid_hour(back):
        missing.append("Uhrzeiten (weg ab, zurück um) angeben")
    elif int(leaves) == int(back):
        missing.append("„Weg ab“ und „zurück um“ müssen verschiedene Uhrzeiten sein")
    if not values.get("connection"):
        missing.append("Wählen, woran das Auto lädt")
    return missing


def _missing_heizung(values: dict[str, Any]) -> list[str]:
    source = values.get("heat_source")
    if not source:
        return ["Heizung wählen (oder „nicht betrachten“)"]
    if source == NO_HEATING:
        return []
    missing: list[str] = []
    if not _positive(values.get("living_area_m2")):
        missing.append("Beheizte Wohnfläche in m² angeben")
    if not values.get("building_age"):
        missing.append("Zustand des Gebäudes wählen")
    power = values.get("heating_power_kw")
    if power is not None and float(power) <= 0.0:
        missing.append("Heizleistung muss größer als 0 sein oder leer bleiben")
    return missing


def _missing_pv_power(has_pv: str, kwp: Any, *, only_field: bool) -> list[str]:
    # The rule of thumb sizes the whole planned system; with several fields each needs its power.
    if has_pv == PLAN and only_field:
        if kwp is not None and float(kwp) <= 0.0:
            return ["Geplante PV-Leistung muss größer als 0 sein oder leer bleiben"]
        return []
    return [] if _positive(kwp) else ["Leistung in kWp angeben"]


def _missing_pv_direction(values: dict[str, Any]) -> list[str]:
    direction = values.get("direction")
    if not direction:
        return ["Ausrichtung der Module wählen"]
    if direction == CUSTOM_DIRECTION:
        azimuth = values.get("azimuth_deg")
        if azimuth is None or not -180.0 <= float(azimuth) <= 180.0:
            return ["Ausrichtung als Winkel zwischen −180° und 180° angeben"]
    return []


def _missing_pv_pitch(values: dict[str, Any]) -> list[str]:
    pitch = values.get("pitch")
    if not pitch:
        return ["Dachneigung wählen"]
    if pitch == "custom":
        tilt = values.get("tilt_deg")
        if tilt is None or not 0.0 <= float(tilt) <= 90.0:
            return ["Eigenen Neigungswinkel zwischen 0° und 90° angeben"]
    return []


def _missing_pv(values: dict[str, Any]) -> list[str]:
    has_pv = values.get("has_pv")
    if has_pv is None:
        return ["Angeben, ob eine PV-Anlage vorhanden ist"]
    if has_pv not in ("yes", PLAN):
        return []
    fields = pv_fields(values)
    return [
        f"PV-Feld {number}: {gap}"
        for number, field in enumerate(fields, start=1)
        for gap in pv_field_gaps(has_pv, field, only_field=len(fields) == 1)
    ]


def pv_field_gaps(has_pv: str, field: dict[str, Any], *, only_field: bool) -> list[str]:
    """What one PV field still needs (empty when it is complete)."""
    return [
        *_missing_pv_power(has_pv, field.get("kwp"), only_field=only_field),
        *_missing_pv_direction(field),
        *_missing_pv_pitch(field),
    ]


def _missing_battery(values: dict[str, Any]) -> list[str]:
    has_battery = values.get("has_battery")
    capacity = values.get("capacity_kwh")
    if has_battery is None:
        return ["Angeben, ob eine Batterie vorhanden ist"]
    if has_battery == "yes" and not _positive(capacity):
        return ["Nutzbare Kapazität der Batterie in kWh angeben"]
    if has_battery == PLAN and capacity is not None and float(capacity) <= 0.0:
        return ["Geplante Batterie muss größer als 0 kWh sein oder leer bleiben"]
    return []


def _missing_pv_battery(values: dict[str, Any]) -> list[str]:
    return _missing_pv(values) + _missing_battery(values)


def _missing_price(tariff_id: Any, cent: Any, *, label: str, positive: bool) -> list[str]:
    if not tariff_id:
        return [f"{label} wählen"]
    if tariff_id == OWN_PRICE:
        if cent is None or (float(cent) <= 0.0 if positive else float(cent) < 0.0):
            bound = "größer als 0" if positive else "0 oder mehr"
            return [f"Eigenen Preis für {label} eingeben ({bound} Cent/kWh)"]
    return []


def _missing_strom(values: dict[str, Any], *, has_pv: bool) -> list[str]:
    missing = _missing_price(
        values.get("import_tariff_id"),
        values.get("import_cent_kwh"),
        label="Stromtarif (Bezug)",
        positive=True,
    )
    if has_pv:
        missing += _missing_price(
            values.get("export_tariff_id"),
            values.get("export_cent_kwh"),
            label="Einspeisetarif",
            positive=False,
        )
    return missing


def missing_answers(answers: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """Per step the German list of what is still to answer (steps without gaps are left out)."""
    # A planned PV system feeds in in its comparison scenario: the export tariff is needed too.
    has_pv = answers.get(STEP_PV_BATTERIE, {}).get("has_pv") in ("yes", PLAN)
    gaps = {
        STEP_HAUS: _missing_haus(answers.get(STEP_HAUS, {})),
        STEP_HAUSHALT: _missing_haushalt(
            answers.get(STEP_HAUSHALT, {}),
            has_appliances=bool(present_appliances(answers.get(STEP_GERAETE, {}))),
        ),
        STEP_GERAETE: _missing_geraete(answers.get(STEP_GERAETE, {})),
        STEP_EAUTO: _missing_eauto(answers.get(STEP_EAUTO, {})),
        STEP_HEIZUNG: _missing_heizung(answers.get(STEP_HEIZUNG, {})),
        STEP_PV_BATTERIE: _missing_pv_battery(answers.get(STEP_PV_BATTERIE, {})),
        STEP_STROM: _missing_strom(answers.get(STEP_STROM, {}), has_pv=has_pv),
    }
    return {step: items for step, items in gaps.items() if items}
