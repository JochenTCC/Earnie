"""Characterization tests (complexity wave 2, group B1): pin today's behaviour.

Covers the branches of the functions split for the cognitive complexity gate
(internal doc ``complexity-gate-15`` § 3.4) in ``house_config`` (baseload, battery_normalize,
consumption_csv, entity_resolution, ha_ehal_bindings, heating_systems). Inputs → current
output; no behaviour is asserted beyond what the code did before the split.
"""
from __future__ import annotations

import shutil

import pytest

from house_config import baseload as bl
from house_config import consumption_csv as cc
from house_config import entity_resolution as er
from house_config import ha_ehal_bindings as hb
from house_config import heating_systems as hs
from house_config.battery_normalize import split_battery_max_power_kw


# --- baseload.consumer_annual_kwh --------------------------------------------------------


def test_annual_kwh_profile_csv_stored_value_wins():
    consumer = {"profile_csv": "x.csv", "use_profile_csv": True, "annual_kwh": 123.0}
    assert bl.consumer_annual_kwh(consumer) == 123.0


def test_annual_kwh_profile_csv_estimates_from_file(monkeypatch):
    seen = []
    monkeypatch.setattr(cc, "estimate_annual_kwh_from_profile_csv", lambda p: seen.append(p) or 42.5)
    consumer = {"profile_csv": " x.csv ", "use_profile_csv": True, "annual_kwh": 0, "type": "ev"}
    assert bl.consumer_annual_kwh(consumer) == 42.5
    assert seen == ["x.csv"]


def test_annual_kwh_csv_flag_off_falls_to_type():
    consumer = {"profile_csv": "x.csv", "use_profile_csv": False, "annual_kwh": "7"}
    assert bl.consumer_annual_kwh(consumer) == 7.0


def test_annual_kwh_ev(monkeypatch):
    from house_config import ev_profile

    monkeypatch.setattr(ev_profile, "estimate_ev_annual_kwh", lambda c: 1500.0)
    assert bl.consumer_annual_kwh({"type": "ev"}) == 1500.0


def test_annual_kwh_thermal_annual_without_location(monkeypatch):
    from data import heating_need

    monkeypatch.setattr(hs, "consumer_input_power_kw", lambda c: 3.3)
    monkeypatch.setattr(heating_need, "heating_params_from_thermal", lambda t: {"t": dict(t)})
    monkeypatch.setattr(heating_need, "estimate_annual_kwh", lambda **kw: kw)
    consumer = {"type": "thermal_annual", "thermal": {"a": 1}}
    assert bl.consumer_annual_kwh(consumer) == {"t": {"a": 1, "nominal_power_kw": 3.3}}
    consumer = {"type": "thermal_annual", "nominal_power_kw": 9.0, "latitude": 1.0}
    out = bl.consumer_annual_kwh(consumer)
    assert out["t"]["nominal_power_kw"] == 9.0


def test_annual_kwh_thermal_annual_with_location(monkeypatch):
    from optimizer import thermal_parameters as tp

    class _P:
        annual_electric_kwh = 2222.0

    monkeypatch.setattr(hs, "consumer_input_power_kw", lambda c: 3.3)
    monkeypatch.setattr(bl, "_require_config_ready_for_climate", lambda c: None)
    seen = []
    monkeypatch.setattr(tp, "house_thermal_parameters", lambda t: seen.append(t) or _P())
    consumer = {"type": "thermal_annual", "thermal": {"latitude": 1.0, "longitude": 2.0}}
    assert bl.consumer_annual_kwh(consumer) == 2222.0
    assert seen == [{"latitude": 1.0, "longitude": 2.0, "nominal_power_kw": 3.3}]


def test_annual_kwh_generic(monkeypatch):
    from house_config import generic_schedule

    monkeypatch.setattr(generic_schedule, "generic_annual_kwh", lambda c: 77.0)
    assert bl.consumer_annual_kwh({"type": "generic"}) == 77.0


