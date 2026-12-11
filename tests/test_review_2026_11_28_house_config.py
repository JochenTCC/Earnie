"""Regression tests for the house_config/ code review of 2026-11-28 (Medium and Low findings).

One block per finding id (see ``docs/dev/code-review-2026-11-28/house_config.md``).
"""
from __future__ import annotations

import json
import math
from datetime import datetime

import pytest
from pathlib import Path

# Wall-clock zone of the test CSVs (hourly ZOH drops its spring DST gap).
TZ = "Europe/Vienna"

# --- E1: one predicate for "virtual powerstation" (missing backing = virtual) ---------------


def test_e1_powerstation_without_backing_needs_no_inverter_id():
    from house_config.inverter import needs_inverter_migration

    doc = {
        "inverters": [{"id": "wr", "type": "hybrid"}],
        "batteries": [{"id": "ps", "type": "powerstation"}],
        "pv_systems": [],
    }
    assert needs_inverter_migration(doc) is False


def test_e1_owned_by_powerstation_without_backing_is_virtual():
    from house_config.inverter import _validate_inverter_ownership

    inverters = {"wr_ps": {"id": "wr_ps", "owned_by": "ps"}}
    batteries = {"ps": {"id": "ps", "type": "powerstation", "inverter_id": "wr_ps"}}
    with pytest.raises(ValueError, match="virtuelle Powerstation"):
        _validate_inverter_ownership(inverters, batteries)


def test_e1_lifecycle_predicate_matches_powerstation_module():
    from house_config.inverter_lifecycle import is_physical_powerstation

    assert is_physical_powerstation({"type": "powerstation"}) is False
    assert is_physical_powerstation({"type": "powerstation", "backing": "physical"}) is True


# --- B1: ensure_migrated keeps empty-string activation keys ----------------------------------


def test_b1_ensure_migrated_keeps_empty_plant_and_consumer_activation_keys():
    from house_config.ehal_bindings import ensure_migrated

    house = {
        "plant": {"ehal_bindings": {"set_grid_limit": "", "sens_grid_power": "Netz"}},
        "profiles": [
            {
                "id": "home",
                "consumers": [
                    {
                        "id": "pumpe",
                        "type": "generic",
                        "ehal_bindings": {"consumer.pumpe.set_enable": ""},
                    }
                ],
            }
        ],
    }
    out, _config, _changed = ensure_migrated(house, {}, migrate_secrets=False)
    assert out["plant"]["ehal_bindings"]["set_grid_limit"] == ""
    assert out["plant"]["ehal_bindings"]["sens_grid_power"] == "Netz"
    consumer = out["profiles"][0]["consumers"][0]
    assert consumer["ehal_bindings"] == {"consumer.pumpe.set_enable": ""}


def test_b1_legacy_address_fills_an_empty_activation_key():
    from house_config.ehal_bindings_util import _put_binding

    bindings = {"x": ""}
    _put_binding(bindings, "x", "Merker")
    assert bindings == {"x": "Merker"}
    _put_binding(bindings, "x", "Other")
    assert bindings == {"x": "Merker"}


# --- B2: clean_entity_ids rewrites consumers, owned_by and pv bindings -----------------------


def _b2_components(old_bat: str, old_pv: str) -> dict:
    return {
        "inverters": [{"id": "wr_x", "owned_by": old_bat}],
        "batteries": [{"id": old_bat, "label": "Keller", "inverter_id": "wr_x"}],
        "pv_systems": [
            {
                "id": old_pv,
                "label": "Dach",
                "ehal_bindings": {f"pv.{old_pv}.sens_pv_power": "PV"},
            }
        ],
    }


def test_b2_rewrites_powerstation_refs_in_stored_consumers():
    from house_config.clean_entity_ids import apply_clean_entity_ids

    house = {
        "profiles": [
            {
                "id": "efh",
                "consumers": [
                    {"id": "ps_load", "appliance_recommendation": {"powerstation_id": "keller_copy"}}
                ],
            }
        ]
    }
    _c, _s, house_out, _r = apply_clean_entity_ids(
        _b2_components("keller_copy", "dach_copy"), None, house
    )
    rec = house_out["profiles"][0]["consumers"][0]["appliance_recommendation"]
    assert rec["powerstation_id"] == "keller"


def test_b2_rewrites_inverter_owned_by_and_pv_bindings():
    from house_config.clean_entity_ids import apply_clean_entity_ids

    comp_out, _s, _h, _r = apply_clean_entity_ids(_b2_components("keller_copy", "dach_copy"))
    assert comp_out["inverters"][0]["owned_by"] == "keller"
    assert comp_out["pv_systems"][0]["ehal_bindings"] == {"pv.dach.sens_pv_power": "PV"}


# --- B3 / B4: unreadable components.json fails loud ------------------------------------------


@pytest.fixture
def broken_components(monkeypatch, tmp_path):
    path = tmp_path / "components.json"
    path.write_text("{}", encoding="utf-8")

    def boom(_path):
        raise ValueError("components.json kaputt")

    monkeypatch.setattr(
        "runtime_store.persist_paths.resolve_components_json_path", lambda: str(path)
    )
    monkeypatch.setattr("house_config.components_store.load_components_document", boom)
    return path


@pytest.mark.parametrize(
    "name", ["_batteries_for_aggregate", "_inverters_for_aggregate", "_pv_systems_for_aggregate"]
)
def test_b3_aggregate_reraises_component_load_errors(broken_components, name):
    import house_config.ha_ehal_bindings as mod

    with pytest.raises(ValueError, match="kaputt"):
        getattr(mod, name)(None)


