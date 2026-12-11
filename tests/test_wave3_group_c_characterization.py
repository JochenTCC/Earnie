"""Characterization tests for the wave-3 group C complexity splits (pure refactor).

Inputs -> today's output for the branches of the split functions that the existing tests
do not reach directly. Written and run green before the split.
"""
from __future__ import annotations

import asyncio
import copy
import importlib
import sys
import types
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

# --- ehal/field_registry.py: _openems_specs ----------------------------------------------


def test_openems_specs_skips_bad_entries_and_defaults(monkeypatch):
    from ehal import field_registry as fr

    docs = {
        "a": {
            "ehal_fields": [
                "not-a-dict",
                {"field": "no_block"},
                {"field": "bad_block", "openems": "x"},
                {"field": "  ", "openems": {"sign": 1}},
                {"field": " f1 ", "openems": {"sign": -1}},
            ]
        },
        "b": {"ehal_fields": None},
        "c": {
            "ehal_fields": [
                {
                    "field": "f2",
                    "openems": {
                        "unit": "kW",
                        "ehal_unit": "W",
                        "factor": 1000,
                        "sign": 1,
                        "clamp_min": 0,
                        "clamp_max": "5",
                    },
                },
                {"field": "f1", "openems": {"sign": 1, "factor": 2}},
            ]
        },
    }
    monkeypatch.setattr(fr, "list_device_roles", lambda: list(docs))
    monkeypatch.setattr(fr, "load_device_role", lambda rid: docs[rid])
    fr.clear_loxone_spec_cache()
    try:
        out = fr._openems_specs()
        assert list(out) == ["f1", "f2"]
        assert out["f1"] == fr.OpenemsConversionSpec(
            field="f1", unit="W", ehal_unit="W", factor=2.0, sign=1.0,
            clamp_min=None, clamp_max=None,
        )
        assert out["f2"] == fr.OpenemsConversionSpec(
            field="f2", unit="kW", ehal_unit="W", factor=1000.0, sign=1.0,
            clamp_min=0.0, clamp_max=5.0,
        )
    finally:
        fr.clear_loxone_spec_cache()


def test_openems_specs_missing_sign_raises(monkeypatch):
    from ehal import field_registry as fr

    monkeypatch.setattr(fr, "list_device_roles", lambda: ["a"])
    monkeypatch.setattr(
        fr, "load_device_role", lambda rid: {"ehal_fields": [{"field": "f", "openems": {}}]}
    )
    fr.clear_loxone_spec_cache()
    try:
        with pytest.raises(KeyError):
            fr._openems_specs()
    finally:
        fr.clear_loxone_spec_cache()


def test_openems_specs_real_roles():
    from ehal import field_registry as fr

    fr.clear_loxone_spec_cache()
    out = fr._openems_specs()
    assert len(out) == 7
    assert list(out)[:2] == ["sens_grid_power_active", "sens_pv_production_active"]


# --- ehal/signal_catalog.py: _wallbox_use --------------------------------------------------


def _fixed(wid: str) -> dict:
    return {"mode": "fixed", "wallbox_id": wid}


def _dyn(*ids: str) -> dict:
    return {"mode": "dynamic", "wallbox_ids": list(ids)}


def _ev(cid: str, assignment: dict | None) -> dict:
    out: dict[str, Any] = {"id": cid, "type": "ev"}
    if assignment is not None:
        out["wallbox_assignment"] = assignment
    return out


def test_wallbox_use_list_profiles():
    from ehal.signal_catalog import _wallbox_use

    house = {
        "profiles": [
            "junk",
            {
                "id": "p1",
                "consumers": [
                    "junk",
                    {"id": "g", "type": "generic"},
                    _ev("e1", _fixed("wb1")),
                    _ev("e2", None),
                    _ev("e3", _dyn("wb2", "", "wb3")),
                ],
                "inactive_consumers": [_ev("e4", _fixed("wb9")), _ev("e5", _dyn("wb4"))],
            },
            {"id": "p2", "consumers": None},
        ]
    }
    used, dynamic = _wallbox_use(house)
    assert used == {"wb1", "wb2", "wb3", "wb4"}
    assert dynamic == {"wb2", "wb3", "wb4"}


def test_wallbox_use_dict_profiles_and_empty():
    from ehal.signal_catalog import _wallbox_use

    house = {"profiles": {"p1": {"id": "p1", "consumers": [_ev("e1", _fixed("wb1"))]}}}
    assert _wallbox_use(house) == ({"wb1"}, set())
    assert _wallbox_use({}) == (set(), set())
    assert _wallbox_use({"profiles": None}) == (set(), set())


# --- house_config/clean_entity_ids.py: _rewrite_house_powerstation_refs --------------------


def test_rewrite_house_powerstation_refs():
    from house_config.clean_entity_ids import _rewrite_house_powerstation_refs

    house = {
        "profiles": [
            "junk",
            {"consumers": None},
            {
                "consumers": [
                    "junk",
                    {"id": "a"},
                    {"id": "b", "appliance_recommendation": "x"},
                    {"id": "c", "appliance_recommendation": {"powerstation_id": " old "}},
                    {"id": "d", "appliance_recommendation": {"powerstation_id": "other"}},
                    {"id": "e", "appliance_recommendation": {}},
                ]
            },
        ]
    }
    assert _rewrite_house_powerstation_refs(house, {"old": "new"}) is True
    consumers = house["profiles"][2]["consumers"]
    assert consumers[3]["appliance_recommendation"] == {"powerstation_id": "new"}
    assert consumers[4]["appliance_recommendation"] == {"powerstation_id": "other"}
    assert consumers[5]["appliance_recommendation"] == {}
    assert _rewrite_house_powerstation_refs(house, {"zzz": "y"}) is False
    assert _rewrite_house_powerstation_refs({}, {"": "x"}) is False
    # An empty id maps when "" is a key of the mapping.
    house2 = {"profiles": [{"consumers": [{"appliance_recommendation": {}}]}]}
    assert _rewrite_house_powerstation_refs(house2, {"": "x"}) is True
    assert house2["profiles"][0]["consumers"][0]["appliance_recommendation"] == {
        "powerstation_id": "x"
    }