def test_annual_kwh_thermal_rc(monkeypatch):
    from optimizer import thermal_parameters as tp

    class _P:
        annual_electric_kwh = 3333.0

    monkeypatch.setattr(bl, "_require_config_ready_for_climate", lambda c: None)
    monkeypatch.setattr(tp, "thermal_rc_parameters", lambda c: _P())
    rc = {"type": "thermal_rc", "thermal_rc": {"latitude": 1, "longitude": 2}}
    assert bl.consumer_annual_kwh(rc) == 3333.0
    rc_flat = {"type": "thermal_rc", "latitude": 1, "longitude": 2}
    assert bl.consumer_annual_kwh(rc_flat) == 3333.0
    assert bl.consumer_annual_kwh({"type": "thermal_rc", "annual_kwh": None}) == 0.0
    assert bl.consumer_annual_kwh({"type": "thermal_rc", "latitude": 1, "annual_kwh": 5}) == 5.0


def test_annual_kwh_default_type():
    assert bl.consumer_annual_kwh({"type": "other", "annual_kwh": "12.5"}) == 12.5
    assert bl.consumer_annual_kwh({}) == 0.0


def test_annual_kwh_thermal_rc_climate_guard_raises(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "config", None)
    with pytest.raises(RuntimeError, match="Jahresverbrauch von Verbraucher 'rc'"):
        bl.consumer_annual_kwh({"type": "thermal_rc", "id": "rc", "latitude": 1, "longitude": 2})


# --- battery_normalize.split_battery_max_power_kw ----------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"battery_max_power_kw": 5}, (5.0, 5.0)),
        ({"battery_max_charge_power_kw": 3}, (3.0, 3.0)),
        ({"battery_max_discharge_power_kw": "4"}, (4.0, 4.0)),
        ({"battery_max_charge_power_kw": 3, "battery_max_discharge_power_kw": 4}, (3.0, 4.0)),
        ({"battery_max_charge_power_kw": 0, "battery_max_discharge_power_kw": 0}, (0.0, 0.0)),
        (
            {"battery_max_charge_power_kw": 2, "battery_max_discharge_power_kw": 0, "type": "powerstation"},
            (2.0, 0.0),
        ),
        (
            {"battery_max_charge_power_kw": 2, "battery_max_discharge_power_kw": 0, "type": " PowerStation "},
            (2.0, 0.0),
        ),
        ({"battery_max_charge_power_kw": 2, "battery_max_power_kw": 9}, (2.0, 2.0)),
    ],
)
def test_split_battery_power_ok(raw, expected):
    out = split_battery_max_power_kw(raw, battery_id="b", index=1)
    assert out == expected
    assert all(type(v) is float for v in out)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"battery_max_power_kw": "x"}, r"batteries\[1\] \('b'\): battery_max_power_kw ungültig\.$"),
        (
            {"battery_max_power_kw": "x", "battery_max_charge_power_kw": "y"},
            r"battery_max_power_kw ungültig",
        ),
        ({"battery_max_charge_power_kw": "y"}, r"\('b'\): battery_max_charge/discharge_power_kw ungültig\.$"),
        ({"battery_max_discharge_power_kw": []}, r"battery_max_charge/discharge_power_kw ungültig"),
        ({}, r"\(oder legacy battery_max_power_kw\) fehlt\.$"),
        ({"battery_max_charge_power_kw": -1}, r"muss >= 0 sein\.$"),
        ({"battery_max_discharge_power_kw": -1, "battery_max_charge_power_kw": 1}, r"muss >= 0 sein"),
        (
            {"battery_max_charge_power_kw": 2, "battery_max_discharge_power_kw": 0},
            r"müssen beide 0 oder beide > 0 sein\.$",
        ),
        (
            {"battery_max_charge_power_kw": 0, "battery_max_discharge_power_kw": 1, "type": "house"},
            r"müssen beide 0 oder beide > 0 sein",
        ),
    ],
)
def test_split_battery_power_errors(raw, message):
    with pytest.raises(ValueError, match=message):
        split_battery_max_power_kw(raw, battery_id="b", index=1)


def test_split_battery_power_nan_passes_through():
    out = split_battery_max_power_kw({"battery_max_power_kw": "nan"})
    assert out[0] != out[0] and out[1] != out[1]


# --- consumption_csv.replace_files_together ---------------------------------------------


def _pair(tmp_path, name, new, old=None):
    staging = tmp_path / f"{name}.staging"
    staging.write_text(new, encoding="utf-8")
    target = tmp_path / f"{name}.csv"
    if old is not None:
        target.write_text(old, encoding="utf-8")
    return staging, target


