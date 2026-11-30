"""Binding P5a — required-signal kinds and activation."""
from __future__ import annotations

import pytest

from ehal.ess_fields import ess_field
from ehal.inverter_fields import inv_field
from ehal.pv_fields import pv_field
from ehal.required_signals import (
    activate_required_keys,
    missing_required_keys,
    required_binding_keys,
    required_kinds_for_battery,
    required_kinds_for_inverter,
    required_kinds_for_pv_system,
)
from house_config.required_signal_activation import (
    activate_battery_required,
    activate_inverter_required,
    activate_plant_required,
    activate_pv_system_required,
    activate_required_in_components,
    pack_missing_required,
)
from runtime_store.migration.steps.required_signal_activation import (
    STEP_ID,
    apply,
    detect,
)


def test_battery_control_levels():
    assert required_kinds_for_battery("read_only", backend="loxone") == ("sens_ess_soc",)
    assert "set_ess_charge_power_limit" in required_kinds_for_battery("limits_only", backend="loxone")
    assert "set_ess_active_power" not in required_kinds_for_battery("limits_only", backend="loxone")
    assert "set_ess_active_power" in required_kinds_for_battery("full", backend="loxone")


def test_battery_keys_entity_scoped():
    keys = required_binding_keys(
        component_kind="battery", entity_id="house", control="full", backend="loxone"
    )
    assert ess_field("house", "sens_ess_soc") in keys
    assert ess_field("house", "set_ess_active_power") in keys


def test_activate_preserves_existing_values():
    bindings = {ess_field("house", "sens_ess_soc"): "Merker_SoC"}
    keys = required_binding_keys(
        component_kind="battery", entity_id="house", control="read_only", backend="loxone"
    )
    out = activate_required_keys(bindings, keys)
    assert out[ess_field("house", "sens_ess_soc")] == "Merker_SoC"


def test_activate_battery_required_adds_empty_keys():
    bat = activate_battery_required({"id": "house", "control": "full"}, backend="loxone")
    assert bat["ehal_bindings"][ess_field("house", "sens_ess_soc")] == ""
    assert bat["ehal_bindings"][ess_field("house", "set_ess_active_power")] == ""


def test_activate_plant_required_no_plant_pv():
    plant = activate_plant_required(
        {"ehal_bindings": {"sens_pv_production_active": "Old_PV"}}
    )
    assert plant["ehal_bindings"]["sens_grid_power_active"] == ""
    assert "sens_pv_production_active" not in plant["ehal_bindings"]


def test_pv_system_has_no_required_kinds():
    assert required_kinds_for_pv_system() == ()
    keys = required_binding_keys(component_kind="pv_system", entity_id="dach")
    assert keys == ()


def test_inverter_requires_pv_when_attached():
    assert "sens_inv_power_pv" in required_kinds_for_inverter(
        "read_only", has_attached_pv=True
    )
    assert "sens_inv_power_pv" not in required_kinds_for_inverter(
        "read_only", has_attached_pv=False
    )
    with_pv = activate_inverter_required(
        {"id": "wr", "control": "read_only"},
        pv_systems=[{"id": "p1", "inverter_id": "wr"}],
    )
    assert inv_field("wr", "sens_inv_power_pv") in with_pv["ehal_bindings"]
    without = activate_inverter_required(
        {"id": "wr", "control": "read_only"},
        pv_systems=[],
    )
    assert inv_field("wr", "sens_inv_power_pv") not in without.get("ehal_bindings", {})


def test_empty_pv_production_kept_on_activate():
    # Empty key = push-only activation (see test_pv_push_key_activation.py).
    key = pv_field("dach", "sens_pv_production_active")
    pv = activate_pv_system_required(
        {"id": "dach", "ehal_bindings": {key: "", "other": "x"}}
    )
    assert pv["ehal_bindings"] == {key: "", "other": "x"}
    kept = activate_pv_system_required(
        {"id": "dach", "ehal_bindings": {key: "Merker_PV"}}
    )
    assert kept["ehal_bindings"][key] == "Merker_PV"


