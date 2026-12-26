"""Characterization tests (complexity wave 1, group B): pin today's migration behaviour.

Covers the branches of the config-migration functions that are split for the cognitive
complexity gate (internal doc ``complexity-gate-15`` § 3.4) and that the existing tests
leave uncovered. Inputs → current output; no behaviour is asserted beyond what the code
did before the split.
"""
from __future__ import annotations

import pytest

from house_config import ehal_bindings as eb
from house_config import inverter as inv
from house_config import migrate_consumer_flex_bindings as mcf
from house_config import migrate_pool_filter as mpf
from house_config.planning_flex_bridge import POOL_FILTER_ID


# --- ehal_bindings._strip_consumer_marker_nests ---------------------------------


def test_strip_marker_nests_thermal_loxone_only_drops_whole_thermal():
    consumer = {"thermal_control": {"loxone": {"actual_temp_name": "T"}}}
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {}


def test_strip_marker_nests_thermal_keeps_other_keys():
    consumer = {"thermal_control": {"loxone": {}, "mode": "x"}}
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {"thermal_control": {"mode": "x"}}


def test_strip_marker_nests_inputs_partial_and_full():
    consumer = {"loxone_inputs": {"power_name": "P", "other": "O"}}
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {"loxone_inputs": {"other": "O"}}
    consumer = {"loxone_inputs": {"power_name": "P"}}
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {}
    consumer = {"loxone_inputs": {"other": "O"}}
    assert eb._strip_consumer_marker_nests(consumer) is False
    assert consumer == {"loxone_inputs": {"other": "O"}}


def test_strip_marker_nests_outputs_schedules_and_target_hours():
    consumer = {
        "loxone_outputs": {},
        "charging_schedule": {"loxone": {}, "a": 1},
        "filter_schedule": {"loxone": {}},
        "loxone_target_hours_name": "",
        "keep": 1,
    }
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {
        "charging_schedule": {"a": 1},
        "filter_schedule": {},
        "keep": 1,
    }


def test_strip_marker_nests_nothing_to_do():
    consumer = {
        "thermal_control": {"mode": "x"},
        "loxone_outputs": "not a dict",
        "charging_schedule": {"a": 1},
        "filter_schedule": "x",
        "swimspa_filter_bindings": {},
    }
    before = dict(consumer)
    assert eb._strip_consumer_marker_nests(consumer) is False
    assert consumer == before


def test_strip_marker_nests_swimspa_ehal_with_extra_keys():
    consumer = {
        "swimspa_filter_bindings": {
            "ehal_bindings": {"get_filter_remaining_hours": "H"},
            "loxone_target_hours_name": "X",
        }
    }
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {
        "swimspa_filter_bindings": {
            "ehal_bindings": {"get_filter_remaining_hours": "H"}
        }
    }


def test_strip_marker_nests_swimspa_only_ehal_unchanged():
    consumer = {"swimspa_filter_bindings": {"ehal_bindings": {"a": "b"}}}
    assert eb._strip_consumer_marker_nests(consumer) is False


def test_strip_marker_nests_swimspa_legacy_keys_mapped():
    consumer = {"swimspa_filter_bindings": {"loxone_target_hours_name": "H"}}
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {
        "swimspa_filter_bindings": {
            "ehal_bindings": {"get_filter_remaining_hours": "H"}
        }
    }
    consumer = {"swimspa_filter_bindings": {"junk": "x"}}
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {"swimspa_filter_bindings": {}}
    # empty ehal + legacy key → mapped branch
    consumer = {"swimspa_filter_bindings": {"ehal_bindings": {}, "junk": 1}}
    assert eb._strip_consumer_marker_nests(consumer) is True
    assert consumer == {"swimspa_filter_bindings": {}}


def test_strip_legacy_marker_nests_walks_profiles():
    house = {
        "profiles": {
            "a": {"consumers": [{"loxone_outputs": {}}, "x"]},
            "b": {"consumers": "nope"},
        }
    }
    out = eb.strip_legacy_marker_nests(house)
    assert out == {"profiles": {"a": {"consumers": [{}, "x"]}, "b": {"consumers": "nope"}}}
    assert house["profiles"]["a"]["consumers"][0] == {"loxone_outputs": {}}
    assert eb.strip_legacy_marker_nests(None) == {}