def test_replace_together_success_removes_backups(tmp_path):
    pairs = [_pair(tmp_path, "a", "A2", "A1"), _pair(tmp_path, "b", "B2")]
    cc.replace_files_together(pairs)
    assert (tmp_path / "a.csv").read_text(encoding="utf-8") == "A2"
    assert (tmp_path / "b.csv").read_text(encoding="utf-8") == "B2"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "b.csv"]


def test_replace_together_backup_failure(tmp_path, monkeypatch):
    pairs = [_pair(tmp_path, "a", "A2", "A1"), _pair(tmp_path, "b", "B2", "B1")]
    real_copy = shutil.copy2

    def fake_copy(src, dst, *a, **k):
        if str(src).endswith("b.csv"):
            raise OSError(13, "denied", str(src))
        return real_copy(src, dst, *a, **k)

    monkeypatch.setattr(cc.shutil, "copy2", fake_copy)
    with pytest.raises(OSError, match=r"^Sicherung von 'b.csv' fehlgeschlagen \(denied\)\.$"):
        cc.replace_files_together(pairs)
    assert (tmp_path / "a.csv").read_text(encoding="utf-8") == "A1"
    assert not (tmp_path / "a.upload-bak.csv").exists()


def test_replace_together_replace_failure_rolls_back(tmp_path, monkeypatch):
    pairs = [_pair(tmp_path, "a", "A2", "A1"), _pair(tmp_path, "n", "N2"), _pair(tmp_path, "b", "B2", "B1")]
    real_replace = cc.os.replace

    def fake_replace(src, dst):
        if str(dst).endswith("b.csv"):
            raise OSError(13, "locked")
        return real_replace(src, dst)

    monkeypatch.setattr(cc.os, "replace", fake_replace)
    with pytest.raises(OSError) as info:
        cc.replace_files_together(pairs)
    assert type(info.value) is OSError
    assert str(info.value) == (
        "'b.csv' konnte nicht ersetzt werden (locked). Ist die Datei in einem anderen Programm geöffnet?"
    )
    assert (tmp_path / "a.csv").read_text(encoding="utf-8") == "A1"
    assert not (tmp_path / "n.csv").exists()
    assert (tmp_path / "b.csv").read_text(encoding="utf-8") == "B1"
    assert not list(tmp_path.glob("*.upload-bak.csv"))


def _partial_failure(tmp_path, monkeypatch, pairs, fail_restore):
    real_replace = cc.os.replace
    real_copy = shutil.copy2

    def fake_replace(src, dst):
        if str(dst).endswith("z.csv"):
            raise OSError(13, "locked")
        return real_replace(src, dst)

    def fake_copy(src, dst, *a, **k):
        if str(src).endswith(".upload-bak.csv") and any(str(dst).endswith(n) for n in fail_restore):
            raise OSError(5, "io")
        return real_copy(src, dst, *a, **k)

    def fake_unlink(self, *a, **k):
        if any(str(self).endswith(n) for n in fail_restore):
            raise OSError(5, "io")
        return real_unlink(self, *a, **k)

    real_unlink = type(tmp_path).unlink
    monkeypatch.setattr(cc.os, "replace", fake_replace)
    monkeypatch.setattr(cc.shutil, "copy2", fake_copy)
    monkeypatch.setattr(type(tmp_path), "unlink", fake_unlink)
    with pytest.raises(cc.PartialImportError) as info:
        cc.replace_files_together(pairs)
    monkeypatch.undo()
    return str(info.value)


def test_replace_together_partial_with_backups(tmp_path, monkeypatch):
    pairs = [_pair(tmp_path, "a", "A2", "A1"), _pair(tmp_path, "c", "C2", "C1"), _pair(tmp_path, "z", "Z2", "Z1")]
    msg = _partial_failure(tmp_path, monkeypatch, pairs, ["a.csv"])
    assert msg == (
        "'z.csv' konnte nicht ersetzt werden (locked), und das Zurücksetzen ist fehlgeschlagen. "
        "Neu (nicht zurückgesetzt): 'a.csv'; unverändert: 'c.csv', 'z.csv'. "
        "Sicherungen der bisherigen Dateien: 'a.upload-bak.csv'. "
        "Die Dateien passen nicht zusammen; bitte den Import wiederholen."
    )
    assert sorted(p.name for p in tmp_path.glob("*.upload-bak.csv")) == ["a.upload-bak.csv"]
    assert (tmp_path / "c.csv").read_text(encoding="utf-8") == "C1"


