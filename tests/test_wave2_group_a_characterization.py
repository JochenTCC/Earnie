"""Characterization tests for the complexity-gate wave 2 splits (group A).

Inputs -> today's output for functions split to cognitive complexity <= 15
(internal doc ``complexity-gate-15`` § 3.4). Written and run green before the split.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

# --- data.eu_market_features.compute_country_shares ---------------------------------


def _random_year_frames(seed: int = 7) -> dict[str, pd.DataFrame]:
    from data.eu_market_features import GENERATION_COUNTRIES

    rng = np.random.default_rng(seed)
    index = pd.date_range("2025-01-01", "2025-12-31 23:00", freq="h", tz="Europe/Vienna")
    frames = {}
    for country in GENERATION_COUNTRIES:
        solar = rng.uniform(0.0, 300.0, len(index))
        solar[(index.hour < 6) | (index.hour > 19)] = 0.0
        frames[country] = pd.DataFrame(
            {
                "wind_mw": rng.uniform(0.0, 500.0, len(index)),
                "solar_mw": solar,
                "load_mw": rng.uniform(500.0, 2000.0, len(index)),
                "residual_load_mw": rng.uniform(-200.0, 1500.0, len(index)),
            },
            index=index,
        )
    return frames


def _digest(payload) -> str:
    return hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()


def test_country_shares_digest_on_random_year():
    from data.eu_market_features import compute_country_shares

    shares = compute_country_shares(
        _random_year_frames(), range_start=date(2025, 1, 1), range_end=date(2026, 1, 1)
    )
    payload = shares.to_dict()
    assert payload["range_start"] == "2025-01-01"
    assert payload["range_end"] == "2026-01-01"
    assert list(payload["countries"]) == list(
        __import__("data.eu_market_features", fromlist=["x"]).GENERATION_COUNTRIES
    )
    assert _digest(payload) == COUNTRY_SHARES_DIGEST


COUNTRY_SHARES_DIGEST = "850d104b06c6bc3ea54486cded2ad5cff84c952ce79051187fb6383422e124c0"


def test_country_shares_missing_country_raises():
    from data.eu_market_features import GENERATION_COUNTRIES, compute_country_shares

    frames = _random_year_frames()
    del frames[GENERATION_COUNTRIES[1]]
    del frames[GENERATION_COUNTRIES[-1]]
    with pytest.raises(ValueError) as err:
        compute_country_shares(frames, range_start=date(2025, 1, 1), range_end=date(2026, 1, 1))
    assert str(err.value) == (
        f"Länderanteile: keine Daten für {GENERATION_COUNTRIES[1]}, {GENERATION_COUNTRIES[-1]}."
    )


def test_country_shares_missing_month_raises():
    from data.eu_market_features import GENERATION_COUNTRIES, compute_country_shares

    frames = _random_year_frames()
    country = GENERATION_COUNTRIES[0]
    frame = frames[country].copy()
    frame.loc[frame.index.month == 4, "solar_mw"] = np.nan
    frames[country] = frame
    with pytest.raises(ValueError) as err:
        compute_country_shares(frames, range_start=date(2025, 1, 1), range_end=date(2026, 1, 1))
    assert str(err.value) == (
        "Länderanteile: solar_mw deckt nur die Monate [1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12] "
        "ab (alle 12 nötig)."
    )


def test_country_shares_missing_hour_raises():
    from data.eu_market_features import GENERATION_COUNTRIES, compute_country_shares

    frames = _random_year_frames()
    country = GENERATION_COUNTRIES[2]
    frame = frames[country].copy()
    frame.loc[(frame.index.month == 3) & (frame.index.hour == 5), "load_mw"] = np.nan
    frames[country] = frame
    with pytest.raises(ValueError) as err:
        compute_country_shares(frames, range_start=date(2025, 1, 1), range_end=date(2026, 1, 1))
    assert str(err.value) == "Länderanteile: load_mw ohne Daten für Monat 3, Stunde 5."


# --- ehal.push_signals --------------------------------------------------------------


def _house_and_components():
    house = {
        "plant": {"ehal_bindings": {"sens_grid_power_active": "Grid", "set_x": None}},
        "profiles": {
            "p1": {
                "consumers": [
                    {
                        "id": "waermepumpe",
                        "type": "heat_pump",
                        "ehal_bindings": {"sens_power_act": "WP", "set_power": ""},
                    },
                    {"id": None, "type": None, "ehal_bindings": None},
                    {"id": "e_auto", "type": "ev", "ehal_bindings": {"sens_evcs_soc": 7}},
                ]
            },
            "p2": {"consumers": []},
        },
    }
    components = {
        "batteries": [{"id": "bat1", "ehal_bindings": {"sens_ess_soc": "SOC"}}, {"id": None}],
        "inverters": [{"id": "wr1", "ehal_bindings": {"set_inv_limit": "Lim"}}],
        "pv_systems": [{"id": "pv1", "ehal_bindings": {"sens_pv_power": None}}],
    }
    return house, components


def _patch_rods_and_chargers(monkeypatch):
    import house_config.heating_rod_bindings as rods
    import house_config.wallboxes as wallboxes

    monkeypatch.setattr(
        rods,
        "rod_binding_entities",
        lambda consumers: [
            {"id": f"rod_{c['id']}", "type": "heating_rod", "ehal_bindings": {"set_rod": "R"}}
            for c in consumers
            if c.get("type") == "heat_pump"
        ],
    )
    monkeypatch.setattr(
        wallboxes,
        "dynamic_charger_consumers",
        lambda house, components: [
            {"id": "wb1", "type": "ev", "ehal_bindings": {"set_evcs_max_current": "I", "x": None}}
        ],
    )


def test_binding_entries_order_and_shape(monkeypatch):
    from ehal.push_signals import binding_entries

    _patch_rods_and_chargers(monkeypatch)
    house, components = _house_and_components()
    assert binding_entries(house, components) == [
        ("plant", "plant", "", "sens_grid_power_active", "Grid"),
        ("plant", "plant", "", "set_x", ""),
        ("consumer", "waermepumpe", "heat_pump", "sens_power_act", "WP"),
        ("consumer", "waermepumpe", "heat_pump", "set_power", ""),
        ("consumer", "e_auto", "ev", "sens_evcs_soc", "7"),
        ("consumer", "rod_waermepumpe", "heating_rod", "set_rod", "R"),
        ("consumer", "wb1", "ev", "set_evcs_max_current", "I"),
        ("consumer", "wb1", "ev", "x", ""),
        ("battery", "bat1", "", "sens_ess_soc", "SOC"),
        ("inverter", "wr1", "", "set_inv_limit", "Lim"),
        ("pv_system", "pv1", "", "sens_pv_power", ""),
    ]


def test_binding_entries_profiles_as_list_and_empty_docs(monkeypatch):
    from ehal.push_signals import binding_entries

    _patch_rods_and_chargers(monkeypatch)
    house = {
        "plant": None,
        "profiles": [{"consumers": [{"id": "c", "type": "t", "ehal_bindings": {"f": "n"}}]}],
    }
    assert binding_entries(house, {}) == [
        ("consumer", "c", "t", "f", "n"),
        ("consumer", "wb1", "ev", "set_evcs_max_current", "I"),
        ("consumer", "wb1", "ev", "x", ""),
    ]
    assert binding_entries({}, {"batteries": []}) == [
        ("consumer", "wb1", "ev", "set_evcs_max_current", "I"),
        ("consumer", "wb1", "ev", "x", ""),
    ]


def test_signals_from_entries_dedupe_titles_skip_and_reject(monkeypatch):
    import ehal.push_signals as ps

    entries = [
        ("plant", "plant", "", "sens_a", ""),
        ("plant", "plant", "", "sens_a", " Named "),
        ("plant", "plant", "", "sens_a", "Other"),
        ("plant", "plant", "", "set_ignored", "S"),
        ("battery", "b1", "", "sens_b", None),
        ("consumer", "pool_filter", "", "sens_c", "C"),
        ("consumer", "zz", "", "sens_skip", "K"),
    ]
    monkeypatch.setattr(ps, "SKIP_KINDS", frozenset({"sens_skip"}))
    signals = ps._signals_from_entries(
        entries,
        accept_field=lambda f: f.startswith("sens_"),
        title_fn=lambda ehal_id: "T",
        validate_id=lambda ehal_id: True,
        reject_msg="bad {ehal_id} {kind} {entity_id}",
    )
    assert [(s.group, s.ehal_id, s.old_name, s.title, s.digital) for s in signals] == [
        ("Plant", ps.pilot_id("plant", "plant", "sens_a"), "Named", "T", False),
        ("Batterie_b1", ps.pilot_id("battery", "b1", "sens_b"), ps.pilot_id("battery", "b1", "sens_b"), "T_2", False),
        ("Pool", ps.pilot_id("consumer", "pool_filter", "sens_c"), "C", "T_3", False),
    ]
    with pytest.raises(ValueError) as err:
        ps._signals_from_entries(
            entries[:1],
            accept_field=lambda f: True,
            title_fn=lambda ehal_id: "T",
            validate_id=lambda ehal_id: False,
            reject_msg="bad {ehal_id} {kind} {entity_id}",
        )
    assert str(err.value) == f"bad {ps.pilot_id('plant', 'plant', 'sens_a')} plant plant"


def test_signals_from_entries_named_first_keeps_name():
    import ehal.push_signals as ps

    signals = ps._signals_from_entries(
        [("plant", "plant", "", "sens_a", "First"), ("plant", "plant", "", "sens_a", "Second")],
        accept_field=lambda f: True,
        title_fn=ps.title_from_qualified_id,
        validate_id=lambda ehal_id: True,
        reject_msg="",
    )
    assert [(s.old_name, s.title) for s in signals] == [
        ("First", ps.title_from_qualified_id(ps.pilot_id("plant", "plant", "sens_a")))
    ]


# --- settings.flexible_consumers.consumer_has_daily_target --------------------------

_SCHED_ON = {"enabled": True, "battery_capacity_kwh": 50.0, "weekday": {"daily_rest_soc": 30}}


@pytest.mark.parametrize(
    ("consumer", "expected"),
    [
        ({"generic_flex_window": {"x": 1}}, True),
        ({"daily_target_source": "thermal_annual"}, True),
        ({"daily_target_source": "heating_rod"}, True),
        ({"daily_target_source": "historical", "charging_schedule": _SCHED_ON}, False),
        (
            {
                "daily_target_source": "historical",
                "charging_schedule": _SCHED_ON,
                "path_historical_log": "x.csv",
            },
            True,
        ),
        ({"daily_target_source": "loxone", "charging_schedule": {"enabled": True}}, True),
        ({"charging_schedule": _SCHED_ON}, True),
        (
            {
                "charging_schedule": {
                    "enabled": True,
                    "battery_capacity_kwh": 50.0,
                    "weekend": {"daily_rest_soc": 0},
                }
            },
            True,
        ),
        (
            {
                "charging_schedule": {
                    "enabled": True,
                    "battery_capacity_kwh": 50.0,
                    "weekday": None,
                    "weekend": {},
                }
            },
            False,
        ),
        (
            {"charging_schedule": {"enabled": True, "battery_capacity_kwh": None, "weekday": {"daily_rest_soc": 3}}},
            False,
        ),
        ({"charging_schedule": {"enabled": False, "battery_capacity_kwh": 50.0, "weekday": {"daily_rest_soc": 3}}}, False),
        ({"charging_schedule": _SCHED_ON, "daily_target_source": "thermal"}, True),
        ({"daily_target_source": "historical"}, True),
        ({"daily_target_source": "loxone"}, True),
        ({"daily_target_source": "loxone_remaining_hours"}, True),
        ({"daily_target_source": "thermal"}, True),
        ({"daily_target_kwh": 3.5}, True),
        ({"daily_target_kwh": 0}, False),
        ({"daily_target_kwh": None}, False),
        ({"daily_target_source": "config", "charging_schedule": {"enabled": True}}, False),
        ({}, False),
    ],
)
def test_consumer_has_daily_target(consumer, expected):
    from settings.flexible_consumers import consumer_has_daily_target

    assert consumer_has_daily_target(consumer) is expected


# --- house_sim.core.archetype -------------------------------------------------------


def _write_archetype(root, *, entities, ehal_map, house_params, pv):
    root.mkdir(parents=True)
    (root / "entities.json").write_text(json.dumps(entities), encoding="utf-8")
    (root / "ehal.ha.entities.json").write_text(json.dumps(ehal_map), encoding="utf-8")
    (root / "house_params.json").write_text(json.dumps(house_params), encoding="utf-8")
    (root / "pv_series.json").write_text(json.dumps(pv), encoding="utf-8")


def test_load_archetype_dict_shapes(tmp_path):
    from house_sim.core.archetype import load_archetype

    _write_archetype(
        tmp_path / "a",
        entities={"entities": [{"entity_id": "sensor.x"}], "devices": [{"id": "d"}]},
        ehal_map={
            "entities": {"sens_a": "sensor.x", "sens_b": "  ", "sign": "ignored"},
            "sign": {"sens_a": "negate"},
        },
        house_params={"k": 1},
        pv={"pv_kw": [1, "2.5"]},
    )
    pkg = load_archetype("a", fixtures_dir=tmp_path)
    assert pkg.entities == [{"entity_id": "sensor.x"}]
    assert pkg.devices == [{"id": "d"}]
    assert pkg.ehal_entities == {"sens_a": "sensor.x"}
    assert pkg.ehal_sign == {"sens_a": "negate"}
    assert pkg.house_params == {"k": 1}
    assert pkg.pv_series_kw == [1.0, 2.5]
    assert pkg.root == tmp_path / "a"
    assert pkg.name == "a"


def test_load_archetype_list_shapes_and_flat_map(tmp_path):
    from house_sim.core.archetype import load_archetype

    _write_archetype(
        tmp_path / "b",
        entities=[{"entity_id": "sensor.y"}],
        ehal_map={"sens_a": "sensor.y", "sign": ["x"]},
        house_params={},
        pv=[0.5],
    )
    pkg = load_archetype("b", fixtures_dir=tmp_path)
    assert pkg.entities == [{"entity_id": "sensor.y"}]
    assert pkg.devices == []
    assert pkg.ehal_entities == {"sens_a": "sensor.y"}
    assert pkg.ehal_sign == {}
    assert pkg.pv_series_kw == [0.5]


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"entities": "x"}, "entities.json must be a list or {entities: [...]}: "),
        ({"ehal_map": []}, "ehal.ha.entities.json must be an object"),
        ({"house_params": []}, "house_params.json must be an object"),
        ({"pv": "x"}, "pv_series.json must be a list or {kw: [...]}"),
        ({"pv": {"kw": []}}, "pv_series.json is empty: "),
    ],
)
def test_load_archetype_errors(tmp_path, override, message):
    from house_sim.core.archetype import load_archetype

    kwargs = {
        "entities": [],
        "ehal_map": {},
        "house_params": {},
        "pv": [1.0],
        **override,
    }
    _write_archetype(tmp_path / "c", **kwargs)
    with pytest.raises(ValueError) as err:
        load_archetype("c", fixtures_dir=tmp_path)
    assert str(err.value).startswith(message)


def test_load_archetype_missing_dir(tmp_path):
    from house_sim.core.archetype import load_archetype

    with pytest.raises(FileNotFoundError):
        load_archetype("nope", fixtures_dir=tmp_path)


def _package(**overrides):
    from pathlib import Path

    from house_sim.core.archetype import ArchetypePackage

    base = {
        "name": "t",
        "root": Path("."),
        "entities": [
            {"entity_id": "sensor.pv", "attributes": {"unit_of_measurement": "kW"}},
            {"entity_id": "sensor.grid", "attributes": {"unit_of_measurement": "W"}},
            {"entity_id": "sensor.soc", "attributes": {"unit_of_measurement": "%"}},
            {"entity_id": "sensor.ev", "attributes": {"unit_of_measurement": "W"}},
            {"entity_id": "sensor.chg", "attributes": {"unit_of_measurement": "Wh"}},
            {"entity_id": "sensor.imp", "attributes": {"unit_of_measurement": "kW"}},
        ],
        "ehal_entities": {
            "sens_pv_production_active": "sensor.pv",
            "sens_grid_power_active": "sensor.grid",
            "ess.bat1.sens_ess_soc": "sensor.soc",
            "sens_evcs_active_power": "sensor.ev",
        },
        "ehal_sign": {"sens_grid_power_active": "negate", "sens_ess_soc": "negate"},
        "house_params": {
            "battery_energy_entities": {"charge": "sensor.chg", "discharge": ""},
            "derived_entities": {"sensor.imp": "grid_import_power_w", "sensor.exp": "grid_export_power_w"},
        },
        "pv_series_kw": [1.0],
        "devices": [],
    }
    base.update(overrides)
    return ArchetypePackage(**base)


def test_physics_entity_values_units_signs_and_derived():
    from house_sim.core.archetype import physics_entity_values

    physics = {
        "pv_kw": 2.5,
        "grid_power_w": -1200.0,
        "soc_pct": 55.0,
        "evcs_power_w": 3000.0,
        "ess_charge_energy_kwh": 1.25,
        "ess_discharge_energy_kwh": 9.0,
    }
    out = physics_entity_values(_package(), physics)
    assert out == {
        "sensor.pv": (2.5, "kw"),
        "sensor.soc": (55.0, "%"),
        "sensor.grid": (1200.0, "w"),
        "sensor.ev": (3000.0, "w"),
        "sensor.chg": (1250.0, "wh"),
        "sensor.imp": (0.0, "kw"),
        "sensor.exp": (1200.0, ""),
    }
    assert list(out) == ["sensor.pv", "sensor.soc", "sensor.grid", "sensor.ev", "sensor.chg", "sensor.imp", "sensor.exp"]


def test_physics_entity_values_without_derived_and_missing_keys():
    from house_sim.core.archetype import physics_entity_values

    pkg = _package(house_params={"derived_entities": {}})
    assert physics_entity_values(pkg, {"pv_kw": 1.0}) == {"sensor.pv": (1.0, "kw")}
    pkg = _package(house_params={"derived_entities": ["x"]})
    assert physics_entity_values(pkg, {}) == {}


def test_physics_entity_values_unknown_derived_key():
    from house_sim.core.archetype import physics_entity_values

    pkg = _package(house_params={"derived_entities": {"sensor.imp": "bogus"}})
    with pytest.raises(ValueError) as err:
        physics_entity_values(pkg, {})
    assert str(err.value) == "Unknown derived physics key 'bogus' for sensor.imp"


def test_physics_entity_values_wallbox_model_skips_flat_evcs(monkeypatch):
    import house_sim.core.archetype as arch

    monkeypatch.setattr(arch, "has_wallbox_model", lambda params: True)
    pkg = _package(house_params={})
    assert arch.physics_entity_values(pkg, {"evcs_power_w": 10.0, "pv_kw": 1.0}) == {
        "sensor.pv": (1.0, "kw")
    }


# --- house_sim.core.evcs.apply_events -----------------------------------------------


def _evcs_fixture():
    from house_sim.core.evcs import EvParams, WallboxParams

    wallboxes = (
        WallboxParams(id="wb1", voltage_v=230.0, phases=3, min_current_a=6.0, max_current_a=16.0),
        WallboxParams(id="wb2", voltage_v=230.0, phases=1, min_current_a=6.0, max_current_a=32.0),
    )
    evs = (
        EvParams(id="car1", capacity_kwh=60.0, initial_soc_pct=40.0, min_current_a=6.0, max_current_a=16.0, phases=3),
        EvParams(id="car2", capacity_kwh=40.0, initial_soc_pct=20.0, min_current_a=6.0, max_current_a=16.0, phases=1),
    )
    return wallboxes, evs


def test_apply_events_sequence():
    from house_sim.core.evcs import EvcsEvent, EvcsState, apply_events

    wallboxes, evs = _evcs_fixture()
    state = EvcsState(ev_at_wallbox={"wb2": "car2"}, ev_soc_pct={"car2": 33.0}, wallbox_power_w={"wb2": 5.0})
    out = apply_events(
        state,
        [
            EvcsEvent(wallbox_id="wb1", ev_id="car1", soc_pct=55),
            EvcsEvent(wallbox_id="wb1", ev_id="car1"),
            EvcsEvent(wallbox_id="wb2"),
            EvcsEvent(wallbox_id="wb2"),
            EvcsEvent(wallbox_id="wb2", ev_id="car2", soc_pct=0),
            EvcsEvent(wallbox_id="wb2", ev_id="car2", soc_pct=100.0),
        ],
        wallboxes=wallboxes,
        evs=evs,
    )
    assert dict(out.ev_at_wallbox) == {"wb1": "car1", "wb2": "car2"}
    assert dict(out.ev_soc_pct) == {"car2": 100.0, "car1": 55.0}
    assert dict(out.wallbox_power_w) == {"wb2": 5.0}
    assert dict(state.ev_at_wallbox) == {"wb2": "car2"}


@pytest.mark.parametrize(
    ("events", "message"),
    [
        ([("wbX", None, None)], "Unknown wallbox 'wbX'"),
        ([("wb1", "carX", None)], "Unknown EV 'carX'"),
        ([("wb2", "car1", None)], "Wallbox 'wb2' already has EV 'car2' plugged in"),
        ([("wb1", "car2", None)], "EV 'car2' is already plugged into 'wb2'"),
        ([("wb1", "car1", 100.5)], "soc_pct must be within 0..100"),
        ([("wb1", "car1", -0.1)], "soc_pct must be within 0..100"),
    ],
)
def test_apply_events_errors(events, message):
    from house_sim.core.evcs import EvcsEvent, EvcsState, apply_events

    wallboxes, evs = _evcs_fixture()
    state = EvcsState(ev_at_wallbox={"wb2": "car2"})
    with pytest.raises(ValueError) as err:
        apply_events(
            state,
            [EvcsEvent(wallbox_id=w, ev_id=e, soc_pct=s) for w, e, s in events],
            wallboxes=wallboxes,
            evs=evs,
        )
    assert str(err.value) == message


# --- house_sim.state_store.StateStore.apply_service ---------------------------------


def _store():
    from house_sim.state_store import StateStore

    return StateStore(
        [
            {"entity_id": "number.limit", "state": "5", "attributes": {"min": 0, "max": 10}},
            {"entity_id": "number.free", "state": "1", "attributes": {}},
            {"entity_id": "input_number.lo", "state": "1", "attributes": {"min": "2"}},
            {"entity_id": "select.mode", "state": "a", "attributes": {"options": ["a", 2]}},
            {"entity_id": "select.any", "state": "a", "attributes": {"options": "a"}},
        ]
    )


@pytest.mark.parametrize(
    ("domain", "service", "data", "result", "entity", "state"),
    [
        ("Number ", " SET_VALUE", {"entity_id": "number.limit", "value": "7.5"}, (200, "ok"), "number.limit", "7.5"),
        ("number", "set_value", {"entity_id": "number.limit", "value": 10}, (200, "ok"), "number.limit", "10"),
        ("number", "set_value", {"entity_id": "number.limit", "value": 11}, (400, "Value 11.0 out of range [0, 10] for number.limit"), "number.limit", "5"),
        ("number", "set_value", {"entity_id": "number.limit", "value": -1}, (400, "Value -1.0 out of range [0, 10] for number.limit"), "number.limit", "5"),
        ("number", "set_value", {"entity_id": "number.limit", "value": "x"}, (400, "Non-numeric value for number.limit"), "number.limit", "5"),
        ("number", "set_value", {"entity_id": "number.limit", "value": None}, (400, "Non-numeric value for number.limit"), "number.limit", "5"),
        ("number", "set_value", {"entity_id": "number.limit"}, (400, "Missing value"), "number.limit", "5"),
        ("number", "set_value", {"entity_id": "number.free", "value": 1e9}, (200, "ok"), "number.free", "1000000000.0"),
        ("input_number", "set_value", {"entity_id": "input_number.lo", "value": 1}, (400, "Value 1.0 out of range [2, None] for input_number.lo"), "input_number.lo", "1"),
        ("select", "select_option", {"entity_id": "select.mode", "option": 2}, (200, "ok"), "select.mode", "2"),
        ("select", "select_option", {"entity_id": "select.mode", "option": "b"}, (400, "Invalid option 'b' for select.mode"), "select.mode", "a"),
        ("select", "select_option", {"entity_id": "select.mode"}, (400, "Missing option"), "select.mode", "a"),
        ("select", "select_option", {"entity_id": "select.any", "option": "zz"}, (200, "ok"), "select.any", "zz"),
        ("select", "select_option", {"entity_id": "select.missing", "option": "a"}, (404, "Unknown entity select.missing"), "select.mode", "a"),
        ("select", "select_option", {"entity_id": "number.limit", "option": "a"}, (400, "Entity domain mismatch for number.limit"), "number.limit", "5"),
        ("select", "select_option", {"entity_id": "  "}, (400, "Missing entity_id"), "select.mode", "a"),
        ("select", "select_option", {}, (400, "Missing entity_id"), "select.mode", "a"),
        ("light", "turn_on", {"entity_id": "light.x"}, (400, "Unsupported service light.turn_on"), "select.mode", "a"),
    ],
)
def test_apply_service(domain, service, data, result, entity, state):
    store = _store()
    assert store.apply_service(domain, service, data) == result
    assert store.get(entity)["state"] == state


def test_apply_service_forced_and_huawei():
    store = _store()
    assert store.apply_service("huawei_solar", "forcible_charge", {}) == (400, "Missing device_id")
    store.force_service_status(503)
    assert store.apply_service("light", "x", {}) == (503, "Forced HTTP 503")


# --- ui.tariff_filter_helpers.filter_tariffs ----------------------------------------


def test_filter_tariffs_axes():
    from ui.tariff_filter_helpers import EXPORT_MONTHLY_UI_TYPES, filter_tariffs

    monthly = sorted(EXPORT_MONTHLY_UI_TYPES)
    tariffs = [
        {"id": 1, "land": " at ", "type": "Fixed"},
        {"id": 2, "land": "DE", "type": "dynamic"},
        {"id": 3, "land": None, "type": None},
        {"id": 4, "land": "AT", "type": monthly[0]},
        {"id": 5, "land": "AT", "type": "fixed_export"},
    ]
    ids = lambda items: [t["id"] for t in items]  # noqa: E731
    assert ids(filter_tariffs(tariffs)) == [1, 2, 3, 4, 5]
    assert ids(filter_tariffs(tariffs, land=" at", tariff_type="  ")) == [1, 4, 5]
    assert ids(filter_tariffs(tariffs, tariff_type="FIXED ")) == [1]
    assert ids(filter_tariffs(tariffs, tariff_type=monthly[0])) == [4]
    assert ids(filter_tariffs(tariffs, tariff_type=" MONTHLY_TABLE", kind="export")) == [4]
    assert ids(filter_tariffs(tariffs, tariff_type="fixed_export", kind="export")) == [5]
    assert ids(filter_tariffs(tariffs, land="AT", tariff_type="fixed", kind="export")) == [1]
    assert ids(filter_tariffs(tariffs, land="CH")) == []
    assert ids(filter_tariffs(tariffs, tariff_type="dynamic", kind="import")) == [2]


# --- ui.house_config_entities_io ----------------------------------------------------


def test_inverter_save_spec_defaults_and_existing():
    from house_config.entity_id_lock import ID_LOCKED_KEY
    from house_config.inverter import DEFAULT_INVERTER_EFFICIENCY
    from ui.house_config_entities_io import _inverter_save_spec

    spec = _inverter_save_spec({}, None, entity_id="wr", label="", id_locked=False)
    assert list(spec.items()) == [
        ("id", "wr"),
        ("label", "wr"),
        ("type", "hybrid"),
        ("ac_connection", "grid_tied"),
        ("control", "full"),
        ("efficiency", float(DEFAULT_INVERTER_EFFICIENCY)),
        (ID_LOCKED_KEY, False),
    ]
    existing = {"efficiency": 0.91, "regulates_on": "grid", "owned_by": " ps1 "}
    spec = _inverter_save_spec(
        {
            "efficiency": "",
            "type": " PV ",
            "ac_connection": "Backup",
            "control": "Read_Only",
            "max_ac_power_kw": "5",
            "max_pv_input_kw": "",
            "max_ac_charge_kw": None,
            "regulates_on": "",
            "owned_by": "",
        },
        existing,
        entity_id="wr",
        label="WR",
        id_locked=True,
    )
    assert list(spec.items()) == [
        ("id", "wr"),
        ("label", "WR"),
        ("type", "pv"),
        ("ac_connection", "backup"),
        ("control", "read_only"),
        ("efficiency", 0.91),
        (ID_LOCKED_KEY, True),
        ("max_ac_power_kw", 5.0),
        ("regulates_on", "grid"),
        ("owned_by", "ps1"),
    ]
    spec = _inverter_save_spec(
        {"efficiency": 0.8, "regulates_on": "x", "owned_by": "me", "max_ac_charge_kw": 2},
        {"efficiency": "", "regulates_on": "", "owned_by": None},
        entity_id="w",
        label="L",
        id_locked=True,
    )
    assert spec["efficiency"] == 0.8
    assert spec["max_ac_charge_kw"] == 2.0
    assert spec["regulates_on"] == "x"
    assert spec["owned_by"] == "me"
    spec = _inverter_save_spec(
        {}, {"efficiency": None, "regulates_on": None}, entity_id="w", label="L", id_locked=True
    )
    assert spec["efficiency"] == float(DEFAULT_INVERTER_EFFICIENCY)
    assert "regulates_on" not in spec and "owned_by" not in spec


class _FakeIo:
    def __init__(self, doc):
        self.doc = doc
        self.saved: list = []
        self.events: list = []

    def load_backtesting_scenarios_raw(self):
        return self.doc

    def save_backtesting_scenarios(self, doc):
        self.saved.append(json.loads(json.dumps(doc)))
        self.events.append("save_scenarios")

    def deferred_reinit(self):
        from contextlib import contextmanager

        @contextmanager
        def _cm():
            self.events.append("enter")
            yield
            self.events.append("exit")

        return _cm()


def _patch_io(monkeypatch, fake):
    import ui.house_config_io as io_mod

    for name in ("load_backtesting_scenarios_raw", "save_backtesting_scenarios", "deferred_reinit"):
        monkeypatch.setattr(io_mod, name, getattr(fake, name))


def _scenarios_doc():
    return {
        "scenarios": [
            "junk",
            {"id": "no_settings"},
            {"id": "s0", "settings": "x"},
            {"id": "s1", "settings": {"pv_system_ids": ["a", " b ", "", None, "a"]}},
            {"id": "s2", "settings": {"pv_system_ids": "a"}},
            {"id": "s3", "settings": {"pv_system_ids": ["b", "c"]}},
            {"id": "s4", "settings": {"pv_system_ids": ["c"]}},
            {"id": "s5", "settings": {"pv_system_id": "a"}},
        ]
    }


def test_rewrite_id_list_in_scenarios(monkeypatch):
    import ui.house_config_entities_io as ent

    fake = _FakeIo(_scenarios_doc())
    _patch_io(monkeypatch, fake)
    assert ent._rewrite_id_list_in_scenarios("pv_system_ids", "a", "b") is True
    assert len(fake.saved) == 1
    assert fake.saved[0]["scenarios"][3]["settings"] == {"pv_system_ids": ["b"]}
    assert fake.saved[0]["scenarios"][4]["settings"] == {"pv_system_ids": "a"}
    assert fake.saved[0]["scenarios"][5]["settings"] == {"pv_system_ids": ["b", "c"]}
    assert fake.saved[0]["scenarios"][7]["settings"] == {"pv_system_id": "a"}

    # Today a list that only needed strip/dedupe counts as changed too.
    fake = _FakeIo(_scenarios_doc())
    _patch_io(monkeypatch, fake)
    assert ent._rewrite_id_list_in_scenarios("pv_system_ids", "zz", "yy") is True
    assert fake.saved[0]["scenarios"][3]["settings"] == {"pv_system_ids": ["a", "b"]}
    fake = _FakeIo({"scenarios": [{"settings": {"k": ["a", "c"]}}]})
    _patch_io(monkeypatch, fake)
    assert ent._rewrite_id_list_in_scenarios("k", "zz", "yy") is False
    assert fake.saved == []
    # Strip/drop of blanks alone without a replacement is not a change.
    fake = _FakeIo({"scenarios": [{"settings": {"k": [" a", None]}}]})
    _patch_io(monkeypatch, fake)
    assert ent._rewrite_id_list_in_scenarios("k", "q", "r") is False
    for args in (("k", "", "b"), ("k", "a", ""), ("k", "a", "a")):
        assert ent._rewrite_id_list_in_scenarios(*args) is False
    fake = _FakeIo({})
    _patch_io(monkeypatch, fake)
    assert ent._rewrite_id_list_in_scenarios("k", "a", "b") is False


def test_delete_pv_system_scrubs_scenarios(monkeypatch):
    import ui.house_config_entities_io as ent

    saved: list = []
    doc = _scenarios_doc()
    doc["scenarios"][7] = {"id": "s5", "settings": {"pv_system_ids": ["a"], "x": 1}}
    fake = _FakeIo(doc)
    _patch_io(monkeypatch, fake)
    monkeypatch.setattr(
        ent,
        "_load_components_document",
        lambda: {"pv_systems": [{"id": "a"}, {"id": " b"}], "inverters": []},
    )
    monkeypatch.setattr(
        ent, "_save_components_document", lambda data: (saved.append(data), fake.events.append("save_comp"))
    )
    ent.delete_pv_system(" a ")
    assert saved == [{"pv_systems": [{"id": " b"}], "inverters": []}]
    assert fake.events == ["enter", "save_comp", "save_scenarios", "exit"]
    scen = fake.saved[0]["scenarios"]
    assert scen[3]["settings"] == {"pv_system_ids": ["b"]}
    assert scen[4]["settings"] == {"pv_system_ids": "a"}
    assert scen[5]["settings"] == {"pv_system_ids": ["b", "c"]}
    assert scen[7]["settings"] == {"x": 1}

    fake = _FakeIo({"scenarios": [{"settings": {"pv_system_ids": ["b"]}}]})
    _patch_io(monkeypatch, fake)
    ent.delete_pv_system("a")
    assert fake.events == ["enter", "save_comp", "exit"]

    fake = _FakeIo({"scenarios": [{"settings": {"pv_system_id": "a"}}]})
    _patch_io(monkeypatch, fake)
    with pytest.raises(ValueError, match="pv_system_id ist nicht mehr"):
        ent.delete_pv_system("a")
    assert fake.events == []

    with pytest.raises(ValueError, match="^PV-Feld-ID fehlt.$"):
        ent.delete_pv_system("  ")
    with pytest.raises(ValueError, match="^Unbekanntes PV-Feld 'x'.$"):
        ent.delete_pv_system("x")


def test_upsert_pv_system_inverter_fallbacks(monkeypatch):
    import ui.house_config_entities_io as ent

    saved: list = []
    rewrites: list = []
    fake = _FakeIo({"scenarios": []})
    _patch_io(monkeypatch, fake)
    doc = {
        "pv_systems": [
            {"id": "pv_alt", "label": "PV Alt", "kwp": 5.0, "dc_loss_fraction": 0.1, "inverter_id": "wr_main", "id_locked": True}
        ],
        "inverters": ["junk", {"id": "wr_main", "label": "WR", "type": "hybrid"}],
    }
    monkeypatch.setattr(ent, "_load_components_document", lambda: json.loads(json.dumps(doc)))
    monkeypatch.setattr(ent, "_save_components_document", lambda data: saved.append(data))
    monkeypatch.setattr(
        ent, "_rewrite_id_list_in_scenarios", lambda *args: rewrites.append(args) or True
    )
    new_id = ent.upsert_pv_system(
        {"label": "PV Alt", "kwp": "6", "dc_loss_fraction": 0.1, "inverter_id": " "}, stable_id="pv_alt"
    )
    assert new_id == "pv_alt"
    assert len(saved) == 1
    out = saved[0]
    assert [inv["id"] for inv in out["inverters"]] == ["wr_main"]
    pv = out["pv_systems"][0]
    assert pv["inverter_id"] == "wr_main"
    assert list(pv)[:8] == [
        "id", "label", "kwp", "pv_tilt", "pv_azimuth", "dc_loss_fraction", "inverter_id", "id_locked"
    ]
    assert (pv["kwp"], pv["pv_tilt"], pv["pv_azimuth"]) == (6.0, 25.0, 0.0)
    assert rewrites == []
    with pytest.raises(ValueError, match="^PV-Feld: inverter_id fehlt.$"):
        ent.upsert_pv_system({"label": "Neu", "kwp": 3})