# --- ehal_bindings._promote_ambient_to_plant ------------------------------------


def test_promote_ambient_plant_already_set():
    plant = {"sens_temperature_outside": "P"}
    house = {"profiles": [{"consumers": [{"ehal_bindings": {"sens_temperature_outside": "C"}}]}]}
    assert eb._promote_ambient_to_plant(house, plant) is False
    assert plant == {"sens_temperature_outside": "P"}


def test_promote_ambient_from_consumer_bindings_first():
    plant: dict[str, str] = {"sens_temperature_outside": " "}
    house = {
        "profiles": [
            {"consumers": "x"},
            {
                "consumers": [
                    "skip",
                    {"ehal_bindings": {"sens_temperature_outside": ""}},
                    {"thermal_control": "x"},
                    {"thermal_control": {"loxone": "x"}},
                    {"thermal_control": {"loxone": {"ambient_temp_name": ""}}},
                    {"ehal_bindings": {"sens_temperature_outside": " C1 "}},
                    {"thermal_control": {"loxone": {"ambient_temp_name": "L"}}},
                ]
            },
        ]
    }
    assert eb._promote_ambient_to_plant(house, plant) is True
    assert plant == {"sens_temperature_outside": "C1"}


def test_promote_ambient_from_thermal_loxone():
    plant: dict[str, str] = {}
    house = {
        "profiles": {
            "p": {
                "consumers": [
                    {
                        "ehal_bindings": {},
                        "thermal_control": {"loxone": {"ambient_temp_name": " L "}},
                    }
                ]
            }
        }
    }
    assert eb._promote_ambient_to_plant(house, plant) is True
    assert plant == {"sens_temperature_outside": "L"}


def test_promote_ambient_none_found():
    plant: dict[str, str] = {}
    assert eb._promote_ambient_to_plant({"profiles": [{"consumers": [{}]}]}, plant) is False
    assert plant == {}


# --- ehal_bindings._migrate_consumer_io -----------------------------------------


def test_migrate_consumer_io_without_id():
    bindings: dict[str, str] = {}
    consumer = {
        "loxone_inputs": {"power_name": "P", "alternate_binary_power_name": "A"},
        "loxone_outputs": {"enable_name": "E", "set_evcs_mode": "M"},
    }
    eb._migrate_consumer_io(consumer, bindings)
    assert bindings == {
        "flex.power_name": "P",
        "flex.alternate_binary_power_name": "A",
        "flex.enable_name": "E",
        "set_evcs_mode": "M",
    }


def test_migrate_consumer_io_with_id_generic_and_pool_filter():
    from ehal.flex_fields import (
        KIND_SENS_CONSUMER_ACTIVE,
        KIND_SENS_POWER_ACT,
        KIND_SET_ENABLE,
        consumer_storage_field,
    )

    bindings: dict[str, str] = {}
    consumer = {
        "id": "dw",
        "type": "generic",
        "loxone_inputs": {"power_name": "P", "alternate_binary_power_name": "A"},
        "loxone_outputs": {"enable_name": "E"},
    }
    eb._migrate_consumer_io(consumer, bindings)
    assert bindings == {
        consumer_storage_field("dw", "generic", KIND_SENS_POWER_ACT): "P",
        "flex.alternate_binary_power_name": "A",
        consumer_storage_field("dw", "generic", KIND_SENS_CONSUMER_ACTIVE): "A",
        consumer_storage_field("dw", "generic", KIND_SET_ENABLE): "E",
    }
    bindings = {}
    consumer = {
        "id": "pool_filter",
        "type": "pool_filter",
        "loxone_inputs": {"alternate_binary_power_name": "A"},
    }
    eb._migrate_consumer_io(consumer, bindings)
    assert bindings == {"flex.alternate_binary_power_name": "A"}


