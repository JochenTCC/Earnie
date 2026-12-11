"""Tests für Hauskonfigurator-Entitäten, Tarife und Szenario-Auflösung (Version 1.24)."""
from __future__ import annotations

from tests.fixtures.heating_catalog import (
    normalize_inline_house,
    save_inline_house,
    write_inline_house,
)
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest

import config
from data.consumption_profiles import build_hourly_kw_profile
from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock
from house_config.baseload import (
    compute_baseload_kwh,
    consumer_annual_kwh,
    profile_baseload_kwh,
    resolve_profile_baseload,
)
from house_config.entity_resolution import (
    batteries_by_id,
    resolve_battery_into_settings,
    resolve_pv_into_settings,
)
from house_config.ev_profile import estimate_ev_annual_kwh, ev_hourly_kw_for_day
from house_config.profiles_store import load_house_profiles_document
from house_config.tariffs_store import load_tariffs_document
from optimizer.charging_context import hour_in_charging_window


def _sample_ev_consumer() -> dict:
    return {
        "id": "ev",
        "label": "E-Auto",
        "type": "ev",
        "nominal_power_kw": 3.5,
        "min_power_kw": 1.4,
        "min_on_quarterhours": 4,
        "battery_capacity_kwh": 60.0,
        "charging_schedule": {
            "target_soc_percent": 100.0,
            "charging_efficiency": 0.95,
            "forecast_when_absent": True,
            "weekday": {
                "car_available_from_hour": 18,
                "ready_by_hour": 7,
                "daily_rest_soc": 40.0,
            },
            "weekend": {
                "car_available_from_hour": 20,
                "ready_by_hour": 9,
                "daily_rest_soc": 30.0,
            },
        },
    }


def test_batteries_by_id_from_fixture():
    batteries = batteries_by_id(config.CONFIG.get_components_catalog())
    assert "test_battery" in batteries
    assert batteries["test_battery"]["battery_capacity_kwh"] == 8.0


def test_resolve_battery_into_settings():
    batteries = batteries_by_id(config.CONFIG.get_components_catalog())
    resolved = resolve_battery_into_settings(
        {"battery_ids": ["test_battery"]}, batteries
    )
    assert resolved["battery_capacity_kwh"] == 8.0
    assert resolved["_battery_wear"]["enabled"] is True
    assert "battery_id" not in resolved
    assert "battery_ids" not in resolved
    assert len(resolved["_planning_batteries"]) == 1
    assert resolved["_planning_batteries"][0]["id"] == "test_battery"


def test_resolve_battery_into_settings_without_id():
    from house_config.entity_resolution import ZERO_BATTERY_FLAT

    resolved = resolve_battery_into_settings({}, {})
    assert resolved["battery_capacity_kwh"] == ZERO_BATTERY_FLAT["battery_capacity_kwh"]
    assert resolved["battery_max_power_kw"] == 0.0
    assert "battery_id" not in resolved
    assert "battery_ids" not in resolved
    assert resolved["_planning_batteries"] == []


def test_battery_wear_cent_per_kwh_from_entity():
    from house_config.entity_resolution import battery_wear_cent_per_kwh

    batteries = batteries_by_id(config.CONFIG.get_components_catalog())
    bat = batteries["test_battery"]
    wear = battery_wear_cent_per_kwh(bat)
    assert wear == pytest.approx(2.5, rel=1e-3)


def test_resolve_pv_into_settings():
    from house_config.entity_resolution import pv_systems_by_id

    pv_map = pv_systems_by_id(config.CONFIG.get_components_catalog())
    with pytest.raises(ValueError, match="pv_system_ids"):
        resolve_pv_into_settings({"pv_system_id": "test_pv"}, pv_map)
    resolved = resolve_pv_into_settings({"pv_system_ids": ["test_pv"]}, pv_map)
    assert resolved["pv_kwp"] == 6.0
    assert len(resolved["_planning_pv_systems"]) == 1
    assert resolved["_planning_pv_systems"][0]["id"] == "test_pv"


def test_resolve_pv_into_settings_multi():
    from house_config.entity_resolution import pv_systems_by_id

    pv_map = {
        "a": {
            "id": "a",
            "label": "A",
            "pv_kwp": 4.0,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 20.0,
            "pv_azimuth": 0.0,
        },
        "b": {
            "id": "b",
            "label": "B",
            "pv_kwp": 6.0,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 30.0,
            "pv_azimuth": -90.0,
        },
    }
    resolved = resolve_pv_into_settings({"pv_system_ids": ["a", "b"]}, pv_map)
    assert resolved["pv_kwp"] == 10.0
    assert [item["id"] for item in resolved["_planning_pv_systems"]] == ["a", "b"]
    assert "pv_tilt" not in resolved
    assert "pv_system_ids" not in resolved


def test_resolve_pv_into_settings_without_id():
    from house_config.entity_resolution import ZERO_PV_FLAT

    resolved = resolve_pv_into_settings({"battery_ids": ["bat"]}, {})
    assert resolved["pv_kwp"] == ZERO_PV_FLAT["pv_kwp"]
    assert resolved["_planning_pv_systems"] == []
    assert "pv_system_id" not in resolved
    assert "pv_system_ids" not in resolved


def test_strip_assets_for_reference():
    from house_config.entity_resolution import (
        ZERO_BATTERY_FLAT,
        ZERO_PV_FLAT,
        strip_assets_for_reference,
    )

    live = {
        "battery_ids": ["home"],
        "pv_system_ids": ["roof"],
        "battery_capacity_kwh": 10.0,
        "pv_kwp": 8.0,
        "import_tariff_id": "fixed_25ct",
        "_battery_wear": {"enabled": True},
        "_planning_batteries": [{"id": "home"}],
        "_planning_pv_systems": [{"id": "roof"}],
    }
    stripped = strip_assets_for_reference(live)
    assert stripped["battery_capacity_kwh"] == ZERO_BATTERY_FLAT["battery_capacity_kwh"]
    assert stripped["pv_kwp"] == ZERO_PV_FLAT["pv_kwp"]
    assert "battery_id" not in stripped
    assert "battery_ids" not in stripped
    assert "pv_system_id" not in stripped
    assert "pv_system_ids" not in stripped
    assert "_battery_wear" not in stripped
    assert "_planning_batteries" not in stripped
    assert "_planning_pv_systems" not in stripped
    assert stripped["import_tariff_id"] == "fixed_25ct"


def test_house_profile_without_consumers():
    from house_config.profiles_store import normalize_house_profiles_document

    doc = normalize_inline_house(
        {
            "profiles": [
                {
                    "id": "minimal",
                    "label": "Minimal",
                    "annual_kwh": 3000.0,
                    "latitude": 48.2,
                    "longitude": 11.0,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": [],
                }
            ]
        }
    )
    profile = doc["profiles"]["minimal"]
    assert profile["consumers"] == []
    assert profile["land"] == "AT"
    assert "baseload_kwh" not in profile  # derived lazily, see resolve_profile_baseload
    assert profile_baseload_kwh(profile) == pytest.approx(3000.0, rel=1e-3)


def _ev_profile_doc(**ev_overrides):
    consumer = {
        "id": "e_auto",
        "label": "EV",
        "type": "ev",
        "nominal_power_kw": 3.5,
        "min_power_kw": 1.4,
        "battery_capacity_kwh": 50.0,
        "charging_schedule": {
            "weekday": {
                "car_available_from_hour": 18,
                "ready_by_hour": 7,
                "daily_rest_soc": 40.0,
            }
        },
    }
    consumer.update(ev_overrides)
    return {
        "profiles": [
            {
                "id": "ev_profile",
                "label": "EV Profile",
                "annual_kwh": 3000.0,
                "latitude": 48.2,
                "longitude": 11.0,
                "netznutzung": {"area_id": "user_no_grid_fee"},
                "consumers": [consumer],
            }
        ]
    }


def test_ev_min_current_must_not_exceed_max_current():
    from house_config.profiles_store import normalize_house_profiles_document
    from tests.fixtures.ev_wallbox import ev_fields, wallbox_catalog, wallbox_entry

    doc = _ev_profile_doc(**ev_fields("e_auto", min_current_a=10.0, max_current_a=8.0))
    for key in ("nominal_power_kw", "min_power_kw"):
        doc["profiles"][0]["consumers"][0].pop(key)
    with pytest.raises(ValueError, match="min_current_a .* darf nicht größer"):
        normalize_house_profiles_document(
            doc, wallboxes=wallbox_catalog(wallbox_entry("e_auto"))
        )


def test_ev_and_wallbox_without_common_current_fail_loud():
    """D2: a pair whose minimum exceeds its maximum is an error, never clamped."""
    from house_config.profiles_store import normalize_house_profiles_document
    from tests.fixtures.ev_wallbox import ev_fields, wallbox_catalog, wallbox_entry

    doc = _ev_profile_doc(**ev_fields("e_auto", min_current_a=6.0, max_current_a=16.0))
    for key in ("nominal_power_kw", "min_power_kw"):
        doc["profiles"][0]["consumers"][0].pop(key)
    box = wallbox_entry("e_auto", min_current_a=20.0, max_current_a=32.0)
    with pytest.raises(ValueError, match="keinen gemeinsamen Ladestrom"):
        normalize_house_profiles_document(doc, wallboxes=wallbox_catalog(box))