def test_replace_together_partial_without_backups(tmp_path, monkeypatch):
    pairs = [_pair(tmp_path, "n", "N2"), _pair(tmp_path, "z", "Z2", "Z1")]
    msg = _partial_failure(tmp_path, monkeypatch, pairs, ["n.csv"])
    assert msg == (
        "'z.csv' konnte nicht ersetzt werden (locked), und das Zurücksetzen ist fehlgeschlagen. "
        "Neu (nicht zurückgesetzt): 'n.csv'; unverändert: 'z.csv'. "
        "Die Dateien passen nicht zusammen; bitte den Import wiederholen."
    )
    assert not list(tmp_path.glob("*.upload-bak.csv"))


# --- entity_resolution.resolve_inverters_into_settings -----------------------------------


def test_resolve_inverters_order_dedup_and_copy(monkeypatch):
    monkeypatch.setattr(er, "planning_inverter_entry", lambda inv: {"p": inv["id"]})
    settings = {
        "x": 1,
        "_planning_batteries": [{"inverter_id": " i2 "}, {"inverter_id": None}, {"inverter_id": "i1"}],
        "_planning_powerstations": [{"inverter_id": "i3"}, {"inverter_id": "i2"}],
        "_planning_pv_systems": [{"inverter_id": "i1"}, {"inverter_id": "i4"}, {}],
    }
    inverters = {k: {"id": k} for k in ("i1", "i2", "i3", "i4")}
    out = er.resolve_inverters_into_settings(settings, inverters=inverters, batteries={}, pv_systems={})
    assert out["_planning_inverters"] == [{"p": "i2"}, {"p": "i1"}, {"p": "i3"}, {"p": "i4"}]
    assert list(out) == ["x", "_planning_batteries", "_planning_powerstations", "_planning_pv_systems", "_planning_inverters"]
    assert "_planning_inverters" not in settings


def test_resolve_inverters_empty_and_unknown(monkeypatch):
    monkeypatch.setattr(er, "planning_inverter_entry", lambda inv: inv)
    out = er.resolve_inverters_into_settings({"_planning_batteries": None}, inverters={}, batteries={}, pv_systems={})
    assert out == {"_planning_batteries": None, "_planning_inverters": []}
    with pytest.raises(ValueError, match=r"^Unbekannte inverter_id 'q'\.$"):
        er.resolve_inverters_into_settings(
            {"_planning_pv_systems": [{"inverter_id": "q"}]}, inverters={}, batteries={}, pv_systems={}
        )


# --- ha_ehal_bindings ---------------------------------------------------------------------


def _ev_house(ev_bindings=None, plant_bindings=None):
    ev = {"id": "auto", "type": "ev"}
    if ev_bindings is not None:
        ev["ehal_bindings"] = ev_bindings
    house = {"profiles": {"live": {"id": "live", "consumers": [{"id": "x", "type": "generic"}, ev]}}}
    if plant_bindings is not None:
        house["plant"] = {"ehal_bindings": plant_bindings}
    return house


def test_migrate_ha_entities_no_input():
    assert hb.migrate_ha_entities_to_house(None, None) == ({}, False)
    assert hb.migrate_ha_entities_to_house({"a": 1}, {}) == ({"a": 1}, False)
    assert hb.migrate_ha_entities_to_house({"a": 1}, {" ": "x"}) == ({"a": 1}, False)


def test_migrate_ha_entities_without_ev():
    house = {"plant": {"ehal_bindings": {"sens_grid_power": "s.x"}}}
    out, changed = hb.migrate_ha_entities_to_house(
        house, {"sens_grid_power": "e1", "set_evcs_mode": "e2", "sens_pv_power": "e3"}
    )
    assert changed is True
    assert out["plant"]["ehal_bindings"] == {
        "sens_grid_power": "s.x", "set_evcs_mode": "", "sens_pv_power": ""
    }
    assert house == {"plant": {"ehal_bindings": {"sens_grid_power": "s.x"}}}