# --- house_config/entity_id_lock.py: resolve_id_on_save ------------------------------------


_UNLOCKED = {"id_locked": False}
_UNLOCKED_ALT = {"id_locked": False, "id_provisional_label": "Alt"}


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (dict(label="Neu", stable_id="alt", existing=None, taken={"alt"}, force_from_label=True),
         ("neu", True, "")),
        (dict(label="", stable_id="", existing=None, taken=set(), force_from_label=True),
         ("eintrag", True, "")),
        (dict(label="", stable_id="alt", existing=None, taken={"alt"}, force_from_label=True),
         ("alt", True, "")),
        (dict(label="Mein Akku", stable_id="", existing=None, taken={"mein_akku"}),
         ("mein_akku_2", False, "Mein Akku")),
        (dict(label="", stable_id="", existing=None, taken=set(), provisional_from_ui="Seed"),
         ("seed", False, "Seed")),
        (dict(label="", stable_id="", existing=None, taken=set()),
         ("eintrag", False, "eintrag")),
        (dict(label="X", stable_id="s", existing={"id_locked": True}, taken={"s"}),
         ("s", True, "")),
        (dict(label="Neu", stable_id="s", existing=_UNLOCKED_ALT, taken={"s"}),
         ("neu", True, "")),
        (dict(label="Alt", stable_id="s", existing=_UNLOCKED_ALT, taken={"s"}),
         ("s", False, "Alt")),
        (dict(label="Neu", stable_id="s", existing=_UNLOCKED, taken={"s"},
              provisional_from_ui="Ui"),
         ("neu", True, "")),
        (dict(label="Neu", stable_id="s", existing=_UNLOCKED, taken={"s"}),
         ("s", False, "Neu")),
        (dict(label="", stable_id="s", existing=_UNLOCKED_ALT, taken={"s"}),
         ("s", False, "Alt")),
    ],
)
def test_resolve_id_on_save(kwargs, expected):
    from house_config.entity_id_lock import resolve_id_on_save

    taken = set(kwargs["taken"])
    assert resolve_id_on_save(**kwargs) == expected
    assert kwargs["taken"] == taken  # input set is not mutated


# --- house_config/heat_source.py: normalize_parts ------------------------------------------


def _rod(**extra) -> dict:
    return {"id": "heating_rod", "type": "heating_rod", "nominal_power_kw": 3, **extra}


def test_normalize_parts_ok_and_empty():
    from house_config.heat_source import normalize_parts

    assert normalize_parts(None, label="L", has_heat_storage=False) == []
    assert normalize_parts([], label="L", has_heat_storage=False) == []
    out = normalize_parts([_rod(type=" Heating_Rod ")], label="L", has_heat_storage=True)
    assert list(out[0]) == ["id", "type", "nominal_power_kw", "internal_gain_factor"]
    assert out[0]["id"] == "heating_rod"
    assert out[0]["type"] == "heating_rod"
    assert out[0]["nominal_power_kw"] == 3.0


@pytest.mark.parametrize(
    ("raw", "storage", "match"),
    [
        ("x", True, r"^L: parts muss eine Liste sein\.$"),
        (["x"], True, r"^L: parts\[0\] muss ein Objekt sein\.$"),
        ([_rod(type="boiler")], True, r"^L: parts\[0\]: type 'boiler' unbekannt \(erlaubt: "),
        ([_rod(id="rod")], True, r"^L: parts\[0\]: id muss 'heating_rod' sein \(ist 'rod'\)\.$"),
        ([_rod(), _rod()], True, r"^L: parts\[1\]: id 'heating_rod' doppelt\.$"),
        ([_rod(z=1, a=2)], True, r"^L: parts\[0\]: unbekannte Felder a, z\.$"),
        ([_rod()], False, r"^L: parts\[0\]: Heizstab nur mit Wärmespeicher"),
        ([_rod(id="rod", type="x")], True, r"type 'x' unbekannt"),
        ([_rod(nominal_power_kw=0)], True, r"parts\[0\]\.nominal_power_kw"),
    ],
)
def test_normalize_parts_errors(raw, storage, match):
    from house_config.heat_source import normalize_parts

    with pytest.raises(ValueError, match=match):
        normalize_parts(raw, label="L", has_heat_storage=storage)


# --- house_config/house_gains.py: normalize_solar_gains ------------------------------------