@pytest.mark.parametrize(
    ("outputs", "expected"),
    [
        ({"power_setpoint_name": "S1", "set_evcs_max_current": "S2"}, "S1"),
        ({"set_evcs_max_current": "S2", "set_evcs_current": "S3"}, "S2"),
        ({"set_evcs_current": "S3"}, "S3"),
    ],
)
def test_migrate_consumer_io_ev_setpoint_order(outputs, expected):
    bindings: dict[str, str] = {}
    eb._migrate_consumer_io({"type": "ev", "loxone_outputs": outputs}, bindings)
    assert bindings == {"set_evcs_max_current": expected}


def test_migrate_consumer_io_non_dict_nests():
    bindings: dict[str, str] = {}
    eb._migrate_consumer_io({"id": "x", "loxone_inputs": "a", "loxone_outputs": "b"}, bindings)
    assert bindings == {}


# --- ehal_bindings._migrate_house_bindings_in_memory / ensure_migrated / needs_ --


def test_migrate_house_bindings_in_memory_all_steps():
    house = {
        "plant": {"ehal_bindings": {"a": " x "}, "event_triggers": [1]},
        "profiles": [
            {
                "consumers": [
                    {
                        "ehal_bindings": {
                            "sens_temperature_outside": "AMB",
                            "sens_energy_export": "EX",
                        },
                        "event_triggers": [],
                        "loxone_target_hours_name": "H",
                    }
                ]
            }
        ],
    }
    assert eb._migrate_house_bindings_in_memory(house, strip_legacy=True) is True
    assert house["plant"] == {"ehal_bindings": {"a": "x", "sens_temperature_outside": "AMB"}}
    assert house["profiles"][0]["consumers"] == [{"ehal_bindings": {}}]


def test_migrate_house_bindings_in_memory_no_plant_no_change():
    house = {"profiles": [{"consumers": [{"loxone_target_hours_name": "H"}]}]}
    assert eb._migrate_house_bindings_in_memory(house, strip_legacy=False) is False
    assert "plant" not in house
    assert eb._migrate_house_bindings_in_memory(house, strip_legacy=True) is True
    assert house == {"profiles": [{"consumers": [{}]}]}


def test_migrate_house_bindings_in_memory_consumers_none_in_strip():
    house = {"plant": "x", "profiles": [{"consumers": None}]}
    assert eb._migrate_house_bindings_in_memory(house, strip_legacy=True) is False
    assert house == {"plant": "x", "profiles": [{"consumers": None}]}


def test_ensure_migrated_rejects_loxone_blocks():
    with pytest.raises(ValueError, match="loxone_blocks is no longer migrated"):
        eb.ensure_migrated({}, {"loxone_blocks": {"x": "y"}})


def test_ensure_migrated_ha_entities_no_strip(monkeypatch):
    import house_config.ha_ehal_bindings as hab

    calls = []

    def fake_migrate(house, ents):
        calls.append(("migrate", dict(ents)))
        return {"migrated": True}, True

    def fake_strip(config):
        calls.append(("strip",))
        return {"stripped": True}, True

    monkeypatch.setattr(hab, "migrate_ha_entities_to_house", fake_migrate)
    monkeypatch.setattr(hab, "strip_ha_entities_from_config", fake_strip)
    cfg = {"ehal": {"ha": {"entities": {"a": "b"}}}}
    house, config, changed = eb.ensure_migrated({}, cfg, strip_legacy=False)
    assert (house, config, changed) == ({"migrated": True}, cfg, True)
    assert calls == [("migrate", {"a": "b"})]
    calls.clear()
    house, config, changed = eb.ensure_migrated(
        {}, cfg, strip_legacy=True, migrate_secrets=False
    )
    assert (house, config, changed) == ({"migrated": True}, {"stripped": True}, True)
    assert calls == [("migrate", {"a": "b"}), ("strip",)]


def test_ensure_migrated_ha_entities_unchanged(monkeypatch):
    import house_config.ha_ehal_bindings as hab

    monkeypatch.setattr(hab, "migrate_ha_entities_to_house", lambda h, e: (h, False))
    monkeypatch.setattr(hab, "strip_ha_entities_from_config", lambda c: (c, False))
    cfg = {"ehal": {"ha": {"entities": {"a": "b"}}}}
    _house, config, changed = eb.ensure_migrated(
        {}, cfg, strip_legacy=True, migrate_secrets=False
    )
    assert changed is False
    assert config == cfg


