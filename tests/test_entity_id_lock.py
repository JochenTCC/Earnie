"""Deferred id lock from Bezeichnung (batteries + PV + consumers)."""
from __future__ import annotations

import json

import pytest

from ehal.ess_fields import ess_field
from ehal.flex_fields import flex_field
from house_config.entity_id_lock import (
    FORCE_ID_FROM_LABEL_KEY,
    is_id_locked,
    resolve_id_on_save,
    rewrite_consumer_bindings_slug,
    rewrite_ess_bindings_slug,
)
from ui.house_config_entities_io import upsert_battery, upsert_pv_system
from ui.house_config_profile_save import _resolve_consumer_ids

_WR_MAIN = {
    "id": "wr_main",
    "label": "Haupt-Wechselrichter",
    "type": "hybrid",
    "ac_connection": "grid_tied",
    "control": "full",
    "efficiency": 0.97,
}


def test_resolve_new_unlocked_then_locks_on_label_change():
    taken: set[str] = set()
    eid, locked, provisional = resolve_id_on_save(
        label="15 kWh Speicher copy",
        stable_id="",
        existing=None,
        taken=taken,
        provisional_from_ui="15 kWh Speicher copy",
    )
    assert eid == "15_kwh_speicher_copy"
    assert locked is False
    assert provisional == "15 kWh Speicher copy"

    eid2, locked2, provisional2 = resolve_id_on_save(
        label="Garage West",
        stable_id=eid,
        existing={
            "id": eid,
            "id_locked": False,
            "id_provisional_label": provisional,
        },
        taken={eid},
    )
    assert eid2 == "garage_west"
    assert locked2 is True
    assert provisional2 == ""


def test_resolve_legacy_missing_flag_stays_locked():
    eid, locked, _ = resolve_id_on_save(
        label="Nice Name",
        stable_id="15_kwh_speicher_copy_3",
        existing={"id": "15_kwh_speicher_copy_3", "label": "Nice Name"},
        taken={"15_kwh_speicher_copy_3"},
    )
    assert eid == "15_kwh_speicher_copy_3"
    assert locked is True


def test_force_from_label_renames_locked():
    eid, locked, _ = resolve_id_on_save(
        label="Garage West",
        stable_id="15_kwh_speicher_copy_3",
        existing={"id": "15_kwh_speicher_copy_3", "id_locked": True},
        taken={"15_kwh_speicher_copy_3"},
        force_from_label=True,
    )
    assert eid == "garage_west"
    assert locked is True


def test_rewrite_ess_bindings_slug():
    old = "ugly_copy_3"
    new = "garage"
    bindings = {
        ess_field(old, "sens_ess_soc"): "sensor.soc",
        ess_field(old, "set_ess_mode"): "number.mode",
        "unrelated": "x",
    }
    out = rewrite_ess_bindings_slug(bindings, old_id=old, new_id=new)
    assert out[ess_field(new, "sens_ess_soc")] == "sensor.soc"
    assert out[ess_field(new, "set_ess_mode")] == "number.mode"
    assert out["unrelated"] == "x"
    assert ess_field(old, "sens_ess_soc") not in out


def test_rewrite_ess_bindings_slug_keeps_empty_activation_flags():
    """Loxone activation flags are keys with an empty address; a rename keeps them."""
    old = "ugly_copy_3"
    new = "garage"
    bindings = {
        ess_field(old, "sens_ess_soc"): "Merker1",
        ess_field(old, "sens_ess_power"): "",
    }
    out = rewrite_ess_bindings_slug(bindings, old_id=old, new_id=new)
    assert out == {
        ess_field(new, "sens_ess_soc"): "Merker1",
        ess_field(new, "sens_ess_power"): "",
    }


def test_rewrite_consumer_bindings_slug():
    old = "waschmaschine_copy"
    new = "waschmaschine"
    bindings = {
        flex_field(old, "sens_power_act"): "Merker1",
        f"consumer.{old}.set_enable": "",
        f"ev.{old}.sens_evcs_soc_act": "SoC",
        "unrelated": "x",
    }
    out = rewrite_consumer_bindings_slug(
        bindings, old_id=old, new_id=new, consumer_type="generic"
    )
    assert out[f"consumer.{new}.sens_power_act"] == "Merker1"
    assert out[f"consumer.{new}.set_enable"] == ""
    assert out[f"ev.{new}.sens_evcs_soc_act"] == "SoC"
    assert out["unrelated"] == "x"
    assert flex_field(old, "sens_power_act") not in out
    assert flex_field(new, "sens_power_act") not in out