def test_normalize_solar_gains_defaults_and_values():
    from house_config.house_gains import normalize_solar_gains

    default = normalize_solar_gains(None, label="L")
    assert list(default) == ["enabled", "window_area_m2", "g_value", "frame_shading_factor"]
    assert default["enabled"] is False
    assert list(default["window_area_m2"]) == ["s", "e", "w", "n"]
    assert normalize_solar_gains({}, label="L") == default
    out = normalize_solar_gains(
        {
            "enabled": True,
            "window_area_m2": {"s": "4", "e": "", "w": 0},
            "g_value": "0.5",
            "frame_shading_factor": "",
        },
        label="L",
    )
    assert out["enabled"] is True
    assert out["window_area_m2"]["s"] == 4.0
    assert out["window_area_m2"]["e"] == default["window_area_m2"]["e"]
    assert out["window_area_m2"]["w"] == 0.0
    assert out["g_value"] == 0.5
    assert out["frame_shading_factor"] == default["frame_shading_factor"]


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        ("x", r"^L: thermal\.solar_gains muss ein Objekt sein\.$"),
        ({"b": 1, "a": 2}, r"enthält unbekannte Felder a, b\.$"),
        ({"enabled": "yes"}, r"\.enabled muss true oder false sein\.$"),
        ({"window_area_m2": [1]}, r"\.window_area_m2 muss ein Objekt sein\.$"),
        ({"window_area_m2": {"x": 1, "s": 1}}, r"unbekannte Richtung x \(erlaubt: s, e, w, n\)\.$"),
        ({"window_area_m2": {"e": -1}}, r"\.window_area_m2\.e muss >= 0 sein \(ist -1\)\.$"),
        ({"g_value": 0}, r"g_value und frame_shading_factor müssen > 0 sein\.$"),
        ({"frame_shading_factor": 0}, r"g_value und frame_shading_factor müssen > 0 sein\.$"),
        ({"g_value": 2}, r"g_value"),
    ],
)
def test_normalize_solar_gains_errors(raw, match):
    from house_config.house_gains import normalize_solar_gains

    with pytest.raises(ValueError, match=match):
        normalize_solar_gains(raw, label="L")


# --- house_config/house_thermal.py: normalize_house_thermal --------------------------------


def test_normalize_house_thermal_defaults_and_overrides():
    from house_config.house_thermal import normalize_house_thermal

    out = normalize_house_thermal({}, label="L")
    assert list(out) == [
        "living_area_m2",
        "building_class",
        "building_mass",
        "target_temp_c",
        "heating_limit_c",
        "house_tolerance_c",
        "absent_mode_enabled",
        "absent_temp_reduction_c",
        "solar_gains",
    ]
    full = normalize_house_thermal(
        {
            "building_class": "2",
            "living_area_m2": 120,
            "hwb_kwh_m2": "80",
            "house_heat_loss_kw_per_k": "",
            "gross_floor_area_m2": 150,
        },
        label="L",
    )
    assert full["building_class"] == 2
    assert full["living_area_m2"] == 120.0
    assert full["hwb_kwh_m2"] == 80.0
    assert "house_heat_loss_kw_per_k" not in full
    assert list(full)[-3:] == ["hwb_kwh_m2", "gross_floor_area_m2", "solar_gains"]


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        ("x", r"^L: thermal muss ein Objekt sein\.$"),
        ({"zz": 1, "aa": 1}, r"^L: thermal enthält unbekannte Felder aa, zz\.$"),
        ({"building_class": 5}, r"building_class muss 1 bis 4 sein \(ist 5\)\.$"),
        ({"house_tolerance_c": 0.01}, r"house_tolerance_c muss >= 0.05 sein \(ist 0.01\)\.$"),
        ({"absent_temp_reduction_c": -1}, r"absent_temp_reduction_c muss >= 0 sein \(ist -1.0\)"),
        ({"living_area_m2": -1}, r"living_area_m2 muss >= 0 sein \(ist -1.0\)\.$"),
        ({"living_area_m2": "nan"}, r"living_area_m2 muss >= 0 sein \(ist nan\)\.$"),
        ({"hwb_kwh_m2": 0}, r"thermal\.hwb_kwh_m2 muss > 0 sein \(ist 0\); Feld leer"),
        ({"house_heat_loss_kw_per_k": "inf"},
         r"thermal\.house_heat_loss_kw_per_k muss > 0 sein \(ist 'inf'\)"),
        ({"gross_floor_area_m2": -2}, r"gross_floor_area_m2 muss > 0 sein"),
    ],
)
def test_normalize_house_thermal_errors(raw, match):
    from house_config.house_thermal import normalize_house_thermal

    with pytest.raises(ValueError, match=match):
        normalize_house_thermal(raw, label="L")


# --- house_config/inverter_lifecycle.py: inverter_refs_blocking_delete ----------------------


def test_inverter_refs_blocking_delete():
    from house_config.inverter_lifecycle import inverter_refs_blocking_delete

    batteries = [
        "junk",
        {"id": "b1", "inverter_id": " inv "},
        {"id": "b2", "inverter_id": "inv"},
        {"id": "b3", "inverter_id": "other"},
    ]
    pv = ["junk", {"id": "p1", "inverter_id": "inv"}, {"id": "p2"}, {"inverter_id": "inv"}]
    assert inverter_refs_blocking_delete(
        inverter_id=" inv", batteries=batteries, pv_systems=pv, exclude_battery_id="b2"
    ) == ["Batterie 'b1'", "PV-Feld 'p1'", "PV-Feld ''"]
    assert inverter_refs_blocking_delete(
        inverter_id="inv", batteries=batteries, pv_systems=[]
    ) == ["Batterie 'b1'", "Batterie 'b2'"]
    # Empty target matches entries without an inverter, and exclude "" skips id-less ones.
    assert inverter_refs_blocking_delete(
        inverter_id="", batteries=[{"inverter_id": ""}, {"id": "b"}], pv_systems=[{"id": "p"}]
    ) == ["Batterie 'b'", "PV-Feld 'p'"]


# --- house_config/migrate_consumer_bare_bindings.py: migrate_house_bare_bindings ----------