def test_b3_aggregate_without_components_path_is_empty(monkeypatch):
    import house_config.ha_ehal_bindings as mod

    monkeypatch.setattr("runtime_store.persist_paths.resolve_components_json_path", lambda: "")
    assert mod._batteries_for_aggregate(None) == []
    assert mod._inverters_for_aggregate(None) == []
    assert mod._pv_systems_for_aggregate(None) == []


def test_b4_mappable_batteries_reraises_component_load_errors(broken_components):
    from house_config.ess_bindings import mappable_batteries

    with pytest.raises(ValueError, match="kaputt"):
        mappable_batteries()


# --- B5: JSON null is no "None" address / label ----------------------------------------------


def _pv_raw(**fields) -> dict:
    return {"id": "dach", "kwp": 5.0, "dc_loss_fraction": 0.1, "inverter_id": "wr", **fields}


def test_b5_pv_null_label_and_binding():
    from house_config.entity_resolution import normalize_pv_system

    out = normalize_pv_system(_pv_raw(label=None, ehal_bindings={"pv.dach.sens_pv_power": None}), 0)
    assert out["label"] == "dach"
    assert out["ehal_bindings"] == {"pv.dach.sens_pv_power": ""}


def _battery_raw(**fields) -> dict:
    raw = {
        "id": "haus",
        "type": "house",
        "regulates_on": "grid",
        "inverter_id": "wr",
        "battery_capacity_kwh": 10.0,
        "battery_max_charge_power_kw": 5.0,
        "battery_max_discharge_power_kw": 5.0,
        "battery_efficiency": 0.95,
        "battery_min_soc": 10.0,
        "battery_max_soc": 100.0,
    }
    raw.update(fields)
    return raw


def test_b5_battery_null_label_and_binding():
    from house_config.battery_normalize import normalize_battery

    out = normalize_battery(
        _battery_raw(label=None, ehal_bindings={"ess.haus.sens_ess_soc": None}), 0
    )
    assert out["label"] == "haus"
    assert out["ehal_bindings"] == {"ess.haus.sens_ess_soc": ""}


# --- B6: ha_ess_force duration 0 is a range error ---------------------------------------------


def test_b6_force_duration_zero_is_rejected():
    from house_config.ha_ess_force import normalize_ha_ess_force

    with pytest.raises(ValueError, match="duration_min"):
        normalize_ha_ess_force({"driver": "huawei_solar", "device_id": "d", "duration_min": 0})
    assert normalize_ha_ess_force({"driver": "huawei_solar", "device_id": "d"})["duration_min"] == 20


# --- B7: unknown control level raises ---------------------------------------------------------


def test_b7_unknown_control_level_raises():
    from house_config.battery_control import control_from_battery_params

    with pytest.raises(ValueError, match="control"):
        control_from_battery_params({"control": "bogus"})
    assert control_from_battery_params({}) == "full"
    assert control_from_battery_params(None) == "full"


# --- E2: SoC window and capacity ranges ------------------------------------------------------


@pytest.mark.parametrize(
    "fields, match",
    [
        ({"battery_min_soc": -5.0}, "battery_min_soc"),
        ({"battery_max_soc": 150.0}, "battery_max_soc"),
        ({"battery_capacity_kwh": -1.0}, "battery_capacity_kwh"),
        ({"battery_capacity_kwh": float("nan")}, "battery_capacity_kwh"),
    ],
)
def test_e2_battery_ranges(fields, match):
    from house_config.battery_normalize import normalize_battery

    with pytest.raises(ValueError, match=match):
        normalize_battery(_battery_raw(**fields), 0)


# --- E3: owned island inverter never takes over a foreign inverter ----------------------------


@pytest.mark.parametrize("owner", [None, "other_battery"])
def test_e3_existing_foreign_island_inverter_raises(owner):
    from house_config.inverter_lifecycle import ensure_owned_island_inverter

    existing = {"id": "wr_pack", "type": "string", "ac_connection": "ac_bus"}
    if owner:
        existing["owned_by"] = owner
    with pytest.raises(ValueError, match="wr_pack"):
        ensure_owned_island_inverter([existing], battery_id="pack", battery_label="Pack")


def test_e3_own_island_inverter_is_kept():
    from house_config.inverter_lifecycle import ensure_owned_island_inverter

    existing = {"id": "wr_pack", "type": "hybrid", "owned_by": "pack", "ac_connection": "island"}
    invs, inv_id = ensure_owned_island_inverter([existing], battery_id="pack", battery_label="P")
    assert inv_id == "wr_pack"
    assert invs[0]["owned_by"] == "pack"


# --- A1: one charger binding per kind --------------------------------------------------------


def _wallbox(**fields) -> dict:
    raw = {
        "id": "W",
        "voltage_v": 230.0,
        "phases": 3,
        "min_current_a": 6.0,
        "max_current_a": 16.0,
        "ehal_bindings": {},
    }
    raw.update(fields)
    return raw


def test_a1_load_refuses_two_keys_of_one_kind():
    """Second half of A1: a wallbox with the bare and the qualified key of one kind fails
    loud at load (the readers took whichever came first) and points to the migration."""
    from house_config.wallboxes import normalize_wallbox

    raw = _wallbox(
        ehal_bindings={"set_evcs_max_current": "", "evcs.W.set_evcs_max_current": ""}
    )
    with pytest.raises(ValueError, match="unter zwei Schlüsseln.*set_evcs_max_current"):
        normalize_wallbox(raw, index=0)