def test_pack_missing_inv_pv_when_attached():
    house = {"plant": {"ehal_bindings": {"sens_grid_power_active": ""}}, "profiles": {}}
    components = {
        "batteries": [],
        "inverters": [{"id": "wr", "control": "read_only", "ehal_bindings": {}}],
        "pv_systems": [{"id": "p1", "inverter_id": "wr", "ehal_bindings": {}}],
    }
    assert pack_missing_required(house, components, backend="loxone") is True
    updated = activate_required_in_components(components, backend="loxone")
    assert inv_field("wr", "sens_inv_power_pv") in updated["inverters"][0]["ehal_bindings"]
    assert pack_missing_required(house, updated, backend="loxone") is False


def test_pack_missing_and_migration_step():
    house = {"plant": {"ehal_bindings": {}}, "profiles": {}}
    components = {
        "batteries": [{"id": "house", "control": "read_only", "ehal_bindings": {}}]
    }
    assert pack_missing_required(house, components, backend="loxone") is True
    assert detect(
        {"house_profiles.json": house, "components.json": components}
    ) is True
    result = apply(
        {"house_profiles.json": house, "components.json": components},
        {},
    )
    assert STEP_ID.startswith("dm4.")
    assert "house_profiles.json" in result.changed_files
    assert not missing_required_keys(
        result.docs["components.json"]["batteries"][0]["ehal_bindings"],
        required_binding_keys(
            component_kind="battery", entity_id="house", control="read_only", backend="loxone"
        ),
    )
    assert pack_missing_required(
        result.docs["house_profiles.json"],
        result.docs["components.json"], backend="loxone",
    ) is False


def _grid_tied_pack(*, ac_connection: str = "grid_tied") -> tuple[dict, dict]:
    house = {"plant": {"ehal_bindings": {"sens_grid_power_active": ""}}, "profiles": {}}
    components = {
        "batteries": [
            {
                "id": "house",
                "control": "read_only",
                "inverter_id": "wr",
                "ehal_bindings": {ess_field("house", "sens_ess_soc"): ""},
            }
        ],
        "inverters": [
            {"id": "wr", "control": "read_only", "ac_connection": ac_connection,
             "ehal_bindings": {}}
        ],
        "pv_systems": [],
    }
    return house, components


def test_grid_tied_house_battery_requires_ess_power():
    # HA testbed F14: plant sens_ess_power is derived from ess.<id>.sens_ess_power.
    assert "sens_ess_power" not in required_kinds_for_battery("read_only", backend="loxone")
    assert "sens_ess_power" in required_kinds_for_battery(
        "read_only", grid_tied_house=True, backend="loxone"
    )
    keys = required_binding_keys(
        component_kind="battery",
        entity_id="house",
        control="full",
        grid_tied_house=True, backend="loxone",
    )
    assert ess_field("house", "sens_ess_power") in keys


def test_grid_tied_battery_ids_follow_inverter_topology():
    from ehal.required_signals import grid_tied_house_battery_ids

    _, tied = _grid_tied_pack()
    _, island = _grid_tied_pack(ac_connection="island")
    assert grid_tied_house_battery_ids(tied["batteries"], tied["inverters"]) == {"house"}
    assert grid_tied_house_battery_ids(island["batteries"], island["inverters"]) == frozenset()


def test_pack_missing_ess_power_and_migration_activates_it():
    house, components = _grid_tied_pack()
    assert pack_missing_required(house, components, backend="loxone") is True
    assert detect({"house_profiles.json": house, "components.json": components}) is True
    result = apply({"house_profiles.json": house, "components.json": components}, {})
    bindings = result.docs["components.json"]["batteries"][0]["ehal_bindings"]
    assert ess_field("house", "sens_ess_power") in bindings
    assert pack_missing_required(
        result.docs["house_profiles.json"], result.docs["components.json"], backend="loxone"
    ) is False