def test_migrate_house_bare_bindings_merges_and_conflicts():
    from house_config.ehal_bindings import consumer_bare_stored_kinds
    from house_config.migrate_consumer_bare_bindings import migrate_house_bare_bindings

    kind = sorted(consumer_bare_stored_kinds("thermal_annual"))[0]
    other = sorted(consumer_bare_stored_kinds("thermal_annual"))[-1]
    house = {
        "profiles": [
            {
                "id": "p",
                "consumers": [
                    "junk",
                    {"id": "g", "type": "generic"},
                    {
                        "id": "h",
                        "type": "thermal_annual",
                        "ehal_bindings": {
                            f"heatpump.h.{kind}": "M1",
                            "unrelated": "x",
                        },
                    },
                    {
                        "id": "h2",
                        "type": "thermal_annual",
                        "ehal_bindings": {f"heatpump.h2.{kind}": " ", kind: "M2"},
                    },
                    {
                        "id": "h3",
                        "type": "thermal_annual",
                        "ehal_bindings": {f"heatpump.h3.{other}": "same", other: "same"},
                    },
                ],
            }
        ]
    }
    before = copy.deepcopy(house)
    out, changed, conflicts = migrate_house_bare_bindings(house)
    assert house == before
    assert changed is True and conflicts == []
    cons = out["profiles"][0]["consumers"]
    assert cons[2]["ehal_bindings"] == {"unrelated": "x", kind: "M1"}
    assert cons[3]["ehal_bindings"] == {kind: "M2"}
    assert cons[4]["ehal_bindings"] == {other: "same"}

    clash = copy.deepcopy(before)
    clash["profiles"][0]["consumers"][2]["ehal_bindings"][kind] = "M9"
    res = migrate_house_bare_bindings(clash)
    assert res[0] is clash and res[1] is False
    assert res[2] == [
        f"Verbraucher 'h': {kind} ist zweimal gemappt ('M9' und 'M1' unter heatpump.h.{kind}). "
        "Bitte im EHAL-Mapping einen der beiden Merker entfernen."
    ]

    plain = {"profiles": [{"id": "p", "consumers": [{"id": "g", "type": "generic"}]}]}
    res = migrate_house_bare_bindings(plain)
    assert res == (plain, False, []) and res[0] is not plain


# --- house_config/migrate_conversion_efficiency.py -----------------------------------------


def test_migrate_components_conversion_efficiency():
    from house_config.inverter import DEFAULT_INVERTER_EFFICIENCY
    from house_config.migrate_conversion_efficiency import (
        migrate_components_conversion_efficiency as migrate,
    )

    with pytest.raises(ValueError, match="components.json muss ein Objekt sein"):
        migrate([])
    done = {"inverters": [{"id": "i", "efficiency": 0.9}]}
    assert migrate(done) == (done, False)
    doc = {
        "x": 1,
        "inverters": ["junk", {"id": "i1"}, {"id": "i2", "efficiency": 0.5}, {"id": ""}],
        "batteries": [
            "junk",
            {"id": "b0", "inverter_id": "i1"},
            {"id": "b1", "inverter_id": "i1", "battery_efficiency": 0.9},
            {"id": "b2", "inverter_id": "i2", "battery_efficiency": 0.9},
            {"id": "b3", "inverter_id": "i2", "battery_efficiency": 0.0},
        ],
    }
    out, changed = migrate(doc)
    assert changed is True
    assert list(out) == ["x", "inverters", "batteries"]
    assert out["inverters"] == [
        {"id": "i1", "efficiency": DEFAULT_INVERTER_EFFICIENCY},
        {"id": "i2", "efficiency": 0.5},
        {"id": "", "efficiency": DEFAULT_INVERTER_EFFICIENCY},
    ]
    assert out["batteries"] == [
        {"id": "b0", "inverter_id": "i1"},
        {"id": "b1", "inverter_id": "i1",
         "battery_efficiency": 0.9 / DEFAULT_INVERTER_EFFICIENCY},
        {"id": "b2", "inverter_id": "i2", "battery_efficiency": 1.0},
        {"id": "b3", "inverter_id": "i2", "battery_efficiency": 1e-9},
    ]
    with pytest.raises(ValueError, match="inverter_id fehlt"):
        migrate({"inverters": [{"id": "i"}], "batteries": [{"id": "b", "battery_efficiency": 1}]})
    with pytest.raises(ValueError, match="unbekannte inverter_id 'q'"):
        migrate({"inverters": [{"id": "i"}],
                 "batteries": [{"id": "b", "inverter_id": "q", "battery_efficiency": 1}]})


# --- house_config/profiles_consumers.py: _normalize_consumer / _normalize_earnie_role ------


def _norm(raw: dict, wallboxes: dict | None = None) -> dict:
    from house_config.profiles_consumers import _normalize_consumer

    return _normalize_consumer(raw, 0, "home", wallboxes=wallboxes)


def _generic(**extra) -> dict:
    return {"id": "wm", "label": "WM", "type": "generic", "nominal_power_kw": 2.0, **extra}


_SCHED = {"runs_per_week": 5, "duration_h": 2.0, "start_hour": 15}


def test_normalize_consumer_generic_no_schedule():
    spec = _norm(_generic(earnie_role="flex", appliance_recommendation={"x": 1}))
    assert "earnie_role" not in spec and "appliance_recommendation" not in spec
    assert spec["schedule"] is None
    assert list(spec) == [
        "id", "label", "type", "nominal_power_kw", "profile_csv", "use_profile_csv",
        "absent_mode_enabled", "internal_gain_factor", "schedule", "annual_kwh",
    ]


