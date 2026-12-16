"""Load the house generator parameter file (``haeuser.json``) and fail loud on anything unexpected.

One file holds every value the generator uses: price year, assumptions, derivation rules, fuel
prices per year, heating systems, axes, scenario tariffs and the sample houses. Subscription
tiers and prices are business data and live outside this repository. Keys starting with ``_``
are comments.

The file is chosen by ``--params PATH`` on a script's command line, else the environment
variable ``EARNIE_STUDY_PARAMS``, else ``haeuser.json`` next to this module.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any


ENV_VAR = "EARNIE_STUDY_PARAMS"
DEFAULT_PATH = Path(__file__).resolve().parent / "haeuser.json"

_SECTIONS = {
    "preisjahr", "annahmen", "solver", "regeln", "brennstoffpreise", "heizsysteme", "achsen", "eauto_muster",
    "szenarien", "standard_szenarien", "stichproben", "netz", "geraete",
}
_GRID = {"snap_im_preisjahr", "nutzer_tarife"}
_FENSTER_EARNIE_KEY = "geraete.fenster_earnie"
_APPLIANCES = {
    "aktiv", "seed", "rolle", "fenster_start", "fenster_earnie", "haeufungen", "haeufung_gewicht", "haeufung_breite_h",
    "geraete", "laeufe_je_woche",
}
APPLIANCE_ROLES = ("known", "flex")
HOURS_PER_DAY = 24
# Same value as data.backtesting_prices.EPEX_DAY_AHEAD_PUBLISH_HOUR (a test keeps them equal); not imported,
# because that module loads Earnie's config and the parameter file must load without an Earnie environment.
EPEX_DAY_AHEAD_PUBLISH_HOUR = 12
_EPS = 1e-9
_APPLIANCE_KEYS = {"kwh_je_lauf", "dauer_h"}
_ASSUMPTIONS = {
    "standort", "netzbereich", "pv_neigung_grad", "akku_leistung_c",
    "akku_zell_wirkungsgrad", "akku_verschleiss_eur_pro_kwh", "ev_km_pro_jahr", "ev_kwh_pro_100km", "ev_akku_kwh",
    "ev_ziel_soc_prozent", "wallbox_kw", "wallbox_min_kw", "wallbox_phasen", "solltemperatur_c",
    "heizgrenze_c", "absenkung_c", "heizstab_kw", "kollektor_neigung_grad",
    "komfortband_unten_k", "komfortband_oben_k", "komfortband_flaechenanteil",
}
_RULES = {
    "wohnflaeche_basis_m2", "wohnflaeche_je_person_m2", "bgf_faktor", "haushaltsstrom_kwh",
    "warmwasser_kwh_je_person_tag", "huellen", "heizlast_delta_t_k", "heizgradtage_kd",
    "heizlast_kw_je_person", "kollektor_m2_je_person", "speicher_l_je_kw", "speicher_min_l", "speicher_max_l",
    "speicher_l_je_m2_kollektor", "speicher_band_c", "speicher_verlust_w", "dach_geschosse", "dach_neigung_grad",
    "dach_nutzbar", "dach_m2_je_kwp", "pv_min_kwp",
}
_STORE_LOSS = {"basis", "faktor", "exponent", "bezug_k"}
_STORE_BAND = {"von", "bis"}
_AXES = {
    "personen", "heizsystem", "huelle", "pv_kwp_je_mwh", "pv_belegung", "speicher_kwh_je_kwp", "eauto",
}
_HEATING_KEYS = {"quelle", "kollektor", "heizstab", "speicher", "huellen"}
# Optional per-house values a list may fix for a sensitivity run (the grid never sets them): the roof cap in kWp
# instead of the roof rule, the battery in kWh instead of kWp times the storage axis, the PV in kWp instead of
# the demand rule (so a changed demand leaves the plant as it is).
HOUSE_OVERRIDES = ("dach_kwp", "speicher_kwh", "pv_kwp")
# A heat-pump system names its type (``wp_typ``); a list may set another type per house (``wp_typ`` on the
# house) to compare the same house with an air and a ground-source heat pump. Each type takes its seasonal
# performance factor from the envelope: ``jaz`` for air, ``jaz_erde`` for ground source.
HEAT_PUMP_TYPES = ("luft", "erde")
JAZ_KEYS = {"luft": "jaz", "erde": "jaz_erde"}
_HOUSE_KEYS = _AXES | {"id", "szenarien", "wp_typ"} | set(HOUSE_OVERRIDES)
FUELS = {"gas", "pellets"}
HEAT_PUMP = "heat_pump"


class ParameterError(ValueError):
    """The parameter file is invalid."""


def _fail(where: str, message: str) -> None:
    raise ParameterError(f"{where}: {message}")


def _public(obj: Any, where: str) -> dict:
    if not isinstance(obj, dict):
        _fail(where, "Objekt erwartet")
    return {k: v for k, v in obj.items() if not str(k).startswith("_")}


def _exact_keys(obj: Any, allowed: set[str], where: str) -> dict:
    data = _public(obj, where)
    unknown, missing = sorted(set(data) - allowed), sorted(allowed - set(data))
    if unknown:
        _fail(where, f"unbekannte Schluessel {unknown}")
    if missing:
        _fail(where, f"fehlende Schluessel {missing}")
    return data


def validate_heating_system(system: dict, where: str) -> None:
    """A heat pump with a heating rod is not an allowed configuration (decided 2026-11-06)."""
    if system["quelle"] == HEAT_PUMP and system["heizstab"]:
        _fail(where, "Waermepumpe mit Heizstab ist keine erlaubte Konfiguration")


def check_heat_pump_type(wp_typ: Any, huelle: str, rules: dict, where: str) -> None:
    """The type must be known and the envelope must carry its seasonal performance factor."""
    if wp_typ not in HEAT_PUMP_TYPES:
        _fail(where, f"wp_typ {wp_typ!r} ist nicht {' oder '.join(HEAT_PUMP_TYPES)}")
    key = JAZ_KEYS[wp_typ]
    value = rules["huellen"][huelle].get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        _fail(f"regeln.huellen.{huelle}.{key}", f"fehlt oder ist keine Zahl ueber 0 (gebraucht fuer wp_typ {wp_typ})")


def validate_house(raw: Any, doc: dict, where: str) -> dict:
    """Axis values of one house; an invalid combination fails here."""
    data = _public(raw, where)
    unknown = sorted(set(data) - _HOUSE_KEYS)
    missing = sorted((_AXES | {"id"}) - set(data))
    if unknown:
        _fail(where, f"unbekannte Schluessel {unknown}")
    if missing:
        _fail(where, f"fehlende Schluessel {missing}")
    axes = doc["achsen"]
    for axis in _AXES:
        if data[axis] not in axes[axis]:
            _fail(f"{where}.{axis}", f"{data[axis]!r} ist keine Stufe der Achse {axes[axis]}")
    system = doc["heizsysteme"][data["heizsystem"]]
    if data["huelle"] not in system["huellen"]:
        _fail(where, f"{data['heizsystem']} gibt es nur mit Huelle {system['huellen']}, nicht {data['huelle']}")
    if "wp_typ" in data:
        if system["quelle"] != HEAT_PUMP:
            _fail(f"{where}.wp_typ", f"{data['heizsystem']} hat keine Waermepumpe")
        check_heat_pump_type(data["wp_typ"], data["huelle"], doc["regeln"], f"{where}.wp_typ")
    scenarios = data.get("szenarien", doc["standard_szenarien"])
    unknown_scenarios = sorted(set(scenarios) - set(doc["szenarien"]))
    if unknown_scenarios or not scenarios:
        _fail(f"{where}.szenarien", f"ungueltig: {scenarios}")
    for key in HOUSE_OVERRIDES:
        value = data.get(key)
        if value is None:
            continue
        positive = key in ("dach_kwp", "pv_kwp")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or (positive and value == 0):
            _fail(f"{where}.{key}", f"{value!r} ist keine Zahl {'ueber' if positive else 'ab'} 0")
        data[key] = float(value)
    return {**data, "szenarien": list(scenarios)}


def check_appliance_window(data: dict) -> None:
    """``rolle`` must be known or flex; Earnie's flex window must be symmetric and hold every random start.

    Earnie's start window is start hour +- whole hours, so a flex window has an even width, and it
    holds ``fenster_start`` so that Earnie can keep every start of the profile (L0, L1).
    """
    if data["rolle"] not in APPLIANCE_ROLES:
        _fail("geraete.rolle", f"{data['rolle']!r} ist nicht {' oder '.join(APPLIANCE_ROLES)}")
    if data["rolle"] != "flex":
        return
    first, last = data["fenster_earnie"]
    if (last - first) % 2 or last - first < 2:
        _fail(
            _FENSTER_EARNIE_KEY,
            f"bei rolle flex muss die Breite gerade und mindestens 2 h sein, nicht {last - first} h",
        )
    longest = max(math.ceil(spec["dauer_h"] - _EPS) for spec in data["geraete"].values())
    if first < EPEX_DAY_AHEAD_PUBLISH_HOUR and last + longest > HOURS_PER_DAY:
        # L2 prices a block only up to the last published day-ahead day: before noon a block past
        # midnight is never priced, so L2 would pull every late run before midnight.
        _fail(
            _FENSTER_EARNIE_KEY,
            f"{data['fenster_earnie']} beginnt vor {EPEX_DAY_AHEAD_PUBLISH_HOUR} Uhr und reicht ueber Mitternacht; "
            "L2 kennt dann die Preise nach Mitternacht nicht",
        )
    start_first, start_last = data["fenster_start"]
    if not first <= start_first <= start_last <= last:
        _fail(
            _FENSTER_EARNIE_KEY,
            f"{data['fenster_earnie']} enthaelt die Starts fenster_start {data['fenster_start']} nicht",
        )


def _validated_appliances(raw: Any, persons: list[int]) -> dict:
    data = _exact_keys(raw, _APPLIANCES, "geraete")
    specs = {
        name: _exact_keys(spec, _APPLIANCE_KEYS, f"geraete.geraete.{name}")
        for name, spec in _public(data["geraete"], "geraete.geraete").items()
    }
    data["geraete"] = specs
    first, last = data["fenster_start"]
    if not 0 <= first <= last <= 23:
        _fail("geraete.fenster_start", f"ungueltig: {data['fenster_start']}")
    earnie_first, earnie_last = data["fenster_earnie"]
    # Start hours of the run day; 24 is midnight after it (Earnie reads start hours modulo 24).
    if not 0 <= earnie_first <= earnie_last <= 24:
        _fail(_FENSTER_EARNIE_KEY, f"ungueltig: {data['fenster_earnie']}")
    check_appliance_window(data)
    per_week = _public(data["laeufe_je_woche"], "geraete.laeufe_je_woche")
    data["laeufe_je_woche"] = {
        str(count): _exact_keys(per_week.get(str(count)), set(specs), f"geraete.laeufe_je_woche.{count}")
        for count in persons
    }
    for count, values in data["laeufe_je_woche"].items():
        for name, runs in values.items():
            if not 0 < runs < 7:
                _fail(f"geraete.laeufe_je_woche.{count}.{name}", f"{runs} ist nicht zwischen 0 und 7")
    return data


def _validated_store_rules(rules: dict) -> dict:
    """The store's volume limits, band per heat source and loss formula."""
    if not 0 < rules["speicher_min_l"] <= rules["speicher_max_l"]:
        _fail("regeln.speicher_min_l", f"{rules['speicher_min_l']} passt nicht zu {rules['speicher_max_l']}")
    bands = {
        source: _exact_keys(band, _STORE_BAND, f"regeln.speicher_band_c.{source}")
        for source, band in _exact_keys(rules["speicher_band_c"], FUELS | {HEAT_PUMP}, "regeln.speicher_band_c").items()
    }
    for source, band in bands.items():
        if band["von"] >= band["bis"]:
            _fail(f"regeln.speicher_band_c.{source}", f"von {band['von']} muss unter bis {band['bis']} liegen")
    return {
        **rules,
        "speicher_band_c": bands,
        "speicher_verlust_w": _exact_keys(rules["speicher_verlust_w"], _STORE_LOSS, "regeln.speicher_verlust_w"),
    }