def test_ev_min_on_quarterhours_defaults_to_one_and_is_never_zero():
    from house_config.profiles_store import normalize_house_profiles_document

    raw = _ev_profile_doc()
    assert "min_on_quarterhours" not in raw["profiles"][0]["consumers"][0]
    doc = normalize_inline_house(raw)
    assert doc["profiles"]["ev_profile"]["consumers"][0]["min_on_quarterhours"] == 1

    doc_zero = normalize_inline_house(_ev_profile_doc(min_on_quarterhours=0))
    assert doc_zero["profiles"]["ev_profile"]["consumers"][0]["min_on_quarterhours"] == 1


def test_scenario_entity_resolution():
    scenarios = config.get_backtesting_scenarios()
    assert "entity_test" in scenarios
    entity = scenarios["entity_test"]
    assert entity["battery_capacity_kwh"] == 8.0
    assert entity["pv_kwp"] == 6.0
    assert entity["_export_tariff_spec"]["type"] == "monthly_table"
    assert entity["_export_tariff_spec"]["monthly_rates"]
    assert entity.get("_house_profile") is not None


def test_baseload_minimum_fraction():
    result = compute_baseload_kwh(4000, [{"annual_kwh": 3900, "type": "generic"}])
    assert result["baseload_min_kwh"] == pytest.approx(80.0)
    assert result["baseload_kwh"] == pytest.approx(100.0)
    # Floor applies when raw residual is below 2 %.
    floored = compute_baseload_kwh(4000, [{"annual_kwh": 3950, "type": "generic"}])
    assert floored["raw_baseload_kwh"] == pytest.approx(50.0)
    assert floored["baseload_kwh"] == pytest.approx(80.0)


def test_trim_baseload_floor_to_match_ist():
    from house_config.baseload import trim_baseload_floor_to_match_ist

    consumers = [{"annual_kwh": 9000, "type": "generic"}]
    # Ist leaves 800 kWh for baseload; 2% of 10000=200 would be lower — use ideal 800.
    matched = trim_baseload_floor_to_match_ist(10000, consumers, ist_annual_kwh=9800)
    assert matched["baseload_kwh"] == pytest.approx(800.0)
    assert matched["floor_fraction"] == pytest.approx(0.08)
    # Ist leaves only 50 kWh → clamp to 1 % floor (100 kWh).
    floored = trim_baseload_floor_to_match_ist(10000, consumers, ist_annual_kwh=9050)
    assert floored["ideal_baseload_kwh"] == pytest.approx(50.0)
    assert floored["baseload_kwh"] == pytest.approx(100.0)
    assert floored["floor_fraction"] == pytest.approx(0.01)
    with pytest.raises(ValueError, match="1 %"):
        trim_baseload_floor_to_match_ist(
            10000, consumers, 9000, min_floor_fraction=0.005
        )


def test_monthly_aligned_baseload_kw_fits_each_month():
    from house_config.baseload import monthly_aligned_baseload_kw

    # 2 h in Jan, 2 h in Feb. Ist high in Jan, low in Feb; consumers mid.
    timestamps = [
        "2025-01-01 00:00:00",
        "2025-01-01 01:00:00",
        "2025-02-01 00:00:00",
        "2025-02-01 01:00:00",
    ]
    ist_kw = [3.0, 3.0, 0.5, 0.5]
    consumer_kw = [1.0, 1.0, 1.0, 1.0]
    series = monthly_aligned_baseload_kw(timestamps, ist_kw, consumer_kw)
    # Jan: max(0, 6−2)/2 = 2.0 kW; Feb: max(0, 1−2)/2 = 0
    assert series == pytest.approx([2.0, 2.0, 0.0, 0.0])
    assert sum(consumer_kw[:2]) + sum(series[:2]) == pytest.approx(sum(ist_kw[:2]))
    # Overshoot month: baseload 0 → stack stays at consumer sum
    assert sum(consumer_kw[2:]) + sum(series[2:]) == pytest.approx(sum(consumer_kw[2:]))
    # Flat annual residual would differ from monthly shape
    annual_residual = max(0.0, sum(ist_kw) - sum(consumer_kw))
    flat_kw = annual_residual / len(timestamps)
    assert series != pytest.approx([flat_kw] * len(timestamps))


def test_monthly_aligned_baseload_kw_length_mismatch():
    from house_config.baseload import monthly_aligned_baseload_kw

    with pytest.raises(ValueError, match="Length mismatch"):
        monthly_aligned_baseload_kw(["2025-01-01 00:00:00"], [1.0], [1.0, 2.0])
    assert monthly_aligned_baseload_kw([], [], []) == []


def test_consumer_annual_kwh_flat_thermal():
    consumer = {
        "type": "thermal_annual",
        "living_area_m2": 120.0,
        "building_class": 3,
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
        "nominal_power_kw": 3.0,
        "persons": 2,
    }
    assert consumer_annual_kwh(consumer) > 0.0


def test_consumer_annual_kwh_thermal_without_power_fails_loud():
    consumer = {
        "id": "wp",
        "type": "thermal_annual",
        "living_area_m2": 120.0,
        "building_class": 3,
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
        "persons": 2,
    }
    with pytest.raises(ValueError, match="Leistung des Wärmeerzeugers fehlt"):
        consumer_annual_kwh(consumer)


def test_house_profile_thermal_annual(monkeypatch):
    install_open_meteo_climate_mock(monkeypatch)
    path = config.HOUSE_PROFILES_JSON_PATH
    doc = load_house_profiles_document(path)
    profile = doc["profiles"]["test_home"]
    resolve_profile_baseload(profile)
    assert profile["baseload_kwh"] >= profile["baseload_min_kwh"]
    hourly = build_hourly_kw_profile(profile, hours=168)
    assert len(hourly) == 168
    assert sum(hourly) > 0


def test_tariffs_document_fixture():
    doc = load_tariffs_document(config.TARIFFS_JSON_PATH)
    assert doc.get("catalog_as_of")
    assert "monthly_test" in doc["export_tariffs"]


def test_dach_tariffs_catalog():
    root = Path(__file__).resolve().parents[1]
    doc = load_tariffs_document(str(root / "share" / "config" / "tariffs.json"))
    # Monatlicher Tarif-Scan setzt das ISO-Datum des Laufs.
    assert re.fullmatch(r"\d{4}(-\d{2}-\d{2})?", doc.get("catalog_as_of", ""))
    assert len(doc["import_tariffs"]) == 37
    assert len(doc["export_tariffs"]) == 13
    assert "awattar_at" in doc["import_tariffs"]
    assert "at_vkw_strom_dynamisch" in doc["import_tariffs"]
    assert "at_vkw_strom_duo" in doc["import_tariffs"]
    assert "at_vkw_strom_duo_normalpreis" in doc["import_tariffs"]
    assert "at_vkw_strom_einfach" in doc["import_tariffs"]
    assert "dynamic_epex" in doc["export_tariffs"]
    assert "at_vkw_pv_flex" in doc["export_tariffs"]
    assert "de_eeg_staatliche_verguetung_eeg_einspeiseverguetung_10kwp" not in doc[
        "export_tariffs"
    ]
    assert doc["export_tariffs"]["at_oemag_gesetzlicher_marktpreis"]["type"] == "monthly_table"

def test_import_monthly_table_tariff_normalization():
    from house_config.tariffs_store import normalize_tariffs_document

    doc = normalize_tariffs_document(
        {
            "tariff_format": 1,
            "import_tariffs": [
                {
                    "id": "monthly_import",
                    "land": "AT",
                    "label": "Monatlich",
                    "type": "monthly_table",
                    "monthly_rates": [
                        {"year": 2025, "month": 1, "tariff_cent_kwh": 20.0},
                    ],
                }
            ],
            "export_tariffs": [],
        }
    )
    assert doc["import_tariffs"]["monthly_import"]["type"] == "monthly_table"
    assert len(doc["import_tariffs"]["monthly_import"]["monthly_rates"]) == 1


def test_legacy_export_monthly_float_rejected():
    from house_config.tariffs_store import normalize_tariffs_document

    oemag = [
        {"year": 2025, "month": i, "tariff_cent_kwh": 7.15} for i in range(1, 13)
    ]
    with pytest.raises(ValueError, match="monthly_table"):
        normalize_tariffs_document(
            {
                "monthly_float_reference_cent_kwh": 7.15,
                "oemag_monthly_feed_in_rates": oemag,
                "import_tariffs": [],
                "export_tariffs": [
                    {
                        "id": "legacy_float",
                        "label": "Legacy Float",
                        "type": "monthly_float",
                        "land": "AT",
                        "settlement_fee_cent_kwh": 0.5,
                        "arbeitspreis_kwh_cent": 7.15,
                    }
                ],
            }
        )