def test_ensure_migrated_secrets_flag(monkeypatch):
    import runtime_store.ha_secrets_migrate as hsm

    seen = []

    def fake(config):
        seen.append(dict(config))
        return {"secret": "moved"}, True

    monkeypatch.setattr(hsm, "migrate_ha_secrets_to_dotenv", fake)
    house, config, changed = eb.ensure_migrated(None, None)
    assert (house, config, changed) == ({}, {"secret": "moved"}, True)
    assert seen == [{}]
    seen.clear()
    _h, config, changed = eb.ensure_migrated(None, {"k": 1}, migrate_secrets=False)
    assert (config, changed, seen) == ({"k": 1}, False, [])


@pytest.mark.parametrize(
    ("house", "config", "expected"),
    [
        (None, None, False),
        ({}, {"loxone_blocks": {"a": "b"}}, True),
        ({}, {"loxone_blocks": {}}, False),
        ({}, {"ehal": {"ha": {"entities": {"x": "y"}}}}, True),
        ({}, {"ehal": {"ha": {"entities": {}}}}, False),
        ({}, {"ehal": "x"}, False),
        ({"profiles": [{"consumers": "x"}, {"consumers": [1, {}]}]}, None, False),
        ({"profiles": {"p": {"consumers": [{"thermal_control": {"loxone": {}}}]}}}, None, True),
        ({"profiles": [{"consumers": [{"thermal_control": {"loxone": "x"}}]}]}, None, False),
        ({"profiles": [{"consumers": [{"loxone_inputs": {"power_name": ""}}]}]}, None, True),
        ({"profiles": [{"consumers": [{"loxone_inputs": {"foo": "x"}}]}]}, None, False),
        ({"profiles": [{"consumers": [{"loxone_outputs": {}}]}]}, None, True),
        ({"profiles": [{"consumers": [{"charging_schedule": {"loxone": {}}}]}]}, None, True),
        ({"profiles": [{"consumers": [{"filter_schedule": {"loxone": {}}}]}]}, None, True),
        ({"profiles": [{"consumers": [{"loxone_target_hours_name": "H"}]}]}, None, True),
        ({"profiles": [{"consumers": [{"loxone_target_hours_name": ""}]}]}, None, False),
        ({"profiles": [{"consumers": [{"swimspa_filter_bindings": {"x": 1}}]}]}, None, True),
        (
            {"profiles": [{"consumers": [{"swimspa_filter_bindings": {"ehal_bindings": {}}}]}]},
            None,
            False,
        ),
    ],
)
def test_needs_ehal_bindings_migration(house, config, expected):
    assert eb.needs_ehal_bindings_migration(house, config) is expected


# --- inverter -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("doc", "expected"),
    [
        ("x", False),
        ({}, False),
        ({"batteries": [{"kind": "x"}]}, True),
        ({"batteries": ["x", {"id": "b"}]}, True),
        ({"batteries": [], "pv_systems": []}, False),
        ({"batteries": "x", "pv_systems": "y"}, False),
        ({"pv_systems": [{}]}, True),
        ({"pv_systems": [{}], "inverters": []}, True),
        ({"pv_systems": [{"inverter_id": " "}], "inverters": []}, True),
        ({"pv_systems": [{"inverter_id": "i"}, "x"], "inverters": []}, False),
        ({"batteries": [{"inverter_id": "i"}], "inverters": []}, False),
        ({"batteries": [{"inverter_id": ""}], "inverters": []}, True),
        (
            {"batteries": [{"type": "powerstation"}], "inverters": []},
            False,
        ),
        (
            {"batteries": [{"inverter_id": "i"}], "pv_systems": [{}], "inverters": []},
            True,
        ),
    ],
)
def test_needs_inverter_migration(doc, expected):
    assert inv.needs_inverter_migration(doc) is expected


