"""Tests für Planungs-Editoren und ID-Generierung (1.24.e)."""
from __future__ import annotations

from tests.fixtures.heating_catalog import save_inline_house, write_inline_house
import json

import pytest

import config
from house_config.id_slug import slug_id
from house_config.profiles_store import load_house_profiles_document, save_house_profiles_document
from data.heating_need import specific_heating_kwh_m2
from ui import setup_readiness
from ui.house_config_io import (
    delete_battery,
    delete_house_profile,
    delete_scenario,
    get_planning_tariff_selection,
    load_backtesting_scenarios_raw,
    reorder_scenarios,
    save_planning_tariff_selection,
    upsert_battery,
    upsert_house_profile,
    upsert_pv_system,
    upsert_scenario,
)

_WR_MAIN = {
    "id": "wr_main",
    "label": "Haupt-Wechselrichter",
    "type": "hybrid",
    "ac_connection": "grid_tied",
    "control": "full",
    "efficiency": 0.97,
}
from tests.config_fixtures import default_live_settings, minimal_config_payload
from ui.house_config_profile_form import (
    _NEW_PROFILE_OPTION,
    _consumer_type_options,
    _default_additional_consumer,
    _default_consumer,
    _default_ev_consumer,
    _flatten_consumer_for_edit,
    _profile_select_fallback_after_delete,
    _profile_session_scope,
    _schedule_defaults,
    _seed_ev_defaults_on_type_switch,
    _seed_profile_widget_state,
    _sync_profile_session,
)