def test_legacy_awattar_and_dynamic_epex_types_rejected():
    from house_config.tariffs_store import normalize_tariffs_document

    with pytest.raises(ValueError, match="spot_hourly"):
        normalize_tariffs_document(
            {
                "tariff_format": 1,
                "import_tariffs": [
                    {
                        "id": "awattar_at",
                        "label": "aWATTar — HOURLY",
                        "type": "awattar",
                        "land": "AT",
                        "settlement_fee_cent_kwh": 1.5,
                        "markup_percent": 3.0,
                        "prices_include_vat": False,
                        "vat_percent": 20.0,
                    }
                ],
                "export_tariffs": [],
            }
        )
    with pytest.raises(ValueError, match="spot_hourly"):
        normalize_tariffs_document(
            {
                "tariff_format": 1,
                "import_tariffs": [],
                "export_tariffs": [
                    {
                        "id": "dynamic_epex",
                        "label": "aWATTar — SUNNY SPOT",
                        "type": "dynamic_epex",
                        "land": "AT",
                        "feed_in_fee_factor": 0.19,
                        "feed_in_fix_cent": 0.0,
                    }
                ],
            }
        )


def test_awattar_tariff_spec_includes_surcharges():
    root = Path(__file__).resolve().parents[1]
    doc = load_tariffs_document(str(root / "share" / "config" / "tariffs.json"))
    awattar = doc["import_tariffs"]["awattar_at"]
    assert awattar["type"] == "spot_hourly"
    assert awattar["settlement_fee_cent_kwh"] == pytest.approx(1.5)
    assert awattar["markup_percent"] == pytest.approx(3.0)
    assert awattar["vat_percent"] == pytest.approx(20.0)
    assert awattar.get("prices_include_vat") is False
    dynamic = doc["export_tariffs"]["dynamic_epex"]
    assert dynamic["type"] == "spot_hourly"
    assert dynamic["feed_in_fee_factor"] == pytest.approx(0.19)
    assert dynamic["settlement_fee_cent_kwh"] == pytest.approx(0.0)
    assert dynamic["monthly_fee_eur"] == pytest.approx(4.79)
    assert awattar["supplier_id"] == "awattar_at"
    assert dynamic["supplier_id"] == "awattar_at"
    assert awattar["settlement_mtu"] == "60min"
    assert dynamic["settlement_mtu"] == "60min"


def test_settlement_mtu_survives_normalization_round_trip():
    from house_config.tariffs_store import normalize_tariffs_document

    doc = normalize_tariffs_document(
        {
            "tariff_format": 1,
            "import_tariffs": [
                {
                    "id": "hourly_import",
                    "label": "Hourly Import",
                    "type": "spot_hourly",
                    "land": "AT",
                    "settlement_fee_cent_kwh": 1.0,
                    "markup_percent": 0.0,
                    "prices_include_vat": False,
                    "vat_percent": 20.0,
                    "settlement_mtu": "60min",
                }
            ],
            "export_tariffs": [],
        }
    )
    assert doc["import_tariffs"]["hourly_import"]["settlement_mtu"] == "60min"


def test_settlement_mtu_defaults_when_absent():
    from house_config.tariffs_store import normalize_tariffs_document

    doc = normalize_tariffs_document(
        {
            "tariff_format": 1,
            "import_tariffs": [
                {
                    "id": "qh_import",
                    "label": "QH Import",
                    "type": "spot_hourly",
                    "land": "AT",
                    "settlement_fee_cent_kwh": 1.0,
                    "markup_percent": 0.0,
                    "prices_include_vat": False,
                    "vat_percent": 20.0,
                }
            ],
            "export_tariffs": [],
        }
    )
    assert "settlement_mtu" not in doc["import_tariffs"]["qh_import"]


def test_settlement_mtu_rejects_unknown_value():
    from house_config.tariffs_store import normalize_tariffs_document

    with pytest.raises(ValueError, match="settlement_mtu"):
        normalize_tariffs_document(
            {
                "tariff_format": 1,
                "import_tariffs": [
                    {
                        "id": "bad_mtu",
                        "label": "Bad MTU",
                        "type": "spot_hourly",
                        "land": "AT",
                        "settlement_fee_cent_kwh": 1.0,
                        "markup_percent": 0.0,
                        "prices_include_vat": False,
                        "vat_percent": 20.0,
                        "settlement_mtu": "30min",
                    }
                ],
                "export_tariffs": [],
            }
        )


def test_export_tariff_id_alias_awattar_sunny_float_rejected():
    from house_config.tariffs_store import resolve_export_tariff_id

    with pytest.raises(ValueError, match="dynamic_epex"):
        resolve_export_tariff_id("awattar_sunny_float")


def test_tariff_spec_resolution_de_spot_ch_fix():
    resolved = config.CONFIG.resolve_scenario_settings_dict(
        {
            "import_tariff_id": "de_spot_test",
            "export_tariff_id": "ch_fix_test",
        }
    )
    assert resolved["market_zone"] == "DE-LU"
    assert resolved["_import_tariff_spec"]["type"] == "spot_hourly"
    assert resolved["_export_tariff_spec"]["type"] == "fixed"
    assert resolved["_export_tariff_spec"]["land"] == "CH"


def test_profile_netznutzung_arbeitspreis_resolution(tmp_path):
    import json

    from house_config.scenario_resolution import resolve_scenario_settings

    profiles_path = tmp_path / "house_profiles.json"
    profiles_path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "home",
                        "label": "Home",
                        "annual_kwh": 4000,
                        "latitude": 48.2,
                        "longitude": 16.3,
                        "netznutzung": {"area_id": "user_home"},
                        "consumers": [],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    components_path = tmp_path / "components.json"
    components_path.write_text(
        json.dumps({"inverters": [], "batteries": [], "pv_systems": []}), encoding="utf-8"
    )
    tariffs_path = tmp_path / "tariffs.json"
    tariffs_path.write_text(
        json.dumps(
            {
                "tariff_format": 1,
                "import_tariffs": [
                    {
                        "id": "fix",
                        "label": "Fix",
                        "type": "fixed_cent",
                        "supplier_id": "x",
                        "land": "AT",
                        "fix_cent_kwh": 20.0,
                        "prices_include_vat": True,
                        "vat_percent": 20.0,
                    }
                ],
                "export_tariffs": [],
            }
        ),
        encoding="utf-8",
    )
    # Own work price = user grid area next to grid_fees.json (data model 5)
    from house_config.tared_tariffs import flat_user_grid_area, save_user_grid_area

    import shutil

    shutil.copy(
        Path(__file__).resolve().parents[1] / "share" / "config" / "grid_fees.json",
        tmp_path / "grid_fees.json",
    )
    save_user_grid_area(
        str(tmp_path / "user_grid_fees.json"),
        flat_user_grid_area("user_home", 5.353, label="Eigener Arbeitspreis", land="AT"),
    )
    resolved = resolve_scenario_settings(
        {"house_profile_id": "home", "import_tariff_id": "fix"},
        raw_config={},
        components_path=str(components_path),
        tariffs_path=str(tariffs_path),
        house_profiles_path=str(profiles_path),
        grid_fees_path=str(tmp_path / "grid_fees.json"),
    )
    from data.backtesting_prices import import_brutto_cent_for_slots, pricing_kwargs_from_resolved
    from data.tared_slot_prices import grid_fee

    assert grid_fee(resolved["_tared_pricing"]).base_cent_kwh == pytest.approx(5.353)
    kwargs = pricing_kwargs_from_resolved(resolved)
    # Gross tariff: the net own work price gets the tariff's VAT on top.
    assert import_brutto_cent_for_slots([0.0], [datetime(2026, 1, 15, 12)], **kwargs) == [
        pytest.approx(20.0 + 5.353 * 1.2)
    ]


def test_monthly_table_export_tariff_resolution():
    root = Path(__file__).resolve().parents[1]
    doc = load_tariffs_document(str(root / "share" / "config" / "tariffs.json"))
    oemag = doc["export_tariffs"].get("at_oemag_gesetzlicher_marktpreis")
    assert oemag is not None
    assert oemag["type"] == "monthly_table"
    assert len(oemag["monthly_rates"]) >= 12
    june = next(r for r in oemag["monthly_rates"] if r[:2] == (2026, 6))
    assert june[2] == pytest.approx(6.772)


def test_ev_consumer_normalization(tmp_path):
    import json

    path = tmp_path / "house_profiles.json"
    write_inline_house(
        path,
        (
            {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {
                                "id": "ev",
                                "type": "ev",
                                "nominal_power_kw": 3.5,
                                "min_power_kw": 1.4,
                                "min_on_quarterhours": 4,
                                "battery_capacity_kwh": 60.0,
                                "charging_schedule": _sample_ev_consumer()["charging_schedule"],
                            }
                        ],
                    }
                ]
            }
        ),
    )
    doc = load_house_profiles_document(str(path))
    ev = doc["profiles"]["home"]["consumers"][0]
    assert ev["type"] == "ev"
    assert ev["battery_capacity_kwh"] == 60.0
    assert "loxone" not in ev.get("charging_schedule", {})