def _inv(**kw):
    base = {"id": "i1", "efficiency": 0.95}
    base.update(kw)
    return base


def test_normalize_inverter_minimal():
    assert inv.normalize_inverter(_inv(), 0) == {
        "id": "i1",
        "label": "i1",
        "type": "hybrid",
        "ac_connection": "grid_tied",
        "control": "full",
        "efficiency": 0.95,
        "ehal_bindings": {},
    }


def test_normalize_inverter_full():
    out = inv.normalize_inverter(
        _inv(
            label=" ",
            type="PV_String",
            ac_connection="Island",
            control="read_only",
            ehal_bindings={"a": " x ", "": "drop", None: "drop2", "b": None},
            max_ac_power_kw="5",
            max_pv_input_kw=None,
            max_ac_charge_kw="",
            owned_by=" bat ",
            id_locked=0,
            id_provisional_label=" Prov ",
        ),
        3,
    )
    assert out == {
        "id": "i1",
        "label": "i1",
        "type": "pv_string",
        "ac_connection": "island",
        "control": "read_only",
        "efficiency": 0.95,
        "ehal_bindings": {"a": "x", "b": "None"},
        "max_ac_power_kw": 5.0,
        "owned_by": "bat",
        "id_locked": False,
        "id_provisional_label": "Prov",
    }
    assert list(out) == [
        "id",
        "label",
        "type",
        "ac_connection",
        "control",
        "efficiency",
        "ehal_bindings",
        "max_ac_power_kw",
        "owned_by",
        "id_locked",
        "id_provisional_label",
    ]


def test_normalize_inverter_provisional_needs_unlocked():
    out = inv.normalize_inverter(_inv(id_provisional_label="P"), 0)
    assert "id_provisional_label" not in out
    out = inv.normalize_inverter(_inv(id_locked=True, id_provisional_label="P"), 0)
    assert out["id_locked"] is True and "id_provisional_label" not in out


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("x", r"inverters\[2\] muss ein Objekt sein"),
        ({"id": " "}, r"inverters\[2\]: id fehlt"),
        (_inv(type="x"), "type muss"),
        (_inv(ac_connection="x"), "ac_connection muss"),
        (_inv(control="x"), "control ungültig"),
        (_inv(ehal_bindings=[]), "ehal_bindings muss ein Objekt sein"),
        ({"id": "i1"}, "efficiency .η_inv. fehlt"),
        (_inv(efficiency="x"), "efficiency ungültig"),
        (_inv(efficiency=1.5), r"efficiency muss in \(0, 1\]"),
        (_inv(max_ac_power_kw="x"), "max_ac_power_kw ungültig"),
        (_inv(max_pv_input_kw=0), "max_pv_input_kw muss > 0"),
    ],
)
def test_normalize_inverter_errors(raw, message):
    with pytest.raises(ValueError, match=message):
        inv.normalize_inverter(raw, 2)


# --- migrate_consumer_flex_bindings.rekey_consumer_flex_bindings ---------------


def test_rekey_no_bindings():
    assert mcf.rekey_consumer_flex_bindings({"id": "x"}) == ({}, [])


def test_rekey_without_id_conflict():
    consumer = {"ehal_bindings": {"flex.dw.sens_power_act": "P", "other": None}}
    out, conflicts = mcf.rekey_consumer_flex_bindings(consumer)
    assert out == {"flex.dw.sens_power_act": "P", "other": ""}
    assert len(conflicts) == 1
    assert "Verbraucher ohne id" in conflicts[0]
    assert "'flex.dw.sens_power_act'" in conflicts[0]


