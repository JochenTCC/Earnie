"""Steps Haus, Haushalt, Geräte, E-Auto, PV und Batterie and Strom of the setup assistant page.

Each ``render_*`` draws the questions of one step and writes the widget values into the
step's section of ``answers`` (the page keeps ``answers`` in the session and saves it on
„Weiter“ / „Zurück“). Widget keys start with ``sa_``; a missing key is seeded from the answers,
so a step shows the stored answers again after the page was left (Streamlit drops the state of
widgets that were not drawn).
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

import streamlit as st

from setup_assistant import geocoder
from setup_assistant.answers import pv_field_gaps, pv_fields, set_pv_fields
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
    questions_of,
)

from ui.form_layout import hour_select

ANSWERS_KEY = "setup_assistant_answers"
RESULTS_KEY = "sa_haus_results"
ERROR_KEY = "sa_haus_error"
MAP_KEY = "sa_haus_map"
PV_UIDS_KEY = "sa_pv_uids"
# Map section while no position is set: (latitude, longitude, zoom).
_LAND_VIEWS: dict[str, tuple[float, float, int]] = {
    "AT": (47.6, 13.4, 6),
    "DE": (51.2, 10.4, 5),
    "CH": (46.8, 8.2, 7),
}
OWN_PRICE_LABEL = "Eigener Festpreis"
OWN_GRID_LABEL = "Eigenes Netzentgelt (Arbeitspreis)"
_HAUS_PLACE_KEYS = ("place_query", "place_label", "latitude", "longitude", "region", "timezone_name")


def _question(step: str, question_id: str):
    return next(q for q in questions_of(step) if q.id == question_id)


def _seed(key: str, value: Any) -> None:
    if key not in st.session_state:
        st.session_state[key] = value


def _answers() -> dict[str, dict[str, Any]]:
    return st.session_state[ANSWERS_KEY]


# --- Haus ------------------------------------------------------------------------------------


def grid_areas() -> dict[str, dict]:
    from house_config.tared_tariffs import grid_area_view
    from runtime_store.persist_paths import resolve_grid_fees_json_path

    return grid_area_view(resolve_grid_fees_json_path())["areas"]


def _area_labels(areas: dict[str, dict], land: str) -> dict[str, str]:
    """Area id → unique label for the areas of ``land``, sorted by label."""
    labels: dict[str, str] = {}
    seen: set[str] = set()
    for area_id, area in sorted(areas.items(), key=lambda item: item[1]["label"]):
        if area["land"] != land:
            continue
        label = area["label"] if area["label"] not in seen else f"{area['label']} ({area_id})"
        seen.add(label)
        labels[area_id] = label
    return labels


def _on_land_change() -> None:
    haus = _answers()[STEP_HAUS]
    for key in (*_HAUS_PLACE_KEYS, "grid_area_id"):
        haus[key] = None
    haus["grid_own_cent_kwh"] = None
    for key in (
        "sa_haus_lat",
        "sa_haus_lon",
        "sa_haus_place_choice",
        "sa_haus_area",
        "sa_haus_grid_cent",
    ):
        st.session_state.pop(key, None)
    st.session_state.pop(RESULTS_KEY, None)
    st.session_state.pop(ERROR_KEY, None)


def _on_search() -> None:
    land = st.session_state.get("sa_haus_land")
    query = st.session_state.get("sa_haus_query", "")
    st.session_state.pop("sa_haus_place_choice", None)
    try:
        places = geocoder.search_places(query, land)
    except geocoder.GeocoderError as exc:
        st.session_state[ERROR_KEY] = str(exc)
        st.session_state.pop(RESULTS_KEY, None)
        return
    st.session_state.pop(ERROR_KEY, None)
    st.session_state[RESULTS_KEY] = [asdict(place) for place in places]


def _on_place_pick() -> None:
    index = st.session_state.get("sa_haus_place_choice")
    results = st.session_state.get(RESULTS_KEY) or []
    if index is None or index >= len(results):
        return
    place = results[index]
    haus = _answers()[STEP_HAUS]
    haus.update(
        place_query=st.session_state.get("sa_haus_query") or None,
        place_label=place["label"],
        latitude=place["latitude"],
        longitude=place["longitude"],
        region=place["region"],
        timezone_name=place["timezone_name"],
    )
    st.session_state["sa_haus_lat"] = place["latitude"]
    st.session_state["sa_haus_lon"] = place["longitude"]
    if place["region"] and not haus.get("grid_area_id"):
        from house_config.tared_tariffs import region_grid_area

        area_id = region_grid_area(grid_areas(), place["land"], place["region"])
        if area_id:
            haus["grid_area_id"] = area_id
            st.session_state.pop("sa_haus_area", None)


def _render_place_search(haus: dict[str, Any]) -> None:
    question = _question(STEP_HAUS, "place")
    _seed("sa_haus_query", haus.get("place_query") or "")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        st.text_input("Ort suchen", key="sa_haus_query", placeholder="z. B. Dornbirn", help=question.help)
        st.button("Suchen", key="sa_haus_search", on_click=_on_search)
    if st.session_state.get(ERROR_KEY):
        st.error(st.session_state[ERROR_KEY])
    results = st.session_state.get(RESULTS_KEY)
    if results == []:
        st.warning(
            "Kein Ort gefunden. Prüfen Sie die Schreibweise, versuchen Sie den Nachbarort oder "
            "geben Sie die Koordinaten unten von Hand ein."
        )
    elif results:
        st.selectbox(
            "Treffer",
            options=list(range(len(results))),
            format_func=lambda i: results[i]["label"],
            index=None,
            placeholder="Treffer wählen",
            key="sa_haus_place_choice",
            on_change=_on_place_pick,
        )
    if haus.get("place_label"):
        st.caption(f"Gewählt: {haus['place_label']}")


def _on_map_position() -> None:
    """A click on the map sets the coordinates; place, region and time zone stay."""
    position = st.session_state[MAP_KEY].get("position")
    if not position:
        return
    latitude, longitude = round(float(position["lat"]), 5), round(float(position["lon"]), 5)
    _answers()[STEP_HAUS].update(latitude=latitude, longitude=longitude)
    st.session_state["sa_haus_lat"] = latitude
    st.session_state["sa_haus_lon"] = longitude


def _render_coordinates(haus: dict[str, Any]) -> None:
    _seed("sa_haus_lat", haus.get("latitude"))
    _seed("sa_haus_lon", haus.get("longitude"))
    lat_col, lon_col = st.columns(2)
    with lat_col:
        latitude = st.number_input(
            "Breitengrad", min_value=-90.0, max_value=90.0, format="%.5f", key="sa_haus_lat"
        )
    with lon_col:
        longitude = st.number_input(
            "Längengrad", min_value=-180.0, max_value=180.0, format="%.5f", key="sa_haus_lon"
        )
    haus["latitude"] = latitude
    haus["longitude"] = longitude
    from ui.position_map_component import position_map

    st.caption("Verschieben und vergrößern Sie die Karte und klicken Sie auf Ihr Haus.")
    position_map(
        key=MAP_KEY,
        position=None if latitude is None or longitude is None else (latitude, longitude),
        overview=_LAND_VIEWS[haus["land"]],
        on_change=_on_map_position,
    )
    st.caption(
        "Die Kartenbilder lädt Ihr Browser von OpenStreetMap; der Dienst sieht dabei Ihre "
        "IP-Adresse und den gezeigten Ausschnitt, also ungefähr, wo Ihr Haus liegt, aber nicht den "
        "genauen Punkt."
    )


def _render_grid_area(haus: dict[str, Any], land: str) -> None:
    labels = _area_labels(grid_areas(), land)
    labels[OWN_GRID_AREA] = OWN_GRID_LABEL
    by_label = {label: area_id for area_id, label in labels.items()}
    stored = haus.get("grid_area_id")
    _seed("sa_haus_area", labels.get(stored) if stored else None)
    question = _question(STEP_HAUS, "grid_area_id")
    choice = st.selectbox(
        question.text,
        options=list(by_label),
        index=None,
        placeholder="Netzbereich wählen",
        key="sa_haus_area",
        help="Der Netzbereich bestimmt das Netzentgelt. Steht Ihr Netzbetreiber nicht in der "
        "Liste, wählen Sie „Eigenes Netzentgelt“ und tragen den Arbeitspreis von der "
        "Stromrechnung ein.",
    )
    haus["grid_area_id"] = by_label.get(choice) if choice else None
    if len(labels) == 1:
        st.caption(
            "Für dieses Land kennt Earnie noch keine Netzbereiche; bitte das eigene Netzentgelt "
            "eingeben."
        )
    if haus["grid_area_id"] == OWN_GRID_AREA:
        _seed("sa_haus_grid_cent", haus.get("grid_own_cent_kwh"))
        cent = st.number_input(
            "Netzentgelt (Arbeitspreis, Cent/kWh)",
            min_value=0.0,
            step=0.1,
            format="%.2f",
            key="sa_haus_grid_cent",
        )
        haus["grid_own_cent_kwh"] = float(cent) if cent is not None else None
    else:
        haus["grid_own_cent_kwh"] = None


def render_haus() -> None:
    haus = _answers()[STEP_HAUS]
    _seed("sa_haus_land", haus.get("land"))
    land = st.radio(
        "Land",
        options=list(LANDS),
        format_func=LANDS.get,
        index=None,
        horizontal=True,
        key="sa_haus_land",
        on_change=_on_land_change,
    )
    haus["land"] = land
    if land is None:
        st.info("Bitte zuerst das Land wählen.")
        return
    _render_place_search(haus)
    _render_coordinates(haus)
    st.caption(
        "Für die Suche sendet Earnie nur den Suchtext und das Land an den Ortsdienst von "
        "Open-Meteo."
    )
    _render_grid_area(haus, land)


# --- Haushalt --------------------------------------------------------------------------------


def render_haushalt() -> None:
    from house_config.household_reference import household_reference_kwh
    from setup_assistant.proposal import fmt_number

    values = _answers()[STEP_HAUSHALT]
    _seed("sa_haushalt_persons", values.get("persons"))
    _seed("sa_haushalt_annual", values.get("annual_kwh"))
    persons = st.number_input(
        _question(STEP_HAUSHALT, "persons").text,
        min_value=1,
        max_value=30,
        step=1,
        key="sa_haushalt_persons",
    )
    annual_question = _question(STEP_HAUSHALT, "annual_kwh")
    annual = st.number_input(
        annual_question.text,
        min_value=0.0,
        step=100.0,
        format="%.0f",
        key="sa_haushalt_annual",
        help=annual_question.help,
    )
    values["persons"] = int(persons) if persons is not None else None
    values["annual_kwh"] = float(annual) if annual else None
    at_home_question = _question(STEP_HAUSHALT, "at_home")
    _seed("sa_haushalt_at_home", values.get("at_home"))
    values["at_home"] = st.radio(
        at_home_question.text,
        options=list(AT_HOME),
        format_func=AT_HOME.get,
        index=None,
        horizontal=True,
        key="sa_haushalt_at_home",
        help=at_home_question.help,
    )
    if persons:
        st.caption(
            f"Richtwert für {int(persons)} Person{'en' if int(persons) != 1 else ''}: "
            f"{fmt_number(household_reference_kwh(int(persons)))} kWh im Jahr (Haushaltsstrom "
            "ohne Heizung und E-Auto)."
        )


# --- Geräte ----------------------------------------------------------------------------------

_CLASS_LABELS = {**{c: c for c in ENERGY_CLASSES}, UNKNOWN_CLASS: "weiß ich nicht"}


def _render_appliance(values: dict[str, Any], appliance: str) -> None:
    label = APPLIANCES[appliance]
    key = f"sa_geraete_{appliance}"
    _seed(key, values.get(appliance) == "yes")
    present = st.checkbox(label, key=key)
    values[appliance] = "yes" if present else "no"
    if not present:
        return
    _seed(f"{key}_class", values.get(f"{appliance}_class"))
    energy_class = st.radio(
        f"Effizienzklasse {label}",
        options=[*ENERGY_CLASSES, UNKNOWN_CLASS],
        format_func=_CLASS_LABELS.get,
        index=None,
        horizontal=True,
        key=f"{key}_class",
        help="Die Klasse steht auf dem EU-Energielabel des Geräts (Skala A bis G).",
    )
    values[f"{appliance}_class"] = energy_class
    if energy_class == UNKNOWN_CLASS:
        _seed(f"{key}_age", values.get(f"{appliance}_age"))
        values[f"{appliance}_age"] = st.radio(
            f"Alter {label}",
            options=list(AGE_BANDS),
            format_func=AGE_BANDS.get,
            index=None,
            horizontal=True,
            key=f"{key}_age",
        )
    else:
        values[f"{appliance}_age"] = None


def render_geraete() -> None:
    values = _answers()[STEP_GERAETE]
    for appliance in APPLIANCES:
        _render_appliance(values, appliance)


# --- E-Auto ----------------------------------------------------------------------------------


def _number(step_id: str, question_id: str, key: str, stored: Any, **kwargs: Any) -> float | None:
    _seed(key, stored)
    value = st.number_input(_question(step_id, question_id).text, key=key, **kwargs)
    return float(value) if value is not None else None


def _hour(question_id: str, key: str, stored: Any) -> int | None:
    return hour_select(_question(STEP_EAUTO, question_id).text, key=key, value=stored)


def _render_ev_details(values: dict[str, Any]) -> None:
    _seed("sa_ev_size", values.get("size"))
    values["size"] = st.radio(
        _question(STEP_EAUTO, "size").text,
        options=list(EV_SIZES),
        format_func=EV_SIZES.get,
        index=None,
        horizontal=True,
        key="sa_ev_size",
        help="Für die Größe nimmt Earnie Akku und Verbrauch aus den ADAC-Tests; mit eigenen "
        "Werten tragen Sie beides aus dem Datenblatt oder dem Bordcomputer ein.",
    )
    if values["size"] == OWN_EV:
        _seed("sa_ev_capacity", values.get("capacity_kwh"))
        capacity = st.number_input(
            "Nutzbare Akkukapazität (kWh)", min_value=1.0, step=1.0, format="%.1f",
            key="sa_ev_capacity",
        )
        values["capacity_kwh"] = float(capacity) if capacity is not None else None
        _seed("sa_ev_consumption", values.get("consumption_kwh_100km"))
        consumption = st.number_input(
            "Verbrauch laut Bordcomputer (kWh/100 km)", min_value=1.0, step=0.5, format="%.1f",
            key="sa_ev_consumption",
        )
        values["consumption_kwh_100km"] = float(consumption) if consumption is not None else None
    else:
        values["capacity_kwh"] = None
        values["consumption_kwh_100km"] = None
    left, right = st.columns(2)
    with left:
        values["km_workday"] = _number(
            STEP_EAUTO, "km_workday", "sa_ev_km_workday", values.get("km_workday"),
            min_value=0.0, step=5.0, format="%.0f",
        )
        values["leaves_hour"] = _hour("leaves_hour", "sa_ev_leaves", values.get("leaves_hour"))
    with right:
        values["km_weekend"] = _number(
            STEP_EAUTO, "km_weekend", "sa_ev_km_weekend", values.get("km_weekend"),
            min_value=0.0, step=5.0, format="%.0f",
        )
        values["back_hour"] = _hour("back_hour", "sa_ev_back", values.get("back_hour"))
    _seed("sa_ev_connection", values.get("connection"))
    values["connection"] = st.radio(
        _question(STEP_EAUTO, "connection").text,
        options=list(EV_CONNECTIONS),
        format_func=EV_CONNECTIONS.get,
        index=None,
        horizontal=True,
        key="sa_ev_connection",
    )


def render_eauto() -> None:
    from setup_assistant.answers import missing_answers
    from setup_assistant.derive_ev import range_conflicts
    from setup_assistant.type_defaults import type_defaults

    answers = _answers()
    values = answers[STEP_EAUTO]
    values["has_ev"] = _yes_no("has_ev", "sa_ev_has", values.get("has_ev"), step=STEP_EAUTO)
    if values["has_ev"] != "yes":
        return
    _render_ev_details(values)
    if STEP_EAUTO not in missing_answers(answers):
        for message in range_conflicts(values, type_defaults()):
            st.error(message)


# --- Heizung ---------------------------------------------------------------------------------


def render_heizung() -> None:
    from house_config.thermal_labels import building_class_option_label
    from setup_assistant.type_defaults import type_defaults

    values = _answers()[STEP_HEIZUNG]
    _seed("sa_heat_source", values.get("heat_source"))
    values["heat_source"] = st.selectbox(
        _question(STEP_HEIZUNG, "heat_source").text,
        options=list(HEAT_SOURCES),
        format_func=lambda key: HEAT_SOURCES[key][0],
        index=None,
        placeholder="Heizung wählen",
        key="sa_heat_source",
        help="„nicht betrachten“: Earnie rechnet ohne Heizung; Heizstrom steckt dann im "
        "Jahresverbrauch.",
    )
    if values["heat_source"] in (None, NO_HEATING):
        return
    values["living_area_m2"] = _number(
        STEP_HEIZUNG, "living_area_m2", "sa_heat_area", values.get("living_area_m2"),
        min_value=10.0, step=5.0, format="%.0f",
    )
    classes = type_defaults()["heating"]["building_class_by_age"]
    _seed("sa_heat_age", values.get("building_age"))
    values["building_age"] = st.radio(
        _question(STEP_HEIZUNG, "building_age").text,
        options=list(BUILDING_AGES),
        format_func=lambda key: f"{BUILDING_AGES[key]} ({building_class_option_label(classes[key]).split(' — ')[1]})",
        index=None,
        key="sa_heat_age",
    )
    question = _question(STEP_HEIZUNG, "heating_power_kw")
    _seed("sa_heat_power", values.get("heating_power_kw"))
    power = st.number_input(
        question.text, min_value=0.5, step=0.5, format="%.1f", key="sa_heat_power", help=question.help
    )
    values["heating_power_kw"] = float(power) if power is not None else None


# --- PV und Batterie -------------------------------------------------------------------------


def _yes_no(
    question_id: str,
    key: str,
    stored: Any,
    *,
    step: str = STEP_PV_BATTERIE,
    choices: dict[str, str] = YES_NO,
) -> str | None:
    _seed(key, stored)
    return st.radio(
        _question(step, question_id).text,
        options=list(choices),
        format_func=choices.get,
        index=None,
        horizontal=True,
        key=key,
    )


def _render_pv_power(
    uid: int, field: dict[str, Any], name: str, *, planned: bool, only_field: bool
) -> None:
    from house_config.pv_power_plausibility import pv_array_kwp_warning

    rule_of_thumb = planned and only_field
    _seed(f"sa_pv_{uid}_kwp", field.get("kwp"))
    if rule_of_thumb:
        label = "Geplante Leistung (kWp, leer = Faustformel)"
    else:
        label = "Geplante Leistung (kWp)" if planned else _question(STEP_PV_BATTERIE, "kwp").text
    kwp = st.number_input(
        label,
        min_value=0.1,
        step=0.1,
        format="%.1f",
        key=f"sa_pv_{uid}_kwp",
        help="Leer lassen: Earnie nimmt 1,5 kWp je 1.000 kWh Jahresverbrauch."
        if rule_of_thumb
        else None,
    )
    field["kwp"] = float(kwp) if kwp is not None else None
    if kwp:
        warning = pv_array_kwp_warning(float(kwp), label=name)
        if warning:
            st.warning(warning)


def _render_pv_direction(uid: int, field: dict[str, Any]) -> None:
    _seed(f"sa_pv_{uid}_direction", field.get("direction"))
    field["direction"] = st.radio(
        _question(STEP_PV_BATTERIE, "direction").text,
        options=list(DIRECTION_CHOICES),
        format_func=DIRECTION_CHOICES.get,
        index=None,
        horizontal=True,
        key=f"sa_pv_{uid}_direction",
    )
    if field["direction"] != CUSTOM_DIRECTION:
        field["azimuth_deg"] = None
        return
    _seed(f"sa_pv_{uid}_azimuth", field.get("azimuth_deg"))
    azimuth = st.number_input(
        "Ausrichtung (Grad, 0 = Süd, −90 = Ost, 90 = West)",
        min_value=-180.0,
        max_value=180.0,
        step=1.0,
        format="%.0f",
        key=f"sa_pv_{uid}_azimuth",
        help="Dieselbe Zählung wie „Ausrichtung Azimut“ im Hauskonfigurator. Kompasswert minus "
        "180, zum Beispiel 210° auf dem Kompass = 30.",
    )
    field["azimuth_deg"] = float(azimuth) if azimuth is not None else None


def _render_pv_pitch(uid: int, field: dict[str, Any]) -> None:
    _seed(f"sa_pv_{uid}_pitch", field.get("pitch"))
    field["pitch"] = st.radio(
        _question(STEP_PV_BATTERIE, "pitch").text,
        options=list(PITCHES),
        format_func=PITCHES.get,
        index=None,
        horizontal=True,
        key=f"sa_pv_{uid}_pitch",
    )
    if field["pitch"] != "custom":
        field["tilt_deg"] = None
        return
    _seed(f"sa_pv_{uid}_tilt", field.get("tilt_deg"))
    tilt = st.number_input(
        "Neigung (Grad)",
        min_value=0.0,
        max_value=90.0,
        step=1.0,
        format="%.0f",
        key=f"sa_pv_{uid}_tilt",
    )
    field["tilt_deg"] = float(tilt) if tilt is not None else None


def _pv_uids(count: int) -> list[int]:
    """Widget ids of the PV fields: they stay with a field when another one is removed."""
    uids = st.session_state.get(PV_UIDS_KEY)
    if uids is None or len(uids) != count:
        uids = list(range(1, count + 1))
        st.session_state[PV_UIDS_KEY] = uids
    return uids


def _on_add_pv_field() -> None:
    values = _answers()[STEP_PV_BATTERIE]
    uids = st.session_state[PV_UIDS_KEY]
    set_pv_fields(values, [*pv_fields(values), {}])
    st.session_state[PV_UIDS_KEY] = [*uids, max(uids) + 1]


def _on_remove_pv_field(uid: int) -> None:
    values = _answers()[STEP_PV_BATTERIE]
    uids = st.session_state[PV_UIDS_KEY]
    index = uids.index(uid)
    set_pv_fields(values, [f for i, f in enumerate(pv_fields(values)) if i != index])
    st.session_state[PV_UIDS_KEY] = [u for u in uids if u != uid]
    for name in ("kwp", "direction", "azimuth", "pitch", "tilt"):
        st.session_state.pop(f"sa_pv_{uid}_{name}", None)


def _render_pv_fields(values: dict[str, Any]) -> None:
    """The numbered PV fields; once all are complete, the question for one more."""
    planned = values["has_pv"] == PLAN
    fields = pv_fields(values)
    only_field = len(fields) == 1
    uids = _pv_uids(len(fields))
    for number, (uid, field) in enumerate(zip(uids, fields), start=1):
        name = f"PV-Feld {number}"
        with st.container(border=True):
            with st.container(
                horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"
            ):
                st.markdown(f"**{name}**")
                if not only_field:
                    st.button(
                        f"{name} entfernen",
                        key=f"sa_pv_{uid}_remove",
                        on_click=_on_remove_pv_field,
                        args=(uid,),
                    )
            _render_pv_power(uid, field, name, planned=planned, only_field=only_field)
            _render_pv_direction(uid, field)
            _render_pv_pitch(uid, field)
    set_pv_fields(values, fields)
    # Judged as „one of several“: a planned field needs its own power before a second one.
    open_fields = [
        number
        for number, field in enumerate(fields, start=1)
        if pv_field_gaps(values["has_pv"], field, only_field=False)
    ]
    if open_fields:
        st.caption(
            "Mehrere Dachflächen? Ein weiteres PV-Feld können Sie hinzufügen, sobald "
            f"PV-Feld {open_fields[0]} vollständig ist (mit Leistung)."
        )
        return
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("Gibt es ein weiteres PV-Feld, zum Beispiel auf einer anderen Dachfläche?")
        st.button(
            f"PV-Feld {len(fields) + 1} hinzufügen", key="sa_pv_add", on_click=_on_add_pv_field
        )


def render_pv_batterie() -> None:
    values = _answers()[STEP_PV_BATTERIE]
    values["has_pv"] = _yes_no("has_pv", "sa_pv_has", values.get("has_pv"), choices=YES_NO_PLAN)
    if values["has_pv"] in ("yes", PLAN):
        _render_pv_fields(values)
    st.divider()
    values["has_battery"] = _yes_no(
        "has_battery", "sa_bat_has", values.get("has_battery"), choices=YES_NO_PLAN
    )
    if values["has_battery"] in ("yes", PLAN):
        planned = values["has_battery"] == PLAN
        _seed("sa_bat_capacity", values.get("capacity_kwh"))
        capacity = st.number_input(
            "Geplante nutzbare Kapazität (kWh, leer = Faustformel)"
            if planned
            else _question(STEP_PV_BATTERIE, "capacity_kwh").text,
            min_value=0.1,
            step=0.5,
            format="%.1f",
            key="sa_bat_capacity",
            help=(
                "Leer lassen: Earnie nimmt 1 kWh je 1.000 kWh Jahresverbrauch, höchstens "
                "1,5 kWh je kWp PV."
                if planned
                else "Die nutzbare Kapazität steht im Datenblatt; sie ist meist etwas kleiner "
                "als die Nennkapazität."
            ),
        )
        values["capacity_kwh"] = float(capacity) if capacity is not None else None


# --- Strom -----------------------------------------------------------------------------------


def tariff_choices(direction: str, land: str | None) -> dict[str, str]:
    """Tariff id → display label of the catalog plus user tariffs for ``land``."""
    from ui.house_config_io import list_export_tariffs, list_import_tariffs

    tariffs = list_import_tariffs() if direction == "import" else list_export_tariffs()
    return {
        str(t["id"]): str(t.get("label") or t["id"])
        for t in sorted(tariffs, key=lambda t: str(t.get("label") or t["id"]))
        if land is None or str(t.get("land") or "").upper() == land
    }


def _render_tariff(
    values: dict[str, Any], *, direction: str, land: str, question_id: str, positive: bool
) -> None:
    choices = tariff_choices(direction, land)
    by_label = {label: tariff_id for tariff_id, label in choices.items()}
    by_label[OWN_PRICE_LABEL] = OWN_PRICE
    id_key = f"{direction}_tariff_id"
    cent_key = f"{direction}_cent_kwh"
    stored = values.get(id_key)
    stored_label = OWN_PRICE_LABEL if stored == OWN_PRICE else choices.get(stored or "")
    widget = f"sa_strom_{direction}"
    _seed(widget, stored_label)
    choice = st.selectbox(
        _question(STEP_STROM, question_id).text,
        options=list(by_label),
        index=None,
        placeholder="Tarif wählen",
        key=widget,
    )
    values[id_key] = by_label.get(choice) if choice else None
    if values[id_key] == OWN_PRICE:
        _seed(f"{widget}_cent", values.get(cent_key))
        cent = st.number_input(
            "Preis (Cent/kWh, brutto)" if direction == "import" else "Vergütung (Cent/kWh)",
            min_value=0.01 if positive else 0.0,
            step=0.5,
            format="%.2f",
            key=f"{widget}_cent",
        )
        values[cent_key] = float(cent) if cent is not None else None
    else:
        values[cent_key] = None


def render_strom() -> None:
    answers = _answers()
    values = answers[STEP_STROM]
    land = answers[STEP_HAUS].get("land") or None
    if land is None:
        st.warning("Bitte zuerst im Schritt „Haus“ das Land wählen; die Tarife hängen davon ab.")
        return
    _render_tariff(values, direction="import", land=land, question_id="import_tariff_id", positive=True)
    # A planned PV system feeds in in its comparison scenario: it needs the export tariff too.
    if answers[STEP_PV_BATTERIE].get("has_pv") in ("yes", PLAN):
        _render_tariff(
            values, direction="export", land=land, question_id="export_tariff_id", positive=False
        )
    else:
        st.caption("Ohne PV-Anlage speist das Haus nichts ein; ein Einspeisetarif ist nicht nötig.")


STEP_RENDERERS = {
    STEP_HAUS: render_haus,
    STEP_HAUSHALT: render_haushalt,
    STEP_GERAETE: render_geraete,
    STEP_EAUTO: render_eauto,
    STEP_HEIZUNG: render_heizung,
    STEP_PV_BATTERIE: render_pv_batterie,
    STEP_STROM: render_strom,
}