def test_house_profile_save_preserves_loxone_bindings(tmp_path, monkeypatch):
    from house_config.profiles_store import save_house_profiles_document
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock
    from ui.house_config_profile_form import _merge_passthrough_consumer_fields

    install_open_meteo_climate_mock(monkeypatch)

    path = tmp_path / "house_profiles.json"
    ev_original = {
        "id": "ev",
        "label": "Smart",
        "type": "ev",
        "nominal_power_kw": 3.5,
        "min_power_kw": 1.4,
        "min_on_quarterhours": 1,
        "battery_capacity_kwh": 17.0,
        "loxone_outputs": {"power_setpoint_name": "Ernie_EAuto_Ziel_kW"},
        "loxone_inputs": {"power_name": "Ernie_EAuto_P_act"},
        "charging_schedule": {
            "target_soc_percent": 100.0,
            "charging_efficiency": 0.95,
            "forecast_when_absent": True,
            "loxone": {
                "plugged_in_name": "Ernie_EAuto_Da",
                "charge_enable_name": "Ernie_EAuto_Freigabe",
            },
            "weekday": {
                "car_available_from_hour": 18,
                "ready_by_hour": 7,
                "daily_rest_soc": 30.0,
            },
            "weekend": {
                "car_available_from_hour": 20,
                "ready_by_hour": 12,
                "daily_rest_soc": 50.0,
            },
            "milp": {
                "live_modus_a_min_remaining_kwh": 2.8,
                "tie_break_on_epsilon": 0.001,
                "tie_break_time_epsilon": 0.0001,
            },
        },
    }
    spa_original = {
        "id": "swimspa",
        "label": "SwimSpa",
        "type": "thermal_rc",
        "nominal_power_kw": 2.8,
        "loxone_outputs": {"enable_name": "Ernie_SwimSpa_Freigabe"},
        "loxone_inputs": {"power_name": "Ernie_Swim-Spa-P_act", "signal_type": "analog"},
        "thermal_control": {"loxone": {"heating_active_name": "homie_bwa_spa_heating"}},
        "thermal_rc": {
            "water_volume_liters": 5900.0,
            "setpoint_c": 35.0,
            "tolerance_c": 1.0,
            "heat_loss_kw_per_k": 0.02,
            "heating_efficiency": 0.99,
        },
    }
    wp_original = {
        "id": "wp_heating",
        "label": "Wärmepumpe",
        "type": "thermal_annual",
        "nominal_power_kw": 1.6,
        "living_area_m2": 157.0,
        "building_class": 2,
        "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"}, "heating_surface_w_per_m2": 70.0,
        "persons": 2,
        "loxone_inputs": {"power_name": "Ernie_WP_P_act"},
        "loxone_outputs": {"enable_name": "Ernie_WP_Freigabe"},
    }
    ev_edited = {
        "id": "ev",
        "label": "Smart",
        "type": "ev",
        "nominal_power_kw": 3.5,
        "min_power_kw": 1.4,
        "min_on_quarterhours": 1,
        "battery_capacity_kwh": 17.0,
        "charging_schedule": dict(ev_original["charging_schedule"]),
    }
    ev_edited["charging_schedule"].pop("loxone", None)
    ev_edited["charging_schedule"].pop("milp", None)
    spa_edited = {
        "id": "swimspa",
        "label": "SwimSpa",
        "type": "thermal_rc",
        "nominal_power_kw": 2.8,
        "thermal_rc": dict(spa_original["thermal_rc"]),
    }
    wp_edited = {
        "id": "wp_heating",
        "label": "Wärmepumpe",
        "type": "thermal_annual",
        "nominal_power_kw": 1.6,
        "living_area_m2": 157.0,
        "building_class": 2,
        "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"}, "heating_surface_w_per_m2": 70.0,
        "persons": 2,
    }
    merged = [
        _merge_passthrough_consumer_fields(wp_original, wp_edited),
        _merge_passthrough_consumer_fields(ev_original, ev_edited),
        _merge_passthrough_consumer_fields(spa_original, spa_edited),
    ]
    save_inline_house(
        str(path),
        {
            "profiles": [
                {
                    "id": "example_efh",
                    "label": "Test",
                    "annual_kwh": 11000.0,
                    "latitude": 47.404,
                    "longitude": 9.743,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": merged,
                }
            ]
        },
    )
    doc = load_house_profiles_document(str(path))
    consumers = doc["profiles"]["example_efh"]["consumers"]
    wp = next(item for item in consumers if item["id"] == "wp_heating")
    ev = next(item for item in consumers if item["id"] == "ev")
    spa = next(item for item in consumers if item["id"] == "swimspa")
    assert "legacy_id" not in wp
    assert wp["loxone_outputs"]["enable_name"] == "Ernie_WP_Freigabe"
    assert wp["loxone_inputs"]["power_name"] == "Ernie_WP_P_act"
    assert ev["loxone_outputs"]["power_setpoint_name"] == "Ernie_EAuto_Ziel_kW"
    assert ev["loxone_inputs"]["power_name"] == "Ernie_EAuto_P_act"
    assert ev["charging_schedule"]["loxone"]["plugged_in_name"] == "Ernie_EAuto_Da"
    assert ev["charging_schedule"]["milp"]["live_modus_a_min_remaining_kwh"] == pytest.approx(2.8)
    assert ev["charging_schedule"]["milp"]["tie_break_on_epsilon"] == pytest.approx(0.001)
    assert spa["loxone_outputs"]["enable_name"] == "Ernie_SwimSpa_Freigabe"
    assert spa["thermal_control"]["loxone"]["heating_active_name"] == "homie_bwa_spa_heating"


def test_ev_annual_kwh_from_charging_schedule():
    consumer = _sample_ev_consumer()
    annual = estimate_ev_annual_kwh(consumer)
    assert annual > 5000.0
    assert consumer_annual_kwh(consumer) == annual


def test_ev_hourly_profile_only_in_charging_window():
    consumer = _sample_ev_consumer()
    weekday = date(2023, 6, 7)
    hourly = ev_hourly_kw_for_day(consumer, weekday)
    day_sched = consumer["charging_schedule"]["weekday"]
    from_h = int(day_sched["car_available_from_hour"])
    ready_h = int(day_sched["ready_by_hour"])
    for hour, kw in enumerate(hourly):
        if hour_in_charging_window(hour, from_h, ready_h):
            assert kw >= 0.0
        else:
            assert kw == 0.0
    assert sum(hourly) > 0.0


def test_ev_hourly_profile_charges_at_pmax_from_arrival():
    consumer = _sample_ev_consumer()
    weekday = date(2023, 6, 7)
    hourly = ev_hourly_kw_for_day(consumer, weekday)
    nominal = float(consumer["nominal_power_kw"])
    day_sched = consumer["charging_schedule"]["weekday"]
    from_h = int(day_sched["car_available_from_hour"])
    ready_h = int(day_sched["ready_by_hour"])
    active = [hour for hour, kw in enumerate(hourly) if kw > 0.0]
    assert active
    assert hourly[from_h] == nominal
    partial_hours = [hour for hour, kw in enumerate(hourly) if 0.0 < kw < nominal]
    assert len(partial_hours) <= 1
    if partial_hours:
        last_before_ready = (ready_h - 1) % 24
        hour = from_h
        last_active = from_h
        while True:
            if hourly[hour] > 0.0:
                last_active = hour
            if hour == last_before_ready:
                break
            hour = (hour + 1) % 24
        assert partial_hours[0] == last_active


def test_build_hourly_kw_profile_with_ev_consumer(tmp_path):
    import json

    path = tmp_path / "house_profiles.json"
    ev = _sample_ev_consumer()
    write_inline_house(
        path,
        (
            {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 15000,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {
                                "id": "ev",
                                "type": "ev",
                                "nominal_power_kw": 3.5,
                                "min_power_kw": 1.4,
                                "min_on_quarterhours": 4,
                                "battery_capacity_kwh": 60.0,
                                "charging_schedule": ev["charging_schedule"],
                            }
                        ],
                    }
                ]
            }
        ),
    )
    doc = load_house_profiles_document(str(path))
    profile = doc["profiles"]["home"]
    hourly = build_hourly_kw_profile(profile, hours=168)
    assert len(hourly) == 168
    assert max(hourly) > 0.0
    assert compute_baseload_kwh(profile["annual_kwh"], profile["consumers"])["consumer_kwh"] > 0