@pytest.fixture
def components_env(tmp_path, monkeypatch):
    """Minimal config tree for upsert_* via EARNIE_* path overrides."""
    from house_config.components_store import save_components_document

    cfg = tmp_path / "config"
    cfg.mkdir()
    components = cfg / "components.json"
    scenarios = cfg / "backtesting_scenarios.json"
    config_json = cfg / "config.json"
    save_components_document(
        str(components),
        {"inverters": [_WR_MAIN], "batteries": [], "pv_systems": []},
    )
    scenarios.write_text(
        json.dumps(
            {
                "earnie_data_model": 4,
                "scenarios": [
                    {
                        "id": "live",
                        "label": "Live",
                        "settings": {"battery_ids": [], "pv_system_ids": []},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    config_json.write_text(
        json.dumps(
            {
                "live_scenario_id": "live",
                "system": {"global_timeout": 10, "loop_timeout": 900},
                "planning_horizon": {"mode": "sunrise_window"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(cfg))
    monkeypatch.setenv("EARNIE_COMPONENTS_PATH", str(components))
    monkeypatch.setenv("EARNIE_BACKTESTING_SCENARIOS_PATH", str(scenarios))
    monkeypatch.setenv("EARNIE_OFFLINE", "1")
    monkeypatch.delenv("EARNIE_SHADOW", raising=False)
    monkeypatch.delenv("EARNIE_ENV_PATH", raising=False)

    import config as cfg_mod

    monkeypatch.setattr(cfg_mod, "reinit_config", lambda: None)
    return {"components": components, "scenarios": scenarios}


def test_upsert_battery_locks_after_bezeichnung_change(components_env):
    from house_config.components_store import load_components_document
    from ui import house_config_io as io

    components = components_env["components"]
    first = upsert_battery(
        {
            "label": "15 kWh Speicher copy",
            "id_provisional_label": "15 kWh Speicher copy",
            "battery_capacity_kwh": 15.0,
            "battery_max_charge_power_kw": 5.0,
            "battery_max_discharge_power_kw": 5.0,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "inverter_id": "wr_main",
            "regulates_on": "grid",
            "battery_wear": {"enabled": False},
            "ehal_bindings": {
                ess_field("15_kwh_speicher_copy", "sens_ess_soc"): "SoC",
            },
        },
        stable_id="",
    )
    assert first == "15_kwh_speicher_copy"
    doc = load_components_document(str(components))
    bat = doc["batteries"][0]
    assert bat["id_locked"] is False
    assert bat["id_provisional_label"] == "15 kWh Speicher copy"

    scen = io.load_backtesting_scenarios_raw()
    scen["scenarios"][0]["settings"]["battery_ids"] = [first]
    io.save_backtesting_scenarios(scen)

    second = upsert_battery(
        {
            "label": "Garage West",
            "battery_capacity_kwh": 15.0,
            "battery_max_charge_power_kw": 5.0,
            "battery_max_discharge_power_kw": 5.0,
            "battery_efficiency": 0.97,
            "battery_min_soc": 10.0,
            "battery_max_soc": 100.0,
            "inverter_id": "wr_main",
            "regulates_on": "grid",
            "battery_wear": {"enabled": False},
        },
        stable_id=first,
    )
    assert second == "garage_west"
    doc = load_components_document(str(components))
    bat = doc["batteries"][0]
    assert bat["id"] == "garage_west"
    assert bat["id_locked"] is True
    assert "id_provisional_label" not in bat
    assert bat["ehal_bindings"][ess_field("garage_west", "sens_ess_soc")] == "SoC"
    scen = io.load_backtesting_scenarios_raw()
    assert scen["scenarios"][0]["settings"]["battery_ids"] == ["garage_west"]


def test_upsert_pv_locks_after_bezeichnung_change(components_env):
    from house_config.components_store import load_components_document
    from ui import house_config_io as io

    components = components_env["components"]
    first = upsert_pv_system(
        {
            "label": "Dach Süd copy",
            "id_provisional_label": "Dach Süd copy",
            "kwp": 10.0,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 18.0,
            "pv_azimuth": 0.0,
            "inverter_id": "wr_main",
        },
        stable_id="",
    )
    assert first == "dach_sued_copy"

    scen = io.load_backtesting_scenarios_raw()
    scen["scenarios"][0]["settings"]["pv_system_ids"] = [first]
    io.save_backtesting_scenarios(scen)

    second = upsert_pv_system(
        {
            "label": "Carport Ost",
            "kwp": 10.0,
            "dc_loss_fraction": 0.1,
            "pv_tilt": 18.0,
            "pv_azimuth": -90.0,
            "inverter_id": "wr_main",
        },
        stable_id=first,
    )
    assert second == "carport_ost"
    doc = load_components_document(str(components))
    pv = doc["pv_systems"][0]
    assert pv["id"] == "carport_ost"
    assert pv["id_locked"] is True
    assert "id_provisional_label" not in pv
    scen = io.load_backtesting_scenarios_raw()
    assert scen["scenarios"][0]["settings"]["pv_system_ids"] == ["carport_ost"]


@pytest.fixture
def profiles_env(tmp_path, monkeypatch):
    """Minimal config tree for house-profile consumer lock via upsert."""
    from house_config.components_store import save_components_document
    from house_config.profiles_store import save_house_profiles_document

    cfg = tmp_path / "config"
    cfg.mkdir()
    profiles = cfg / "house_profiles.json"
    components = cfg / "components.json"
    save_house_profiles_document(str(profiles), {"profiles": []})
    save_components_document(
        str(components), {"inverters": [], "batteries": [], "pv_systems": []}
    )
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(cfg))
    monkeypatch.setenv("EARNIE_HOUSE_PROFILES_PATH", str(profiles))
    monkeypatch.setenv("EARNIE_COMPONENTS_PATH", str(components))
    monkeypatch.setenv("EARNIE_OFFLINE", "1")
    monkeypatch.delenv("EARNIE_SHADOW", raising=False)
    monkeypatch.delenv("EARNIE_ENV_PATH", raising=False)
    return {"profiles": profiles}


def _generic_consumer_edit(
    label: str,
    *,
    provisional: str = "",
    bindings: dict | None = None,
    force: bool = False,
) -> dict:
    item: dict = {
        "label": label,
        "type": "generic",
        "nominal_power_kw": 2.0,
        "schedule": {"runs_per_week": 0},
    }
    if provisional:
        item["id_provisional_label"] = provisional
    if bindings is not None:
        item["ehal_bindings"] = dict(bindings)
    if force:
        item[FORCE_ID_FROM_LABEL_KEY] = True
    return item


def test_resolve_consumer_locks_after_bezeichnung_change(profiles_env):
    from house_config.profiles_store import load_house_profiles_document
    from ui.house_config_io import upsert_house_profile

    seed = "Waschmaschine copy"
    first_edit = _generic_consumer_edit(
        seed,
        provisional=seed,
        bindings={flex_field("waschmaschine_copy", "sens_power_act"): "P"},
    )
    first = _resolve_consumer_ids([{}], [first_edit])
    assert first[0]["id"] == "waschmaschine_copy"
    assert first[0]["id_locked"] is False
    assert first[0]["id_provisional_label"] == seed

    upsert_house_profile(
        {
            "id": "home",
            "label": "Home",
            "annual_kwh": 5000.0,
            "latitude": 47.4,
            "longitude": 9.7,
            "netznutzung": {"area_id": "user_no_grid_fee"},
            "consumers": first,
        }
    )
    doc = load_house_profiles_document(str(profiles_env["profiles"]))
    cons = doc["profiles"]["home"]["consumers"][0]
    assert cons["id_locked"] is False
    assert cons["id_provisional_label"] == seed

    second_edit = _generic_consumer_edit("Waschküche")
    second = _resolve_consumer_ids(first, [second_edit])
    assert second[0]["id"] == "waschkueche"
    assert second[0]["id_locked"] is True
    assert "id_provisional_label" not in second[0]
    assert second[0]["ehal_bindings"]["consumer.waschkueche.sens_power_act"] == "P"

    upsert_house_profile(
        {
            "id": "home",
            "label": "Home",
            "annual_kwh": 5000.0,
            "latitude": 47.4,
            "longitude": 9.7,
            "netznutzung": {"area_id": "user_no_grid_fee"},
            "consumers": second,
        }
    )
    doc = load_house_profiles_document(str(profiles_env["profiles"]))
    cons = doc["profiles"]["home"]["consumers"][0]
    assert cons["id"] == "waschkueche"
    assert cons["id_locked"] is True
    assert "id_provisional_label" not in cons


def test_resolve_consumer_legacy_missing_flag_stays_locked():
    existing = [{"id": "ugly_copy_3", "label": "Nice Name", "type": "generic"}]
    edited = [_generic_consumer_edit("Waschküche")]
    resolved = _resolve_consumer_ids(existing, edited)
    assert resolved[0]["id"] == "ugly_copy_3"
    assert is_id_locked(resolved[0])
    assert "id_locked" not in resolved[0]


def test_resolve_consumer_force_from_label_renames_locked():
    existing = [
        {
            "id": "ugly_copy_3",
            "label": "Nice Name",
            "type": "generic",
            "id_locked": True,
            "ehal_bindings": {
                flex_field("ugly_copy_3", "sens_power_act"): "P",
            },
        }
    ]
    edited = [_generic_consumer_edit("Waschküche", force=True)]
    resolved = _resolve_consumer_ids(existing, edited)
    assert resolved[0]["id"] == "waschkueche"
    assert resolved[0]["id_locked"] is True
    assert (
        resolved[0]["ehal_bindings"]["consumer.waschkueche.sens_power_act"] == "P"
    )