def test_rekey_moves_and_conflicts():
    from ehal.qualified_ids import parse_qualified_id, qualified_consumer_id

    key = "flex.dw.sens_power_act"
    parsed = parse_qualified_id(key)
    assert parsed is not None and parsed.is_legacy_flex
    target = qualified_consumer_id("dw", "generic", parsed.kind)
    # plain move, key order: non-flex first, then moved targets
    consumer = {"id": "dw", "type": "generic", "ehal_bindings": {key: " A ", "z": 1}}
    assert mcf.rekey_consumer_flex_bindings(consumer) == ({"z": "1", target: "A"}, [])
    # target exists empty → filled
    consumer = {"id": "dw", "type": "generic", "ehal_bindings": {target: "", key: "A"}}
    assert mcf.rekey_consumer_flex_bindings(consumer) == ({target: "A"}, [])
    # target exists equal → kept
    consumer = {"id": "dw", "type": "generic", "ehal_bindings": {target: "A", key: "A"}}
    assert mcf.rekey_consumer_flex_bindings(consumer) == ({target: "A"}, [])
    # target set, flex empty → kept
    consumer = {"id": "dw", "type": "generic", "ehal_bindings": {target: "B", key: ""}}
    assert mcf.rekey_consumer_flex_bindings(consumer) == ({target: "B"}, [])
    # conflict with label fallback
    consumer = {"id": "dw", "type": "generic", "ehal_bindings": {target: "B", key: "A"}}
    out, conflicts = mcf.rekey_consumer_flex_bindings(consumer)
    assert out == {target: "B", key: "A"}
    assert conflicts == [
        f"Verbraucher 'dw' (dw): Konflikt zwischen '{key}'='A' und '{target}'='B'. "
        "Bitte eines der Bindings bereinigen und Migration erneut starten."
    ]


# --- migrate_pool_filter --------------------------------------------------------


def test_needs_pool_filter_migration_cases():
    assert mpf.needs_pool_filter_migration(None) is False
    assert mpf.needs_pool_filter_migration({"profiles": [{"consumers": "x"}]}) is False
    assert (
        mpf.needs_pool_filter_migration(
            {"profiles": [{"consumers": ["x", {"swimspa_filter_bindings": {"a": 1}}]}]}
        )
        is True
    )
    assert (
        mpf.needs_pool_filter_migration(
            {"profiles": [{"consumers": [{"swimspa_filter_bindings": {}}]}]}
        )
        is False
    )
    assert (
        mpf.needs_pool_filter_migration(
            {"profiles": [{"consumers": [{"id": POOL_FILTER_ID}]}]}
        )
        is True
    )
    assert (
        mpf.needs_pool_filter_migration(
            {
                "profiles": [
                    {
                        "consumers": [
                            {
                                "id": POOL_FILTER_ID,
                                "daily_target_source": "loxone_remaining_hours",
                            }
                        ]
                    }
                ]
            }
        )
        is True
    )
    complete = {
        "id": POOL_FILTER_ID,
        "daily_target_source": "loxone_remaining_hours",
        "filter_schedule": {},
    }
    assert mpf.needs_pool_filter_migration({"profiles": [{"consumers": [complete]}]}) is False
    thermal_with_hours = {
        "type": "thermal_rc",
        "ehal_bindings": {"get_filter_remaining_hours": "H"},
    }
    assert (
        mpf.needs_pool_filter_migration({"profiles": [{"consumers": [thermal_with_hours]}]})
        is True
    )
    thermal_plain = {"type": "thermal_rc"}
    assert mpf.needs_pool_filter_migration({"profiles": [{"consumers": [thermal_plain]}]}) is False
    assert (
        mpf.needs_pool_filter_migration(
            {"profiles": [{"consumers": [thermal_with_hours, complete]}]}
        )
        is False
    )
    assert mpf.needs_pool_filter_migration({}, {"rules": [{"scope": " swimspa_filter "}]}) is True
    assert mpf.needs_pool_filter_migration({}, {"rules": ["x", {"scope": "pool_filter"}]}) is False
    assert mpf.needs_pool_filter_migration({}, {"rules": "x"}) is False


def test_promote_pool_filter_in_profile_no_consumers():
    profile = {"consumers": "x"}
    assert mpf.promote_pool_filter_in_profile(profile) == (False, [])
    assert profile == {"consumers": "x"}