def _sample_generic_consumer(**overrides) -> dict:
    base = {
        "id": "washer",
        "label": "Waschmaschine",
        "type": "generic",
        "nominal_power_kw": 1.0,
        "schedule": {
            "runs_per_week": 2,
            "duration_h": 2.0,
            "start_hour": 18,
            "start_shift_h": 0.0,
        },
    }
    base.update(overrides)
    return base


def test_generic_annual_kwh_from_schedule():
    from house_config.generic_schedule import generic_annual_kwh

    consumer = _sample_generic_consumer()
    assert generic_annual_kwh(consumer) == pytest.approx(1.0 * 2.0 * 2 * 52)


def test_eligible_start_hours_shift_cases():
    from house_config.generic_schedule import eligible_start_hours

    assert eligible_start_hours(18, 0.0) == frozenset({18})
    assert eligible_start_hours(18, 2.0) == frozenset({16, 17, 18, 19, 20})
    assert len(eligible_start_hours(18, 12.0)) == 24


def test_start_window_caption_runs_past_midnight():
    from house_config.generic_schedule import format_start_window_caption

    assert format_start_window_caption(18, 2.0) == "Erlaubter Start: 16:00–20:00 Uhr."
    # 18 ± 6 h reaches midnight: the caption shows 12:00 to 00:00, not the sorted hours 00 to 23.
    assert format_start_window_caption(18, 6.0) == "Erlaubter Start: 12:00–00:00 Uhr."
    assert format_start_window_caption(2, 4.0) == "Erlaubter Start: 22:00–06:00 Uhr."
    assert format_start_window_caption(18, 0.5) == "Erlaubter Start: 18:00 Uhr."


def test_reject_legacy_start_flexibility():
    from house_config.generic_schedule import reject_legacy_start_flexibility

    with pytest.raises(ValueError, match="start_shift_h"):
        reject_legacy_start_flexibility({"start_flexibility": "fixed"})
    with pytest.raises(ValueError, match="start_shift_h"):
        reject_legacy_start_flexibility({"start_flexibility": "day"})


def test_normalize_generic_schedule_rejects_legacy_flexibility(tmp_path):
    import json

    path = tmp_path / "house_profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {
                                "id": "washer",
                                "type": "generic",
                                "nominal_power_kw": 1.0,
                                "annual_kwh": 208.0,
                                "schedule": {
                                    "runs_per_week": 2,
                                    "start_flexibility": "day",
                                },
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="start_shift_h"):
        load_house_profiles_document(str(path))


def test_generic_hourly_profile_fixed_start():
    from datetime import date

    from house_config.generic_schedule import generic_hourly_kw_for_day

    consumer = _sample_generic_consumer()
    monday = date(2023, 6, 5)
    hourly = generic_hourly_kw_for_day(consumer, monday)
    assert hourly[18] == pytest.approx(1.0)
    assert hourly[19] == pytest.approx(1.0)
    assert sum(hourly) == pytest.approx(2.0)


def test_generic_hourly_profile_fractional_duration_uses_duty_cycle():
    """Swimspa Jets: 2.65 kW × 0.25 h → hour average 0.6625 kW, not full nominal."""
    from datetime import date

    from house_config.generic_schedule import (
        generic_daily_target_kwh_for_day,
        generic_hourly_kw_for_day,
        generic_reference_run_end,
    )

    consumer = {
        "id": "swimspa_jets",
        "label": "Swimspa Jets",
        "type": "generic",
        "nominal_power_kw": 2.65,
        "schedule": {
            "runs_per_week": 7,
            "duration_h": 0.25,
            "start_hour": 20,
            "start_shift_h": 0.0,
        },
    }
    day = date(2026, 7, 6)
    hourly = generic_hourly_kw_for_day(consumer, day)
    assert hourly[20] == pytest.approx(2.65 * 0.25)
    assert sum(hourly) == pytest.approx(generic_daily_target_kwh_for_day(consumer, day))
    assert sum(h for i, h in enumerate(hourly) if i != 20) == pytest.approx(0.0)
    end = generic_reference_run_end(day, 20, 0.25)
    assert end.hour == 20
    assert end.minute == 15


def test_build_hourly_kw_profile_generic_blocks(tmp_path):
    import json

    path = tmp_path / "house_profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {
                                "id": "washer",
                                "type": "generic",
                                "nominal_power_kw": 1.0,
                                "schedule": {
                                    "runs_per_week": 2,
                                    "duration_h": 2.0,
                                    "start_hour": 10,
                                    "start_shift_h": 0.0,
                                },
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    doc = load_house_profiles_document(str(path))
    profile = doc["profiles"]["home"]
    hourly = build_hourly_kw_profile(profile, hours=168)
    assert max(hourly) >= 1.0
    assert sum(hourly) > 0.0


def test_planning_flex_bridge_split():
    from house_config.planning_flex_bridge import split_planning_generic_consumers

    profile = {
        "consumers": [
            _sample_generic_consumer(),
            _sample_generic_consumer(
                id="dryer",
                schedule={
                    "runs_per_week": 3,
                    "duration_h": 1.5,
                    "start_hour": 12,
                    "start_shift_h": 4.0,
                },
            ),
        ]
    }
    fixed, flex = split_planning_generic_consumers(profile)
    assert len(fixed) == 1
    assert len(flex) == 1
    assert flex[0]["generic_flex_window"]["start_shift_h"] == 4.0


def test_merge_flexible_consumers_assigns_chart_color_index():
    from house_config.planning_flex_bridge import merge_flexible_consumers

    base = [{"id": "swimspa", "chart_color_index": 0}]
    planning = [{"id": "herd_kochen", "name": "Herd (Kochen)"}]
    merged = merge_flexible_consumers(base, planning)
    herd = next(item for item in merged if item["id"] == "herd_kochen")
    # First free in non-green-preferring order after 0: index 1
    assert herd["chart_color_index"] == 1


def test_merge_empty_base_uses_historical_chart_color_indices():
    """Planning-only merge (no config.json flex) must keep P1 SwimSpa/EV/WP colors."""
    from house_config.planning_flex_bridge import (
        collect_planning_flex_consumers,
        merge_flexible_consumers,
    )

    profile = {
        "consumers": [
            {
                "id": "wp_heating",
                "label": "WP",
                "type": "thermal_annual",
                "nominal_power_kw": 1.6,
                "living_area_m2": 120.0,
                "building_class": 2,
                "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"}, "heating_surface_w_per_m2": 70.0,
                "persons": 2,
                "target_temp_c": 21.5,
                "heating_limit_c": 15.0,
            },
            {
                "id": "ev",
                "label": "EV",
                "type": "ev",
                "nominal_power_kw": 3.5,
                "battery_capacity_kwh": 17.0,
                "charging_schedule": {
                    "weekday": {
                        "car_available_from_hour": 18,
                        "ready_by_hour": 7,
                        "daily_rest_soc": 40.0,
                    },
                    "weekend": {
                        "car_available_from_hour": 20,
                        "ready_by_hour": 9,
                        "daily_rest_soc": 30.0,
                    },
                },
            },
            {
                "id": "swimspa",
                "label": "SwimSpa",
                "type": "thermal_rc",
                "nominal_power_kw": 2.8,
                "thermal_rc": {
                    "water_volume_liters": 6000.0,
                    "setpoint_c": 36.0,
                    "tolerance_c": 1.0,
                    "heat_loss_kw_per_k": 0.1,
                    "heating_efficiency": 0.95,
                },
            },
        ]
    }
    planning = collect_planning_flex_consumers(profile)
    merged = merge_flexible_consumers([], planning)
    by_id = {item["id"]: item["chart_color_index"] for item in merged}
    assert by_id["swimspa"] == 0
    assert by_id["ev"] == 2
    assert by_id["wp_heating"] == 7


def test_merge_flexible_consumers_pool_filter_chart_color():
    from house_config.planning_flex_bridge import (
        collect_planning_flex_consumers,
        merge_flexible_consumers,
    )

    profile = {
        "consumers": [
            {
                "id": "swimspa",
                "label": "SwimSpa",
                "type": "thermal_rc",
                "nominal_power_kw": 2.8,
                "thermal_rc": {
                    "water_volume_liters": 6000.0,
                    "setpoint_c": 36.0,
                    "tolerance_c": 1.0,
                    "heat_loss_kw_per_k": 0.1,
                    "heating_efficiency": 0.95,
                },
            },
            {
                "id": "pool_filter",
                "label": "Pool Filter",
                "type": "generic",
                "nominal_power_kw": 0.18,
            },
        ]
    }
    planning = collect_planning_flex_consumers(profile)
    merged = merge_flexible_consumers([], planning)
    by_id = {item["id"]: item["chart_color_index"] for item in merged}
    assert by_id["swimspa"] == 0
    assert by_id["pool_filter"] == 1