def test_migrate_ha_entities_with_ev_and_unchanged():
    house = _ev_house(ev_bindings={"set_evcs_mode": "m"}, plant_bindings={"sens_grid_power": ""})
    out, changed = hb.migrate_ha_entities_to_house(
        house, {"set_evcs_mode": "x", "sens_grid_power": "y"}
    )
    assert changed is False
    assert out == house
    out, changed = hb.migrate_ha_entities_to_house(
        house, {"sens_evcs_active_power": "x", "sens_pv_power": "y"}
    )
    assert changed is True
    assert out["profiles"]["live"]["consumers"][1]["ehal_bindings"] == {
        "set_evcs_mode": "m", "sens_evcs_active_power": ""
    }
    assert out["plant"]["ehal_bindings"] == {"sens_grid_power": "", "sens_pv_power": ""}


def test_migrate_ha_entities_normalizes_existing_maps():
    # Key-only canonicalization of an existing map counts as a change (non-dict plant too).
    house = {"plant": "x", "profiles": [{"consumers": [{"type": "ev", "ehal_bindings": {"": "a"}}]}]}
    out, changed = hb.migrate_ha_entities_to_house(house, {"sens_grid_power": "1"})
    assert changed is True
    assert out["plant"] == {"ehal_bindings": {"sens_grid_power": ""}}
    assert out["profiles"][0]["consumers"][0]["ehal_bindings"] == {"": "a"}


def test_apply_ha_entities_without_ev():
    house = {"plant": {"ehal_bindings": {"sens_grid_power_active": "", "set_evcs_mode": "", "custom": "c"}}}
    out = hb.apply_ha_entities_to_house(
        house, {"sens_pv_energy": "1", "sens_evcs_active_power": "", "ess.b1.sens_ess_soc": "x"}
    )
    assert out["plant"]["ehal_bindings"] == {
        "custom": "c", "sens_pv_energy": "", "ess.b1.sens_ess_soc": "", "sens_evcs_active_power": ""
    }


def test_apply_ha_entities_with_ev():
    house = _ev_house(
        ev_bindings={"set_evcs_mode": "m", "other": "o"},
        plant_bindings={"set_evcs_max_current": "", "sens_grid_power_active": ""},
    )
    out = hb.apply_ha_entities_to_house(house, {"set_evcs_max_current": "1", "sens_grid_power_active": "1"})
    assert out["plant"]["ehal_bindings"] == {"sens_grid_power_active": ""}
    assert out["profiles"]["live"]["consumers"][1]["ehal_bindings"] == {
        "other": "o", "set_evcs_max_current": ""
    }
    assert hb.apply_ha_entities_to_house(None, None) == {"plant": {"ehal_bindings": {}}}


def test_ev_charger_entities(monkeypatch):
    from ehal import qualified_ids
    from house_config import wallboxes

    monkeypatch.setattr(wallboxes, "is_dynamic_ev", lambda c: bool(c.get("dyn")))
    monkeypatch.setattr(
        wallboxes,
        "dynamic_charger_consumers",
        lambda house: [{"id": "wb9", "ehal_bindings": {"evcs.wb9.set_evcs_mode": "", "sens_pv_power": ""}}],
    )
    monkeypatch.setattr(qualified_ids, "charger_id_of_ev", lambda c: c.get("cid", ""))
    house = {
        "profiles": [
            {"consumers": [
                {"type": "ev", "cid": "wb1", "ehal_bindings": {"set_evcs_mode": "", "sens_x": ""}},
                {"type": "ev", "dyn": True, "cid": "wbD", "ehal_bindings": {"set_evcs_mode": ""}},
                {"type": "generic", "cid": "g", "ehal_bindings": {"set_evcs_mode": ""}},
                {"charging_schedule": {"enabled": True}, "ehal_bindings": {"set_evcs_mode": ""}},
                "junk",
            ]},
            {"consumers": None},
        ]
    }
    out = hb._ev_charger_entities(house, hb._activation_map)
    assert out == {"evcs.wb1.set_evcs_mode": ""}
    house["profiles"][0]["consumers"][3]["cid"] = "wb2"
    out = hb._ev_charger_entities(house, hb._activation_map)
    assert list(out) == ["evcs.wb1.set_evcs_mode", "evcs.wb2.set_evcs_mode"]


def test_ev_charger_entities_dynamic_charger_ids(monkeypatch):
    from ehal import qualified_ids
    from house_config import wallboxes

    monkeypatch.setattr(
        wallboxes,
        "dynamic_charger_consumers",
        lambda house: [{"id": "wb9", "cid": "wb9", "ehal_bindings": {"evcs.wb9.sens_evcs_active_power": ""}}],
    )
    monkeypatch.setattr(qualified_ids, "charger_id_of_ev", lambda c: c.get("cid", ""))
    assert hb._ev_charger_entities({}, hb._activation_map) == {"evcs.wb9.sens_evcs_active_power": ""}


