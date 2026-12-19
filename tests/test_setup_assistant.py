"""SetupAssistant P1: answers, type defaults, geocoder, derivations and apply (no Streamlit)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests

from setup_assistant import geocoder
from setup_assistant.answers import (
    empty_answers,
    load_answers_document,
    missing_answers,
    pv_fields,
    save_answers_document,
    set_pv_fields,
)
from setup_assistant.apply import ApplyError, apply_proposal, default_paths
from setup_assistant.proposal import (
    ORIGIN_ANSWER,
    ORIGIN_CALCULATED,
    ORIGIN_TYPE_DEFAULT,
    IncompleteAnswersError,
    build_proposal,
)
from setup_assistant.questions import OWN_GRID_AREA, OWN_PRICE
from setup_assistant.type_defaults import DEFAULTS_PATH, load_type_defaults, type_defaults
from tests.setup_assistant_fixtures import (
    GRID_AREA,
    GRID_AREA_LABELS,
    DYNAMIC_IMPORT_IDS,
    EXPORT_TARIFF,
    IMPORT_TARIFF,
    TARIFF_LABELS,
    complete_answers,
    empty_config_dir,
)


def _proposal(answers):
    return build_proposal(
        answers,
        type_defaults(),
        tariff_labels=TARIFF_LABELS,
        grid_area_labels=GRID_AREA_LABELS,
        dynamic_import_ids=DYNAMIC_IMPORT_IDS,
    )


def _item(proposal, step, label):
    card = next(c for c in proposal.cards if c.step == step)
    return next(i for i in card.items if i.label == label)


# --- type defaults ---------------------------------------------------------------------------


def test_shipped_type_defaults_load_with_sources():
    defaults = load_type_defaults()
    for block in ("pv", "inverter", "battery"):
        assert defaults[block]["source"].strip(), block


def test_type_defaults_missing_key_is_an_error(tmp_path):
    doc = json.loads(Path(DEFAULTS_PATH).read_text(encoding="utf-8"))
    del doc["battery"]["c_rate"]
    broken = tmp_path / "setup_type_defaults.json"
    broken.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="c_rate"):
        load_type_defaults(str(broken))


# --- answers ---------------------------------------------------------------------------------


def test_answers_round_trip(tmp_path):
    path = str(tmp_path / "setup_assistant.json")
    answers = complete_answers()
    save_answers_document(path, answers, {"house_profile_id": "haus_dornbirn"})
    loaded = load_answers_document(path)
    assert loaded["answers"]["haus"]["grid_area_id"] == GRID_AREA
    assert loaded["answers"]["haushalt"]["persons"] == 3
    assert loaded["created"] == {"house_profile_id": "haus_dornbirn"}


def test_missing_answers_file_is_an_empty_interview(tmp_path):
    doc = load_answers_document(str(tmp_path / "setup_assistant.json"))
    assert doc == {"answers": empty_answers(), "created": {}}


@pytest.mark.parametrize(
    "doc, match",
    [
        ({"format_version": 99, "answers": {}}, "format_version"),
        ({"format_version": 1, "answers": {"haus": {"street": "x"}}}, "haus.street"),
        ({"format_version": 1, "answers": {"haushalt": {"persons": "drei"}}}, "Zahl"),
        ({"format_version": 1, "answers": {"pv_batterie": {"direction": "SSW"}}}, "SSW"),
    ],
)
def test_bad_answers_file_is_an_error(tmp_path, doc, match):
    path = tmp_path / "setup_assistant.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_answers_document(str(path))


def test_missing_answers_lists_every_step_of_an_empty_interview():
    gaps = missing_answers(empty_answers())
    assert set(gaps) == {"haus", "haushalt", "eauto", "heizung", "pv_batterie", "strom"}


def test_complete_answers_have_no_gaps():
    assert missing_answers(complete_answers()) == {}


def test_missing_answers_names_dependent_gaps():
    answers = complete_answers()
    answers["pv_batterie"]["kwp"] = None
    answers["strom"]["import_tariff_id"] = OWN_PRICE
    answers["haus"]["grid_area_id"] = OWN_GRID_AREA
    gaps = missing_answers(answers)
    assert gaps["pv_batterie"] == ["PV-Feld 1: Leistung in kWp angeben"]
    assert "Eigenen Preis für Stromtarif (Bezug)" in gaps["strom"][0]
    assert "Eigenes Netzentgelt" in gaps["haus"][0]


def test_without_pv_no_export_tariff_is_needed():
    answers = complete_answers(pv=False)
    answers["strom"]["export_tariff_id"] = None
    assert missing_answers(answers) == {}


# --- derivations -----------------------------------------------------------------------------


def test_incomplete_answers_give_no_proposal():
    with pytest.raises(IncompleteAnswersError) as info:
        _proposal(empty_answers())
    assert "haus" in info.value.gaps


def test_annual_kwh_without_bill_is_the_reference_for_the_household_size():
    proposal = _proposal(complete_answers())
    assert proposal.profile["annual_kwh"] == 4200.0
    item = _item(proposal, "haushalt", "Jahresverbrauch")
    assert item.origin == ORIGIN_CALCULATED
    assert item.value == "4.200 kWh"
    assert "3 Personen" in item.explanation


def test_bill_far_from_the_reference_is_noted_not_changed():
    answers = complete_answers()
    answers["haushalt"]["annual_kwh"] = 9000.0
    proposal = _proposal(answers)
    assert proposal.profile["annual_kwh"] == 9000.0
    assert _item(proposal, "haushalt", "Jahresverbrauch").origin == ORIGIN_ANSWER
    card = next(c for c in proposal.cards if c.step == "haushalt")
    assert "über dem Richtwert" in card.notes[0]


def test_house_profile_from_place_and_grid_area():
    proposal = _proposal(complete_answers())
    profile = proposal.profile
    assert profile["label"] == "Haus Dornbirn"
    assert (profile["land"], profile["region"]) == ("AT", "8")
    assert profile["netznutzung"]["area_id"] == GRID_AREA
    assert profile["timezone_name"] == "Europe/Vienna"
    assert profile["heating_enabled"] is False
    assert profile["consumers"] == []


def test_pv_battery_and_inverter_from_rules_of_thumb():
    proposal = _proposal(complete_answers())
    (pv,), battery, inverter = proposal.pv_systems, proposal.battery, proposal.inverter
    assert (pv["kwp"], pv["pv_azimuth"], pv["pv_tilt"]) == (8.2, 45.0, 35.0)
    assert battery["battery_max_charge_power_kw"] == 5.0  # 10 kWh × 0.5 C
    assert inverter["type"] == "hybrid"
    assert inverter["max_ac_power_kw"] == round(8.2 / 1.1, 2)
    assert pv["inverter_id"] == battery["inverter_id"] == inverter["id"]
    assert _item(proposal, "pv_batterie", "PV-Feld 1: Neigung").origin == ORIGIN_TYPE_DEFAULT
    assert _item(proposal, "pv_batterie", "PV-Feld 1: Ausrichtung").value == "Südwest"


def test_battery_only_inverter_follows_the_battery_power():
    proposal = _proposal(complete_answers(pv=False))
    assert proposal.pv_systems == ()
    assert proposal.inverter["type"] == "battery"
    assert proposal.inverter["max_ac_power_kw"] == 5.0


def test_no_pv_no_battery_creates_no_components_and_no_export():
    proposal = _proposal(complete_answers(pv=False, battery=False))
    assert (proposal.inverter, proposal.battery, proposal.pv_systems) == (None, None, ())
    assert proposal.live_settings["export_tariff_id"] == "__user_fixed__"
    assert proposal.live_settings["user_export_cent_kwh"] == 0.0
    assert _item(proposal, "strom", "Einspeisetarif").origin == ORIGIN_CALCULATED


def test_custom_tilt_and_own_import_price():
    answers = complete_answers()
    answers["pv_batterie"].update(pitch="custom", tilt_deg=22.0)
    answers["strom"].update(import_tariff_id=OWN_PRICE, import_cent_kwh=28.5)
    proposal = _proposal(answers)
    assert proposal.pv_systems[0]["pv_tilt"] == 22.0
    assert _item(proposal, "pv_batterie", "PV-Feld 1: Neigung").origin == ORIGIN_ANSWER
    assert proposal.live_settings["import_tariff_id"] == "__user_fixed__"
    assert proposal.live_settings["user_import_cent_kwh"] == 28.5


def test_heating_is_named_as_not_modelled():
    proposal = _proposal(complete_answers())
    assert any("Die Heizung ist nicht berücksichtigt" in note for note in proposal.notes)


# --- geocoder --------------------------------------------------------------------------------


class _Response:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.headers = {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


def _transport(payload, calls=None):
    def send(url, params, timeout):
        if calls is not None:
            calls.append(params)
        return _Response(payload)

    return send


_DORNBIRN = {
    "name": "Dornbirn",
    "latitude": 47.41427,
    "longitude": 9.74195,
    "country_code": "AT",
    "timezone": "Europe/Vienna",
    "admin1": "Vorarlberg",
    "admin2": "Politischer Bezirk Dornbirn",
}


def test_search_places_maps_hits_and_region():
    calls: list[dict] = []
    places = geocoder.search_places("Dornbirn", "AT", transport=_transport({"results": [_DORNBIRN]}, calls))
    assert calls[0]["countryCode"] == "AT"
    assert calls[0]["name"] == "Dornbirn"
    (place,) = places
    assert (place.latitude, place.longitude, place.region) == (47.41427, 9.74195, "8")
    assert place.label == "Dornbirn, Politischer Bezirk Dornbirn, Vorarlberg"


def test_search_places_drops_hits_of_other_countries():
    other = {**_DORNBIRN, "country_code": "DE"}
    assert geocoder.search_places("Dornbirn", "AT", transport=_transport({"results": [other]})) == []


def test_search_places_without_hits_is_an_empty_list():
    assert geocoder.search_places("Xqzzv", "AT", transport=_transport({"generationtime_ms": 0.1})) == []


def test_unreachable_geocoder_is_an_error_not_a_default_position():
    def down(url, params, timeout):
        raise requests.ConnectionError("no route")

    with pytest.raises(geocoder.GeocoderError, match="Koordinaten von Hand"):
        geocoder.search_places("Dornbirn", "AT", transport=down)


def test_swiss_canton_names_map_to_region_codes():
    assert geocoder.region_code("CH", "Kanton Zürich") == "ZH"
    assert geocoder.region_code("DE", "Bayern") == "BY"
    assert geocoder.region_code("AT", "Atlantis") is None


# --- apply -----------------------------------------------------------------------------------


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _apply(answers, created=None):
    return apply_proposal(
        _proposal(answers), answers=answers, created=created or {}, paths=default_paths()
    )


def test_apply_on_an_empty_config_reaches_a_runnable_reference_scenario(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    from ui import setup_readiness

    assert setup_readiness.is_planning_ready() is False
    created = _apply(complete_answers())

    assert created == {
        "house_profile_id": "haus_dornbirn",
        "inverter_id": "wechselrichter",
        "battery_id": "batterie",
        "pv_system_id": "pv_feld_1",
    }
    live = _read(config_dir / "backtesting_scenarios.json")["scenarios"][0]["settings"]
    assert live["house_profile_id"] == "haus_dornbirn"
    assert live["battery_ids"] == ["batterie"]
    assert live["pv_system_ids"] == ["pv_feld_1"]
    assert (live["import_tariff_id"], live["export_tariff_id"]) == ("awattar_at", "dynamic_epex")
    stored = load_answers_document(str(config_dir / "setup_assistant.json"))
    assert stored["created"] == created
    assert setup_readiness.is_planning_ready() is True

    from house_config.scenario_resolution import resolve_live_scenario_settings

    resolved = resolve_live_scenario_settings(
        _read(config_dir / "config.json"),
        backtesting_scenarios_path=str(config_dir / "backtesting_scenarios.json"),
        components_path=str(config_dir / "components.json"),
        tariffs_path=str(config_dir / "tariffs.json"),
        house_profiles_path=str(config_dir / "house_profiles.json"),
    )
    assert resolved["battery_capacity_kwh"] == 10.0
    assert resolved["pv_kwp"] == pytest.approx(8.2)


def test_reapply_replaces_only_the_assistants_objects(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    created = _apply(complete_answers())
    answers = complete_answers(battery=False)
    answers["haushalt"]["persons"] = 2

    again = _apply(answers, created)

    assert "battery_id" not in again
    assert again["house_profile_id"] == created["house_profile_id"]
    components = _read(config_dir / "components.json")
    assert components["batteries"] == []
    assert [i["type"] for i in components["inverters"]] == ["pv_string"]
    (profile,) = _read(config_dir / "house_profiles.json")["profiles"]
    assert profile["persons"] == 2
    live = _read(config_dir / "backtesting_scenarios.json")["scenarios"][0]["settings"]
    assert live["battery_ids"] == []


def test_foreign_live_scenario_is_not_overwritten(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    path = config_dir / "backtesting_scenarios.json"
    doc = _read(path)
    doc["scenarios"][0]["settings"]["house_profile_id"] = "my_house"
    path.write_text(json.dumps(doc), encoding="utf-8")
    before = {p.name: p.read_bytes() for p in config_dir.iterdir()}

    with pytest.raises(ApplyError, match="Hausprofil 'my_house'"):
        _apply(complete_answers())

    assert {p.name: p.read_bytes() for p in config_dir.iterdir()} == before


def test_failed_write_restores_every_file(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    before = {p.name: p.read_bytes() for p in config_dir.iterdir()}
    import setup_assistant.apply as apply_module

    def fail(path, doc):
        raise OSError("disk full")

    monkeypatch.setattr(apply_module, "write_json_dict", fail)
    with pytest.raises(ApplyError, match="nichts geändert"):
        _apply(complete_answers())

    assert {p.name: p.read_bytes() for p in config_dir.iterdir()} == before


def test_own_grid_fee_writes_a_user_grid_area(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    answers = complete_answers()
    answers["haus"].update(
        land="DE",
        place_label="München, Bayern",
        region="BY",
        timezone_name="Europe/Berlin",
        grid_area_id=OWN_GRID_AREA,
        grid_own_cent_kwh=9.5,
    )
    answers["strom"].update(
        import_tariff_id=OWN_PRICE,
        import_cent_kwh=32.0,
        export_tariff_id=OWN_PRICE,
        export_cent_kwh=8.0,
    )

    _apply(answers)

    (profile,) = _read(config_dir / "house_profiles.json")["profiles"]
    assert profile["netznutzung"]["area_id"] == "user_haus_muenchen"
    (area,) = _read(config_dir / "user_grid_fees.json")["areas"]
    assert area["id"] == "user_haus_muenchen"
    from ui import setup_readiness

    assert setup_readiness.is_planning_ready() is True


def test_config_pack_carries_the_answers(tmp_path, monkeypatch):
    import io
    import zipfile

    config_dir = empty_config_dir(tmp_path, monkeypatch)
    _apply(complete_answers())
    from runtime_store.config_pack import build_config_pack_bytes

    with zipfile.ZipFile(io.BytesIO(build_config_pack_bytes())) as archive:
        assert "setup_assistant.json" in archive.namelist()
        doc = json.loads(archive.read("setup_assistant.json"))
    assert doc["created"]["house_profile_id"] == "haus_dornbirn"
    assert (config_dir / "setup_assistant.json").is_file()


# --- appliances (P2) -------------------------------------------------------------------------


def test_appliances_become_flex_consumers_from_class_persons_and_presence():
    proposal = _proposal(complete_answers(appliances=True))
    washer, dishwasher = proposal.profile["consumers"]
    assert (washer["id"], washer["type"], washer["earnie_role"]) == (
        "waschmaschine",
        "generic",
        "flex",
    )
    # class C: 0.56 kWh per 2 h run; 3 persons: 4 runs; partly at home: 14 h ± 4 h
    assert washer["nominal_power_kw"] == pytest.approx(0.28)
    assert washer["schedule"] == {
        "runs_per_week": 4,
        "duration_h": 2.0,
        "start_hour": 14,
        "start_shift_h": 4.0,
    }
    # „weiß ich nicht“ + up to 10 years → class D: 0.79 kWh, 3 persons: 5 runs
    assert dishwasher["nominal_power_kw"] == pytest.approx(0.395)
    assert dishwasher["schedule"]["runs_per_week"] == 5
    item = _item(proposal, "geraete", "Geschirrspüler (Klasse D aus dem Alter „bis 10 Jahre“)")
    assert item.origin == ORIGIN_CALCULATED
    assert "205 kWh/Jahr" in item.value  # 0.79 × 5 × 52
    assert proposal.conflicts == ()


def test_present_appliance_needs_class_or_age_and_presence():
    answers = complete_answers(appliances=True)
    answers["haushalt"]["at_home"] = None
    answers["geraete"]["dishwasher_age"] = None
    gaps = missing_answers(answers)
    assert gaps["haushalt"] == ["Angeben, ob werktags tagsüber jemand zu Hause ist"]
    assert gaps["geraete"] == ["Geschirrspüler: Alter wählen"]


def test_appliances_above_the_annual_consumption_are_a_conflict_not_trimmed():
    answers = complete_answers(appliances=True)
    answers["haushalt"]["annual_kwh"] = 300.0
    proposal = _proposal(answers)
    assert proposal.profile["annual_kwh"] == 300.0
    (conflict,) = proposal.conflicts
    assert "Jahresverbrauch" in conflict
    with pytest.raises(ApplyError, match="Geräte, E-Auto und Heizung brauchen zusammen"):
        apply_proposal(proposal, answers=answers, created={}, paths=default_paths())


def test_reapply_keeps_consumers_and_fields_added_in_the_forms(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    created = _apply(complete_answers(appliances=True))
    assert created["consumer_ids"] == ["waschmaschine", "geschirrspueler"]
    path = config_dir / "house_profiles.json"
    doc = _read(path)
    doc["profiles"][0]["consumers"].append(
        {
            "id": "sauna",
            "label": "Sauna",
            "type": "generic",
            "earnie_role": "flex",
            "nominal_power_kw": 6.0,
            "schedule": {"runs_per_week": 1, "duration_h": 2.0, "start_hour": 18, "start_shift_h": 2.0},
        }
    )
    doc["profiles"][0]["vat_deductible"] = True
    path.write_text(json.dumps(doc), encoding="utf-8")
    answers = complete_answers(appliances=True)
    answers["geraete"]["dishwasher"] = "no"

    again = _apply(answers, created)

    (profile,) = _read(path)["profiles"]
    assert [c["id"] for c in profile["consumers"]] == ["sauna", "waschmaschine"]
    assert profile["vat_deductible"] is True
    assert again["consumer_ids"] == ["waschmaschine"]


def test_appliance_energy_follows_the_eu_label_formulas():
    """Washing machine 7 kg and dishwasher 13 place settings: class middle × reference energy."""
    types = type_defaults()["appliances"]["types"]
    sce_washing = -0.0025 * 7**2 + 0.0846 * 7 + 0.392  # EU 2019/2014 Annex IV
    spec_dishwasher = 0.025 * 13 + 1.35  # EU 2019/2017 Annex IV
    assert types["washing_machine"]["kwh_per_run"]["C"] == round(64.5 / 100 * sce_washing, 2)
    assert types["dishwasher"]["kwh_per_run"]["A"] == round(29 / 100 * spec_dishwasher, 2)
    for appliance in types.values():
        energy = [appliance["kwh_per_run"][c] for c in "ABCDEFG"]
        assert energy == sorted(energy), "worse class must not use less energy"
    assert "NOT YET SOURCED" not in type_defaults()["appliances"]["source"]


# --- P3: E-Auto ------------------------------------------------------------------------------


def _ev(proposal):
    return next(c for c in proposal.profile["consumers"] if c["type"] == "ev")


def test_ev_from_distances_hours_and_wallbox():
    proposal = _proposal(complete_answers(ev=True))
    ev = _ev(proposal)
    # compact: 60 kWh usable, ADAC 17.6 kWh/100 km × 0.931 = 16.4 kWh/100 km from the battery
    assert ev["battery_capacity_kwh"] == 60.0
    schedule = ev["charging_schedule"]
    assert schedule["target_soc_percent"] == 80.0
    # 40 km × 16.4 / 100 = 6.56 kWh = 10.9 % of 60 kWh
    assert schedule["weekday"] == {
        "car_available_from_hour": 17,
        "ready_by_hour": 7,
        "daily_rest_soc": 69.1,
    }
    assert schedule["weekend"]["daily_rest_soc"] == 74.5
    assert schedule["charging_efficiency"] == 0.931
    assert proposal.wallbox["phases"] == 3 and proposal.wallbox["max_current_a"] == 16.0
    assert ev["wallbox_assignment"] == {"mode": "fixed", "wallbox_id": proposal.wallbox["id"]}
    assert proposal.conflicts == ()


def test_ev_energy_is_added_to_the_household_reference_not_to_a_bill():
    without = _proposal(complete_answers())
    with_ev = _proposal(complete_answers(ev=True))
    year = _item(with_ev, "eauto", "Strom im Jahr").value
    ev_kwh = float(year.split()[0].replace(".", "").replace(",", "."))
    assert 1500 < ev_kwh < 2500  # (40 km × 5 + 20 km × 2) × 52 × 0.164 / 0.931 ≈ 2,200
    assert with_ev.profile["annual_kwh"] == pytest.approx(without.profile["annual_kwh"] + ev_kwh, abs=1)
    answers = complete_answers(ev=True)
    answers["haushalt"]["annual_kwh"] = 6000.0
    assert _proposal(answers).profile["annual_kwh"] == 6000.0


def test_distance_beyond_the_usable_band_is_a_conflict_with_the_numbers():
    answers = complete_answers(ev=True)
    answers["eauto"].update(size="small", km_workday=200.0)
    proposal = _proposal(answers)
    (conflict,) = proposal.conflicts
    # small: 42.2 kWh, 18.5 × 0.931 = 17.2 kWh/100 km; 200 km = 34.4 kWh > 70 % of 42.2 = 29.5
    assert "200 km an einem Werktag brauchen 34,4 kWh" in conflict
    assert "29,5 kWh nutzbar" in conflict
    with pytest.raises(ApplyError, match="200 km"):
        apply_proposal(proposal, answers=answers, created={}, paths=default_paths())


def test_ev_own_values_and_gaps():
    answers = complete_answers(ev=True)
    answers["eauto"].update(size="own", capacity_kwh=None, leaves_hour=8, back_hour=8)
    assert missing_answers(answers)["eauto"] == [
        "Nutzbare Akkukapazität in kWh angeben",
        "Verbrauch in kWh/100 km angeben",
        "„Weg ab“ und „zurück um“ müssen verschiedene Uhrzeiten sein",
    ]
    answers["eauto"].update(capacity_kwh=50.0, consumption_kwh_100km=20.0, back_hour=18)
    ev = _ev(_proposal(answers))
    assert ev["battery_capacity_kwh"] == 50.0
    assert ev["charging_schedule"]["weekday"]["daily_rest_soc"] == 64.0  # 80 − 40 × 0.2 / 50


def test_apply_writes_the_wallbox_and_removes_it_with_the_answer_no(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    answers = complete_answers(ev=True)
    answers["eauto"]["connection"] = "wallbox_3_7"
    created = _apply(answers)
    components = _read(config_dir / "components.json")
    (wallbox,) = components["wallboxes"]
    assert wallbox["id"] == created["wallbox_id"]
    assert (wallbox["phases"], wallbox["max_current_a"]) == (1, 16.0)
    (profile,) = _read(config_dir / "house_profiles.json")["profiles"]
    (ev,) = [c for c in profile["consumers"] if c["type"] == "ev"]
    assert ev["wallbox_assignment"]["wallbox_id"] == wallbox["id"]
    assert created["consumer_ids"] == [ev["id"]]

    answers["eauto"] = {"has_ev": "no"}
    again = _apply(answers, created)

    assert not _read(config_dir / "components.json").get("wallboxes")
    (profile,) = _read(config_dir / "house_profiles.json")["profiles"]
    assert profile["consumers"] == []
    assert "wallbox_id" not in again


# --- P4: „planen“ and comparison scenarios ---------------------------------------------------


def _scenario(proposal, scenario_id):
    return next(s for s in proposal.scenarios if s["id"] == scenario_id)


def test_planned_pv_and_battery_are_sized_by_the_rule_of_thumb_and_kept_out_of_the_reference():
    answers = complete_answers()
    answers["pv_batterie"].update(has_pv="plan", kwp=None, has_battery="plan", capacity_kwh=None)
    proposal = _proposal(answers)
    # 4,200 kWh: PV 1.5 kWp/MWh = 6.3 → 6.5 kWp; battery 1.0 kWh/MWh = 4.2 → 4 kWh (≤ 1.5 × 6.5)
    assert proposal.pv_planned[0]["kwp"] == 6.5
    assert proposal.battery_planned["battery_capacity_kwh"] == 4.0
    assert proposal.pv_systems == () and proposal.battery is None
    assert proposal.live_settings["pv_system_ids"] == [] and proposal.live_settings["battery_ids"] == []
    assert proposal.live_settings["user_export_cent_kwh"] == 0.0
    with_pv = _scenario(proposal, "einrichtung_mit_pv")
    assert with_pv["label"] == "Mit PV 6,5 kWp"
    assert with_pv["settings"]["pv_system_ids"] == [proposal.pv_planned[0]["id"]]
    assert with_pv["settings"]["export_tariff_id"] == EXPORT_TARIFF
    assert "user_export_cent_kwh" not in with_pv["settings"]
    both = _scenario(proposal, "einrichtung_mit_batterie")
    assert both["label"] == "Mit Batterie 4,0 kWh und PV 6,5 kWp"
    assert both["settings"]["battery_ids"] == [proposal.battery_planned["id"]]
    # awattar_at is dynamic already: no comparison with the dynamic tariff
    assert [s["id"] for s in proposal.scenarios] == ["einrichtung_mit_pv", "einrichtung_mit_batterie"]


def test_planned_battery_is_capped_by_the_pv_size():
    answers = complete_answers()
    answers["pv_batterie"].update(kwp=2.0, has_battery="plan", capacity_kwh=None)
    proposal = _proposal(answers)
    assert proposal.battery_planned["battery_capacity_kwh"] == 3.0  # 1.5 × 2 kWp < 4.2


def test_fixed_price_gets_a_comparison_with_the_dynamic_tariff_of_the_country():
    answers = complete_answers()
    answers["strom"].update(import_tariff_id="own_price", import_cent_kwh=30.0)
    proposal = _proposal(answers)
    (dynamic,) = proposal.scenarios
    assert dynamic["label"] == "Mit dynamischem Tarif"
    assert dynamic["settings"]["import_tariff_id"] == "awattar_at"
    assert "user_import_cent_kwh" not in dynamic["settings"]
    assert dynamic["settings"]["battery_ids"] == proposal.live_settings["battery_ids"]


def test_apply_writes_planned_components_and_scenarios_and_replaces_only_its_own(
    tmp_path, monkeypatch
):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    answers = complete_answers(battery=False)
    answers["pv_batterie"].update(has_battery="plan", capacity_kwh=None)
    answers["strom"].update(import_tariff_id="own_price", import_cent_kwh=30.0)
    created = _apply(answers)
    doc = _read(config_dir / "backtesting_scenarios.json")
    by_id = {s["id"]: s for s in doc["scenarios"]}
    assert created["scenario_ids"] == ["einrichtung_mit_batterie", "einrichtung_dynamischer_tarif"]
    batteries = {b["id"] for b in _read(config_dir / "components.json")["batteries"]}
    assert by_id["einrichtung_mit_batterie"]["settings"]["battery_ids"] == [created["battery_planned_id"]]
    assert created["battery_planned_id"] in batteries
    assert by_id["live"]["settings"]["battery_ids"] == []
    doc["scenarios"].append({"id": "eigenes", "label": "Eigenes", "settings": {"house_profile_id": created["house_profile_id"]}})
    (config_dir / "backtesting_scenarios.json").write_text(json.dumps(doc), encoding="utf-8")

    answers["pv_batterie"]["has_battery"] = "no"
    answers["strom"].update(import_tariff_id=IMPORT_TARIFF, import_cent_kwh=None)
    again = _apply(answers, created)

    ids = [s["id"] for s in _read(config_dir / "backtesting_scenarios.json")["scenarios"]]
    assert ids == ["live", "eigenes"]
    assert "scenario_ids" not in again
    assert not _read(config_dir / "components.json").get("batteries")


def test_removing_a_planned_battery_used_by_a_foreign_scenario_is_an_error(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    answers = complete_answers(battery=False)
    answers["pv_batterie"].update(has_battery="plan", capacity_kwh=None)
    created = _apply(answers)
    doc = _read(config_dir / "backtesting_scenarios.json")
    doc["scenarios"].append(
        {"id": "eigenes", "label": "Eigenes", "settings": {"battery_ids": [created["battery_planned_id"]]}}
    )
    (config_dir / "backtesting_scenarios.json").write_text(json.dumps(doc), encoding="utf-8")
    answers["pv_batterie"]["has_battery"] = "no"
    with pytest.raises(ApplyError, match="Eigenes"):
        _apply(answers, created)


def test_dynamic_tariffs_of_the_type_defaults_are_in_the_shipped_catalog():
    catalog = json.loads(Path("share/config/tariffs.json").read_text(encoding="utf-8"))
    for land, tariff_id in type_defaults()["planning"]["dynamic_import_tariff_by_land"].items():
        tariffs = catalog["import_tariffs"]
        tariff = (
            tariffs[tariff_id]
            if isinstance(tariffs, dict)
            else next(t for t in tariffs if t["id"] == tariff_id)
        )
        assert (tariff["type"], tariff["land"]) == ("spot_hourly", land)


def test_preview_lists_what_a_reapply_changes_in_the_assistants_objects(tmp_path, monkeypatch):
    from setup_assistant.apply import plan_apply
    from setup_assistant.changes import CHANGED, NEW, REMOVED, preview_changes

    config_dir = empty_config_dir(tmp_path, monkeypatch)
    answers = complete_answers(appliances=True)
    first = plan_apply(_proposal(answers), created={}, paths=default_paths())
    assert {(c.kind, c.action) for c in preview_changes(first, {})} >= {
        ("Hausprofil", NEW),
        ("Batterie", NEW),
        ("Ist-Szenario", CHANGED),  # the empty config has a Live scenario without references
    }
    created = _apply(answers)
    # an edit in the forms since then
    components = _read(config_dir / "components.json")
    components["batteries"][0]["battery_capacity_kwh"] = 12.0
    (config_dir / "components.json").write_text(json.dumps(components), encoding="utf-8")
    answers["pv_batterie"]["kwp"] = 9.0
    answers["geraete"]["dishwasher"] = "no"

    changes = preview_changes(
        plan_apply(_proposal(answers), created=created, paths=default_paths()), created
    )

    by_kind = {(c.kind, c.action): c for c in changes}
    assert "battery_capacity_kwh: 12.0 → 10.0" in by_kind[("Batterie", CHANGED)].details
    assert "kwp: 8.2 → 9.0" in by_kind[("PV-Feld", CHANGED)].details
    assert "Verbraucher Geschirrspüler: entfernt" in by_kind[("Hausprofil", CHANGED)].details
    assert ("Ist-Szenario", CHANGED) not in by_kind  # same ids and tariffs
    assert all(c.action != REMOVED for c in changes)


# --- P5: Heizung -----------------------------------------------------------------------------


def test_heat_pump_from_area_building_state_and_persons():
    proposal = _proposal(complete_answers(heating=True))
    # existing → class 3, 80 kWh/m²a: 140 m² = 11,200 kWh; hot water 3 × 2 × 7 × 52 = 2,184 kWh
    assert proposal.profile["heating_enabled"] is True
    assert proposal.profile["thermal"] == {"living_area_m2": 140.0, "building_class": 3}
    system = proposal.heating_system
    assert system["heat_source"] == {"type": "heat_pump", "heat_pump_type": "luft"}
    assert system["heating_power_kw"] == 6.5  # 11,200 kWh / 1,800 h = 6.2 → 6.5
    (heating,) = [c for c in proposal.profile["consumers"] if c["type"] == "thermal_annual"]
    assert heating["heating_system_id"] == system["id"]
    electric = _item(proposal, "heizung", "Strom für die Heizung").value
    assert electric == "3.824 kWh im Jahr"  # 13,384 / 3.5
    # no bill: reference 4,200 + heat pump
    assert proposal.profile["annual_kwh"] == pytest.approx(4200 + 13384 / 3.5)
    assert proposal.notes == ()


def test_gas_heating_uses_no_electricity_and_an_own_power_is_kept():
    answers = complete_answers(heating=True)
    answers["heizung"].update(heat_source="gas", heating_power_kw=12.0)
    proposal = _proposal(answers)
    assert proposal.heating_system["heating_power_kw"] == 12.0
    assert proposal.profile["annual_kwh"] == 4200
    assert not any(i.label == "Strom für die Heizung" for c in proposal.cards for i in c.items)


def test_heating_gaps():
    answers = complete_answers(heating=True)
    answers["heizung"].update(living_area_m2=None, building_age=None)
    assert missing_answers(answers)["heizung"] == [
        "Beheizte Wohnfläche in m² angeben",
        "Zustand des Gebäudes wählen",
    ]


def test_apply_writes_heating_and_refuses_next_to_a_form_heating(tmp_path, monkeypatch):
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    install_open_meteo_climate_mock(monkeypatch)
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    created = _apply(complete_answers(heating=True))
    components = _read(config_dir / "components.json")
    (system,) = components["heating_systems"]
    assert system["id"] == created["heating_system_id"]
    (profile,) = _read(config_dir / "house_profiles.json")["profiles"]
    assert profile["heating_enabled"] is True
    assert profile["thermal"]["living_area_m2"] == 140.0
    (heating,) = [c for c in profile["consumers"] if c["type"] == "thermal_annual"]
    assert heating["heating_system_id"] == system["id"]

    # „nicht betrachten“: the assistant's heating goes, the switch goes off
    again = _apply(complete_answers(heating=False), created)
    (profile,) = _read(config_dir / "house_profiles.json")["profiles"]
    assert profile["heating_enabled"] is False
    assert not [c for c in profile["consumers"] if c["type"] == "thermal_annual"]
    assert not _read(config_dir / "components.json").get("heating_systems")

    # a heating from the forms stays with „nicht betrachten“ and blocks an assistant heating
    components = _read(config_dir / "components.json")
    components["heating_systems"] = [
        {"id": "hk", "label": "HK", "heat_source": {"type": "gas"}, "heating_power_kw": 9.0}
    ]
    (config_dir / "components.json").write_text(json.dumps(components), encoding="utf-8")
    doc = _read(config_dir / "house_profiles.json")
    doc["profiles"][0]["consumers"].append(
        {"id": "hk_heizung", "label": "Gasheizung", "type": "thermal_annual", "heating_system_id": "hk"}
    )
    doc["profiles"][0]["heating_enabled"] = True
    (config_dir / "house_profiles.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ApplyError, match="Gasheizung"):
        _apply(complete_answers(heating=True), again)
    _apply(complete_answers(heating=False), again)
    (profile,) = _read(config_dir / "house_profiles.json")["profiles"]
    assert profile["heating_enabled"] is True


def test_unreachable_weather_for_the_heating_is_an_apply_error_and_writes_nothing(
    tmp_path, monkeypatch
):
    from data import open_meteo_solar_archive as archive
    from opendata.http import ApiUnreachableError

    def down(**kwargs):
        raise ApiUnreachableError("archive-api.open-meteo.com: timeout")

    from optimizer.thermal_year_cache import clear_year_model_caches

    # Earlier tests in the same worker may have cached the climate year on disk or in memory.
    monkeypatch.setenv("EARNIE_OPEN_METEO_CACHE_PATH", str(tmp_path / "open_meteo_cache"))
    archive.clear_open_meteo_bundle_mem_cache()
    clear_year_model_caches()
    monkeypatch.setattr(archive, "_fetch_hourly_archive_chunk", down)
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    before = _read(config_dir / "house_profiles.json")
    with pytest.raises(ApplyError, match="Wetterdaten für die Heizung"):
        _apply(complete_answers(heating=True))
    assert _read(config_dir / "house_profiles.json") == before


def test_heating_full_load_hours_are_sourced():
    heating = type_defaults()["heating"]
    assert heating["full_load_hours_by_class"] == {"1": 1000, "2": 1000, "3": 1800, "4": 1800}
    assert "NOT SOURCED" not in heating["source"] and "npro.energy" in heating["source"]


# --- several PV fields -----------------------------------------------------------------------

_EAST = {"kwp": 4.0, "direction": "O", "azimuth_deg": None, "pitch": "normal", "tilt_deg": None}
_ANGLE = {"kwp": 3.0, "direction": "custom", "azimuth_deg": 30.0, "pitch": "flat", "tilt_deg": None}


def _two_fields(**changes):
    answers = complete_answers(**changes)
    set_pv_fields(answers["pv_batterie"], [dict(_EAST), dict(_ANGLE)])
    return answers


def test_several_pv_fields_share_the_inverter_and_take_an_angle():
    proposal = _proposal(_two_fields(battery=False))
    east, angle = proposal.pv_systems
    assert (east["label"], angle["label"]) == ("PV-Feld 1", "PV-Feld 2")
    assert (east["pv_azimuth"], angle["pv_azimuth"]) == (-90.0, 30.0)
    assert proposal.inverter["max_ac_power_kw"] == round(7.0 / 1.1, 2)
    assert east["inverter_id"] == angle["inverter_id"] == proposal.inverter["id"]
    assert proposal.live_settings["pv_system_ids"] == [east["id"], angle["id"]]
    assert _item(proposal, "pv_batterie", "PV-Feld 2: Ausrichtung").value.startswith("30°")


def test_gaps_name_the_pv_field():
    answers = _two_fields()
    answers["pv_batterie"]["more_pv_fields"][0]["azimuth_deg"] = None
    assert missing_answers(answers)["pv_batterie"] == [
        "PV-Feld 2: Ausrichtung als Winkel zwischen −180° und 180° angeben"
    ]


def test_several_planned_pv_fields_need_their_power_and_are_summed_up():
    answers = _two_fields(battery=False)
    answers["pv_batterie"]["has_pv"] = "plan"
    proposal = _proposal(answers)
    with_pv = _scenario(proposal, "einrichtung_mit_pv")
    assert with_pv["label"] == "Mit PV 7,0 kWp"
    assert with_pv["settings"]["pv_system_ids"] == [f["id"] for f in proposal.pv_planned]
    answers["pv_batterie"]["kwp"] = None
    assert missing_answers(answers)["pv_batterie"] == ["PV-Feld 1: Leistung in kWp angeben"]


def test_several_pv_fields_round_trip_and_bad_ones_are_errors(tmp_path):
    path = str(tmp_path / "setup_assistant.json")
    created = {"pv_system_id": "a", "more_pv_system_ids": ["b"]}
    save_answers_document(path, _two_fields(), created)
    doc = load_answers_document(path)
    assert pv_fields(doc["answers"]["pv_batterie"]) == [_EAST, _ANGLE]
    assert doc["created"] == created
    for bad, match in (("x", "Liste"), ([{"foo": 1}], "foo"), ([{"pitch": "x"}], "PV-Feld 2")):
        answers = complete_answers()
        answers["pv_batterie"]["more_pv_fields"] = bad
        with pytest.raises(ValueError, match=match):
            save_answers_document(path, answers, {})


def test_apply_writes_every_pv_field_and_removes_a_dropped_one(tmp_path, monkeypatch):
    from setup_assistant.apply import plan_apply
    from setup_assistant.changes import REMOVED, preview_changes

    config_dir = empty_config_dir(tmp_path, monkeypatch)
    created = _apply(_two_fields())
    ids = [created["pv_system_id"], *created["more_pv_system_ids"]]
    components = _read(config_dir / "components.json")
    assert [(p["id"], p["kwp"]) for p in components["pv_systems"]] == list(zip(ids, (4.0, 3.0)))
    live = _read(config_dir / "backtesting_scenarios.json")["scenarios"][0]["settings"]
    assert live["pv_system_ids"] == ids
    assert _apply(_two_fields(), created) == created  # own fields are not foreign

    answers = complete_answers()
    plan = plan_apply(_proposal(answers), created=created, paths=default_paths())
    assert ("PV-Feld", "PV-Feld 2", REMOVED) in [
        (c.kind, c.label, c.action) for c in preview_changes(plan, created)
    ]
    again = _apply(answers, created)
    assert "more_pv_system_ids" not in again
    assert [p["id"] for p in _read(config_dir / "components.json")["pv_systems"]] == ids[:1]


def test_dropping_a_pv_field_used_by_a_foreign_scenario_is_an_error(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    created = _apply(_two_fields())
    path = config_dir / "backtesting_scenarios.json"
    doc = _read(path)
    doc["scenarios"].append(
        {"id": "eigenes", "label": "Eigenes", "settings": {"pv_system_ids": created["more_pv_system_ids"]}}
    )
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ApplyError, match="Eigenes"):
        _apply(complete_answers(), created)