def test_merge_flexible_consumers_matches_canonical_id_only():
    """Config row and planning row merge by ``id``; legacy ids stay separate entries."""
    from house_config.planning_flex_bridge import merge_flexible_consumers

    base = [
        {
            "id": "eauto",
            "name": "E-Auto Legacy",
            "chart_color_index": 2,
            "loxone_outputs": {"power_setpoint_name": "Ernie_EAuto_Ziel_kW"},
        }
    ]
    planning = [
        {
            "id": "ev",
            "name": "Smart",
            "nominal_power_kw": 3.5,
            "charging_schedule": {"enabled": True, "weekday": {"daily_rest_soc": 30.0}},
        }
    ]
    merged = merge_flexible_consumers(base, planning)
    assert {item["id"] for item in merged} == {"eauto", "ev"}
    ev = next(item for item in merged if item["id"] == "ev")
    assert "legacy_id" not in ev
    assert "loxone_outputs" not in ev


def test_merge_flexible_consumers_config_row_wins_for_same_id():
    from house_config.planning_flex_bridge import merge_flexible_consumers

    base = [
        {
            "id": "ev",
            "name": "E-Auto Config",
            "chart_color_index": 2,
            "loxone_outputs": {"power_setpoint_name": "Earnie_EAuto_Soll_A"},
        }
    ]
    planning = [{"id": "ev", "name": "Smart", "nominal_power_kw": 3.5}]
    merged = merge_flexible_consumers(base, planning)
    assert len(merged) == 1
    assert merged[0]["name"] == "E-Auto Config"


def test_runtime_consumer_id_for_cons_data():
    from settings.flexible_consumers import runtime_consumer_id

    assert runtime_consumer_id({"id": "ev"}) == "ev"
    assert runtime_consumer_id({"id": "swimspa"}) == "swimspa"


def test_planning_thermal_rc_to_milp_bridge():
    from house_config.planning_flex_bridge import (
        collect_planning_flex_consumers,
        planning_thermal_rc_to_milp,
    )

    consumer = {
        "id": "swimspa",
        "label": "SwimSpa",
        "type": "thermal_rc",
        "nominal_power_kw": 2.8,
        "thermal_rc": {
            "water_volume_liters": 6000,
            "setpoint_c": 36.5,
            "tolerance_c": 1.0,
            "heat_loss_kw_per_k": 0.1,
            "heating_efficiency": 0.95,
        },
    }
    milp = planning_thermal_rc_to_milp(consumer)
    assert milp["daily_target_source"] == "thermal"
    assert milp["type"] == "thermal_rc"
    assert milp["thermal_control"]["enabled"] is True
    assert "legacy_id" not in milp
    profile = {"consumers": [consumer]}
    flex = collect_planning_flex_consumers(profile)
    ids = {entry["id"] for entry in flex}
    assert "swimspa" in ids
    assert "pool_filter" not in ids
    heat = next(entry for entry in flex if entry["id"] == "swimspa")
    assert (heat.get("loxone_inputs") or {}).get("subtract_consumer_ids") in (None, [])


def test_planning_thermal_rc_with_pool_filter():
    from house_config.planning_flex_bridge import collect_planning_flex_consumers

    profile = {
        "consumers": [
            {
                "id": "swimspa",
                "label": "SwimSpa",
                "type": "thermal_rc",
                "nominal_power_kw": 2.8,
                "use_profile_csv": False,
                "thermal_rc": {
                    "water_volume_liters": 6000,
                    "setpoint_c": 36.5,
                    "tolerance_c": 1.0,
                    "heat_loss_kw_per_k": 0.1,
                    "heating_efficiency": 0.95,
                },
            },
            {
                "id": "pool_filter",
                "label": "Pool Filter",
                "type": "generic",
                "nominal_power_kw": 0.18,
                "ehal_bindings": {
                    "get_filter_remaining_hours": "Earnie_Pool_Filter_Sollstunden",
                    "flex.pool_filter.set_enable": "Earnie_Pool_Filter_Freigabe",
                },
            },
        ]
    }
    flex = collect_planning_flex_consumers(profile)
    ids = {entry["id"] for entry in flex}
    assert "pool_filter" in ids
    heat = next(entry for entry in flex if entry["id"] == "swimspa")
    assert (heat.get("loxone_inputs") or {}).get("subtract_consumer_ids") == [
        "pool_filter"
    ]
    filt = next(entry for entry in flex if entry["id"] == "pool_filter")
    assert filt["daily_target_source"] == "loxone_remaining_hours"
    assert filt["ehal_bindings"]["flex.pool_filter.set_enable"] == (
        "Earnie_Pool_Filter_Freigabe"
    )


def test_consumer_annual_kwh_thermal_rc_with_geo(monkeypatch):
    # Open-Meteo RC path needs config.CONFIG (xdist workers may not have imported it yet).
    import config  # noqa: F401

    install_open_meteo_climate_mock(monkeypatch)

    consumer = {
        "id": "swimspa",
        "type": "thermal_rc",
        "nominal_power_kw": 2.8,
        "thermal_rc": {
            "water_volume_liters": 5900.0,
            "setpoint_c": 36.5,
            "tolerance_c": 1.0,
            "heat_loss_kw_per_k": 0.07,
            "heating_efficiency": 0.99,
            "latitude": 47.404,
            "longitude": 9.743,
            "timezone_name": "Europe/Vienna",
        },
    }
    annual = consumer_annual_kwh(consumer)
    assert annual > 1000.0
    assert annual < consumer["nominal_power_kw"] * 8760


def test_inject_profile_geo_adds_thermal_rc_coordinates(monkeypatch):
    import config  # noqa: F401

    install_open_meteo_climate_mock(monkeypatch)
    from ui.house_config_profile_form import _inject_profile_geo

    consumers = [
        {
            "id": "swimspa",
            "type": "thermal_rc",
            "nominal_power_kw": 2.8,
            "thermal_rc": {
                "water_volume_liters": 5900.0,
                "setpoint_c": 36.5,
                "tolerance_c": 1.0,
                "heat_loss_kw_per_k": 0.07,
                "heating_efficiency": 0.99,
            },
        }
    ]
    enriched = _inject_profile_geo(
        consumers,
        47.404,
        9.743,
        timezone_name="Europe/Vienna",
    )
    rc = enriched[0]["thermal_rc"]
    assert rc["latitude"] == pytest.approx(47.404)
    assert rc["longitude"] == pytest.approx(9.743)
    assert rc["timezone_name"] == "Europe/Vienna"
    annual = consumer_annual_kwh(enriched[0])
    assert annual > 0.0


def test_generic_flex_allowed_hours():
    from house_config.generic_schedule import generic_allowed_slot_hours

    allowed = generic_allowed_slot_hours(18, 2.0, 2.0)
    assert 16 in allowed
    assert 19 in allowed
    assert 21 in allowed
    assert 15 not in allowed
    assert 22 not in allowed


def test_scenario_resolution_includes_planning_flex(tmp_path):
    import json

    from house_config.scenario_resolution import resolve_scenario_settings

    path = tmp_path / "house_profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {
                                "id": "washer",
                                "type": "generic",
                                "nominal_power_kw": 1.0,
                                "schedule": {
                                    "runs_per_week": 2,
                                    "duration_h": 2.0,
                                    "start_hour": 12,
                                    "start_shift_h": 6.0,
                                },
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    resolved = resolve_scenario_settings(
        {"house_profile_id": "home"},
        raw_config=config.CONFIG._raw_config,
        components_path=config.CONFIG.components_path,
        tariffs_path=config.TARIFFS_JSON_PATH,
        house_profiles_path=str(path),
    )
    assert resolved.get("_house_profile") is not None
    flex = resolved.get("_planning_flex_consumers") or []
    assert any(item["id"] == "washer" for item in flex)


def test_scenario_resolution_ignores_geo_override(tmp_path):
    import json

    from house_config.scenario_resolution import resolve_scenario_settings

    path = tmp_path / "house_profiles.json"
    path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "latitude": 47.404,
                        "longitude": 9.743,
                        "timezone_name": "Europe/Vienna",
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    resolved = resolve_scenario_settings(
        {
            "house_profile_id": "home",
            "latitude": 1.0,
            "longitude": 2.0,
            "timezone_name": "UTC",
        },
        raw_config=config.CONFIG._raw_config,
        components_path=config.CONFIG.components_path,
        tariffs_path=config.TARIFFS_JSON_PATH,
        house_profiles_path=str(path),
    )
    assert resolved["latitude"] == pytest.approx(47.404)
    assert resolved["longitude"] == pytest.approx(9.743)
    assert resolved["timezone_name"] == "Europe/Vienna"