def test_normalize_consumer_roles():
    known = _norm(_generic(earnie_role="KNOWN", schedule={**_SCHED, "start_shift_h": 3}))
    assert known["earnie_role"] == "known"
    assert known["schedule"]["start_shift_h"] == 0.0
    inferred = _norm(_generic(schedule={**_SCHED, "start_shift_h": 3}))
    assert inferred["earnie_role"] == "flex"
    with pytest.raises(ValueError, match=r"^profiles 'home' consumers\[0\] 'wm': earnie_role=flex"):
        _norm(_generic(earnie_role="flex", schedule=dict(_SCHED)))
    manual = _norm(_generic(earnie_role="manual", schedule={**_SCHED, "start_shift_h": 0.5}))
    assert manual["earnie_role"] == "manual"
    assert manual["schedule"]["start_shift_h"] == 6.0
    assert manual["appliance_recommendation"]["power_source"] == "manual"
    assert "loxone_inputs" not in manual
    manual2 = _norm(
        _generic(
            schedule={**_SCHED, "start_shift_h": 4},
            appliance_recommendation={"power_source": "manual", "default_power_kw": 1.5},
            loxone_inputs={"power_name": "P"},
        )
    )
    assert manual2["earnie_role"] == "manual"
    assert manual2["schedule"]["start_shift_h"] == 4
    assert "loxone_inputs" not in manual2
    lox = _norm(
        _generic(
            earnie_role="manual",
            schedule={**_SCHED, "start_shift_h": 4},
            appliance_recommendation={"power_source": " Loxone "},
            loxone_inputs={"power_name": "P"},
        )
    )
    assert lox["loxone_inputs"]["power_name"] == "P"
    with pytest.raises(ValueError, match="power_source=loxone erfordert loxone_inputs.power_name"):
        _norm(
            _generic(
                earnie_role="manual",
                schedule={**_SCHED, "start_shift_h": 4},
                appliance_recommendation={"power_source": "loxone"},
            )
        )


def test_normalize_consumer_ids_and_errors():
    spec = _norm(_generic(id_locked=0, id_provisional_label=" Seed "))
    assert spec["id_locked"] is False
    assert spec["id_provisional_label"] == "Seed"
    assert "id_provisional_label" not in _norm(_generic(id_provisional_label="Seed"))
    assert "id_provisional_label" not in _norm(_generic(id_locked=1, id_provisional_label="S"))
    assert _norm(_generic(label=" ", id="z"))["label"] == "z"
    with pytest.raises(ValueError, match=r"^profiles 'home' consumers\[0\] muss ein Objekt sein"):
        _norm("x")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match=r"^profiles 'home' consumers\[0\]: id fehlt\.$"):
        _norm(_generic(id=" "))
    with pytest.raises(ValueError, match="type muss generic, thermal_annual, ev oder thermal_rc"):
        _norm(_generic(type="pool"))
    with pytest.raises(ValueError, match="cooling gehört an den Haus-Wärme-Verbraucher"):
        _norm(_generic(cooling={}))
    with pytest.raises(ValueError, match="rod_bindings|gehört an den Haus-Wärme"):
        from house_config.heating_rod_bindings import ROD_BINDINGS_KEY

        _norm(_generic(**{ROD_BINDINGS_KEY: {}}))


def test_normalize_consumer_ev_and_rc():
    from tests.fixtures.ev_wallbox import ev_fields, wallbox_catalog, wallbox_entry

    wallboxes = wallbox_catalog(wallbox_entry("wb", max_current_a=16.0))
    ev = {
        "id": "car",
        "label": "Car",
        "type": "ev",
        **ev_fields("wb"),
        "battery_capacity_kwh": 60.0,
        "charging_schedule": {
            "weekday": {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0},
        },
    }
    spec = _norm(ev, wallboxes)
    assert spec["type"] == "ev"
    assert "schedule" not in spec
    rc = _norm(
        {
            "id": "boiler",
            "type": "thermal_rc",
            "nominal_power_kw": 3.0,
            "water_volume_liters": 300.0,
            "heating_efficiency": 0.95,
            "heat_loss_kw_per_k": 0.002,
            "setpoint_c": 55.0,
            "tolerance_c": 5.0,
        }
    )
    assert rc["type"] == "thermal_rc"


def test_normalize_consumer_pool_filter_keeps_milp_fields():
    from house_config.planning_flex_bridge import POOL_FILTER_ID

    raw = _generic(
        id=POOL_FILTER_ID,
        nominal_power_kw=0.18,
        schedule={"runs_per_week": 7, "duration_h": 4.0, "start_hour": 12, "start_shift_h": 0.0},
        earnie_role="known",
    )
    spec = _norm(raw)
    assert "earnie_role" not in spec


# --- house_config/profiles_normalize.py: _profile_geo_and_csv_fields ----------------------


def test_profile_geo_and_csv_fields():
    from house_config.profiles_normalize import _profile_geo_and_csv_fields as geo

    base = {"id": "p", "netznutzung": {"area_id": "user_no_grid_fee"}}
    out = geo(dict(base))
    assert list(out) == [
        "region", "annual_kwh", "total_profile_csv", "pv_profile_csv", "battery_profile_csv",
        "grid_profile_csv", "historical_csv_source", "land", "latitude", "longitude",
        "timezone_name", "default_pv_tilt", "default_pv_azimuth", "netznutzung",
    ]
    assert out["land"] == "AT"
    assert out["historical_csv_source"] == "separate"
    out2 = geo({**base, "land": " de ", "historical_csv_source": " Balance ",
                "total_profile_csv": " t.csv ", "annual_kwh": None})
    assert out2["land"] == "DE"
    assert out2["historical_csv_source"] == "balance"
    assert out2["total_profile_csv"] == "t.csv"
    assert out2["annual_kwh"] == 0.0
    with pytest.raises(ValueError, match=r"^profiles 'p': historical_csv_source 'x' ist unbekannt"):
        geo({**base, "historical_csv_source": "x"})
    with pytest.raises(ValueError, match=r"^profiles '\?': land 'FR' ist unbekannt"):
        geo({"land": "FR", "historical_csv_source": "x2"} | {"historical_csv_source": ""})
    with pytest.raises(ValueError, match="^netznutzung_arbeitspreis_cent_kwh wird nicht mehr"):
        geo({**base, "netznutzung_arbeitspreis_cent_kwh": 1})
    # Order: the source check fires before the land check.
    with pytest.raises(ValueError, match="historical_csv_source"):
        geo({**base, "historical_csv_source": "x", "land": "FR"})