# --- heating_systems ----------------------------------------------------------------------


def test_reference_ids_by_profile():
    doc = {
        "profiles": {
            "a": {"id": "a", "consumers": [
                {"id": "h", "type": "thermal_annual", "heating_system_id": " s1 "},
                {"id": "g", "type": "generic", "heating_system_id": "zz"},
                {"id": "n", "type": "thermal_annual"},
                "junk",
            ], "inactive_consumers": [{"id": "i", "type": "thermal_annual", "heating_system_id": "s2"}]},
            "b": {"id": "b", "consumers": [{"type": "thermal_annual", "heating_system_id": "s3"}]},
            "c": {"id": "c"},
            "d": "junk",
        }
    }
    assert hs.reference_ids_by_profile(doc) == {"a": {"h": "s1", "i": "s2"}, "b": {"": "s3"}}
    assert hs.reference_ids_by_profile([]) == {}
    assert hs.reference_ids_by_profile({"profiles": [{"consumers": [
        {"id": "h", "type": "thermal_annual", "heating_system_id": "s"}]}]}) == {"": {"h": "s"}}


def _fake_split(consumer, *, system_id, label):
    return ({"id": consumer.get("id"), "heating_system_id": system_id},
            {"id": system_id, "label": label, "src": consumer.get("heat_source") or consumer["thermal"]["heat_source"]})


def test_merge_inline_reference_systems(monkeypatch):
    monkeypatch.setattr(hs, "split_inline_heating_system", _fake_split)
    profile = {
        "id": "home",
        "label": "",
        "consumers": [
            {"id": "a", "type": "thermal_annual", "heat_source": {"type": "gas"}},
            {"id": "b", "type": "thermal_annual", "thermal": {"heat_source": {"type": "oil"}}},
            {"id": "c", "type": "thermal_annual", "heating_system_id": "keep", "heat_source": {"type": "hp"}},
            {"id": "d", "type": "thermal_annual"},
            {"id": "e", "type": "generic", "heat_source": {}},
            "junk",
        ],
        "inactive_consumers": [{"id": "f", "type": "thermal_annual", "heat_source": {"type": "pellet"}}],
    }
    catalog = [{"id": "keep", "label": "Old"}, {"id": "heating_home", "label": "x"}, "junk"]
    out_profile, out_catalog = hs.merge_inline_reference_systems(
        profile, catalog, existing_refs={"b": "known"}
    )
    assert out_profile["consumers"][:3] == [
        {"id": "a", "heating_system_id": "heating_home_2"},
        {"id": "b", "heating_system_id": "known"},
        {"id": "c", "heating_system_id": "keep"},
    ]
    assert out_profile["consumers"][3:] == profile["consumers"][3:]
    assert out_profile["inactive_consumers"] == [{"id": "f", "heating_system_id": "heating_home_3"}]
    assert out_catalog == [
        {"id": "keep", "label": "Old", "src": {"type": "hp"}},
        {"id": "heating_home", "label": "x"},
        "junk",
        {"id": "heating_home_2", "label": "Heizsystem home", "src": {"type": "gas"}},
        {"id": "known", "label": "Heizsystem home", "src": {"type": "oil"}},
        {"id": "heating_home_3", "label": "Heizsystem home", "src": {"type": "pellet"}},
    ]
    assert profile["consumers"][0]["heat_source"] == {"type": "gas"}


def test_merge_inline_reference_systems_label_and_no_refs(monkeypatch):
    monkeypatch.setattr(hs, "split_inline_heating_system", _fake_split)
    profile = {"id": "p", "label": "Mein Haus", "consumers": [
        {"id": "a", "type": "thermal_annual", "heat_source": {"type": "gas"}}]}
    _, cat = hs.merge_inline_reference_systems(profile, [])
    assert cat == [{"id": "heating_p", "label": "Heizsystem Mein Haus", "src": {"type": "gas"}}]
    assert hs.merge_inline_reference_systems({}, []) == ({}, [])