def test_a1_one_key_per_kind_still_loads():
    from house_config.wallboxes import normalize_wallbox

    raw = _wallbox(
        ehal_bindings={"evcs.W.set_evcs_max_current": "m1", "evcs.W.set_evcs_mode": "m2"}
    )
    assert normalize_wallbox(raw, index=0)["ehal_bindings"] == raw["ehal_bindings"]


def test_a1_recorder_snapshot_of_the_same_model_gets_the_charger_key_merge(tmp_path):
    """Recorder snapshots (data model 6) with both spellings must still replay: the snapshot
    migration runs ``dm6.wallbox_charger_keys`` although it is a same-model step."""
    import json
    import shutil

    from house_config.wallboxes import normalize_wallboxes
    from runtime_store.migration.runner import migrate_config_dir_unattended

    fixture = Path(__file__).parent / "fixtures" / "migration" / "v6_pre_wallbox_charger_keys"
    config_dir = tmp_path / "config"
    shutil.copytree(fixture, config_dir)

    written = migrate_config_dir_unattended(
        config_dir, label="recorder config snapshot", model_bump_only=True
    )

    assert "components.json" in written
    components = json.loads((config_dir / "components.json").read_text(encoding="utf-8"))
    wallboxes = normalize_wallboxes(components["wallboxes"])
    assert wallboxes[0]["ehal_bindings"]["evcs.e_auto.set_evcs_max_current"] == "alias_6"


def test_a1_route_replaces_stored_bare_key_of_same_kind():
    from house_config.wallboxes import _route_one_ev

    by_id = {"W": _wallbox(ehal_bindings={"set_evcs_max_current": "old"})}
    consumer = {
        "id": "ev1",
        "type": "ev",
        "wallbox_assignment": {"mode": "fixed", "wallbox_id": "W"},
        "ehal_bindings": {"evcs.W.set_evcs_max_current": "new"},
    }
    _route_one_ev(consumer, by_id, ["W"])
    bindings = by_id["W"]["ehal_bindings"]
    kinds = [k for k in bindings if k.endswith("set_evcs_max_current")]
    assert kinds == ["evcs.W.set_evcs_max_current"]
    assert bindings["evcs.W.set_evcs_max_current"] == "new"


# --- A2 / A9: wallbox ranges ----------------------------------------------------------------


@pytest.mark.parametrize(
    "fields, match",
    [
        ({"max_current_a": 0.0, "min_current_a": 0.0}, "max_current_a"),
        ({"voltage_v": float("nan")}, "voltage_v"),
        ({"max_current_a": float("nan")}, "max_current_a"),
        ({"voltage_v": float("inf")}, "voltage_v"),
    ],
)
def test_a2_a9_wallbox_ranges(fields, match):
    from house_config.wallboxes import normalize_wallbox

    with pytest.raises(ValueError, match=match):
        normalize_wallbox(_wallbox(**fields), index=0)


def test_a9_heating_power_nan_raises():
    from house_config.heating_systems import _heating_power

    with pytest.raises(ValueError, match="heating_power_kw"):
        _heating_power(float("nan"), label="Heizsystem 'x'")


# --- A3: heating rod without power -----------------------------------------------------------


def test_a3_rod_without_power_has_labeled_error():
    from house_config.heat_source import normalize_parts

    with pytest.raises(ValueError, match="nominal_power_kw"):
        normalize_parts(
            [{"id": "heating_rod", "type": "heating_rod"}], label="Heizsystem 'x'",
            has_heat_storage=True,
        )


# --- A4 / A5: house thermal block -----------------------------------------------------------


@pytest.mark.parametrize(
    "fields, match",
    [
        ({"living_area_m2": -10.0}, "living_area_m2"),
        ({"hwb_kwh_m2": -5.0}, "hwb_kwh_m2"),
        ({"house_heat_loss_kw_per_k": -0.1}, "house_heat_loss_kw_per_k"),
        ({"absent_mode_enabled": "false"}, "absent_mode_enabled"),
    ],
)
def test_a4_a5_house_thermal_rejects_invalid(fields, match):
    from house_config.house_thermal import normalize_house_thermal

    raw = {"living_area_m2": 150.0, "building_class": 2, **fields}
    with pytest.raises(ValueError, match=match):
        normalize_house_thermal(raw, label="Hausprofil 'h'")


def test_a5_house_thermal_bool_kept():
    from house_config.house_thermal import normalize_house_thermal

    out = normalize_house_thermal(
        {"living_area_m2": 150.0, "building_class": 2, "absent_mode_enabled": True}, label="h"
    )
    assert out["absent_mode_enabled"] is True


# --- A6: EV target SoC ----------------------------------------------------------------------


def _ev_schedule(**fields) -> dict:
    return {"weekday": {"car_available_from_hour": 18, "ready_by_hour": 7}, **fields}


def test_a6_target_soc_zero_is_kept_and_range_checked():
    from house_config.ev_profile import normalize_ev_charging_schedule

    assert normalize_ev_charging_schedule(_ev_schedule(target_soc_percent=0))[
        "target_soc_percent"
    ] == 0.0
    assert normalize_ev_charging_schedule(_ev_schedule())["target_soc_percent"] == 100.0
    for bad in (250, -1, float("nan")):
        with pytest.raises(ValueError, match="target_soc_percent"):
            normalize_ev_charging_schedule(_ev_schedule(target_soc_percent=bad))


# --- A7: min_on_quarterhours ----------------------------------------------------------------