def test_scenario_resolution_includes_ev_planning_flex(tmp_path):
    import json

    from house_config.scenario_resolution import resolve_scenario_settings

    path = tmp_path / "house_profiles.json"
    write_inline_house(
        path,
        (
            {
                "profiles": [
                    {
                        "id": "home_ev",
                        "annual_kwh": 6000,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {
                                "id": "ev",
                                "type": "ev",
                                "label": "EV",
                                "nominal_power_kw": 11.0,
                                "min_power_kw": 1.4,
                                "min_on_quarterhours": 4,
                                "battery_capacity_kwh": 40.0,
                                "charging_schedule": {
                                    "weekday": {
                                        "car_available_from_hour": 18,
                                        "ready_by_hour": 7,
                                        "daily_rest_soc": 60.0,
                                    },
                                    "weekend": {
                                        "car_available_from_hour": 18,
                                        "ready_by_hour": 7,
                                        "daily_rest_soc": 30.0,
                                    },
                                },
                            }
                        ],
                    }
                ]
            }
        ),
    )
    resolved = resolve_scenario_settings(
        {"house_profile_id": "home_ev"},
        raw_config=config.CONFIG._raw_config,
        components_path=config.CONFIG.components_path,
        tariffs_path=config.TARIFFS_JSON_PATH,
        house_profiles_path=str(path),
    )
    flex = resolved.get("_planning_flex_consumers") or []
    ev = next(item for item in flex if item["id"] == "ev")
    assert ev["charging_schedule"]["enabled"] is True
    assert ev["signal_type"] == "power"


def test_live_scenario_resolves_entity_refs(tmp_path, monkeypatch):
    from house_config.scenario_resolution import (
        DEFAULT_LIVE_SCENARIO_ID,
        resolve_live_scenario_settings,
    )
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    install_open_meteo_climate_mock(monkeypatch)

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    from tests.config_fixtures import copy_fixture_grid_fees

    copy_fixture_grid_fees(config_dir)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(config_dir / "config.json"))
    monkeypatch.setenv(
        "EARNIE_HOUSE_PROFILES_PATH",
        str(config_dir / "house_profiles.json"),
    )
    monkeypatch.setenv("EARNIE_TARIFFS_PATH", str(config_dir / "tariffs.json"))
    monkeypatch.setenv(
        "EARNIE_BACKTESTING_SCENARIOS_PATH",
        str(config_dir / "backtesting_scenarios.json"),
    )
    monkeypatch.setenv(
        "EARNIE_COMPONENTS_PATH",
        str(config_dir / "components.json"),
    )

    (config_dir / "config.json").write_text(
        """
        {
            "live_scenario_id": "live",
            "system": {"global_timeout": 10, "loop_timeout": 900},
            "loxone_blocks": {"soc_name": "Battery_SOC"},
            "scenario_explorer_conf": {"path_cons_data": "runtime/cons_data.csv"},
            "planning_horizon": {"mode": "sunrise_window"}
        }
        """.strip(),
        encoding="utf-8",
    )
    (config_dir / "components.json").write_text(
        """
        {
            "inverters": [{
                "id": "wr_main",
                "label": "Haupt-WR",
                "type": "hybrid",
                "ac_connection": "grid_tied",
                "efficiency": 0.97,
                "control": "full"
            }],
            "batteries": [{
                "id": "home_5kwh",
                "label": "5 kWh",
                "inverter_id": "wr_main",
                "battery_capacity_kwh": 5.0,
                "battery_max_power_kw": 2.5,
                "battery_efficiency": 0.97,
                "battery_min_soc": 10.0,
                "battery_max_soc": 100.0,
                "threshold_power": 0.05,
                "regulates_on": "grid",
                "battery_wear": {"enabled": false}
            }],
            "pv_systems": [{
                "id": "roof",
                "label": "Dach",
                "kwp": 10.0,
                "dc_loss_fraction": 0.1,
                "pv_tilt": 30,
                "pv_azimuth": 180,
                "inverter_id": "wr_main"
            }],
            "heating_systems": [{
                "id": "heating_efh",
                "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
                "heating_power_kw": 10.5,
                "heating_surface_w_per_m2": 70.0
            }]
        }
        """.strip(),
        encoding="utf-8",
    )
    (config_dir / "house_profiles.json").write_text(
        """
        {
            "profiles": [{
                "id": "efh",
                "label": "EFH",
                "annual_kwh": 4000,
                "land": "DE",
                "latitude": 48.2,
                "longitude": 11.0,
                "netznutzung": {"area_id": "user_no_grid_fee"},
                "heating_enabled": true,
                "thermal": {},
                "consumers": [
                    {
                        "id": "heat",
                        "type": "thermal_annual",
                        "heating_system_id": "heating_efh"
                    }
                ]
            }]
        }
        """.strip(),
        encoding="utf-8",
    )
    (config_dir / "tariffs.json").write_text(
        """
        {
            "tariff_format": 1,
            "import_tariffs": [{"id": "fixed_imp", "land": "AT", "label": "Fix", "type": "fixed_cent", "fix_cent_kwh": 37, "supplier_id": "fix", "vat_percent": 0.0}],
            "export_tariffs": [{"id": "fixed_exp", "land": "AT", "label": "Fix", "type": "fixed", "k_push_cent": 3.7, "supplier_id": "fix", "vat_percent": 0.0}]
        }
        """.strip(),
        encoding="utf-8",
    )

    (config_dir / "backtesting_scenarios.json").write_text(
        """
        {
            "scenarios": [{
                "id": "live",
                "label": "Live",
                "settings": {
                    "battery_ids": ["home_5kwh"],
                    "pv_system_ids": ["roof"],
                    "import_tariff_id": "fixed_imp",
                    "export_tariff_id": "fixed_exp",
                    "house_profile_id": "efh"
                }
            }]
        }
        """.strip(),
        encoding="utf-8",
    )

    import json

    raw = json.loads((config_dir / "config.json").read_text(encoding="utf-8"))
    resolved = resolve_live_scenario_settings(
        raw,
        backtesting_scenarios_path=str(config_dir / "backtesting_scenarios.json"),
        components_path=str(config_dir / "components.json"),
        tariffs_path=str(config_dir / "tariffs.json"),
        house_profiles_path=str(config_dir / "house_profiles.json"),
    )
    assert resolved["battery_capacity_kwh"] == 5.0
    assert resolved["pv_kwp"] == 10.0
    assert resolved.get("_house_profile") is not None
    assert resolved["latitude"] == pytest.approx(48.2)
    assert resolved["timezone_name"] == "Europe/Berlin"


def test_merge_passthrough_keeps_edited_markers():
    from ui.house_config_profile_form import _merge_passthrough_consumer_fields

    original = {
        "id": "ev",
        "type": "ev",
        "loxone_inputs": {"power_name": "Old_P"},
        "loxone_outputs": {"power_setpoint_name": "Old_Set"},
        "charging_schedule": {
            "target_soc_percent": 100.0,
            "loxone": {"plugged_in_name": "Old_Da"},
            "milp": {"tie_break_on_epsilon": 0.001},
        },
    }
    edited = {
        "id": "ev",
        "type": "ev",
        "loxone_inputs": {"power_name": "New_P"},
        "loxone_outputs": {
            "power_setpoint_name": "New_Set",
        },
        "charging_schedule": {
            "target_soc_percent": 90.0,
            "loxone": {"plugged_in_name": "New_Da"},
        },
    }
    merged = _merge_passthrough_consumer_fields(original, edited)
    assert merged["loxone_inputs"]["power_name"] == "New_P"
    assert merged["loxone_outputs"]["power_setpoint_name"] == "New_Set"
    assert merged["charging_schedule"]["loxone"]["plugged_in_name"] == "New_Da"
    assert merged["charging_schedule"]["milp"]["tie_break_on_epsilon"] == pytest.approx(
        0.001
    )


def test_planning_pool_filter_to_milp_bindings():
    from house_config.planning_flex_bridge import (
        collect_planning_flex_consumers,
        planning_pool_filter_to_milp,
    )

    custom = planning_pool_filter_to_milp(
        {
            "id": "pool_filter",
            "label": "Pool Filter",
            "nominal_power_kw": 0.18,
            "ehal_bindings": {
                "get_filter_remaining_hours": "Custom_Filter_Hours",
                "flex.pool_filter.set_enable": "Custom_Filter_Enable",
            },
        }
    )
    assert custom["id"] == "pool_filter"
    assert custom["ehal_bindings"]["get_filter_remaining_hours"] == "Custom_Filter_Hours"
    assert custom["ehal_bindings"]["flex.pool_filter.set_enable"] == (
        "Custom_Filter_Enable"
    )

    profile = {
        "consumers": [
            {
                "id": "swimspa",
                "label": "SwimSpa",
                "type": "thermal_rc",
                "nominal_power_kw": 2.8,
                "use_profile_csv": False,
                "thermal_rc": {
                    "water_volume_liters": 6000.0,
                    "setpoint_c": 36.0,
                    "tolerance_c": 1.0,
                    "heat_loss_kw_per_k": 0.1,
                    "heating_efficiency": 0.95,
                },
            },
            {
                "id": "pool_filter",
                "label": "Pool Filter",
                "type": "generic",
                "nominal_power_kw": 0.18,
                "ehal_bindings": {
                    "get_filter_remaining_hours": "Profile_Filter_Hours",
                },
            },
        ]
    }
    flex = collect_planning_flex_consumers(profile)
    filt = next(item for item in flex if item["id"] == "pool_filter")
    assert filt["ehal_bindings"]["get_filter_remaining_hours"] == "Profile_Filter_Hours"


