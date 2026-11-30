"""Per-PV-system push key ``pv.{id}.sens_pv_production_active`` stays activated.

Bug 2026-11-29: the optional signal toggle writes the key with an empty value (Loxone /
HA push-only activation), but saving a PV system and both dm4 migration steps stripped
empty ``pv.*`` keys again, so the pushed per-plane values were never read.
"""
from __future__ import annotations

from ehal.inverter_fields import inv_field
from ehal.pv_fields import pv_field
from ehal.signal_catalog import set_binding_activation
from house_config.required_signal_activation import (
    activate_pv_system_required,
    activate_required_in_components,
    pack_missing_required,
)
from integrations.pv_attribution import collect_scoped_pv_live_from_bindings
from runtime_store.migration.steps import required_signal_activation as step_required
from runtime_store.migration.steps import retire_plant_pv_binding as step_retire

PV_WEST = pv_field("roof_west", "sens_pv_production_active")
PV_EAST = pv_field("roof_east", "sens_pv_production_active")
INV_PV = inv_field("inv_a", "sens_inv_power_pv")


def _house() -> dict:
    return {"plant": {"ehal_bindings": {"sens_grid_power_active": ""}}, "profiles": {}}


def _components(pv_bindings: dict | None = None) -> dict:
    return {
        "batteries": [],
        "inverters": [
            {
                "id": "inv_a",
                "ac_connection": "grid_tied",
                "control": "read_only",
                "ehal_bindings": {INV_PV: ""},
            }
        ],
        "pv_systems": [
            {
                "id": "roof_west",
                "inverter_id": "inv_a",
                "ehal_bindings": dict(pv_bindings or {}),
            },
            {"id": "roof_east", "inverter_id": "inv_a"},
        ],
    }


def test_toggle_on_creates_empty_push_key():
    _, components = set_binding_activation(
        _house(),
        _components(),
        component_kind="pv_system",
        entity_id="roof_west",
        binding_key=PV_WEST,
        activated=True,
    )
    assert components["pv_systems"][0]["ehal_bindings"] == {PV_WEST: ""}


def test_save_pv_system_keeps_empty_push_key():
    pv = activate_pv_system_required(
        {"id": "roof_west", "ehal_bindings": {PV_WEST: "", "other": "x"}}
    )
    assert pv["ehal_bindings"] == {PV_WEST: "", "other": "x"}


def test_empty_push_key_is_not_a_migration_leftover():
    house = _house()
    components = _components({PV_WEST: ""})
    docs = {"house_profiles.json": house, "components.json": components}
    assert pack_missing_required(house, components, backend="loxone") is False
    assert step_required.detect(docs) is False
    assert step_retire.detect(docs) is False


def test_activation_in_components_keeps_empty_push_key():
    updated = activate_required_in_components(_components({PV_WEST: ""}), backend="loxone")
    assert updated["pv_systems"][0]["ehal_bindings"] == {PV_WEST: ""}


def test_retire_apply_keeps_empty_push_key():
    house = {"plant": {"ehal_bindings": {"sens_pv_production_active": "Merker_PV"}}}
    components = _components({PV_WEST: ""})
    components["inverters"][0]["ehal_bindings"] = {}
    result = step_retire.apply(
        {"house_profiles.json": house, "components.json": components}, {}
    )
    assert not result.blockers
    pv = result.docs["components.json"]["pv_systems"][0]
    assert pv["ehal_bindings"] == {PV_WEST: ""}


def test_activated_push_key_is_read_live():
    components = activate_required_in_components(_components({PV_WEST: ""}), backend="loxone")
    pushed = {INV_PV: 1343.0, PV_WEST: 1343.0, PV_EAST: 0.0}
    scoped = collect_scoped_pv_live_from_bindings(components, read_value=pushed.get)
    # roof_east has no activation key → not read, even though a value is pushed.
    assert scoped == {INV_PV: 1343.0, PV_WEST: 1343.0}