@pytest.mark.parametrize("value", [0, -2])
def test_a7_min_on_below_one_raises(value):
    from house_config.heating_systems import normalize_heating_system

    raw = {
        "id": "hp",
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "heating_power_kw": 8.0,
        "heating_surface_w_per_m2": 70.0,
        "min_on_quarterhours": value,
    }
    with pytest.raises(ValueError, match="min_on_quarterhours"):
        normalize_heating_system(raw, 0)


# --- A8: scenario heating variant re-checks the cooling ---------------------------------------


@pytest.mark.parametrize("cooling_enabled", [True, False])
def test_a8_gas_variant_with_heat_pump_cooling_raises(cooling_enabled):
    """A gas variant refuses heat-pump cooling; a switched-off cooling block is not checked
    (maintainer decision 2026-11-30, review of 77f6d981)."""
    from house_config.heating_systems import (
        apply_scenario_heating_systems,
        heating_systems_by_id,
    )
    from house_config.profiles_store import normalize_house_profiles_document

    catalog = heating_systems_by_id(
        {
            "heating_systems": [
                {
                    "id": "heating_home",
                    "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"},
                    "heating_power_kw": 8.0,
                    "heating_surface_w_per_m2": 70.0,
                },
                {"id": "gas", "heat_source": {"type": "gas"}, "heating_power_kw": 3.0},
            ]
        }
    )
    raw = {
        "profiles": [
            {
                "id": "home",
                "annual_kwh": 9000.0,
                "latitude": 47.4,
                "longitude": 9.7,
                "timezone_name": "Europe/Vienna",
                "netznutzung": {"area_id": "user_no_grid_fee"},
                "heating_enabled": True,
                "cooling_enabled": cooling_enabled,
                "persons": 2,
                "thermal": {"living_area_m2": 150.0, "building_class": 2, "hwb_kwh_m2": 40.0},
                "consumers": [
                    {
                        "id": "waermepumpe",
                        "type": "thermal_annual",
                        "heating_system_id": "heating_home",
                        "cooling": {"type": "heat_pump"},
                    }
                ],
            }
        ]
    }
    profile = normalize_house_profiles_document(raw, heating_systems=catalog)["profiles"]["home"]
    if not cooling_enabled:
        out = apply_scenario_heating_systems(profile, {"waermepumpe": "gas"}, catalog, label="t")
        assert out["consumers"][0]["heating_system_id"] == "gas"
        return
    with pytest.raises(ValueError, match="cooling"):
        apply_scenario_heating_systems(profile, {"waermepumpe": "gas"}, catalog, label="t")


# --- C2: PV sign in the balance import -------------------------------------------------------


def _write_canonical(path, values, header="power_kw") -> str:
    lines = [f"timestamp;{header}"] if header else []
    for hour, value in enumerate(values):
        lines.append(f"2024-01-01 {hour:02d}:00:00;{value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


# --- C3 / C4: generic schedule ----------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, match",
    [
        ({"runs_per_week": 1, "duration_h": 2.0, "start_hour": 23}, "Mitternacht"),
        ({"runs_per_week": 1, "duration_h": 2.0}, "start_hour"),
        ({"runs_per_week": 1, "duration_h": 2.0, "start_hour": 25}, "start_hour"),
        ({"runs_per_week": 1, "duration_h": 2.0, "start_hour": 8, "start_shift_h": 20}, "start_shift_h"),
        ({"runs_per_week": 1, "duration_h": 2.0, "start_hour": 8, "start_shift_h": -1}, "start_shift_h"),
        ({"runs_per_week": 1, "duration_h": -1.0, "start_hour": 8}, "duration_h"),
    ],
)
def test_c3_c4_generic_schedule_validates_raw_values(raw, match):
    from house_config.generic_schedule import normalize_generic_schedule

    with pytest.raises(ValueError, match=match):
        normalize_generic_schedule(raw)


def test_c3_run_ending_at_midnight_and_continuous_load_are_allowed():
    from house_config.generic_schedule import normalize_generic_schedule

    assert normalize_generic_schedule({"runs_per_week": 7, "duration_h": 2.0, "start_hour": 22})
    assert normalize_generic_schedule({"runs_per_week": 7, "duration_h": 24.0, "start_hour": 12})


# --- C5: generic annual_kwh -----------------------------------------------------------------


def test_c5_generic_without_schedule_keeps_annual_kwh():
    from house_config.profiles_consumers import _normalize_consumer

    spec = _normalize_consumer({"id": "herd", "type": "generic", "annual_kwh": 500.0}, 0, "home")
    assert spec["annual_kwh"] == 500.0


# --- C6: unit from the header ---------------------------------------------------------------


def test_c6_watt_header_is_converted(tmp_path):
    from house_config.consumption_csv import load_and_normalize_profile_csv

    path = _write_canonical(tmp_path / "w.csv", [40.0] * 4, header="power_w")
    rows = load_and_normalize_profile_csv(path, min_hours=1, timezone_name=TZ)
    assert all(math.isclose(kw, 0.04) for _ts, kw in rows)


def test_c6_watt_header_is_read_as_kw_at_runtime(tmp_path):
    from house_config.consumption_csv import load_hourly_profile_csv

    path = _write_canonical(tmp_path / "w.csv", [1500.0] * 2, header="power_w")
    assert [kw for _ts, kw in load_hourly_profile_csv(path)] == [1.5, 1.5]