def test_pool_filter_milp_preserves_all_ehal_bindings():
    """pool_filter ehal_bindings reach MILP without remapping to swimspa_filter keys."""
    from house_config.planning_flex_bridge import collect_planning_flex_consumers

    profile = {
        "consumers": [
            {
                "id": "pool_swimspa",
                "label": "Pool",
                "type": "thermal_rc",
                "nominal_power_kw": 2.8,
                "use_profile_csv": False,
                "thermal_rc": {
                    "water_volume_liters": 6000.0,
                    "setpoint_c": 36.0,
                    "tolerance_c": 1.0,
                    "heat_loss_kw_per_k": 0.1,
                    "heating_efficiency": 0.95,
                },
            },
            {
                "id": "pool_filter",
                "label": "Pool Filter",
                "type": "generic",
                "nominal_power_kw": 0.18,
                "ehal_bindings": {
                    "get_filter_remaining_hours": "Earnie_Pool_Filter_Sollstunden",
                    "flex.pool_filter.sens_power_act": "Earnie_Pool_Filter_P_act",
                    "flex.pool_filter.set_enable": "Earnie_Pool_Filter_Freigabe",
                    "sens_filter_active": "Earnie_Pool_Filter_aktiv",
                    "get_filter_native_start_hour": "Earnie_Pool_Filter_NativeStart",
                    "get_filter_native_duration_hours": "Earnie_Pool_Filter_NativeDauer",
                },
            },
        ]
    }
    flex = collect_planning_flex_consumers(profile)
    filt = next(item for item in flex if item["id"] == "pool_filter")
    ehal = filt["ehal_bindings"]
    assert ehal["get_filter_remaining_hours"] == "Earnie_Pool_Filter_Sollstunden"
    assert ehal["flex.pool_filter.sens_power_act"] == "Earnie_Pool_Filter_P_act"
    assert ehal["flex.pool_filter.set_enable"] == "Earnie_Pool_Filter_Freigabe"
    assert ehal["sens_filter_active"] == "Earnie_Pool_Filter_aktiv"
    assert ehal["get_filter_native_start_hour"] == "Earnie_Pool_Filter_NativeStart"
    assert ehal["get_filter_native_duration_hours"] == "Earnie_Pool_Filter_NativeDauer"


def test_assemble_filter_bindings_shape():
    from house_config.ehal_bindings import assemble_filter_bindings

    bindings = assemble_filter_bindings(
        {
            "loxone_target_hours_name": "Hours",
            "power_name": "P2",
            "alternate_binary_power_name": "P1",
            "enable_name": "En",
            "native_start_hour_name": "Start",
            "native_duration_hours_name": "Dur",
        }
    )
    assert bindings == {
        "ehal_bindings": {
            "get_filter_remaining_hours": "Hours",
            "pool.pool_filter.sens_power_act": "P2",
            "sens_filter_active": "P1",
            "pool.pool_filter.set_enable": "En",
            "get_filter_native_start_hour": "Start",
            "get_filter_native_duration_hours": "Dur",
        }
    }


def test_save_main_config_roundtrip_strips_triggers_and_blocks(tmp_path, monkeypatch):
    import json

    from house_config.ehal_bindings import strip_migrated_config_keys
    from runtime_store import persist_paths
    from ui.house_config_io import load_main_config, save_main_config

    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "system": {"global_timeout": 10},
                "loxone_blocks": {
                    "soc_name": "Old_SOC",
                    "log_filename": "Verbrauch.csv",
                    "pv_tuning_log_file": "runtime/pv_accuracy_log.csv",
                    "pv_power_name": "Old_PV",
                    "battery_power_name": "Old_Bat",
                    "grid_power_name": "Old_Grid",
                    "target_charge_power_name": "Old_TCh",
                    "target_discharge_power_name": "Old_TDis",
                    "control_cmd_name": "Old_Cmd",
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        persist_paths, "resolve_config_json_path", lambda: str(config_path)
    )
    monkeypatch.setattr(
        "ui.house_config_io.resolve_config_json_path", lambda: str(config_path)
    )

    def _noop_reinit() -> None:
        return None

    monkeypatch.setattr("ui.house_config_io.config.reinit_config", _noop_reinit)

    data = load_main_config()
    data["system"]["event_triggers"] = [
        {
            "id": "t1",
            "loxone_name": "Merker_A",
            "signal_type": "binary",
            "on_change": "any",
            "label": "Test",
        }
    ]
    data["system"]["event_trigger_enabled"] = True
    save_main_config(strip_migrated_config_keys(data))
    reloaded = json.loads(config_path.read_text(encoding="utf-8"))
    assert "event_triggers" not in reloaded.get("system", {})
    assert "event_trigger_enabled" not in reloaded.get("system", {})
    assert "loxone_blocks" not in reloaded


def test_fixed_pair_keeps_its_wallbox_as_charger_on_the_live_path(monkeypatch):
    """Multi-EV M4: the MILP shape of a fixed pair names its wallbox (evcs.<Wallbox>.*).

    Regression: the live consumers (``config.get_flexible_consumers``) lost ``charger_id``,
    so every Loxone adapter build failed with "keine Wallbox zugeordnet".
    """
    from ehal.qualified_ids import charger_id_of_ev
    from house_config.planning_flex_converters import planning_ev_to_milp
    from house_config.profiles_store import normalize_house_profiles_document
    from integrations import ev_assignment_live
    from integrations.ehal_live_adapters import ev_charger_markers
    from tests.fixtures.ev_wallbox import ev_fields, wallbox_catalog, wallbox_entry

    doc = _ev_profile_doc(**ev_fields("garage", min_current_a=6.0, max_current_a=16.0))
    consumer = doc["profiles"][0]["consumers"][0]
    for key in ("nominal_power_kw", "min_power_kw"):
        consumer.pop(key)
    box = wallbox_entry("garage", ehal_bindings={"set_evcs_max_current": ""})
    loaded = normalize_house_profiles_document(doc, wallboxes=wallbox_catalog(box))
    milp = planning_ev_to_milp(loaded["profiles"]["ev_profile"]["consumers"][0])
    assert charger_id_of_ev(milp) == "garage"

    monkeypatch.setattr("integrations.ehal_live.config.get_flexible_consumers", lambda **_: [milp])
    monkeypatch.setattr(ev_assignment_live, "dynamic_charger_consumers", lambda: [])
    assert [marker[0] for marker in ev_charger_markers()] == ["garage"]


def test_dynamic_ev_loads_with_a_view_and_keeps_its_wallboxes_for_the_live_overlay():
    """Multi-EV M3: a dynamic EV loads; the MILP shape carries what the overlay needs."""
    from house_config.planning_flex_converters import planning_ev_to_milp
    from house_config.profiles_store import normalize_house_profiles_document
    from house_config.wallboxes import VIEW_DYNAMIC_KEY
    from tests.fixtures.ev_wallbox import ev_fields, wallbox_catalog, wallbox_entry

    doc = _ev_profile_doc(**ev_fields("e_auto", min_current_a=6.0, max_current_a=16.0))
    consumer = doc["profiles"][0]["consumers"][0]
    for key in ("nominal_power_kw", "min_power_kw"):
        consumer.pop(key)
    consumer["wallbox_assignment"] = {"mode": "dynamic", "wallbox_ids": ["wb_1", "wb_2"]}
    consumer["charging_schedule"]["forecast_when_absent"] = False
    boxes = [
        {
            **wallbox_entry(wid, max_current_a=max_a, ehal_bindings={f"evcs.{wid}.sens_evcs_connected": ""}),
            "unknown_vehicle": policy,
        }
        for wid, max_a, policy in (("wb_1", 16.0, "off"), ("wb_2", 10.0, "immediate"))
    ]
    loaded = normalize_house_profiles_document(doc, wallboxes=wallbox_catalog(*boxes))
    ev = loaded["profiles"]["ev_profile"]["consumers"][0]
    assert [w["id"] for w in ev[VIEW_DYNAMIC_KEY]] == ["wb_1", "wb_2"]
    assert ev["nominal_power_kw"] == pytest.approx(10 * 230 * ev["phases"] / 1000)
    milp = planning_ev_to_milp(ev)
    assert milp["wallbox_assignment"]["mode"] == "dynamic"
    assert [w["id"] for w in milp[VIEW_DYNAMIC_KEY]] == ["wb_1", "wb_2"]
    assert milp["phases"] == ev["phases"]

    # Planning ahead against the free wallboxes (M4, D8).
    consumer["charging_schedule"]["forecast_when_absent"] = True
    loaded = normalize_house_profiles_document(doc, wallboxes=wallbox_catalog(*boxes))
    ev = loaded["profiles"]["ev_profile"]["consumers"][0]
    assert ev["charging_schedule"]["forecast_when_absent"] is True