def _scenario_profile(**extra):
    return {
        "id": "home",
        "consumers": [
            {"id": "wp", "type": "thermal_annual", "heating_system_id": "ref", "thermal": {"heat_source": {"type": "hp"}}},
            {"id": "wp2", "type": "thermal_annual", "heating_system_id": "ref2", "thermal": {"heat_source": {"type": "hp"}},
             "cooling": {"type": "heat_pump"}},
            {"id": "herd", "type": "generic"},
        ],
        "inactive_consumers": [{"id": "off", "type": "thermal_annual"}],
        **extra,
    }


def _patch_scenario(monkeypatch, calls):
    from house_config import house_cooling

    monkeypatch.setattr(hs, "_reference_heating_params", lambda c: {"ref": c["heating_system_id"]})
    monkeypatch.setattr(
        hs, "apply_heating_system",
        lambda c, s: c["thermal"].__setitem__("heat_source", dict(s["heat_source"])),
    )
    monkeypatch.setattr(hs, "_pin_baseload_to_reference", lambda c, r: c.__setitem__("pinned", r))
    monkeypatch.setattr(hs, "_reference_has_own_meter", lambda p, cid: f"meter-{cid}")
    monkeypatch.setattr(
        house_cooling, "require_heat_pump_for_cooling",
        lambda cooling, *, label, heat_source: calls.append((label, heat_source)),
    )


_SYSTEMS = {"ref": {}, "ref2": {}, "gas": {"heat_source": {"type": "gas"}}, "oil": {"heat_source": {"type": "oil"}}}


@pytest.mark.parametrize(
    ("picks", "foreign", "message"),
    [
        ({"off": "gas"}, (), r"^t: heating_system_ids nennt 'off', aber im Hausprofil 'home' ist"),
        ({"herd": "gas"}, (), r"^t: heating_system_ids nennt 'herd', das ist kein thermal_annual"),
        ({"wp": "nope"}, (), r"^t: heating_system_ids\['wp'\] = 'nope' fehlt in components"),
        ({"wp": "gas"}, ("gas",), r"^t: heating_system_ids\['wp'\] = 'gas' ist das Referenzsystem"),
        ({"wp": "ref", "x": "gas"}, (), r"'x', das ist kein"),
    ],
)
def test_apply_scenario_errors(monkeypatch, picks, foreign, message):
    _patch_scenario(monkeypatch, [])
    with pytest.raises(ValueError, match=message):
        hs.apply_scenario_heating_systems(
            _scenario_profile(), picks, _SYSTEMS, label="t", foreign_references=foreign
        )


def test_apply_scenario_reference_pick_returns_same_object(monkeypatch):
    _patch_scenario(monkeypatch, [])
    profile = _scenario_profile()
    assert hs.apply_scenario_heating_systems(
        profile, {"wp": "ref"}, _SYSTEMS, label="t", foreign_references=("ref",)
    ) is profile
    assert hs.apply_scenario_heating_systems(profile, {}, _SYSTEMS, label="t") is profile


@pytest.mark.parametrize("cooling_enabled", [True, False])
def test_apply_scenario_variants(monkeypatch, cooling_enabled):
    calls = []
    _patch_scenario(monkeypatch, calls)
    profile = _scenario_profile(cooling_enabled=cooling_enabled)
    out = hs.apply_scenario_heating_systems(
        profile, {"wp2": "oil", "wp": "gas"}, _SYSTEMS, label="t"
    )
    assert list(out) == ["id", "consumers", "inactive_consumers", "cooling_enabled",
                         "baseload_reference_consumers", "heating_variants"]
    assert out["baseload_reference_consumers"] == profile["consumers"]
    assert out["consumers"][0] == {
        "id": "wp", "type": "thermal_annual", "heating_system_id": "gas",
        "thermal": {"heat_source": {"type": "gas"}}, "pinned": {"ref": "ref"}, "use_profile_csv": False,
    }
    assert out["consumers"][1]["heating_system_id"] == "oil"
    assert out["heating_variants"] == [
        {"consumer_id": "wp", "reference_system_id": "ref", "system_id": "gas", "measured_heat_meter": "meter-wp"},
        {"consumer_id": "wp2", "reference_system_id": "ref2", "system_id": "oil", "measured_heat_meter": "meter-wp2"},
    ]
    expected = [("t: Heizsystem 'oil' für 'wp2'", {"type": "oil"})] if cooling_enabled else []
    assert calls == expected
    assert profile["consumers"][0]["heating_system_id"] == "ref"