def test_c6_watt_header_with_implausible_values_fails_loud(tmp_path):
    from house_config.consumption_csv import load_and_normalize_profile_csv

    path = _write_canonical(tmp_path / "w.csv", [90_000_000.0] * 4, header="power_w")
    with pytest.raises(ValueError, match="Watt"):
        load_and_normalize_profile_csv(path, min_hours=1, timezone_name=TZ)


# --- C7: baseload_distribution -------------------------------------------------------------


def test_c7_unknown_baseload_distribution_raises():
    from house_config.baseload import normalize_baseload_distribution

    with pytest.raises(ValueError, match="baseload_distribution"):
        normalize_baseload_distribution("weekly")
    assert normalize_baseload_distribution(None) == "equal"
    assert normalize_baseload_distribution("Monthly") == "monthly"


# --- C8: known peel never exceeds the forecast ----------------------------------------------


def test_c8_peel_is_capped_at_the_remaining_baseload(monkeypatch):
    import house_config.known_chart_display as mod

    consumers = [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]
    monkeypatch.setattr(mod, "_known_fixed_for_chart", lambda _profile: consumers)
    monkeypatch.setattr(
        "data.consumption_profiles.modeled_consumer_kw_at_datetime",
        lambda consumer, _slot: 0.8,
    )
    row = {"slot_datetime": datetime(2026, 1, 1, 12), "Verbrauch-Prognose (kW)": 1.0}
    mod.apply_known_generic_to_chart_rows([row], house_profile={"id": "h"})
    stack = row["A (kW)"] + row.get("B (kW)", 0.0) + row["Verbrauch-Prognose (kW)"]
    assert math.isclose(stack, 1.0)
    assert row["Verbrauch-Prognose (kW)"] == 0.0


# --- C9: canonical CSV header and line numbers ---------------------------------------------


def test_c9_headerless_line_numbers_start_at_one(tmp_path):
    from house_config.consumption_csv import load_hourly_profile_csv

    path = tmp_path / "x.csv"
    path.write_text("2024-01-01 00:00:00;1\n2024-01-01 01:00:00;abc\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Zeile 2:"):
        load_hourly_profile_csv(str(path))


def test_c9_unknown_power_header_raises(tmp_path):
    from house_config.consumption_csv import load_hourly_profile_csv

    path = _write_canonical(tmp_path / "x.csv", [1.0, 2.0], header="energy")
    with pytest.raises(ValueError, match="energy"):
        load_hourly_profile_csv(path)


# --- D1: reference fingerprint includes the house profile ---------------------------------


def _d1_params(profile_id: str, *, land: str = "AT", area: str = "AT-VBG", vat: float = 20.0):
    from data.tared_slot_prices import TARED_PRICING_KEY

    return {
        "pv_kwp": 0.0,
        "dc_loss_fraction": 0.1,
        "_house_profile": {"id": profile_id, "land": land},
        TARED_PRICING_KEY: {
            "land": land,
            "region": None,
            "netznutzung": {"area_id": area, "include_status": ["verordnet"]},
            "user_fixed": {"import": {"cent": 30.0, "vat_percent": vat}},
        },
    }


@pytest.mark.parametrize(
    "other",
    [
        {"profile_id": "b"},
        {"profile_id": "a", "land": "DE"},
        {"profile_id": "a", "area": "AT-W"},
        {"profile_id": "a", "vat": 19.0},
    ],
)
def test_d1_reference_fingerprint_separates_house_profiles(other):
    from house_config.planning_flex_bridge import reference_fingerprint

    assert reference_fingerprint(_d1_params("a")) != reference_fingerprint(_d1_params(**other))
    assert reference_fingerprint(_d1_params("a")) == reference_fingerprint(_d1_params("a"))


# --- D2 / D3: pool filter / thermal_rc converters ---------------------------------------------


def test_d2_pool_filter_default_keeps_explicit_zero():
    from house_config.planning_flex_converters import _pool_filter_schedule_default

    out = _pool_filter_schedule_default({"schedule": {"start_hour": 0, "duration_h": 3.0}})
    assert out["config_fallback"]["native_start_hour"] == 0
    assert out["config_fallback"]["native_duration_hours"] == 3.0
    out = _pool_filter_schedule_default({"schedule": {}})
    assert out["config_fallback"] == {"native_start_hour": 10, "native_duration_hours": 4.0}


def test_d3_unparsable_daily_target_raises():
    from house_config.planning_flex_converters import _pool_filter_daily_target_kwh

    with pytest.raises(ValueError, match="daily_target_kwh"):
        _pool_filter_daily_target_kwh({"id": "pool_filter", "daily_target_kwh": "abc"}, 0.2)


def test_d3_thermal_rc_explicit_values_are_not_replaced():
    from house_config import planning_flex_converters as mod

    rc = {
        "setpoint_c": 38.0,
        "tolerance_c": 1.0,
        "water_volume_liters": 1000.0,
        "heat_loss_kw_per_k": 0.05,
        "heating_efficiency": 1.0,
    }
    consumer = {
        "id": "spa",
        "nominal_power_kw": 3.0,
        "heating_power_threshold_kw": 0.0,
    }
    import unittest.mock as um

    with um.patch.object(mod, "_thermal_rc_params", lambda _c: rc):
        entry = mod.planning_thermal_rc_to_milp(consumer)
    assert entry["thermal_control"]["heating_power_threshold_kw"] == 0.0
    with um.patch.object(mod, "_thermal_rc_params", lambda _c: rc):
        with pytest.raises(ValueError, match="nominal_power_kw"):
            mod.planning_thermal_rc_to_milp({**consumer, "nominal_power_kw": 0.0})