def test_promote_pool_filter_in_profile_creates_from_nest():
    profile = {
        "id": "p1",
        "consumers": [
            "drop",
            {
                "id": "spa",
                "type": "thermal_rc",
                "swimspa_filter_bindings": {"loxone_target_hours_name": "H"},
                "ehal_bindings": {"get_filter_remaining_hours": "H2", "x": "y"},
            },
        ],
    }
    changed, warnings = mpf.promote_pool_filter_in_profile(profile)
    assert changed is True
    assert warnings == []
    consumers = profile["consumers"]
    assert consumers[0] == {"id": "spa", "type": "thermal_rc", "ehal_bindings": {"x": "y"}}
    pool = consumers[1]
    assert pool["id"] == POOL_FILTER_ID
    assert pool["ehal_bindings"] == {"get_filter_remaining_hours": "H"}
    assert pool["filter_schedule"] == {
        "enabled": True,
        "config_fallback": {"native_start_hour": 10, "native_duration_hours": 4.0},
    }


def test_promote_pool_filter_in_profile_merges_into_existing():
    pool = {
        "id": POOL_FILTER_ID,
        "ehal_bindings": {"get_filter_remaining_hours": " ", "keep": "k"},
        "daily_target_source": "loxone_remaining_hours",
        "filter_schedule": {"enabled": False, "config_fallback": {}},
        "signal_type": "binary",
        "min_on_quarterhours": 2,
        "nominal_power_kw": 0.2,
    }
    thermal = {
        "type": "thermal_rc",
        "ehal_bindings": {"get_filter_remaining_hours": "H"},
    }
    profile = {"label": "L", "consumers": [thermal, pool]}
    changed, warnings = mpf.promote_pool_filter_in_profile(profile)
    assert (changed, warnings) == (True, [])
    assert pool["ehal_bindings"] == {"get_filter_remaining_hours": "H", "keep": "k"}
    assert thermal == {"type": "thermal_rc"}
    # second run: nothing left
    assert mpf.promote_pool_filter_in_profile(profile) == (False, [])


def test_promote_pool_filter_in_profile_existing_no_change_when_nest_already_set():
    pool = {
        "id": POOL_FILTER_ID,
        "ehal_bindings": {"get_filter_remaining_hours": "X"},
        "daily_target_source": "loxone_remaining_hours",
        "filter_schedule": {"enabled": True, "config_fallback": {}},
        "signal_type": "binary",
        "min_on_quarterhours": 2,
        "nominal_power_kw": 0.2,
    }
    other = {"type": "generic", "ehal_bindings": {"get_filter_remaining_hours": "H"}}
    profile = {"consumers": [other, pool]}
    assert mpf.promote_pool_filter_in_profile(profile) == (False, [])
    assert other == {"type": "generic", "ehal_bindings": {"get_filter_remaining_hours": "H"}}


def test_promote_pool_filter_in_profile_warns_without_pool():
    profile = {"label": "Haus", "consumers": [{"type": "thermal_rc"}]}
    changed, warnings = mpf.promote_pool_filter_in_profile(profile)
    assert changed is False
    assert warnings == [
        "Profile 'Haus': MILP thermal_rc without pool_filter — "
        "filter optimization disabled until pool_filter is added."
    ]
    profile = {"consumers": [{"type": "thermal_rc", "use_profile_csv": True, "profile_csv": "a.csv"}]}
    assert mpf.promote_pool_filter_in_profile(profile) == (False, [])


def test_strip_nests_cases():
    consumers = [
        "x",
        {"swimspa_filter_bindings": None},
        {"type": "generic", "ehal_bindings": {"get_filter_remaining_hours": "H"}},
        {"type": "thermal_rc", "ehal_bindings": {"get_filter_remaining_hours": "H"}},
        {"type": "thermal_rc", "ehal_bindings": {"get_filter_remaining_hours": "H", "a": "b"}},
        {"type": "thermal_rc", "ehal_bindings": "x"},
    ]
    assert mpf._strip_nests(consumers) is True
    assert consumers == [
        "x",
        {},
        {"type": "generic", "ehal_bindings": {"get_filter_remaining_hours": "H"}},
        {"type": "thermal_rc"},
        {"type": "thermal_rc", "ehal_bindings": {"a": "b"}},
        {"type": "thermal_rc", "ehal_bindings": "x"},
    ]
    assert mpf._strip_nests(consumers) is False