def _bind_paths(tmp_path, monkeypatch: pytest.MonkeyPatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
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
    return config_dir


def test_slug_id_normalizes_umlauts_and_collisions():
    assert slug_id("Mein Haushalt") == "mein_haushalt"
    assert slug_id("Wärmepumpe") == "waermepumpe"
    assert slug_id("Mein Haushalt", existing={"mein_haushalt"}) == "mein_haushalt_2"


def test_specific_heating_kwh_m2_hwb_override():
    assert specific_heating_kwh_m2(3, hwb_kwh_m2=55.0) == 55.0
    assert specific_heating_kwh_m2(3) == 80.0


def test_upsert_pv_and_battery_persist(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    config_dir.joinpath("config.json").write_text(
        json.dumps(
            {
                "live_scenario_id": "live",
                "system": {"global_timeout": 10, "loop_timeout": 900},
                "loxone_blocks": {
                    "soc_name": "Battery_SOC",
                    "pv_power_name": "PV_Act",
                    "battery_power_name": "Battery_Act",
                    "grid_power_name": "Grid_Act",
                    "target_charge_power_name": "Target_Charge",
                    "target_discharge_power_name": "Target_Discharge",
                    "control_cmd_name": "Control_Cmd",
                },
                "planning_horizon": {"mode": "sunrise_window"},
                "scenario_explorer_conf": {"path_cons_data": "runtime/cons_data.csv"},
            }
        ),
        encoding="utf-8",
    )
    config_dir.joinpath("components.json").write_text(
        json.dumps({"inverters": [_WR_MAIN], "batteries": [], "pv_systems": []}),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": {
                            "battery_ids": [],
                            "pv_system_ids": [],
                            "house_profile_id": "",
                            "import_tariff_id": "",
                            "export_tariff_id": "",
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    upsert_pv_system(
        {
            "label": "Dach Süd",
            "kwp": 9.5,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 30,
            "pv_azimuth": 0,
            "inverter_id": "wr_main",
        }
    )
    upsert_battery(
        {
            "label": "Speicher 5kWh",
            "battery_capacity_kwh": 5.0,
            "battery_max_power_kw": 2.5,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "threshold_power": 0.05,
            "inverter_id": "wr_main",
            "regulates_on": "grid",
            "battery_wear": {
                "enabled": True,
                "replacement_cost_euro": 1500.0,
                "expected_cycles": 6000.0,
                "cycle_cost_fraction": 0.5,
            },
        }
    )

    components_payload = json.loads(config_dir.joinpath("components.json").read_text(encoding="utf-8"))
    assert components_payload["pv_systems"][0]["id"] == "dach_sued"
    assert components_payload["batteries"][0]["battery_capacity_kwh"] == 5.0
    assert components_payload["batteries"][0]["battery_wear"] == {
        "enabled": True,
        "replacement_cost_euro": 1500.0,
        "expected_cycles": 6000.0,
        "cycle_cost_fraction": 0.5,
    }


def test_upsert_battery_rejects_enabled_wear_missing_fields(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    config_dir.joinpath("components.json").write_text(
        json.dumps({"inverters": [_WR_MAIN], "batteries": [], "pv_systems": []}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="battery_wear"):
        upsert_battery(
            {
                "label": "Speicher 5kWh",
                "battery_capacity_kwh": 5.0,
                "battery_max_power_kw": 2.5,
                "battery_efficiency": 0.97,
                "battery_min_soc": 10.0,
                "battery_max_soc": 100.0,
                "threshold_power": 0.05,
                "inverter_id": "wr_main",
                "regulates_on": "grid",
                "battery_wear": {"enabled": True},
            }
        )


def test_delete_battery_removes_entity_and_scrubs_scenarios(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    config_dir.joinpath("components.json").write_text(
        json.dumps(
            {
                "inverters": [_WR_MAIN],
                "batteries": [
                    {
                        "id": "bat1",
                        "label": "Speicher 1",
                        "battery_capacity_kwh": 5.0,
                        "battery_max_power_kw": 2.5,
                        "battery_efficiency": 0.97,
                        "battery_min_soc": 10.0,
                        "battery_max_soc": 100.0,
                        "threshold_power": 0.05,
                        "inverter_id": "wr_main",
                        "regulates_on": "grid",
                        "battery_wear": {"enabled": False},
                    },
                    {
                        "id": "bat2",
                        "label": "Speicher 2",
                        "battery_capacity_kwh": 10.0,
                        "battery_max_power_kw": 5.0,
                        "battery_efficiency": 0.97,
                        "battery_min_soc": 10.0,
                        "battery_max_soc": 100.0,
                        "threshold_power": 0.05,
                        "inverter_id": "wr_main",
                        "regulates_on": "grid",
                        "battery_wear": {"enabled": False},
                    },
                ],
                "pv_systems": [],
            }
        ),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": {"battery_ids": ["bat1"], "house_profile_id": "home"},
                    },
                    {
                        "id": "alt",
                        "label": "Alt",
                        "settings": {"battery_ids": ["bat2"], "house_profile_id": "home"},
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    delete_battery("bat1")

    components_payload = json.loads(
        config_dir.joinpath("components.json").read_text(encoding="utf-8")
    )
    assert [b["id"] for b in components_payload["batteries"]] == ["bat2"]
    scenarios = load_backtesting_scenarios_raw()["scenarios"]
    by_id = {s["id"]: s for s in scenarios}
    assert by_id["live"]["settings"]["battery_ids"] == []
    assert by_id["alt"]["settings"]["battery_ids"] == ["bat2"]

    with pytest.raises(ValueError, match="Unbekannte Batterie"):
        delete_battery("bat1")


def test_upsert_pv_rejects_duplicate_label(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    config_dir.joinpath("components.json").write_text(
        json.dumps(
            {
                "inverters": [_WR_MAIN],
                "batteries": [],
                "pv_systems": [
                    {
                        "id": "dach_sued",
                        "label": "Dach Süd",
                        "kwp": 10.0,
                        "dc_loss_fraction": 0.1,
                        "pv_tilt": 18.0,
                        "pv_azimuth": 0.0,
                        "inverter_id": "wr_main",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="bereits vergeben"):
        upsert_pv_system(
            {
                "label": "dach süd",
                "kwp": 5.0,
                "dc_loss_fraction": 0.1,
                "pv_tilt": 20,
                "pv_azimuth": 0,
                "inverter_id": "wr_main",
            },
            stable_id="",
        )


def test_upsert_scenario_appends_new_entry(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": {
                            "battery_ids": ["bat1"],
                            "house_profile_id": "home",
                            "import_tariff_id": "imp",
                            "export_tariff_id": "exp",
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    upsert_scenario(
        {
            "id": "ohne_pv",
            "label": "Ohne PV",
            "settings": {
                "battery_ids": ["bat1"],
                "house_profile_id": "home",
                "import_tariff_id": "imp",
                "export_tariff_id": "exp",
            },
        }
    )

    saved = load_backtesting_scenarios_raw()
    scenario_ids = {item["id"] for item in saved["scenarios"]}
    assert scenario_ids == {"live", "ohne_pv"}
    ohne_pv = next(item for item in saved["scenarios"] if item["id"] == "ohne_pv")
    assert ohne_pv["label"] == "Ohne PV"
    assert ohne_pv["settings"]["battery_ids"] == ["bat1"]


def test_delete_scenario_removes_non_live(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    config_dir.joinpath("config.json").write_text(
        json.dumps(minimal_config_payload()),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": default_live_settings(),
                    },
                    {
                        "id": "ohne_pv",
                        "label": "Ohne PV",
                        "settings": default_live_settings(),
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    delete_scenario("ohne_pv")

    saved = load_backtesting_scenarios_raw()
    assert {item["id"] for item in saved["scenarios"]} == {"live"}


def test_delete_scenario_rejects_live(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    config_dir.joinpath("config.json").write_text(
        json.dumps(minimal_config_payload()),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": default_live_settings(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Ist-Szenario"):
        delete_scenario("live")


def test_upsert_scenario_keeps_live_label(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    monkeypatch.setattr(
        "ui.house_config_io.config.get_live_scenario_id",
        lambda: "live",
    )
    config_dir.joinpath("config.json").write_text(
        json.dumps(minimal_config_payload()),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": default_live_settings(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    upsert_scenario(
        {
            "id": "live",
            "label": "Umbenannt",
            "settings": default_live_settings(),
        }
    )

    saved = load_backtesting_scenarios_raw()
    live = next(item for item in saved["scenarios"] if item["id"] == "live")
    assert live["label"] == "Live"


def test_upsert_scenario_preserves_array_position(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    monkeypatch.setattr(
        "ui.house_config_io.config.get_live_scenario_id",
        lambda: "live",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": default_live_settings(),
                    },
                    {
                        "id": "alpha",
                        "label": "Alpha",
                        "settings": default_live_settings(),
                    },
                    {
                        "id": "beta",
                        "label": "Beta",
                        "settings": default_live_settings(),
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    upsert_scenario(
        {
            "id": "alpha",
            "label": "Alpha 2",
            "enabled": True,
            "settings": default_live_settings(),
        }
    )

    saved = load_backtesting_scenarios_raw()
    assert [item["id"] for item in saved["scenarios"]] == ["live", "alpha", "beta"]
    assert saved["scenarios"][1]["label"] == "Alpha 2"


def test_reorder_scenarios_live_first_then_requested(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    monkeypatch.setattr(
        "ui.house_config_io.config.get_live_scenario_id",
        lambda: "live",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "beta",
                        "label": "Beta",
                        "settings": default_live_settings(),
                    },
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": default_live_settings(),
                    },
                    {
                        "id": "alpha",
                        "label": "Alpha",
                        "settings": default_live_settings(),
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    reorder_scenarios(["alpha", "beta"])

    saved = load_backtesting_scenarios_raw()
    assert [item["id"] for item in saved["scenarios"]] == ["live", "alpha", "beta"]


def test_save_planning_tariff_selection(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    config_dir.joinpath("config.json").write_text(
        json.dumps(minimal_config_payload()),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": default_live_settings(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    config_dir.joinpath("house_profiles.json").write_text(
        json.dumps({"profiles": []}),
        encoding="utf-8",
    )
    config_dir.joinpath("tariffs.json").write_text(
        json.dumps(
            {
                "tariff_format": 1,
                "import_tariffs": [
                    {
                        "id": "fixed_25ct",
                        "land": "AT",
                        "label": "Fix 25 ct/kWh",
                        "type": "fixed_cent",
                        "fix_cent_kwh": 25.0,
                    }
                ],
                "export_tariffs": [
                    {
                        "id": "fixed_37ct",
                        "land": "AT",
                        "label": "Fix 3,7 ct/kWh",
                        "type": "fixed",
                        "k_push_cent": 3.7,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    config.reinit_config(require_loxone_credentials=False)
    monkeypatch.setattr(config.Config, "_load_dynamic_params", lambda self: None)

    save_planning_tariff_selection("fixed_25ct", "fixed_37ct")
    assert get_planning_tariff_selection() == ("fixed_25ct", "fixed_37ct")
    saved = json.loads(config_dir.joinpath("backtesting_scenarios.json").read_text(encoding="utf-8"))
    live = next(item for item in saved["scenarios"] if item["id"] == "live")
    assert live["settings"]["import_tariff_id"] == "fixed_25ct"


def test_planning_ready_with_selected_tariffs(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    config_dir.joinpath("config.json").write_text(
        json.dumps(
            {
                "live_scenario_id": "live",
            }
        ),
        encoding="utf-8",
    )
    config_dir.joinpath("components.json").write_text(
        json.dumps({"batteries": [{"id": "bat"}], "pv_systems": [{"id": "pv"}]}),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": {
                            "battery_ids": ["bat"],
                            "pv_system_ids": ["pv"],
                            "house_profile_id": "efh",
                            "import_tariff_id": "imp",
                            "export_tariff_id": "exp",
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    config_dir.joinpath("house_profiles.json").write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "id": "efh",
                        "annual_kwh": 4000,
                        "latitude": 48.2,
                        "longitude": 11.0,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [{"id": "wp", "type": "thermal_annual", "living_area_m2": 100}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    config_dir.joinpath("tariffs.json").write_text(
        json.dumps(
            {
                "tariff_format": 1,
                "import_tariffs": [
                    {"id": "imp", "label": "Import", "type": "spot_hourly", "land": "AT"},
                ],
                "export_tariffs": [
                    {"id": "exp", "land": "AT", "label": "Export", "type": "fixed", "k_push_cent": 3.7},
                ],
            }
        ),
        encoding="utf-8",
    )

    assert setup_readiness.is_planning_ready() is True


def test_house_profile_hwb_normalization(tmp_path, monkeypatch):
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    install_open_meteo_climate_mock(monkeypatch)
    path = tmp_path / "house_profiles.json"
    write_inline_house(path, {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "latitude": 48.2,
                        "longitude": 11.0,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {
                                "id": "heat",
                                "label": "Wärme",
                                "type": "thermal_annual",
                                "nominal_power_kw": 2.0,
                                "living_area_m2": 120,
                                "building_class": 3,
                                "hwb_kwh_m2": 62.0,
                                "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
                                "persons": 2,
                            }
                        ],
                    }
                ]
            })
    doc = load_house_profiles_document(str(path))
    thermal = doc["profiles"]["home"]["consumers"][0]["thermal"]
    assert thermal["hwb_kwh_m2"] == 62.0


_HEATING_ON = {"heating_enabled": True, "persons": 2, "thermal": None}


def test_default_consumer_is_thermal():
    consumer = _default_consumer()
    assert consumer["type"] == "thermal_annual"
    assert consumer["label"] == "Haus Wärme"
    # Building fields live in the house section „Gebäude / Wärmebedarf“.
    assert "living_area_m2" not in consumer


def test_default_additional_consumer_is_generic():
    consumer = _default_additional_consumer()
    assert consumer["type"] == "generic"
    assert consumer["label"] == "Verbraucher"
    assert "schedule" in consumer


def test_consumer_type_options_thermal_uniqueness():
    none_thermal = [{"type": "generic"}, {"type": "ev"}]
    assert "thermal_annual" in _consumer_type_options(none_thermal, 0)
    assert "thermal_annual" in _consumer_type_options(none_thermal, 1)

    self_thermal = [{"type": "generic"}, {"type": "thermal_annual"}]
    assert "thermal_annual" in _consumer_type_options(self_thermal, 1)
    assert "thermal_annual" not in _consumer_type_options(self_thermal, 0)
    assert _consumer_type_options(self_thermal, 0) == [
        "generic",
        "thermal_rc",
        "ev",
    ]

    first_thermal = [{"type": "thermal_annual"}, {"type": "generic"}]
    assert "thermal_annual" in _consumer_type_options(first_thermal, 0)
    assert "thermal_annual" not in _consumer_type_options(first_thermal, 1)


def test_consumer_expander_title_includes_type_label():
    class _Session(dict):
        pass

    session = _Session({"home__house_heating_state": _HEATING_ON})
    consumer = {
        "label": "WP",
        "type": "thermal_annual",
        "nominal_power_kw": 5.0,
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
    }
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        title, _annual, c_type = form._consumer_expander_title(
            consumer, 0, session_scope="home"
        )
    finally:
        form.st.session_state = original

    assert c_type == "thermal_annual"
    assert title.startswith("Verbraucher 1 (Haus Wärme): WP — ")
    assert title.endswith(" kWh/a")


def test_consumer_expander_title_uses_live_type_from_session():
    class _Session(dict):
        pass

    session = _Session(
        {"home__hc_g0_type_1": "ev", "home__hc_g0_label_1": "Garage"}
    )
    consumer = {"label": "Alt", "type": "generic", "nominal_power_kw": 11.0}
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        title, _annual, c_type = form._consumer_expander_title(
            consumer, 1, session_scope="home"
        )
    finally:
        form.st.session_state = original

    assert c_type == "ev"
    assert title.startswith("Verbraucher 2 (E-Auto): Garage — ")


def test_live_consumer_for_annual_type_switch_takes_heat_source_select_start():
    """Switch to Haus Wärme: preview runs before the heat-source selectboxes exist."""
    class _Session(dict):
        pass

    session = _Session(
        {"home__hc_g0_type_0": "thermal_annual", "home__house_heating_state": _HEATING_ON}
    )
    consumer = {"label": "Wasch", "type": "generic", "nominal_power_kw": 2.0}
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        preview = form._live_consumer_for_annual(consumer, 0, session_scope="home")
    finally:
        form.st.session_state = original

    assert preview["heat_source"] == {"type": "heat_pump", "heat_pump_type": "luft"}


def test_live_consumer_for_annual_injects_thermal_rc_geo_from_profile():
    """Form sync drops thermal_rc lat/lon; expander preview must re-inject Standort."""
    class _Session(dict):
        pass

    session = _Session(
        {
            "home__house_profile_latitude": 47.404,
            "home__house_profile_longitude": 9.743,
            "home__house_profile_land": "AT",
        }
    )
    consumer = {
        "label": "Pool / SwimSpa",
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
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        preview = form._live_consumer_for_annual(consumer, 2, session_scope="home")
    finally:
        form.st.session_state = original

    rc = preview["thermal_rc"]
    assert rc["latitude"] == pytest.approx(47.404)
    assert rc["longitude"] == pytest.approx(9.743)
    assert rc["timezone_name"] == "Europe/Vienna"


def test_seed_ev_defaults_on_type_switch_overwrites_generic_power():
    class _Session(dict):
        pass

    session = _Session({"home__hc_g0_type_1": "ev", "home__hc_g0_nom_1": 1.0})
    consumer = {
        "id": "e_auto",
        "label": "Garage",
        "type": "generic",
        "nominal_power_kw": 1.0,
    }
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        seeded = _seed_ev_defaults_on_type_switch(
            consumer, 1, session_scope="home"
        )
    finally:
        form.st.session_state = original

    defaults = _default_ev_consumer()
    assert seeded["label"] == "Garage"
    assert seeded["id"] == "e_auto"
    assert seeded["type"] == "ev"
    assert "nominal_power_kw" not in seeded
    assert seeded["max_current_a"] == defaults["max_current_a"]
    assert seeded["min_current_a"] == defaults["min_current_a"]
    assert session["home__hc_g0_ev_max_a_1"] == defaults["max_current_a"]
    assert session["home__hc_g0_ev_min_a_1"] == defaults["min_current_a"]
    assert session["home__hc_g0_ev_phases_1"] == defaults["phases"]
    assert session["home__hc_g0_ev_min_qh_1"] == defaults["min_on_quarterhours"]


def test_seed_ev_defaults_skips_existing_ev_consumer():
    class _Session(dict):
        pass

    session = _Session({"home__hc_g0_type_0": "ev", "home__hc_g0_nom_0": 11.0})
    consumer = {
        "label": "smart",
        "type": "ev",
        "nominal_power_kw": 11.0,
        "min_power_kw": 1.4,
    }
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        out = _seed_ev_defaults_on_type_switch(consumer, 0, session_scope="home")
    finally:
        form.st.session_state = original

    assert out is consumer
    assert session["home__hc_g0_nom_0"] == 11.0
    assert "home__hc_g0_ev_min_0" not in session


def test_consumer_widget_gen_bump_changes_scoped_hc_keys():
    """Entfernen must invalidate index-keyed widgets so stale labels cannot stick."""
    class _Session(dict):
        pass

    from ui.house_config_profile_session import (
        _bump_consumer_widget_gen,
        _clear_consumer_widget_keys,
        _scoped_key,
    )

    session = _Session(
        {
            "home__hc_g0_label_0": "A",
            "home__hc_g0_label_1": "B",
        }
    )
    import ui.house_config_profile_session as profile_session

    original = profile_session.st.session_state
    profile_session.st.session_state = session
    try:
        assert _scoped_key("home", "hc_label_0") == "home__hc_g0_label_0"
        assert _bump_consumer_widget_gen("home") == 1
        _clear_consumer_widget_keys("home")
        assert "home__hc_g0_label_0" not in session
        assert _scoped_key("home", "hc_label_0") == "home__hc_g1_label_0"
        assert session.get("home__house_consumer_widget_gen") == 1
    finally:
        profile_session.st.session_state = original


def test_profile_accepts_thermal_on_second_consumer(tmp_path):
    path = tmp_path / "house_profiles.json"
    write_inline_house(path, {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "latitude": 48.2,
                        "longitude": 11.0,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "consumers": [
                            {"id": "heat", "type": "generic", "annual_kwh": 1000},
                            {
                                "id": "heat2",
                                "type": "thermal_annual",
                                "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
                                "living_area_m2": 100,
                            },
                        ],
                    }
                ]
            })
    doc = load_house_profiles_document(str(path))
    consumers = doc["profiles"]["home"]["consumers"]
    assert consumers[1]["type"] == "thermal_annual"
    assert _profile_session_scope("— neu —", is_new=True) == "__new__"
    assert _profile_session_scope("example_efh", is_new=False) == "example_efh"


def test_profile_rejects_two_thermal_annual_consumers(tmp_path):
    path = tmp_path / "house_profiles.json"
    write_inline_house(path, {
                "profiles": [
                    {
                        "id": "home",
                        "annual_kwh": 5000,
                        "latitude": 48.2,
                        "longitude": 11.0,
                        "netznutzung": {"area_id": "user_no_grid_fee"},
                        "heating_enabled": True,
                        "thermal": {"living_area_m2": 100},
                        "consumers": [
                            {
                                "id": "heat",
                                "type": "thermal_annual",
                                "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
                            },
                            {
                                "id": "heat2",
                                "type": "thermal_annual",
                                "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
                            },
                        ],
                    }
                ]
            })
    with pytest.raises(ValueError, match="nur ein Verbraucher"):
        load_house_profiles_document(str(path))


def test_initial_profile_index_defaults_to_live_when_runtime_empty(monkeypatch):
    import ui.house_config_profile_session as sess

    monkeypatch.setattr(sess.st, "session_state", {})
    monkeypatch.setattr(
        "ui.house_config_io.get_live_scenario_refs",
        lambda: {"house_profile_id": ""},
    )
    ids = ["alpha", "live"]
    assert sess._initial_profile_index(ids) == ids.index("live") + 1
    assert sess._initial_profile_index([]) is None


def test_initial_profile_index_prefers_runtime_house_profile_id(monkeypatch):
    import ui.house_config_profile_session as sess

    monkeypatch.setattr(sess.st, "session_state", {})
    monkeypatch.setattr(
        "ui.house_config_io.get_live_scenario_refs",
        lambda: {"house_profile_id": "alpha"},
    )
    ids = ["alpha", "live"]
    assert sess._initial_profile_index(ids) == ids.index("alpha") + 1


def test_flatten_consumer_for_edit_merges_thermal_without_building_fields():
    flattened = _flatten_consumer_for_edit(
        {
            "id": "heat",
            "type": "thermal_annual",
            "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"}, "heating_surface_w_per_m2": 70.0,
            "thermal": {
                "living_area_m2": 150.0,
                "building_class": 2,
                "hwb_kwh_m2": 55.0,
                "persons": 3,
                "solar_thermal_area_m2": 6.0,
                "latitude": 48.2,
                "longitude": 11.0,
            },
        }
    )
    # The building fields belong to the house section, the collector to the consumer.
    for key in ("living_area_m2", "building_class", "hwb_kwh_m2", "persons"):
        assert key not in flattened
    assert flattened["solar_thermal_area_m2"] == 6.0
    assert "thermal" not in flattened
    assert "latitude" not in flattened


def test_seed_profile_widget_state_uses_existing_annual_kwh():
    class _Session(dict):
        pass

    session = _Session()
    existing = {
        "label": "EFH", "annual_kwh": 11500.0, "latitude": 47.8, "longitude": 12.1,
        "netznutzung": {"area_id": "AT-VBG"},
    }
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._seed_profile_widget_state("schuetzenstrasse_7c", existing)
    finally:
        form.st.session_state = original

    assert session["schuetzenstrasse_7c__house_annual_kwh"] == 11500.0
    assert session["schuetzenstrasse_7c__house_profile_label"] == "EFH"


def test_sync_profile_session_reseeds_when_widget_keys_missing():
    class _Session(dict):
        pass

    session = _Session(
        {
            "house_profile_sync_id": "mein_haushalt",
            "house_profile_file_stamp": "path:123",
            "house_profile_consumers": [],
        }
    )
    existing = {"label": "EFH", "annual_kwh": 4500.0, "netznutzung": {"area_id": "AT-VBG"}}
    import ui.house_config_profile_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._sync_profile_session("mein_haushalt", existing, file_stamp="path:123")
    finally:
        form.st.session_state = original

    assert session["mein_haushalt__house_profile_label"] == "EFH"
    assert session["mein_haushalt__house_annual_kwh"] == 4500.0


def test_sync_pv_session_reseeds_when_widget_keys_missing():
    class _Session(dict):
        pass

    session = _Session(
        {
            "planning_pv_sync_id": "dach_sued",
            "planning_pv_file_stamp": "path:123",
        }
    )
    existing = {
        "id": "dach_sued",
        "label": "Dach Süd",
        "pv_kwp": 6.0,
        "dc_loss_fraction": 0.1,
        "pv_tilt": 18.0,
        "pv_azimuth": 26.0,
    }
    import ui.planning_pv_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._sync_pv_session(
            "dach_sued",
            existing,
            file_stamp="path:123",
            profiles={},
            default_profile={},
        )
    finally:
        form.st.session_state = original

    assert session["dach_sued__planning_pv_label"] == "Dach Süd"
    assert session["dach_sued__planning_pv_kwp"] == 6.0
    assert session["dach_sued__planning_pv_tilt"] == 18
    assert session["dach_sued__planning_pv_azimuth"] == 26


def test_sync_battery_session_reseeds_when_widget_keys_missing():
    class _Session(dict):
        pass

    session = _Session(
        {
            "planning_battery_sync_id": "5_0_kwh_speicher",
            "planning_battery_file_stamp": "path:123",
        }
    )
    existing = {
        "id": "5_0_kwh_speicher",
        "label": "Hausbatterie 5 kWh",
        "battery_capacity_kwh": 5.0,
        "battery_max_power_kw": 2.5,
        "battery_efficiency": 0.97,
        "battery_min_soc": 10.0,
        "battery_max_soc": 100.0,
        "threshold_power": 0.05,
    }
    import ui.planning_battery_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._sync_battery_session("5_0_kwh_speicher", existing, file_stamp="path:123")
    finally:
        form.st.session_state = original

    assert session["5_0_kwh_speicher__planning_battery_label"] == "Hausbatterie 5 kWh"
    assert session["5_0_kwh_speicher__planning_battery_capacity"] == 5.0
    assert session["5_0_kwh_speicher__planning_battery_charge_power"] == 2.5
    assert session["5_0_kwh_speicher__planning_battery_discharge_power"] == 2.5
    assert session["5_0_kwh_speicher__planning_battery_limits_from_live"] is False


def test_default_live_entity_refs_fills_empty_live_from_catalogs():
    import ui.pages.page_scenario_editor as editor

    profiles = {
        "house_a": {"id": "house_a", "label": "Haus A"},
        "house_b": {"id": "house_b", "label": "Haus B"},
    }
    batteries = [
        {"id": "bat_1", "label": "Bat 1"},
        {"id": "bat_2", "label": "Bat 2"},
    ]
    pv_systems = [
        {"id": "pv_1", "label": "PV 1"},
        {"id": "pv_2", "label": "PV 2"},
    ]
    filled = editor._default_live_entity_refs(
        {"house_profile_id": "", "battery_ids": [], "pv_system_ids": []},
        scenario_id="live",
        live_scenario_id="live",
        profiles=profiles,
        batteries=batteries,
        pv_systems=pv_systems,
    )
    assert filled["house_profile_id"] == "house_a"
    assert filled["battery_ids"] == ["bat_1", "bat_2"]
    assert filled["pv_system_ids"] == ["pv_1", "pv_2"]


def test_default_live_entity_refs_skips_when_any_field_set():
    import ui.pages.page_scenario_editor as editor

    settings = {
        "house_profile_id": "house_a",
        "battery_ids": [],
        "pv_system_ids": [],
    }
    out = editor._default_live_entity_refs(
        settings,
        scenario_id="live",
        live_scenario_id="live",
        profiles={"house_a": {"id": "house_a"}},
        batteries=[{"id": "bat_1"}],
        pv_systems=[{"id": "pv_1"}],
    )
    assert out == settings


def test_default_live_entity_refs_skips_non_live_scenario():
    import ui.pages.page_scenario_editor as editor

    settings = {"house_profile_id": "", "battery_ids": [], "pv_system_ids": []}
    out = editor._default_live_entity_refs(
        settings,
        scenario_id="variant_a",
        live_scenario_id="live",
        profiles={"house_a": {"id": "house_a"}},
        batteries=[{"id": "bat_1"}],
        pv_systems=[{"id": "pv_1"}],
    )
    assert out == settings


def test_default_live_entity_refs_empty_catalogs_leave_empty():
    import ui.pages.page_scenario_editor as editor

    filled = editor._default_live_entity_refs(
        {},
        scenario_id="live",
        live_scenario_id="live",
        profiles={},
        batteries=[],
        pv_systems=[],
    )
    assert "house_profile_id" not in filled
    assert "battery_ids" not in filled
    assert "pv_system_ids" not in filled


def test_sync_scenario_session_reseeds_when_widget_keys_missing():
    class _Session(dict):
        pass

    session = _Session(
        {
            "scenario_editor_sync_id": "live",
            "scenario_editor_file_stamp": "path:123",
        }
    )
    scenario = {
        "id": "live",
        "label": "Live",
        "settings": {
            "house_profile_id": "example_efh",
            "battery_ids": ["5_0_kwh_speicher"],
            "pv_system_ids": ["dach_sued"],
            "import_tariff_id": "awattar_at",
            "export_tariff_id": "monthly_sunny",
        },
    }
    profiles = {
        "example_efh": {"id": "example_efh", "label": "Schützenstraße 7c"},
    }
    batteries = [{"id": "5_0_kwh_speicher", "label": "Hausbatterie 5 kWh"}]
    pv_systems = [{"id": "dach_sued", "label": "Dach Süd"}]
    import_tariffs = [{"id": "awattar_at", "label": "aWATTar"}]
    export_tariffs = [{"id": "monthly_sunny", "label": "Monatliche SUNNY"}]
    import ui.pages.page_scenario_editor as editor

    original = editor.st.session_state
    editor.st.session_state = session
    try:
        editor._sync_scenario_session(
            "live",
            scenario,
            file_stamp="path:123",
            profiles=profiles,
            batteries=batteries,
            pv_systems=pv_systems,
            import_tariffs=import_tariffs,
            export_tariffs=export_tariffs,
        )
    finally:
        editor.st.session_state = original

    assert session["live__scenario_label"] == "Live"
    assert session["live__scenario_profile"] == "Schützenstraße 7c"
    assert session["live__scenario_pv"] == ["Dach Süd"]


def test_sync_scenario_file_changed_preserves_land_filter():
    class _Session(dict):
        pass

    session = _Session(
        {
            "scenario_editor_sync_id": "live",
            "scenario_editor_file_stamp": "path:123",
            "live__scenario_label": "Live",
            "live__scenario_tariff_land": "DE",
            "live__scenario_import_filter_type": "Alle",
            "live__scenario_export_filter_type": "Alle",
            "live__scenario_profile": "Schützenstraße 7c",
        }
    )
    scenario = {
        "id": "live",
        "label": "Live",
        "settings": {
            "house_profile_id": "example_efh",
            "import_tariff_id": "awattar_at",
            "export_tariff_id": "monthly_sunny",
        },
    }
    profiles = {
        "example_efh": {"id": "example_efh", "label": "Schützenstraße 7c"},
    }
    import ui.pages.page_scenario_editor as editor

    original = editor.st.session_state
    editor.st.session_state = session
    try:
        editor._sync_scenario_session(
            "live",
            scenario,
            file_stamp="path:456",
            profiles=profiles,
            batteries=[],
            pv_systems=[],
            import_tariffs=[{"id": "awattar_at", "label": "aWATTar"}],
            export_tariffs=[{"id": "monthly_sunny", "label": "Monatliche SUNNY"}],
        )
    finally:
        editor.st.session_state = original

    assert session["live__scenario_tariff_land"] == "DE"
    assert session["live__scenario_import_filter_type"] == "Alle"
    assert session["live__scenario_export_filter_type"] == "Alle"
    assert session["scenario_editor_file_stamp"] == "path:456"


def test_seed_pv_widget_state_uses_profile_defaults_for_new_system():
    class _Session(dict):
        pass

    session = _Session()
    profiles = {
        "home": {
            "id": "home",
            "default_pv_tilt": 28.0,
            "default_pv_azimuth": -10.0,
        }
    }
    import ui.planning_pv_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._seed_pv_widget_state(
            "__new__",
            {},
            profiles=profiles,
            default_profile=profiles["home"],
        )
    finally:
        form.st.session_state = original

    assert session["__new____planning_pv_tilt"] == 28
    assert session["__new____planning_pv_azimuth"] == -10


def test_apply_profile_pv_defaults_updates_widget_state():
    class _Session(dict):
        pass

    session = _Session()
    profiles = {
        "a": {"default_pv_tilt": 20.0, "default_pv_azimuth": 5.0},
        "b": {"default_pv_tilt": 35.0, "default_pv_azimuth": -15.0},
    }
    session["scope__planning_pv_defaults_profile"] = "b"
    session["scope__planning_pv_tilt"] = 20
    session["scope__planning_pv_azimuth"] = 5
    import ui.planning_pv_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._apply_profile_pv_defaults("scope", profiles)
    finally:
        form.st.session_state = original

    assert session["scope__planning_pv_tilt"] == 35
    assert session["scope__planning_pv_azimuth"] == -15


def test_seed_pv_widget_state_uses_existing_kwp():
    class _Session(dict):
        pass

    session = _Session()
    existing = {
        "label": "Dach Süd",
        "pv_kwp": 6.0,
        "dc_loss_fraction": 0.1,
        "pv_tilt": 18,
        "pv_azimuth": 26,
    }
    import ui.planning_pv_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._seed_pv_widget_state(
            "dach_sued",
            existing,
            profiles={},
            default_profile={},
        )
    finally:
        form.st.session_state = original

    assert session["dach_sued__planning_pv_kwp"] == 6.0
    assert session["dach_sued__planning_pv_label"] == "Dach Süd"
    assert session["dach_sued__planning_pv_tilt"] == 18
    assert session["dach_sued__planning_pv_azimuth"] == 26


def test_seed_battery_widget_state_uses_existing_capacity():
    class _Session(dict):
        pass

    session = _Session()
    existing = {
        "label": "Speicher 8kWh",
        "battery_capacity_kwh": 8.0,
        "battery_max_power_kw": 4.0,
        "battery_efficiency": 0.95,
        "battery_min_soc": 15.0,
        "battery_max_soc": 95.0,
        "threshold_power": 0.08,
    }
    import ui.planning_battery_form as form

    original = form.st.session_state
    form.st.session_state = session
    try:
        form._seed_battery_widget_state("speicher_8kwh", existing)
    finally:
        form.st.session_state = original

    assert session["speicher_8kwh__planning_battery_capacity"] == 8.0
    assert session["speicher_8kwh__planning_battery_label"] == "Speicher 8kWh"
    assert session["speicher_8kwh__planning_battery_charge_power"] == 4.0
    assert session["speicher_8kwh__planning_battery_discharge_power"] == 4.0
    assert session["speicher_8kwh__planning_battery_threshold"] == 8.0


def test_new_pv_system_template_clones_last_selected():
    from ui.planning_pv_form import new_pv_system_template

    systems = [
        {
            "id": "live_pv",
            "label": "Dach Süd",
            "pv_kwp": 8.0,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 20.0,
            "pv_azimuth": -15.0,
        },
        {
            "id": "ost",
            "label": "Dach Ost",
            "pv_kwp": 4.5,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 30.0,
            "pv_azimuth": -90.0,
        },
    ]
    template = new_pv_system_template(
        systems, source_id="ost", live_pv_ids=["live_pv"]
    )
    assert template["label"] == "Dach Ost copy"
    assert template["pv_kwp"] == 4.5
    assert template["pv_tilt"] == 30.0
    assert template["pv_azimuth"] == -90.0
    assert "id" not in template


def test_new_pv_system_template_label_collision_gets_suffix():
    from ui.planning_pv_form import new_pv_system_template

    systems = [
        {"id": "a", "label": "Dach Süd", "pv_kwp": 10.0, "dc_loss_fraction": 0.1, "pv_tilt": 18, "pv_azimuth": 0},
        {
            "id": "b",
            "label": "Dach Süd copy",
            "pv_kwp": 5.0,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 18,
            "pv_azimuth": 0,
        },
    ]
    template = new_pv_system_template(systems, source_id="a", live_pv_ids=[])
    assert template["label"] == "Dach Süd copy 2"


def test_new_pv_system_template_unknown_source_falls_back_to_live():
    from ui.planning_pv_form import new_pv_system_template

    systems = [
        {
            "id": "live_pv",
            "label": "Live PV",
            "pv_kwp": 12.0,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 22.0,
            "pv_azimuth": 5.0,
        }
    ]
    template = new_pv_system_template(
        systems, source_id="missing", live_pv_ids=["live_pv"]
    )
    assert template["label"] == "Live PV copy"
    assert template["pv_kwp"] == 12.0


def test_new_pv_system_template_without_source_returns_empty():
    from ui.planning_pv_form import new_pv_system_template

    assert new_pv_system_template([], source_id="x", live_pv_ids=["y"]) == {}
    systems = [
        {"id": "a", "label": "A", "pv_kwp": 1.0, "dc_loss_fraction": 0.1, "pv_tilt": 10, "pv_azimuth": 0}
    ]
    assert new_pv_system_template(systems, source_id="", live_pv_ids=[]) == {}


def test_new_battery_template_clones_last_selected():
    from ui.planning_battery_form import new_battery_template

    batteries = [
        {
            "id": "live_bat",
            "label": "5 kWh Speicher",
            "battery_capacity_kwh": 5.0,
            "battery_max_power_kw": 2.5,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "threshold_power": 0.05,
            "standby_power_kw": 0.0,
        },
        {
            "id": "big",
            "label": "10 kWh Speicher",
            "battery_capacity_kwh": 10.0,
            "battery_max_power_kw": 5.0,
            "battery_efficiency": 0.95,
            "battery_min_soc": 15.0,
            "battery_max_soc": 95.0,
            "threshold_power": 0.08,
            "standby_power_kw": 0.1,
            "battery_wear": {
                "enabled": True,
                "replacement_cost_euro": 2000.0,
                "expected_cycles": 5000.0,
                "cycle_cost_fraction": 0.4,
            },
        },
    ]
    template = new_battery_template(
        batteries, source_id="big", live_battery_id="live_bat"
    )
    assert template["label"] == "10 kWh Speicher copy"
    assert template["battery_capacity_kwh"] == 10.0
    assert template["battery_max_charge_power_kw"] == 5.0
    assert template["battery_max_discharge_power_kw"] == 5.0
    assert template["battery_efficiency"] == 0.95
    assert template["threshold_power"] == 0.08
    assert template["standby_power_kw"] == 0.1
    assert template["battery_wear"]["enabled"] is True
    assert "id" not in template


def test_new_battery_template_label_collision_gets_suffix():
    from ui.planning_battery_form import new_battery_template

    batteries = [
        {
            "id": "a",
            "label": "5 kWh Speicher",
            "battery_capacity_kwh": 5.0,
            "battery_max_power_kw": 2.5,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "threshold_power": 0.05,
        },
        {
            "id": "b",
            "label": "5 kWh Speicher copy",
            "battery_capacity_kwh": 6.0,
            "battery_max_power_kw": 2.5,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "threshold_power": 0.05,
        },
    ]
    template = new_battery_template(batteries, source_id="a", live_battery_id="")
    assert template["label"] == "5 kWh Speicher copy 2"


def test_new_battery_template_unknown_source_falls_back_to_live():
    from ui.planning_battery_form import new_battery_template

    batteries = [
        {
            "id": "live_bat",
            "label": "Live Speicher",
            "battery_capacity_kwh": 7.0,
            "battery_max_power_kw": 3.0,
            "battery_efficiency": 0.96,
            "battery_min_soc": 12.0,
            "battery_max_soc": 98.0,
            "threshold_power": 0.06,
        }
    ]
    template = new_battery_template(
        batteries, source_id="missing", live_battery_id="live_bat"
    )
    assert template["label"] == "Live Speicher copy"
    assert template["battery_capacity_kwh"] == 7.0


def test_new_battery_template_without_source_returns_empty():
    from ui.planning_battery_form import new_battery_template

    assert new_battery_template([], source_id="x", live_battery_id="y") == {}
    batteries = [
        {
            "id": "a",
            "label": "A",
            "battery_capacity_kwh": 5.0,
            "battery_max_power_kw": 2.5,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "threshold_power": 0.05,
        }
    ]
    assert new_battery_template(batteries, source_id="", live_battery_id="") == {}


def test_new_battery_template_deepcopies_wear():
    from ui.planning_battery_form import new_battery_template

    batteries = [
        {
            "id": "a",
            "label": "Speicher",
            "battery_capacity_kwh": 5.0,
            "battery_max_power_kw": 2.5,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "threshold_power": 0.05,
            "battery_wear": {"enabled": True, "expected_cycles": 6000.0},
        }
    ]
    template = new_battery_template(batteries, source_id="a", live_battery_id="")
    template["battery_wear"]["expected_cycles"] = 1.0
    assert batteries[0]["battery_wear"]["expected_cycles"] == 6000.0


def test_new_battery_template_from_powerstation_coerces_house_powers():
    """Regression: PS charge-only must not crash Hausbatterie new-draft seed."""
    from house_config.entity_resolution import split_battery_max_power_kw
    from ui.planning_battery_form import new_battery_template

    batteries = [
        {
            "id": "ps1",
            "label": "Powerstation",
            "type": "powerstation",
            "backing": "virtual",
            "battery_capacity_kwh": 2.0,
            "battery_max_charge_power_kw": 5.0,
            "battery_max_discharge_power_kw": 0.0,
            "battery_efficiency": 0.95,
            "battery_min_soc": 0.0,
            "battery_max_soc": 100.0,
            "threshold_power": 0.05,
            "control": "limits_only",
        }
    ]
    template = new_battery_template(batteries, source_id="ps1", live_battery_id="")
    assert "type" not in template
    assert template["battery_max_charge_power_kw"] == 5.0
    assert template["battery_max_discharge_power_kw"] == 5.0
    # Seed path calls split without type — must accept house draft.
    charge, discharge = split_battery_max_power_kw(template, battery_id="template")
    assert charge == 5.0
    assert discharge == 5.0


def test_upsert_thermal_profile_roundtrip(tmp_path, monkeypatch):
    from tests.fixtures.open_meteo_mock import install_open_meteo_climate_mock

    install_open_meteo_climate_mock(monkeypatch)
    path = tmp_path / "house_profiles.json"
    save_inline_house(
        str(path),
        {
            "profiles": [
                {
                    "id": "home",
                    "label": "EFH Test",
                    "annual_kwh": 9123.0,
                    "latitude": 47.8,
                    "longitude": 12.1,
                    "default_pv_tilt": 28.0,
                    "default_pv_azimuth": -10.0,
                    "netznutzung": {"area_id": "user_no_grid_fee"},
                    "consumers": [
                        {
                            "id": "heat",
                            "label": "Haus Wärme",
                            "type": "thermal_annual",
                            "nominal_power_kw": 6.0,
                            "living_area_m2": 165.0,
                            "building_class": 2,
                            "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"}, "heating_surface_w_per_m2": 70.0,
                            "persons": 3,
                            "hwb_kwh_m2": 58.0,
                            "solar_thermal_area_m2": 8.0,
                        }
                    ],
                }
            ]
        },
    )
    doc = load_house_profiles_document(str(path))
    profile = doc["profiles"]["home"]
    assert profile["annual_kwh"] == 9123.0
    assert profile["latitude"] == pytest.approx(47.8)
    assert profile["longitude"] == pytest.approx(12.1)
    thermal = profile["consumers"][0]["thermal"]
    assert thermal["living_area_m2"] == 165.0
    assert thermal["building_class"] == 2
    assert thermal["hwb_kwh_m2"] == 58.0
    assert thermal["heat_source"] == {"type": "heat_pump", "heat_pump_type": "erde"}
    assert thermal["latitude"] == pytest.approx(47.8)


def test_upsert_two_consumers_roundtrip(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    # The EV's new wallbox is saved to components.json; no config.json to reload here.
    monkeypatch.setattr(config, "reinit_config", lambda: None)
    path = config_dir / "house_profiles.json"
    upsert_house_profile(
        {
            "id": "home",
            "label": "Test",
            # Σ consumers ≈ 14.5 MWh (EV dominates); must stay below annual_kwh
            # since over-allocation now fails loud on save.
            "annual_kwh": 20000.0,
            "netznutzung": {"area_id": "user_no_grid_fee"},
            "consumers": [
                {
                    "id": "pool",
                    "label": "Pool",
                    "type": "generic",
                    "nominal_power_kw": 2.0,
                    "annual_kwh": 1200.0,
                },
                {
                    "id": "ev",
                    "label": "E-Auto",
                    "type": "ev",
                    # Form shape (data model 6): pair limits as current + wallbox voltage.
                    "phases": 1,
                    "min_current_a": 6.0,
                    "max_current_a": 16.0,
                    "wallbox_voltage_v": 230.0,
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
                },
            ],
        }
    )
    doc = load_house_profiles_document(str(path))
    consumers = doc["profiles"]["home"]["consumers"]
    assert len(consumers) == 2
    assert {consumer["id"] for consumer in consumers} == {"pool", "ev"}
    ev = next(c for c in consumers if c["id"] == "ev")
    assert ev["wallbox_assignment"] == {"mode": "fixed", "wallbox_id": "ev"}
    assert ev["nominal_power_kw"] == pytest.approx(3.68)
    assert ev["min_power_kw"] == pytest.approx(1.38)
    components = json.loads((config_dir / "components.json").read_text(encoding="utf-8"))
    (wallbox,) = components["wallboxes"]
    assert wallbox["id"] == "ev" and wallbox["voltage_v"] == 230.0
    assert wallbox["ehal_bindings"] == {"evcs.ev.set_evcs_max_current": ""}


def test_schedule_defaults_preserves_zero_start_shift_h():
    defaults = _schedule_defaults(
        {
            "runs_per_week": 7,
            "duration_h": 2.0,
            "start_hour": 18,
            "start_shift_h": 0.0,
        }
    )
    assert defaults["start_shift_h"] == 0.0


_NN = {"area_id": "user_no_grid_fee"}


def _write_house_profile_delete_tree(
    config_dir,
    *,
    live_house_id: str,
    extra_house_id: str = "extra",
    extra_scenario_house_id: str | None = None,
) -> None:
    live_settings = default_live_settings()
    live_settings["house_profile_id"] = live_house_id
    extra_settings = default_live_settings()
    extra_settings["house_profile_id"] = extra_scenario_house_id or extra_house_id
    config_dir.joinpath("config.json").write_text(
        json.dumps(minimal_config_payload()),
        encoding="utf-8",
    )
    config_dir.joinpath("backtesting_scenarios.json").write_text(
        json.dumps(
            {
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": live_settings,
                    },
                    {
                        "id": "ohne_pv",
                        "label": "Ohne PV",
                        "settings": extra_settings,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    config_dir.joinpath("house_profiles.json").write_text(
        json.dumps(
            {
                "profiles": [
                    {"id": live_house_id, "label": "Home", "annual_kwh": 4000.0, "netznutzung": _NN},
                    {"id": extra_house_id, "label": "Extra", "annual_kwh": 3000.0, "netznutzung": _NN},
                ]
            }
        ),
        encoding="utf-8",
    )


def test_delete_house_profile_removes_unreferenced(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    monkeypatch.setattr(
        "ui.house_config_io.config.get_live_scenario_id",
        lambda: "live",
    )
    _write_house_profile_delete_tree(
        config_dir,
        live_house_id="home",
        extra_scenario_house_id="home",
    )

    delete_house_profile("extra")

    doc = load_house_profiles_document(str(config_dir / "house_profiles.json"))
    assert set(doc["profiles"]) == {"home"}


def test_delete_house_profile_rejects_live(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    monkeypatch.setattr(
        "ui.house_config_io.config.get_live_scenario_id",
        lambda: "live",
    )
    _write_house_profile_delete_tree(config_dir, live_house_id="home")

    with pytest.raises(ValueError, match="Ist-Szenario"):
        delete_house_profile("home")


def test_delete_house_profile_rejects_scenario_ref(tmp_path, monkeypatch):
    config_dir = _bind_paths(tmp_path, monkeypatch)
    monkeypatch.setattr("ui.house_config_io.config.reinit_config", lambda **kwargs: None)
    monkeypatch.setattr(
        "ui.house_config_io.config.get_live_scenario_id",
        lambda: "live",
    )
    _write_house_profile_delete_tree(
        config_dir,
        live_house_id="home",
        extra_scenario_house_id="extra",
    )

    with pytest.raises(ValueError, match="Szenarien"):
        delete_house_profile("extra")


def test_profile_select_fallback_after_delete():
    assert _profile_select_fallback_after_delete(["home", "extra"], "extra") == "home"
    assert _profile_select_fallback_after_delete(["home"], "home") == _NEW_PROFILE_OPTION