def test_d3_pool_filter_zero_power_raises():
    from house_config.planning_flex_converters import planning_pool_filter_to_milp

    with pytest.raises(ValueError, match="nominal_power_kw"):
        planning_pool_filter_to_milp({"id": "pool_filter", "nominal_power_kw": 0.0})


# --- D4: atomic JSON write -----------------------------------------------------------------


def test_d4_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    import settings.json_io as json_io

    path = tmp_path / "tariffs.json"
    path.write_text(json.dumps({"keep": 1}), encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(json_io.json, "dump", boom)
    with pytest.raises(OSError, match="disk full"):
        json_io.write_json_dict(str(path), {"new": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"keep": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["tariffs.json"]


def test_d4_write_replaces_the_file(tmp_path):
    from settings.json_io import write_json_dict

    path = tmp_path / "tariffs.json"
    path.write_text("{}", encoding="utf-8")
    write_json_dict(str(path), {"new": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"new": 2}


# --- D6: message names the real key ---------------------------------------------------------


def test_d6_missing_fix_cent_message_names_the_key():
    from house_config.tariffs_store import _import_tariff_spec

    with pytest.raises(ValueError, match="fix_cent_kwh fehlt"):
        _import_tariff_spec({"id": "t", "type": "fixed_cent", "land": "AT"}, 0)


# --- review of b8426d67 (2026-11-30) ---------------------------------------------------------


def test_d3_missing_power_of_a_loaded_pool_filter_plans_with_the_documented_default():
    """Bug: normalization stored 0.0 for a missing nominal_power_kw, so the documented
    default (0.18 kW) never reached the plan and the planning raised."""
    from house_config.planning_flex_converters import planning_pool_filter_to_milp
    from house_config.profiles_consumers import _normalize_consumer

    consumer = _normalize_consumer(
        {"id": "pool_filter", "type": "generic", "schedule": {"start_hour": 10, "duration_h": 4}},
        0,
        "p",
    )

    assert planning_pool_filter_to_milp(consumer)["nominal_power_kw"] == pytest.approx(0.18)


def test_d3_missing_power_of_a_loaded_thermal_rc_takes_the_documented_default():
    from house_config.profiles_consumers import _normalize_consumer

    rc = {
        "setpoint_c": 28.0,
        "tolerance_c": 1.0,
        "water_volume_liters": 40000.0,
        "heat_loss_kw_per_k": 0.1,
        "heating_efficiency": 1.0,
    }
    consumer = _normalize_consumer({"id": "pool", "type": "thermal_rc", "thermal_rc": rc}, 0, "p")

    assert consumer["nominal_power_kw"] == pytest.approx(2.8)
    # An explicit 0 stays 0, so the planning refuses it.
    zero = _normalize_consumer(
        {"id": "pool", "type": "thermal_rc", "thermal_rc": rc, "nominal_power_kw": 0}, 0, "p"
    )
    assert zero["nominal_power_kw"] == 0.0


def test_d4_replace_waits_for_a_reader_that_has_the_file_open(tmp_path, monkeypatch):
    """Bug: on Windows os.replace fails with PermissionError while a reader holds the file;
    the save failed at once instead of retrying briefly."""
    import settings.json_io as json_io

    path = tmp_path / "tariffs.json"
    path.write_text("{}", encoding="utf-8")
    real_replace = json_io.os.replace
    calls = {"n": 0}

    def busy_twice(src, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "Zugriff verweigert", dst)
        real_replace(src, dst)

    monkeypatch.setattr(json_io.os, "replace", busy_twice)
    monkeypatch.setattr(json_io.time, "sleep", lambda _s: None)

    json_io.write_json_dict(str(path), {"new": 2})

    assert json.loads(path.read_text(encoding="utf-8"))["new"] == 2
    assert calls["n"] == 3


def test_d4_replace_gives_up_after_the_retries(tmp_path, monkeypatch):
    import settings.json_io as json_io

    path = tmp_path / "tariffs.json"
    path.write_text(json.dumps({"keep": 1}), encoding="utf-8")

    def always_busy(src, dst):
        raise PermissionError(13, "Zugriff verweigert", dst)

    monkeypatch.setattr(json_io.os, "replace", always_busy)
    monkeypatch.setattr(json_io.time, "sleep", lambda _s: None)

    with pytest.raises(PermissionError):
        json_io.write_json_dict(str(path), {"new": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"keep": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["tariffs.json"]


def test_c3_pool_filter_may_run_past_midnight():
    """Maintainer decision 2026-11-30: the pool filter plans through its own window, which
    handles runs past midnight; the midnight rule applies to the other generics."""
    from house_config.profiles_consumers import _normalize_consumer

    schedule = {"runs_per_week": 7, "start_hour": 22, "duration_h": 6}
    pool = _normalize_consumer(
        {"id": "pool_filter", "type": "generic", "nominal_power_kw": 0.2, "schedule": schedule},
        0,
        "p",
    )
    assert pool["schedule"]["start_hour"] == 22
    with pytest.raises(ValueError, match="Mitternacht"):
        _normalize_consumer(
            {"id": "wasch", "type": "generic", "nominal_power_kw": 2.0, "schedule": schedule},
            0,
            "p",
        )


def test_d3_documented_default_power_is_not_written_into_the_file():
    """Maintainer decision 2026-11-30: a nominal_power_kw the file lacked stays out of the
    saved file while unchanged. Its annual energy is default power x schedule, as planned
    (revised 2026-11-30: an entered annual_kwh no longer wins over the planned runs)."""
    from house_config.generic_schedule import generic_annual_kwh
    from house_config.profiles_consumers import _normalize_consumer, _serialize_consumer

    raw = {
        "id": "pool_filter",
        "type": "generic",
        "annual_kwh": 300.0,
        "schedule": {"runs_per_week": 7, "start_hour": 10, "duration_h": 4},
    }
    consumer = _normalize_consumer(raw, 0, "p")

    assert consumer["nominal_power_kw"] == pytest.approx(0.18)
    assert "nominal_power_kw" not in _serialize_consumer(consumer)
    assert generic_annual_kwh(consumer) == pytest.approx(0.18 * 4 * 7 * 52)
    # A value the user sets is written.
    changed = {**consumer, "nominal_power_kw": 0.25}
    assert _serialize_consumer(changed)["nominal_power_kw"] == pytest.approx(0.25)


def test_d4_house_profile_save_waits_for_a_reader_too(tmp_path, monkeypatch):
    """Review 2026-11-30: the replace retry was only in write_json_dict; the house profile
    save (the UI's most frequent write) failed at once while a reader held the file."""
    import settings.json_io as json_io
    from house_config import profiles_store

    path = tmp_path / "house_profiles.json"
    real_replace = json_io.os.replace
    calls = {"n": 0}

    def busy_once(src, dst):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError(13, "Zugriff verweigert", dst)
        real_replace(src, dst)

    monkeypatch.setattr(json_io.os, "replace", busy_once)
    monkeypatch.setattr(json_io.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        profiles_store, "serialize_house_profiles_document", lambda _p, doc: {"profiles": []}
    )

    profiles_store.save_house_profiles_document(str(path), {"profiles": []})

    assert json.loads(path.read_text(encoding="utf-8")) == {"profiles": []}
    assert calls["n"] == 2


_POOL_FILTER_WITHOUT_POWER = {
    "id": "pool_filter",
    "type": "generic",
    "annual_kwh": 300.0,
    "schedule": {"runs_per_week": 7, "start_hour": 22, "duration_h": 6},
}


def test_d3_default_power_stays_out_of_the_file_after_load_and_save():
    """Review of 77f6d981: every save normalizes the already loaded profile again. Then
    nominal_power_kw was present, the marker was lost, 0.18 kW went into the file and the
    annual energy was recomputed (300 -> 393.12 kWh)."""
    from house_config.profiles_consumers import _normalize_consumer, _serialize_consumer

    loaded = _normalize_consumer(dict(_POOL_FILTER_WITHOUT_POWER), 0, "p")
    saved = _serialize_consumer(_normalize_consumer(loaded, 0, "p"))

    assert "nominal_power_kw" not in saved
    assert saved["annual_kwh"] == pytest.approx(0.18 * 6 * 7 * 52)
    # A value the user sets after loading is written and drives the annual energy.
    changed = _normalize_consumer({**loaded, "nominal_power_kw": 0.25}, 0, "p")
    assert _serialize_consumer(changed)["nominal_power_kw"] == pytest.approx(0.25)
    assert changed["annual_kwh"] == pytest.approx(0.25 * 6 * 7 * 52)


def test_d3_pool_filter_without_annual_energy_uses_the_default_power():
    """Review of 77f6d981: without annual_kwh and nominal_power_kw the pool filter had 0 kWh
    a year, so the base load no longer took out the filter the planning still runs."""
    from house_config.profiles_consumers import _normalize_consumer, _serialize_consumer

    raw = {k: v for k, v in _POOL_FILTER_WITHOUT_POWER.items() if k != "annual_kwh"}
    consumer = _normalize_consumer(raw, 0, "p")

    expected = 0.18 * 6 * 7 * 52
    assert consumer["annual_kwh"] == pytest.approx(expected)
    reloaded = _normalize_consumer(_serialize_consumer(consumer), 0, "p")
    assert reloaded["annual_kwh"] == pytest.approx(expected)


def _pool_filter_form_app():
    import streamlit as st

    from house_config.profiles_consumers import _normalize_consumer
    from ui.house_config_profile_consumers import _render_consumer_form_body
    from ui.house_config_profile_session import _scoped_key

    # The group „Heizung“ renders first and leaves its values for the consumer forms.
    st.session_state[_scoped_key("t", "house_heating_state")] = {
        "heating_enabled": True,
        "persons": 4,
    }
    consumer = _normalize_consumer(
        {
            "id": "pool_filter",
            "type": "generic",
            "annual_kwh": 300.0,
            "schedule": {"runs_per_week": 7, "start_hour": 22, "duration_h": 6},
        },
        0,
        "p",
    )
    st.session_state["form_item"] = _render_consumer_form_body(
        consumer, 0, consumers=[consumer], latitude=47.4, longitude=9.7, session_scope="t"
    )


def test_d3_consumer_form_keeps_the_default_power_out_of_the_file():
    """Review of 77f6d981: the house configurator form rebuilt the consumer without the
    default marker, so saving the form wrote the 0.18 kW default into the file."""
    from streamlit.testing.v1 import AppTest

    from house_config.profiles_consumers import _normalize_consumer, _serialize_consumer

    at = AppTest.from_function(_pool_filter_form_app).run(timeout=30)
    assert not at.exception, at.exception
    item = {"id": "pool_filter", **at.session_state["form_item"]}
    saved = _serialize_consumer(_normalize_consumer(item, 0, "p"))

    assert "nominal_power_kw" not in saved
    assert saved["annual_kwh"] == pytest.approx(0.18 * 6 * 7 * 52)


def test_d3_default_marker_does_not_survive_a_type_switch():
    """Review of 964a23da: a thermal_rc without power (default 2.8 kW) switched to generic in
    the form kept the marker, so the 2.8 kW shown was not written and reloaded as 0 kW."""
    from house_config.profiles_consumers import (
        NOMINAL_POWER_DEFAULT_KEY,
        _documented_default_power_kw,
        _normalize_consumer,
        _serialize_consumer,
    )

    switched = {
        "id": "heizstab",
        "type": "generic",
        "nominal_power_kw": 2.8,
        NOMINAL_POWER_DEFAULT_KEY: 2.8,
        "schedule": {"runs_per_week": 7, "start_hour": 10, "duration_h": 2},
    }
    saved = _serialize_consumer(_normalize_consumer(switched, 0, "p"))
    assert saved["nominal_power_kw"] == pytest.approx(2.8)
    # The other way round: the pool filter's 0.18 marker is no default of a thermal_rc.
    raw = {"nominal_power_kw": 0.18, NOMINAL_POWER_DEFAULT_KEY: 0.18}
    assert _documented_default_power_kw(raw, "thermal_rc", "pool_filter") is None


def _pool_filter_edit_app():
    import streamlit as st

    from ui.house_config_profile_consumers import _render_consumer_form_body
    from ui.house_config_profile_session import _scoped_key

    st.session_state[_scoped_key("t", "house_heating_state")] = {
        "heating_enabled": True,
        "persons": 4,
    }
    consumer = st.session_state["consumer_in"]
    st.session_state["form_item"] = _render_consumer_form_body(
        dict(consumer), 0, consumers=[consumer], latitude=47.4, longitude=9.7, session_scope="t"
    )


def _form_round(at, label: str, value: float) -> dict:
    """Sets one number field, reruns, and feeds the item back as the next run's consumer."""
    (field,) = [w for w in at.number_input if w.label == label]
    field.set_value(value)
    at.run(timeout=30)
    assert not at.exception, at.exception
    item = {"id": "pool_filter", **at.session_state["form_item"]}
    at.session_state["consumer_in"] = item
    return item


def _saved_after_reload(item: dict) -> tuple[dict, dict]:
    from house_config.profiles_consumers import _normalize_consumer, _serialize_consumer

    saved = _serialize_consumer(_normalize_consumer(item, 0, "p"))
    return saved, _normalize_consumer(dict(saved), 0, "p")


def test_d3_form_power_set_back_to_the_default_follows_the_power():
    """Review of 964a23da: 0.18 -> 0.25 -> 0.18 kW in the form left the default out of the
    file but kept the annual energy of 0.25 kW (546 kWh)."""
    from streamlit.testing.v1 import AppTest

    from house_config.profiles_consumers import _normalize_consumer

    at = AppTest.from_function(_pool_filter_edit_app)
    at.session_state["consumer_in"] = _normalize_consumer(dict(_POOL_FILTER_WITHOUT_POWER), 0, "p")
    at.run(timeout=30)
    assert not at.exception, at.exception

    changed = _form_round(at, "Nennleistung (kW)", 0.25)
    assert changed["annual_kwh"] == pytest.approx(0.25 * 6 * 7 * 52)
    back = _form_round(at, "Nennleistung (kW)", 0.18)
    saved, reloaded = _saved_after_reload(back)

    assert "nominal_power_kw" not in saved
    assert saved["annual_kwh"] == pytest.approx(0.18 * 6 * 7 * 52)
    assert reloaded["annual_kwh"] == pytest.approx(0.18 * 6 * 7 * 52)


def test_d3_form_derived_annual_energy_follows_the_schedule():
    """Review of 964a23da: a pool filter with the default power froze 393.12 kWh; a longer
    run (6 -> 12 h) kept it instead of 786.24 kWh."""
    from streamlit.testing.v1 import AppTest

    from house_config.profiles_consumers import _normalize_consumer

    raw = {k: v for k, v in _POOL_FILTER_WITHOUT_POWER.items() if k != "annual_kwh"}
    at = AppTest.from_function(_pool_filter_edit_app)
    at.session_state["consumer_in"] = _normalize_consumer(raw, 0, "p")
    at.run(timeout=30)
    assert not at.exception, at.exception

    item = _form_round(at, "Nenndauer pro Lauf (h)", 12.0)
    saved, reloaded = _saved_after_reload(item)

    assert "nominal_power_kw" not in saved
    assert saved["annual_kwh"] == pytest.approx(0.18 * 12 * 7 * 52)
    assert reloaded["annual_kwh"] == pytest.approx(0.18 * 12 * 7 * 52)


def test_d3_form_zero_runs_save_zero_annual_energy():
    """Review of 228443fe: runs per week 0 on a pool filter with the default power showed
    0 kWh but saved the remembered 300 kWh, which the base load kept taking out."""
    from streamlit.testing.v1 import AppTest

    from house_config.profiles_consumers import _normalize_consumer

    at = AppTest.from_function(_pool_filter_edit_app)
    at.session_state["consumer_in"] = _normalize_consumer(dict(_POOL_FILTER_WITHOUT_POWER), 0, "p")
    at.run(timeout=30)
    assert not at.exception, at.exception

    item = _form_round(at, "Läufe pro Woche", 0)
    saved, reloaded = _saved_after_reload(item)

    assert "nominal_power_kw" not in saved
    assert saved["annual_kwh"] == pytest.approx(0.0)
    assert reloaded["annual_kwh"] == pytest.approx(0.0)