def validate(doc: Any) -> dict:
    data = _exact_keys(doc, _SECTIONS, "haeuser.json")
    data["annahmen"] = _exact_keys(data["annahmen"], _ASSUMPTIONS, "annahmen")
    data["regeln"] = _validated_store_rules(_exact_keys(data["regeln"], _RULES, "regeln"))
    data["solver"] = _exact_keys(data["solver"], {"cbc_gap_rel", "cbc_strict_time_limit_sec"}, "solver")
    data["achsen"] = _exact_keys(data["achsen"], _AXES, "achsen")
    data["szenarien"] = _public(data["szenarien"], "szenarien")
    data["netz"] = _exact_keys(data["netz"], _GRID, "netz")
    folder = data["netz"]["nutzer_tarife"]
    if folder is not None and (not isinstance(folder, str) or not folder.strip()):
        _fail("netz.nutzer_tarife", f"{folder!r} ist weder null noch ein Ordnername")
    data["geraete"] = _validated_appliances(data["geraete"], data["achsen"]["personen"])
    data["heizsysteme"] = {
        sid: _exact_keys(
            system,
            _HEATING_KEYS | ({"wp_typ"} if _public(system, f"heizsysteme.{sid}").get("quelle") == HEAT_PUMP else set()),
            f"heizsysteme.{sid}",
        )
        for sid, system in _public(data["heizsysteme"], "heizsysteme").items()
    }
    for sid, system in data["heizsysteme"].items():
        if system["quelle"] not in FUELS | {HEAT_PUMP}:
            _fail(f"heizsysteme.{sid}.quelle", f"{system['quelle']!r} unbekannt")
        if (system["heizstab"] or system["kollektor"]) and not system["speicher"]:
            _fail(f"heizsysteme.{sid}", "Heizstab und Kollektor brauchen einen Waermespeicher")
        validate_heating_system(system, f"heizsysteme.{sid}")
        if system["quelle"] == HEAT_PUMP:
            for huelle in system["huellen"]:
                check_heat_pump_type(system["wp_typ"], huelle, data["regeln"], f"heizsysteme.{sid}.wp_typ")
    data["brennstoffpreise"] = {
        year: _exact_keys(prices, FUELS, f"brennstoffpreise.{year}")
        for year, prices in _public(data["brennstoffpreise"], "brennstoffpreise").items()
    }
    data["eauto_muster"] = _public(data["eauto_muster"], "eauto_muster")
    for name in data["achsen"]["eauto"]:
        if name not in data["eauto_muster"]["fahrzeuge"]:
            _fail("eauto_muster.fahrzeuge", f"Stufe {name!r} fehlt")
    if str(data["preisjahr"]) not in data["brennstoffpreise"]:
        _fail("brennstoffpreise", f"keine Preise fuer das Preisjahr {data['preisjahr']}")
    houses = [validate_house(h, data, f"stichproben[{i}]") for i, h in enumerate(data["stichproben"])]
    ids = [h["id"] for h in houses]
    if len(ids) != len(set(ids)):
        _fail("stichproben", "doppelte id")
    data["stichproben"] = houses
    return data


def resolve_path() -> Path:
    raw = os.environ.get(ENV_VAR, "").strip()
    return Path(raw) if raw else DEFAULT_PATH


def load(path: str | Path | None = None) -> dict:
    file = Path(path) if path else resolve_path()
    if not file.is_file():
        raise ParameterError(f"Parameterdatei nicht gefunden: {file}")
    try:
        return validate(json.loads(file.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise ParameterError(f"{file} ist kein gueltiges JSON: {exc}") from exc