# --- house_config/tariffs_store.py: _normalize_dach_fields ---------------------------------


def test_normalize_dach_fields():
    from house_config.tariffs_store import _normalize_dach_fields

    spec: dict = {"id": "t"}
    _normalize_dach_fields(
        {
            "land": " de ",
            "currency": "chf",
            "vat_percent": "20",
            "markup_percent": None,
            "monthly_fee_eur": 3,
            "prices_include_vat": 0,
            "settlement_mtu": " 15MIN ",
            "notes": "  hi ",
        },
        spec,
    )
    assert spec == {
        "id": "t",
        "land": "DE",
        "currency": "CHF",
        "vat_percent": 20.0,
        "monthly_fee_eur": 3.0,
        "prices_include_vat": False,
        "settlement_mtu": "15min",
        "notes": "hi",
    }
    assert list(spec) == [
        "id", "land", "currency", "vat_percent", "monthly_fee_eur",
        "prices_include_vat", "settlement_mtu", "notes",
    ]
    empty: dict = {}
    _normalize_dach_fields(
        {"land": None, "currency": None, "settlement_mtu": None, "notes": "  "}, empty
    )
    assert empty == {}
    for raw, match in (
        ({"land": "fr"}, r"^land muss AT, DE oder CH sein, nicht 'fr'\.$"),
        ({"currency": "usd"}, r"^currency muss EUR oder CHF sein, nicht 'usd'\.$"),
        ({"settlement_mtu": "30min"}, r"^settlement_mtu muss '15min' oder '60min' sein"),
        ({"land": "fr", "currency": "usd"}, r"^land muss"),
    ):
        with pytest.raises(ValueError, match=match):
            _normalize_dach_fields(raw, {})


# --- house_config/wallboxes.py: iter_house_evs / reject_shared_fixed_wallboxes ------------


def test_iter_house_evs_shapes():
    from house_config.wallboxes import iter_house_evs

    e1, e2, e3 = _ev("e1", None), _ev("e2", None), _ev("e3", None)
    house = {
        "profiles": [
            "junk",
            {"id": "p1", "consumers": ["junk", {"id": "g", "type": "generic"}, e1],
             "inactive_consumers": [e2]},
            {"consumers": [e3]},
        ]
    }
    got = list(iter_house_evs(house))
    assert got == [("p1", e1), ("p1", e2), ("", e3)]
    assert got[0][1] is e1
    assert list(iter_house_evs({"profiles": {"x": {"id": "p", "consumers": [e1]}}})) == [("p", e1)]
    assert list(iter_house_evs(None)) == []
    assert list(iter_house_evs({"profiles": None})) == []
    assert list(iter_house_evs([])) == []


def test_reject_shared_fixed_wallboxes():
    from house_config.wallboxes import reject_shared_fixed_wallboxes as reject

    reject(
        [
            {"id": "g", "type": "generic", "wallbox_assignment": _fixed("wb1")},
            _ev("a", _fixed("wb1")),
            _ev("b", None),
            _ev("c", _dyn("wb2")),
            _ev("d", _dyn("wb2")),
            _ev("e", _fixed("wb3")),
        ],
        profile_id="p",
    )
    with pytest.raises(ValueError) as exc:
        reject([_ev("a", _fixed("wb1")), _ev("b", _fixed("wb1"))], profile_id="p")
    assert str(exc.value) == (
        "profiles 'p': E-Autos 'a' und 'b' sind beide fest der Wallbox 'wb1' zugeordnet. "
        "Eine Wallbox lädt in dieser Version ein E-Auto je Hausprofil; geteilte Wallboxen "
        "folgen mit der dynamischen Zuordnung."
    )
    with pytest.raises(ValueError) as exc:
        reject(
            [_ev("a", _fixed("wb1")), _ev("d1", _dyn("wb1")), _ev("d2", _dyn("wb1"))],
            profile_id="p",
        )
    assert str(exc.value) == (
        "profiles 'p': Wallbox 'wb1' ist dem E-Auto 'a' fest zugeordnet und zugleich für das "
        "dynamische E-Auto 'd1' freigegeben. Eine Wallbox ist entweder fest oder dynamisch."
    )
    # The dynamic conflict is reported before the shared-fixed one.
    with pytest.raises(ValueError, match="zugleich"):
        reject(
            [_ev("a", _fixed("wb1")), _ev("b", _fixed("wb1")), _ev("d", _dyn("wb1"))],
            profile_id="p",
        )


# --- house_sim/archetype_gen.py: _check_canonical / _pack_evs -----------------------------


def _bundle(house: dict, components: dict, read_ids: list[str]):
    from ehal.push_signals import Signal
    from house_sim.contract import ContractBundle

    signals = [Signal(group="g", ehal_id=i, old_name=i, title=i, digital=False) for i in read_ids]
    return ContractBundle(house=house, components=components, read_signals=signals,
                          write_signals=[])


def test_check_canonical():
    from house_sim.archetype_gen import _check_canonical

    comps = {
        "inverters": [{"id": "inv"}, {"id": "lone"}],
        "pv_systems": [{"id": "pv", "inverter_id": "inv"}],
        "batteries": [{"id": "b", "inverter_id": "inv"}, {"id": "ps", "type": "powerstation"}],
    }
    ok_ids = ["inv.inv.sens_inv_power_pv", "ess.b.sens_ess_soc", "ess.b.sens_ess_power"]
    _check_canonical(_bundle({}, comps, ok_ids))
    _check_canonical(_bundle({"plant": {"ehal_bindings": {"sens_grid_power_active": "x"}}},
                             {}, []))
    with pytest.raises(ValueError, match="plant sens_pv_production_active is retired"):
        _check_canonical(
            _bundle({"plant": {"ehal_bindings": {"sens_pv_production_active": "x"}}}, comps,
                    ok_ids)
        )
    with pytest.raises(ValueError, match=r"inverter 'inv' has attached PV but inv\.inv\."):
        _check_canonical(_bundle({}, comps, ok_ids[1:]))
    with pytest.raises(ValueError, match=r"needs ess\.b\.sens_ess_soc activated"):
        _check_canonical(_bundle({}, comps, ok_ids[:1]))
    with pytest.raises(ValueError, match=r"needs ess\.b\.sens_ess_power activated"):
        _check_canonical(_bundle({}, comps, ok_ids[:2]))