def test_island_battery_does_not_require_ess_power():
    house, components = _grid_tied_pack(ac_connection="island")
    components["batteries"][0]["ehal_bindings"] = activate_battery_required(
        components["batteries"][0], backend="loxone"
    )["ehal_bindings"]
    assert pack_missing_required(house, components, backend="loxone") is False


def test_inverter_change_refreshes_battery_requirement():
    from house_config.required_signal_activation import activate_batteries_required

    _, components = _grid_tied_pack()
    out = activate_batteries_required(components["batteries"], components["inverters"], backend="loxone")
    assert ess_field("house", "sens_ess_power") in out[0]["ehal_bindings"]


# --- G6: set_ess_mode required on Loxone with control: full (decision 2026-11-21) ---


def test_loxone_full_battery_requires_ess_mode():
    # Loxone Virtual Inputs are sticky: Automatik is set_ess_mode = 0, so the
    # mode must be part of the required mapping, not only documented as "Pflicht".
    assert "set_ess_mode" in required_kinds_for_battery("full", backend="loxone")
    keys = required_binding_keys(
        component_kind="battery", entity_id="house", control="full", backend="loxone"
    )
    assert ess_field("house", "set_ess_mode") in keys


def test_ess_mode_not_required_off_loxone_or_below_full():
    for backend in ("ha", "openems"):
        assert "set_ess_mode" not in required_kinds_for_battery("full", backend=backend)
    for control in ("read_only", "limits_only"):
        assert "set_ess_mode" not in required_kinds_for_battery(control, backend="loxone")


def test_battery_required_keys_need_a_backend():
    with pytest.raises(ValueError, match="backend"):
        required_binding_keys(component_kind="battery", entity_id="house", control="full")
    with pytest.raises(ValueError, match="backend"):
        required_kinds_for_battery("full", backend="")


def test_activate_loxone_full_battery_preactivates_ess_mode():
    bat = activate_battery_required({"id": "house", "control": "full"}, backend="loxone")
    assert bat["ehal_bindings"][ess_field("house", "set_ess_mode")] == ""
    ha = activate_battery_required({"id": "house", "control": "full"}, backend="ha")
    assert ess_field("house", "set_ess_mode") not in ha["ehal_bindings"]


def _full_battery_pack(backend: str | None) -> dict:
    keys = (
        "sens_ess_soc",
        "sens_ess_power",
        "set_ess_charge_power_limit",
        "set_ess_discharge_power_limit",
        "set_ess_active_power",
    )
    config: dict = {"ehal": {"backend": backend}} if backend is not None else {}
    return {
        "config.json": config,
        "house_profiles.json": {
            "plant": {"ehal_bindings": {"sens_grid_power_active": ""}},
            "profiles": {},
        },
        "components.json": {
            "batteries": [
                {
                    "id": "house",
                    "control": "full",
                    "ehal_bindings": {ess_field("house", k): "" for k in keys},
                }
            ],
            "inverters": [],
            "pv_systems": [],
        },
    }


def test_migration_activates_ess_mode_on_existing_loxone_pack():
    # A pack that passed dm4 before the decision lacks the mode → migration adds it.
    docs = _full_battery_pack("loxone")
    assert detect(docs) is True
    result = apply(docs, {})
    bindings = result.docs["components.json"]["batteries"][0]["ehal_bindings"]
    assert bindings[ess_field("house", "set_ess_mode")] == ""
    assert detect(result.docs) is False
    # Empty ehal.backend means Loxone (``normalize_backend``).
    assert detect(_full_battery_pack(None)) is True


@pytest.mark.parametrize("backend", ["ha", "openems"])
def test_migration_leaves_ha_and_openems_packs_alone(backend):
    import copy

    docs = _full_battery_pack(backend)
    before = copy.deepcopy(docs["components.json"])
    assert detect(docs) is False
    result = apply(docs, {})
    after = result.docs["components.json"]
    after.pop("earnie_data_model", None)  # apply stamps the model; bindings stay
    assert after == before
    bindings = after["batteries"][0]["ehal_bindings"]
    assert ess_field("house", "set_ess_mode") not in bindings