def test_pack_evs():
    from house_sim.archetype_gen import _pack_evs

    a = {"id": "a", "type": "ev", "battery_capacity_kwh": 60, "phases": 3,
         "min_current_a": 6, "max_current_a": 16}
    a_copy = dict(a, label="other label")
    b = {"id": " b ", "type": "ev"}
    house = {"profiles": [
        "junk",
        {"consumers": [{"id": "g", "type": "generic"}, a, b]},
        {"consumers": [a_copy]},
        {"consumers": None},
    ]}
    out = _pack_evs(house)
    assert out == [a, b] and out[0] is a
    assert _pack_evs({"profiles": {"x": {"consumers": [a]}}}) == [a]
    assert _pack_evs({}) == []
    with pytest.raises(ValueError) as exc:
        _pack_evs({"profiles": [{"consumers": [a, dict(a, phases=1)]}]})
    assert str(exc.value) == (
        "EV 'a' has different charge data in two house profiles (battery_capacity_kwh, "
        "phases, min_current_a, max_current_a); the simulator models one car per Kennung"
    )


# --- coordinator.py: HouseSimCoordinator.async_load (HA stubbed) --------------------------

_INTEGRATION_DIR = (
    Path(__file__).resolve().parents[1]
    / "house_sim" / "ha_integration" / "custom_components" / "earnie_house_sim"
)


class _HAError(Exception):
    pass


def _stub_homeassistant(monkeypatch) -> None:
    class _Coord:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, *args, **kwargs):
            pass

    mods = {
        "homeassistant": {},
        "homeassistant.config_entries": {"ConfigEntry": object},
        "homeassistant.core": {"HomeAssistant": object},
        "homeassistant.exceptions": {"HomeAssistantError": _HAError},
        "homeassistant.helpers": {},
        "homeassistant.helpers.storage": {"Store": object},
        "homeassistant.helpers.update_coordinator": {
            "DataUpdateCoordinator": _Coord,
            "UpdateFailed": Exception,
        },
        "homeassistant.helpers.device_registry": {"DeviceInfo": dict},
        "homeassistant.util": {"dt": types.SimpleNamespace()},
    }
    for name, attrs in mods.items():
        module = types.ModuleType(name)
        module.__path__ = []  # type: ignore[attr-defined]
        for key, value in attrs.items():
            setattr(module, key, value)
        monkeypatch.setitem(sys.modules, name, module)
    pkg_name = "_wave3c_earnie_house_sim"
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(_INTEGRATION_DIR)]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, pkg_name, pkg)
    for sub in list(sys.modules):
        if sub.startswith(pkg_name + "."):
            monkeypatch.delitem(sys.modules, sub)


@dataclass
class _Physics:
    soc_pct: float = 50.0
    pv_energy_kwh: float = 1.0
    grid_import_energy_kwh: float = 2.0
    grid_export_energy_kwh: float = 3.0
    ess_charge_energy_kwh: float = 4.0
    ess_discharge_energy_kwh: float = 5.0
    temp_c: float = 20.0
    evcs_power_w: float = 0.0
    evcs: Any = None


class _Store:
    def __init__(self, raw):
        self.raw = raw

    async def async_load(self):
        return self.raw


@dataclass
class _Evcs:
    total_power_w: float


@dataclass
class _Pkg:
    house_params: dict = field(default_factory=dict)


def _coordinator(monkeypatch, raw, *, wallbox: bool, evcs_result=None):
    _stub_homeassistant(monkeypatch)
    mod = importlib.import_module("_wave3c_earnie_house_sim.coordinator")
    cls = mod.HouseSimCoordinator
    calls: list = []

    def fake_evcs(saved, *, wallboxes, evs):
        calls.append((saved, wallboxes, evs))
        if isinstance(evcs_result, Exception):
            raise evcs_result
        return evcs_result

    monkeypatch.setattr(mod, "evcs_state_from_dict", fake_evcs)
    monkeypatch.setattr(mod, "parse_wallboxes", lambda p: ("wb", p))
    monkeypatch.setattr(mod, "parse_evs", lambda p: ("ev", p))
    monkeypatch.setattr(cls, "has_wallbox_model", property(lambda self: wallbox))
    coord = cls.__new__(cls)
    coord._store = _Store(raw)
    coord.physics = _Physics()
    coord.package = _Pkg({"k": 1})
    coord.switch_states = {"keep": True}
    coord.select_states = {}
    coord.setpoints = {"old": 1.0}
    coord._last_tick_monotonic = 99.0
    return coord, calls


def test_async_load_not_a_dict(monkeypatch):
    coord, calls = _coordinator(monkeypatch, None, wallbox=True)
    asyncio.run(coord.async_load())
    assert coord._last_tick_monotonic is None
    assert coord.physics == _Physics()
    assert calls == []


def test_async_load_full(monkeypatch):
    raw = {
        "soc_pct": "60",
        "grid_export_energy_kwh": 9,
        "temp_c": None,
        "evcs_power_w": 7,
        "evcs": {"s": 1},
        "switch_states": {"a": 0, 1: "x"},
        "select_states": {"m": 5},
        "setpoints": {"x": "2.5", "bad": "nope", "none": None},
    }
    coord, calls = _coordinator(monkeypatch, raw, wallbox=True, evcs_result=_Evcs(123.0))
    asyncio.run(coord.async_load())
    assert coord.physics == _Physics(
        soc_pct=60.0, grid_export_energy_kwh=9.0, evcs_power_w=123.0, evcs=_Evcs(123.0)
    )
    assert calls == [({"s": 1}, ("wb", {"k": 1}), ("ev", {"k": 1}))]
    assert coord.switch_states == {"keep": True, "a": False, "1": True}
    assert coord.select_states == {"m": "5"}
    assert coord.setpoints == {"old": 1.0, "x": 2.5}
    assert coord._last_tick_monotonic is None


def test_async_load_without_wallbox_model_and_temp(monkeypatch):
    raw = {"temp_c": "7.5", "evcs": {"s": 1}, "setpoints": ["x"], "evcs_power_w": 4}
    coord, calls = _coordinator(monkeypatch, raw, wallbox=False)
    asyncio.run(coord.async_load())
    assert coord.physics == _Physics(temp_c=7.5, evcs_power_w=4.0)
    assert calls == []
    coord2, calls2 = _coordinator(monkeypatch, {"evcs": "x"}, wallbox=True)
    asyncio.run(coord2.async_load())
    assert calls2 == []


def test_async_load_bad_evcs_raises(monkeypatch):
    coord, _ = _coordinator(
        monkeypatch, {"evcs": {"s": 1}}, wallbox=True, evcs_result=ValueError("boom")
    )
    with pytest.raises(_HAError) as exc:
        asyncio.run(coord.async_load())
    assert str(exc.value) == (
        "earnie_house_sim: saved wallbox state does not fit the archetype (boom); "
        "remove and re-add the integration"
    )
    assert isinstance(exc.value.__cause__, ValueError)
    assert coord._last_tick_monotonic == 99.0


# --- simulation/load_consistency.py: profile_spec_vs_reference ----------------------------


def test_profile_spec_vs_reference_message(monkeypatch):
    import house_config.planning_flex_bridge as bridge
    import house_config.planning_flex_overlays as overlays
    import data.consumption_profiles as cp
    from simulation.load_consistency import profile_spec_vs_reference

    flex = [{"id": "big"}, {"id": "small"}, {"id": "tiny_rel"}, {"id": "near"}]
    monkeypatch.setattr(bridge, "collect_planning_flex_consumers", lambda p: flex)
    monkeypatch.setattr(bridge, "milp_flex_thermal_annual_ids", lambda f: set())
    monkeypatch.setattr(
        bridge,
        "resolve_profile_spec_flex_targets",
        lambda f, p, slots, window_end, climate: {
            "big": 10.0, "small": 0.55, "tiny_rel": 101.0, "near": 52.5
        },
    )
    monkeypatch.setattr(overlays, "house_profile_baseload_overlay", lambda *a, **k: [0.0, 0.0])
    monkeypatch.setattr(overlays, "profile_flat_baseload_kw", lambda p: 1.0)
    kw = {"big": 100.0, "small": 1.0, "tiny_rel": 100.0, "near": 100.0, "base": 5.0}
    monkeypatch.setattr(
        cp, "modeled_consumer_kw_at_datetime", lambda c, slot, climate: kw[c["id"]]
    )
    profile = {"consumers": [{"id": cid} for cid in kw]}
    slots = [datetime(2026, 1, 1, h) for h in range(2)]
    res = profile_spec_vs_reference(
        profile, [datetime(2026, 1, 2)] * 2, window_for_anchor=lambda a: (slots, a)
    )
    assert res["status"] == "deviation"
    assert res["consumers"] == [
        ("big", 100.0, 20.0),
        ("near", 100.0, 105.0),
        ("small", 1.0, 1.1),
        ("tiny_rel", 100.0, 202.0),
    ]
    assert res["message"] == (
        f"Optimierungs-Last ({res['spec_kwh']:.0f} kWh) weicht um "
        f"{res['deviation_rel']:+.1%} von der Referenz-Last ({res['reference_kwh']:.0f} kWh) ab. "
        "big: Plan-Ziel 20 statt 100 kWh (-80); tiny_rel: Plan-Ziel 202 statt 100 kWh (+102). "
        "Prüfe Dauer, Startzeit und Verschiebung der genannten Verbraucher "
        "(Lauf muss in das Startfenster passen)."
    )
    ok = profile_spec_vs_reference(
        profile, [datetime(2026, 1, 2)], window_for_anchor=lambda a: (slots, a), tolerance=10.0
    )
    assert ok["status"] == "ok" and ok["message"] is None
    empty = profile_spec_vs_reference(
        {"consumers": []}, [datetime(2026, 1, 2)], window_for_anchor=lambda a: ([], a)
    )
    assert empty["deviation_rel"] == 0.0


def test_normalize_consumer_generic_manual_snapshot():
    from house_config.profiles_consumers import _normalize_consumer

    spec = _normalize_consumer(
        {
            "id": "wm",
            "type": "generic",
            "id_locked": False,
            "id_provisional_label": "x",
            "earnie_role": "manual",
            "schedule": {"runs_per_week": 5, "duration_h": 2.0, "start_hour": 15,
                         "start_shift_h": 4},
        },
        0,
        "home",
    )
    assert list(spec) == [
        "id", "label", "type", "nominal_power_kw", "profile_csv", "use_profile_csv",
        "absent_mode_enabled", "internal_gain_factor", "id_locked", "id_provisional_label",
        "schedule", "annual_kwh", "earnie_role", "appliance_recommendation",
    ]
    assert spec["appliance_recommendation"] == {
        "mode": "advice", "power_source": "manual", "default_power_kw": 0.0
    }
    assert spec["schedule"]["start_shift_h"] == 4.0
