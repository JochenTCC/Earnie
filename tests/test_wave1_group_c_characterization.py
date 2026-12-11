"""Characterization tests for the wave-1 complexity split (group C).

Inputs -> today's output for the branches of the split functions that the module
tests do not reach: ``integrations.ehal_debug_mapping``,
``integrations.ehal_write_test_bounds``, ``integrations.loxone_efm_meters``,
``integrations.loxone_greenfield_import`` and ``integrations.pv_attribution``.
Expected values were recorded from the code before the split.
"""
from __future__ import annotations

import pytest

import config
from integrations import ehal_debug_mapping as edm
from integrations import ehal_write_test_bounds as bounds
from integrations import loxone_efm_meters as efm
from integrations import loxone_greenfield_import as gfi
from integrations import pv_attribution as pva
from integrations.greenfield_match import EntityMatch

# --- ehal_debug_mapping -----------------------------------------------------

_EV_CASES = [
    {"type": "ev"},
    {"charging_schedule": {"enabled": True}},
    {"charging_schedule": {"loxone": {"actual_soc_name": "Soc"}}},
    {"charging_schedule": {"loxone": {"actual_soc_name": "  "}}},
    {"charging_schedule": {"loxone": {"get_evcs_ready_by_time": "Uhr"}}},
    {"charging_schedule": {"loxone": "not-a-dict"}},
    {"charging_schedule": "not-a-dict", "ehal_bindings": {"set_evcs_mode": "M"}},
    {"ehal_bindings": {"sens_evcs_soc_act": ""}},
    {"ehal_bindings": {"get_evcs_ready_by_time": " x "}},
    {"ehal_bindings": {"sens_other": "x"}},
    {"ehal_bindings": "x"},
    {},
    {"charging_schedule": None, "ehal_bindings": {None: "x"}},
]

_CONSUMERS = [
    {"id": "", "type": "ev"},
    {"id": "ev1", "type": "ev", "ehal_bindings": {"set_evcs_mode": "Lox_Mode", "set_evcs_max_current": ""}},
    {"id": "ev2", "charging_schedule": {"enabled": True}},
    {"id": "pool", "type": "thermal_rc", "ehal_bindings": {"pool.thermal_rc.set_enable": "Pool_En"}},
    {"id": "tv", "type": "generic"},
    {"id": "wash", "type": "generic", "ehal_bindings": {"wash.generic.set_enable": ""}},
]

_BATTERIES = [
    {"id": ""},
    {"id": "b0"},
    {"id": "b1", "ehal_bindings": {"ess.b1.set_ess_mode": "Lox_Mode_B1", "set_ess_target_soc": "Lox_Soc", "ess.b1.set_ess_min_soc": ""}},
    {"id": "b2", "ehal_bindings": {"set_ess_min_soc": "", "ess.b2.set_ess_mode": "Lox_Mode_B1"}},
    {
        "id": "ps",
        "type": "powerstation",
        "role": "standby_backup",
        "backing": "physical",
        "ehal_bindings": {"ess.ps.set_ess_source_select": "Lox_Src"},
    },
    {"id": "ps2", "type": "powerstation", "role": "standby_backup", "backing": "virtual", "ehal_bindings": {}},
    {"id": "ps3", "type": "powerstation", "role": "single_use", "backing": "physical", "ehal_bindings": {}},
]

_INVERTERS = [{"id": ""}, {"id": "inv1"}]


@pytest.fixture
def live_entities(monkeypatch):
    monkeypatch.setattr(edm, "_all_live_consumers", lambda: [dict(c) for c in _CONSUMERS])
    monkeypatch.setattr(edm, "_all_live_batteries", lambda: [dict(b) for b in _BATTERIES])
    monkeypatch.setattr(edm, "_all_live_inverters", lambda: [dict(i) for i in _INVERTERS])


def test_consumer_is_ev_cases():
    assert [edm._consumer_is_ev(c) for c in _EV_CASES] == _EXPECTED["consumer_is_ev"]


_CANON_INPUTS = [
    "",
    "  ",
    "ev1:set_evcs_mode",
    "unknown:set_evcs_mode",
    ":set_ess_mode",
    "ev1: ",
    "sens_grid_power_active",
    "grid.meter.sens_grid_power_active",
    "set_ess_mode",
    "ess.b1.set_ess_mode",
    "tv.generic.set_enable",
]


def test_canonicalize_live_display_field(live_entities, monkeypatch):
    out = {}
    for has in (True, False, None):
        out[str(has)] = [
            edm.canonicalize_live_display_field(f, has_batteries=has) for f in _CANON_INPUTS
        ]
    monkeypatch.setattr(edm, "_all_live_batteries", lambda: [])
    out["none_no_batteries"] = [edm.canonicalize_live_display_field(f) for f in _CANON_INPUTS]
    assert out == _EXPECTED["canonicalize_live_display_field"]


def test_canonicalize_live_union_field_and_ordered_union(live_entities):
    assert [edm._canonicalize_live_union_field(f) for f in _CANON_INPUTS] == _EXPECTED[
        "canonicalize_live_union_field"
    ]
    assert edm.ordered_union(_CANON_INPUTS, list(reversed(_CANON_INPUTS))) == _EXPECTED[
        "ordered_union"
    ]


class _Cfg:
    def __init__(self, resolved):
        self._resolved = resolved

    def get_resolved_runtime_settings(self):
        return self._resolved


@pytest.mark.parametrize(
    "resolved",
    [
        None,
        {"_house_profile": "x"},
        {
            "_house_profile": {
                "consumers": [
                    "bad",
                    {"id": " "},
                    {"id": "a", "src": "profile"},
                    {"id": "b", "src": "profile"},
                    {"id": "a", "src": "profile2"},
                ]
            }
        },
        {"_house_profile": {"consumers": None}},
    ],
)
def test_all_live_consumers(monkeypatch, resolved):
    monkeypatch.setattr(config, "CONFIG", _Cfg(resolved))
    monkeypatch.setattr(
        config,
        "get_flexible_consumers",
        lambda: ["bad", {"id": ""}, {"id": "b", "src": "flex"}, {"id": "c", "src": "flex"}],
    )
    key = "none" if resolved is None else repr(sorted(resolved))
    if isinstance(resolved, dict) and isinstance(resolved.get("_house_profile"), dict):
        key = "profile" if resolved["_house_profile"].get("consumers") else "profile_empty"
    elif isinstance(resolved, dict):
        key = "profile_not_dict"
    assert edm._all_live_consumers() == _EXPECTED["all_live_consumers"][key]


def test_expected_live_write_fields(live_entities, monkeypatch):
    out = {
        "local": edm.expected_live_write_fields(),
        "network": edm.expected_live_write_fields(network_backend=True),
    }
    monkeypatch.setattr(edm, "_all_live_batteries", lambda: [])
    out["local_no_batteries"] = edm.expected_live_write_fields()
    out["network_no_batteries"] = edm.expected_live_write_fields(network_backend=True)
    assert out == _EXPECTED["expected_live_write_fields"]


def _raise():
    raise RuntimeError("no house doc")


@pytest.mark.parametrize("house_mode", ["raise", "not_dict", "plant"])
def test_build_loxone_setpoint_io_index(live_entities, monkeypatch, house_mode):
    from optimizer import live_export_limit

    house = {
        "raise": _raise,
        "not_dict": lambda: ["x"],
        "plant": lambda: {
            "plant": {"ehal_bindings": {"set_grid_export_power_limit": "Lox_Export"}}
        },
    }[house_mode]
    monkeypatch.setattr(live_export_limit, "load_house_doc", house)
    out = {
        "aliases": edm.build_loxone_setpoint_io_index(),
        "primary": edm.build_loxone_setpoint_io_index(include_write_aliases=False),
        "battery_only": {},
    }
    edm._append_battery_write_io(out["battery_only"])
    assert out == _EXPECTED["build_loxone_setpoint_io_index"][house_mode]


# --- ehal_write_test_bounds ---------------------------------------------------


@pytest.fixture
def bound_entities(monkeypatch):
    monkeypatch.setattr(
        config,
        "get_battery_params_list",
        lambda: [{"id": "b1", "max_power_kw": 3.0}, {"id": "b2", "max_power_kw": 0}, {"id": "b3"}],
    )
    monkeypatch.setattr(
        config,
        "get_inverters",
        lambda: [{"id": "inv1", "max_ac_power_kw": 8.0}, {"id": "inv2"}, "bad"],
    )


_BOUND_FIELDS = [
    "ess.b1.set_ess_charge_power_limit",
    "ess.b2.set_ess_charge_power_limit",
    "ess.b3.set_ess_discharge_power_limit",
    "ess.bx.set_ess_discharge_power_limit",
    "inv.inv1.set_inv_ac_power_limit",
    "inv.inv2.set_inv_ac_power_limit",
    "inv.invx.set_inv_ac_power_limit",
    "set_inv_ac_power_limit",
    "set_ess_charge_power_limit",
    "set_evcs_mode",
]


def test_limit_power_bound_kw(bound_entities, monkeypatch):
    out = {"two_inverters": [list(bounds.limit_power_bound_kw(f, 5.0)) for f in _BOUND_FIELDS]}
    monkeypatch.setattr(config, "get_inverters", lambda: [{"id": "inv1", "max_ac_power_kw": 8.0}])
    out["one_inverter"] = [list(bounds.limit_power_bound_kw(f, 5.0)) for f in _BOUND_FIELDS]
    assert out == _EXPECTED["limit_power_bound_kw"]


_CLAMP_CASES = [
    ("set_ess_active_power", 100, {}),
    ("set_ess_active_power", 100, {"force_ess_active": True}),
    ("set_ess_active_power", -200, {"force_ess_active": True}),
    ("set_ess_active_power", 200.5, {"force_ess_active": True}),
    ("ess.b1.set_ess_active_power", "-50", {"force_ess_active": True}),
    ("set_ess_mode", "Auto", {}),
    ("set_ess_mode", "2", {}),
    ("set_ess_mode", 3, {}),
    ("set_ess_mode", "x", {}),
    ("set_ess_charge_power_limit", 4000, {}),
    ("set_ess_charge_power_limit", 6000, {}),
    ("set_ess_charge_power_limit", -1, {}),
    ("ess.b1.set_ess_charge_power_limit", 3000, {}),
    ("ess.b1.set_ess_charge_power_limit", 3001, {}),
    ("inv.inv1.set_inv_ac_power_limit", 8000, {}),
    ("set_grid_export_power_limit", 0, {}),
    ("set_grid_export_power_limit", -5, {}),
    ("set_grid_export_power_limit", 1e12, {}),
    ("set_evcs_max_current", 6, {}),
    ("set_evcs_max_current", 6.5, {}),
    ("set_evcs_max_current", 4, {"ev_nominal_a": 4}),
    ("set_evcs_max_current", 5, {"ev_nominal_a": 4}),
    ("set_evcs_max_current", 6, {"ev_nominal_a": 0}),
    ("set_evcs_max_current", 6, {"ev_nominal_a": 16}),
    ("set_evcs_max_current", -1, {}),
    ("ev1:set_evcs_max_current", 3, {}),
    ("set_evcs_mode", " PV ", {}),
    ("set_evcs_mode", None, {}),
    ("set_evcs_mode", "fast", {}),
    ("set_ess_source_select", 1, {}),
    ("set_ess_source_select", "0", {}),
    ("set_ess_source_select", 2, {}),
    ("set_ess_source_select", "x", {}),
    ("tv.generic.set_enable", 1, {}),
    ("tv:tv.generic.set_enable", None, {}),
    ("set_ess_target_soc", 50, {}),
    ("sens_grid_power_active", 1, {}),
]


def _clamp_outcome(field, value, kwargs):
    try:
        result = bounds.clamp_probe_value(field, value, max_power_kw=5.0, **kwargs)
    except bounds.WriteTestClampError as exc:
        return ["error", str(exc)]
    return ["ok", type(result).__name__, result]


def test_clamp_probe_value(bound_entities):
    assert [_clamp_outcome(*case) for case in _CLAMP_CASES] == _EXPECTED["clamp_probe_value"]


# --- loxone_efm_meters --------------------------------------------------------


def _efm_doc() -> dict:
    return {
        "rooms": {"r1": {"name": "Keller"}, "r2": "bad"},
        "cats": {"c1": {"name": "Energie"}},
        "controls": {
            "efm": {
                "type": "EFM",
                "details": {
                    "nodes": [
                        "bad",
                        {
                            "nodeType": "Group",
                            "title": "Haus",
                            "ctrlUuid": "g1",
                            "nodes": [
                                {"nodeType": "Load", "title": "Kochen", "ctrlUuid": "m_koch"},
                                {"nodeType": "Load", "title": "TV", "ctrlUuid": ""},
                                {"nodeType": "Load", "title": "", "ctrlUuid": ""},
                                {"nodeType": "Load", "title": "TV", "ctrlUuid": ""},
                            ],
                        },
                        {"nodeType": "Grid", "title": "Netz", "ctrlUuid": "m_netz"},
                        {"nodeType": "Production", "title": "PV", "ctrlUuid": "m_pv"},
                        {"nodeType": "Storage", "title": "Akku", "ctrlUuid": "m_bat"},
                        {"nodeType": "Load", "title": "Rest", "ctrlUuid": "m_rest"},
                        {"nodeType": "Weird", "title": "Solar Dach", "ctrlUuid": "m_solar"},
                        {"nodeType": "Load", "title": "Wallbox", "ctrlUuid": "m_wb"},
                        {"nodeType": "Load", "title": "Kochen dup", "ctrlUuid": "m_koch"},
                        {"nodeType": "Load", "title": "NoMeta", "ctrlUuid": "unknown_uuid"},
                        {"nodeType": "Load", "title": "Empty name", "ctrlUuid": "m_empty"},
                        {"nodeType": "Load", "title": "Group empty", "nodes": []},
                    ]
                },
                "subControls": {
                    "s1": {"type": "Meter", "name": "", "details": {"type": "unidirectional"}},
                    "s2": {"type": "Meter", "name": "Rest 2", "room": "r1"},
                    "s3": {"type": "Other", "name": "x"},
                    "s4": "bad",
                    "m_koch": {"type": "Meter", "name": "dup"},
                },
            },
            "efm2": {"type": "EFM", "details": "bad", "subControls": "bad"},
            "efm3": {"type": "EFM", "details": {"nodes": "bad"}},
            "m_koch": {
                "type": "Meter",
                "name": "Zähler Kochen",
                "room": "r1",
                "cat": "c1",
                "details": {"type": "unidirectional"},
            },
            "m_netz": {"type": "Meter", "name": "Zähler Netz", "details": {"type": "bidirectional"}},
            "m_pv": {"type": "Meter", "name": "Zähler PV", "details": "bad"},
            "m_bat": {"type": "Meter", "name": "Batterie", "details": {"type": "storage"}},
            "m_rest": {"type": "Meter", "name": "Rest"},
            "m_solar": {"type": "Meter", "name": "Solar Dach"},
            "m_wb": {"type": "Meter", "name": "Verbraucher 2: smart", "cat": "c1"},
            "m_empty": {"type": "Meter", "name": "  "},
            "orphan1": {"type": "Meter", "name": "Zähler Wärmepumpe", "details": {"type": "x"}},
            "orphan2": {"type": "Meter", "name": ""},
            "orphan3": {"type": "Meter", "name": "Zähler Kochen"},
            "orphan4": {"type": "Meter", "name": "Netz 2", "room": "r1"},
            "other": {"type": "Switch", "name": "Licht"},
            "bad": "x",
        },
    }


def test_extract_efm_meters_tree():
    rows = [row.as_dict() for row in efm.extract_efm_meters(_efm_doc())]
    assert rows == _EXPECTED["extract_efm_meters"]


def test_propose_consumer_imports_batch():
    candidates = efm.extract_efm_meters(_efm_doc()) + [
        efm.EfmMeterCandidate(name="Gruppe", uuid="g", role=efm.ROLE_GROUP),
        efm.EfmMeterCandidate(name="E-Auto", uuid="e", role=efm.ROLE_CONSUMER),
        efm.EfmMeterCandidate(name="Kochen", uuid="k2", role=efm.ROLE_CONSUMER),
        efm.EfmMeterCandidate(name="", uuid="blank", role=efm.ROLE_CONSUMER),
    ]
    existing = ["bad", {"id": "wallbox", "label": "Wallbox"}, {"id": "wp", "label": ""}, {"id": " "}]
    rows = [p.as_dict() for p in efm.propose_consumer_imports(candidates, existing)]
    assert rows == _EXPECTED["propose_consumer_imports"]


def test_apply_plant_power_suggestions(monkeypatch):
    from house_config import required_signal_activation

    monkeypatch.setattr(required_signal_activation, "activate_required_in_house", lambda h: h)
    doc = _efm_doc()
    selected = [
        "bad",
        {"action": "create", "bind_plant": True, "plant_field": "sens_grid_power_active", "power_address": "x"},
        {"action": "skip_plant", "plant_field": "sens_grid_power_active", "power_address": "x"},
        {"action": "skip_plant", "bind_plant": True, "plant_field": "", "power_address": "x"},
        {"action": "skip_plant", "bind_plant": True, "plant_field": "sens_ess_power", "power_address": ""},
        {"action": "skip_plant", "bind_plant": True, "plant_field": "sens_ess_power", "power_address": "Batterie"},
        {"action": "skip_plant", "bind_plant": True, "plant_field": "sens_grid_power_active", "power_address": "Zähler Netz"},
        {"action": "skip_plant", "bind_plant": True, "plant_field": "sens_pv_production_active", "power_address": "Zähler PV"},
    ]
    out = {}
    for name, house, lox in (
        ("plain", {"plant": {"ehal_bindings": {"keep": "K"}}}, doc),
        ("no_doc", {"plant": "bad"}, None),
        ("pair_list_bindings", {"plant": {"ehal_bindings": [["a", "b"]]}}, doc),
    ):
        out[name] = efm.apply_plant_power_suggestions(house, selected=selected, loxapp3_doc=lox)
    with pytest.raises(ValueError):
        efm.apply_plant_power_suggestions(
            {"plant": {"ehal_bindings": "bad"}}, selected=selected, loxapp3_doc=doc
        )
    out["nothing"] = efm.apply_plant_power_suggestions({"a": 1}, selected=selected[:5])
    assert out == _EXPECTED["apply_plant_power_suggestions"]


# --- loxone_greenfield_import -------------------------------------------------


def test_apply_typed_matches(monkeypatch):
    matches = [
        EntityMatch("plant", "", "plant", "Plant", {"sens_grid_power_active": "Lox_Grid"}),
        EntityMatch("consumer", "", "g1", "Kochen", {}),
        EntityMatch("consumer", "thermal_rc", "g2", "Pool", {}),
        EntityMatch("consumer", "thermal_annual", "g3", "Wärmepumpe", {}),
        EntityMatch("consumer", "generic", "g4", "Kochen", {}),
    ]
    out = {}
    for name, house in (
        ("list_profiles", {"profiles": [{"id": "live"}], "plant": "bad"}),
        (
            "geo_set",
            {
                "profiles": {
                    "live": {
                        "latitude": 1.0,
                        "longitude": 2.0,
                        "land": "DE",
                        "consumers": [{"id": "pool", "type": "thermal_rc", "label": "Pool"}, "bad"],
                    }
                },
                "plant": {"ehal_bindings": {"x": "y"}},
            },
        ),
    ):
        rep = gfi.ImportReport()
        doc = gfi.apply_typed_matches(house, matches, profile_id="live", report=rep)
        out[name] = {"house": doc, "report": rep.as_dict()}
    out["no_consumers"] = gfi.apply_typed_matches(
        {"profiles": {"live": {}}}, matches[:1], profile_id="live"
    )
    out["nothing"] = gfi.apply_typed_matches({"profiles": {"live": {}}}, [], profile_id="live")
    with pytest.raises(ValueError, match="missing"):
        gfi.apply_typed_matches({"profiles": {}}, [], profile_id="live")
    assert out == _EXPECTED["apply_typed_matches"]


def test_merge_efm(monkeypatch):
    from house_config import required_signal_activation

    monkeypatch.setattr(required_signal_activation, "activate_required_in_house", lambda h: h)
    out = {}
    for name, house in (
        (
            "typed_bound",
            {
                "profiles": {
                    "live": {
                        "consumers": [
                            {"id": "kochen", "type": "generic", "ehal_bindings": {"kochen.generic.sens_power_act": "Zähler Kochen"}},
                            {"id": "tv", "ehal_bindings": "bad"},
                        ]
                    }
                },
                "plant": {"ehal_bindings": {"sens_grid_power_active": ""}},
            },
        ),
        ("empty", {"profiles": {"live": {}}, "plant": "bad"}),
    ):
        rep = gfi.ImportReport()
        doc = gfi.merge_efm(house, _efm_doc(), profile_id="live", report=rep)
        out[name] = {"house": doc, "report": rep.as_dict()}
    out["no_meters"] = gfi.merge_efm({"profiles": {"live": {}}}, {"controls": {}}, profile_id="live")
    assert out == _EXPECTED["merge_efm"]


# --- pv_attribution -----------------------------------------------------------


_PV_COMPONENTS = {
    "inverters": [
        "bad",
        {"id": ""},
        {"id": "i1", "ehal_bindings": {"inv.i1.sens_inv_power_pv": ""}},
        {"id": "i2", "ehal_bindings": "bad"},
        {"id": "i3", "ehal_bindings": {"inv.i3.sens_inv_power_pv": "X"}},
        {"id": "i4"},
    ],
    "pv_systems": [
        "bad",
        {"id": " "},
        {"id": "p1", "inverter_id": "i2", "ehal_bindings": {"pv.p1.sens_pv_production_active": ""}},
        {"id": "p2", "inverter_id": "i2", "ehal_bindings": "bad"},
        {"id": "p3", "inverter_id": "i4", "ehal_bindings": {"pv.p3.sens_pv_production_active": ""}},
        {"id": "p4", "inverter_id": "i4", "ehal_bindings": {"pv.p4.sens_pv_production_active": ""}},
    ],
}

_PV_VALUES = {
    "inv.i1.sens_inv_power_pv": -5,
    "inv.i3.sens_inv_power_pv": None,
    "pv.p1.sens_pv_production_active": 1200.5,
    "pv.p3.sens_pv_production_active": 7,
    "pv.p4.sens_pv_production_active": None,
}


def test_collect_scoped_pv_live_from_bindings():
    calls: list[str] = []

    def read(field):
        calls.append(field)
        return _PV_VALUES.get(field)

    out = {
        "full": pva.collect_scoped_pv_live_from_bindings(_PV_COMPONENTS, read_value=read),
        "calls": list(calls),
        "not_dict": pva.collect_scoped_pv_live_from_bindings(["x"], read_value=read),
        "not_lists": pva.collect_scoped_pv_live_from_bindings(
            {"inverters": "x", "pv_systems": None}, read_value=read
        ),
    }
    assert out == _EXPECTED["collect_scoped_pv_live_from_bindings"]


def test_inv_pv_coverage_complete():
    pv_systems = _PV_COMPONENTS["pv_systems"][2:] + [
        {"id": "", "inverter_id": "i5"},
        {"id": "p6", "inverter_id": "i6", "ehal_bindings": {}},
        {"id": "p7", "inverter_id": "i6"},
    ]
    invs = [inv for inv in _PV_COMPONENTS["inverters"] if isinstance(inv, dict)] + [
        {"id": "i5"},
        {"id": "i6"},
        {"id": "i7"},
    ]
    lives = [
        None,
        "bad",
        {},
        {"inv.i4.sens_inv_power_pv": 1.0, "pv.p2.sens_pv_production_active": 2.0},
        {"inv.i4.sens_inv_power_pv": None, "pv.p6.sens_pv_production_active": 2.0, "pv.p7.sens_pv_production_active": 0},
    ]
    out = [
        [pva.inv_pv_coverage_complete(inv, pv_systems, scoped_live=live) for inv in invs]
        for live in lives
    ]
    assert out == _EXPECTED["inv_pv_coverage_complete"]


# Recorded from the code before the split (do not regenerate after it).
_EXPECTED: dict = {'consumer_is_ev': [True,
                    True,
                    True,
                    False,
                    True,
                    False,
                    True,
                    False,
                    True,
                    False,
                    False,
                    False,
                    False],
 'canonicalize_live_display_field': {'True': [None,
                                              None,
                                              'evcs.ev1.set_evcs_mode',
                                              'set_evcs_mode',
                                              'set_ess_mode',
                                              '',
                                              'grid.meter.sens_grid_power_active',
                                              'grid.meter.sens_grid_power_active',
                                              None,
                                              'ess.b1.set_ess_mode',
                                              'tv.generic.set_enable'],
                                     'False': [None,
                                               None,
                                               'evcs.ev1.set_evcs_mode',
                                               'set_evcs_mode',
                                               'set_ess_mode',
                                               '',
                                               'grid.meter.sens_grid_power_active',
                                               'grid.meter.sens_grid_power_active',
                                               'set_ess_mode',
                                               'ess.b1.set_ess_mode',
                                               'tv.generic.set_enable'],
                                     'None': [None,
                                              None,
                                              'evcs.ev1.set_evcs_mode',
                                              'set_evcs_mode',
                                              'set_ess_mode',
                                              '',
                                              'grid.meter.sens_grid_power_active',
                                              'grid.meter.sens_grid_power_active',
                                              None,
                                              'ess.b1.set_ess_mode',
                                              'tv.generic.set_enable'],
                                     'none_no_batteries': [None,
                                                           None,
                                                           'evcs.ev1.set_evcs_mode',
                                                           'set_evcs_mode',
                                                           'set_ess_mode',
                                                           '',
                                                           'grid.meter.sens_grid_power_active',
                                                           'grid.meter.sens_grid_power_active',
                                                           'set_ess_mode',
                                                           'ess.b1.set_ess_mode',
                                                           'tv.generic.set_enable']},
 'canonicalize_live_union_field': ['',
                                   '',
                                   'evcs.ev1.set_evcs_mode',
                                   'set_evcs_mode',
                                   'set_ess_mode',
                                   '',
                                   'grid.meter.sens_grid_power_active',
                                   'grid.meter.sens_grid_power_active',
                                   'set_ess_mode',
                                   'ess.b1.set_ess_mode',
                                   'tv.generic.set_enable'],
 'ordered_union': ['evcs.ev1.set_evcs_mode',
                   'set_evcs_mode',
                   'set_ess_mode',
                   'grid.meter.sens_grid_power_active',
                   'ess.b1.set_ess_mode',
                   'tv.generic.set_enable'],
 'all_live_consumers': {'none': [{'id': 'b', 'src': 'flex'}, {'id': 'c', 'src': 'flex'}],
                        'profile_not_dict': [{'id': 'b', 'src': 'flex'},
                                             {'id': 'c', 'src': 'flex'}],
                        'profile': [{'id': 'a', 'src': 'profile2'},
                                    {'id': 'b', 'src': 'profile'},
                                    {'id': 'c', 'src': 'flex'}],
                        'profile_empty': [{'id': 'b', 'src': 'flex'}, {'id': 'c', 'src': 'flex'}]},
 'expected_live_write_fields': {'local': ['grid.meter.set_grid_export_power_limit',
                                          'ess.b0.set_ess_active_power',
                                          'ess.b0.set_ess_charge_power_limit',
                                          'ess.b0.set_ess_discharge_power_limit',
                                          'ess.b0.set_ess_mode',
                                          'ess.b0.set_ess_target_soc',
                                          'ess.b0.set_ess_min_soc',
                                          'ess.b1.set_ess_active_power',
                                          'ess.b1.set_ess_charge_power_limit',
                                          'ess.b1.set_ess_discharge_power_limit',
                                          'ess.b1.set_ess_mode',
                                          'ess.b1.set_ess_target_soc',
                                          'ess.b1.set_ess_min_soc',
                                          'ess.b2.set_ess_active_power',
                                          'ess.b2.set_ess_charge_power_limit',
                                          'ess.b2.set_ess_discharge_power_limit',
                                          'ess.b2.set_ess_mode',
                                          'ess.b2.set_ess_target_soc',
                                          'ess.b2.set_ess_min_soc',
                                          'ess.ps.set_ess_active_power',
                                          'ess.ps.set_ess_charge_power_limit',
                                          'ess.ps.set_ess_discharge_power_limit',
                                          'ess.ps.set_ess_mode',
                                          'ess.ps.set_ess_target_soc',
                                          'ess.ps.set_ess_min_soc',
                                          'ess.ps2.set_ess_active_power',
                                          'ess.ps2.set_ess_charge_power_limit',
                                          'ess.ps2.set_ess_discharge_power_limit',
                                          'ess.ps2.set_ess_mode',
                                          'ess.ps2.set_ess_target_soc',
                                          'ess.ps2.set_ess_min_soc',
                                          'ess.ps3.set_ess_active_power',
                                          'ess.ps3.set_ess_charge_power_limit',
                                          'ess.ps3.set_ess_discharge_power_limit',
                                          'ess.ps3.set_ess_mode',
                                          'ess.ps3.set_ess_target_soc',
                                          'ess.ps3.set_ess_min_soc',
                                          'ess.ps.set_ess_source_select',
                                          'inv.inv1.set_inv_ac_power_limit',
                                          'evcs.ev1.set_evcs_max_current',
                                          'evcs.ev1.set_evcs_mode',
                                          'evcs.ev2.set_evcs_max_current',
                                          'evcs.ev2.set_evcs_mode',
                                          'pool.pool.set_enable',
                                          'consumer.wash.set_enable'],
                                'network': ['set_ess_active_power',
                                            'set_ess_charge_power_limit',
                                            'set_ess_discharge_power_limit',
                                            'set_ess_mode',
                                            'set_ess_target_soc',
                                            'set_ess_min_soc',
                                            'set_evcs_max_current',
                                            'set_evcs_mode',
                                            'set_grid_export_power_limit',
                                            'ess.ps.set_ess_source_select',
                                            'inv.inv1.set_inv_ac_power_limit'],
                                'local_no_batteries': ['set_ess_active_power',
                                                       'set_ess_charge_power_limit',
                                                       'set_ess_discharge_power_limit',
                                                       'set_ess_mode',
                                                       'set_ess_target_soc',
                                                       'set_ess_min_soc',
                                                       'grid.meter.set_grid_export_power_limit',
                                                       'inv.inv1.set_inv_ac_power_limit',
                                                       'evcs.ev1.set_evcs_max_current',
                                                       'evcs.ev1.set_evcs_mode',
                                                       'evcs.ev2.set_evcs_max_current',
                                                       'evcs.ev2.set_evcs_mode',
                                                       'pool.pool.set_enable',
                                                       'consumer.wash.set_enable'],
                                'network_no_batteries': ['set_ess_active_power',
                                                         'set_ess_charge_power_limit',
                                                         'set_ess_discharge_power_limit',
                                                         'set_ess_mode',
                                                         'set_ess_target_soc',
                                                         'set_ess_min_soc',
                                                         'set_evcs_max_current',
                                                         'set_evcs_mode',
                                                         'set_grid_export_power_limit',
                                                         'inv.inv1.set_inv_ac_power_limit']},
 'build_loxone_setpoint_io_index': {'raise': {'aliases': {'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                          'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                          'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                          'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                          'Lox_Src': 'ess.ps.set_ess_source_select',
                                                          'evcs.ev1.set_evcs_max_current': 'evcs.ev1.set_evcs_max_current',
                                                          'Lox_Mode': 'evcs.ev1.set_evcs_mode',
                                                          'Pool_En': 'pool.pool.set_enable',
                                                          'consumer.wash.set_enable': 'consumer.wash.set_enable'},
                                              'primary': {'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                          'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                          'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                          'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                          'Lox_Src': 'ess.ps.set_ess_source_select',
                                                          'evcs.ev1.set_evcs_max_current': 'evcs.ev1.set_evcs_max_current',
                                                          'Lox_Mode': 'evcs.ev1.set_evcs_mode',
                                                          'Pool_En': 'pool.pool.set_enable',
                                                          'consumer.wash.set_enable': 'consumer.wash.set_enable'},
                                              'battery_only': {'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                               'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                               'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                               'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                               'Lox_Src': 'ess.ps.set_ess_source_select'}},
                                    'not_dict': {'aliases': {'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                             'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                             'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                             'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                             'Lox_Src': 'ess.ps.set_ess_source_select',
                                                             'evcs.ev1.set_evcs_max_current': 'evcs.ev1.set_evcs_max_current',
                                                             'Lox_Mode': 'evcs.ev1.set_evcs_mode',
                                                             'Pool_En': 'pool.pool.set_enable',
                                                             'consumer.wash.set_enable': 'consumer.wash.set_enable'},
                                                 'primary': {'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                             'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                             'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                             'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                             'Lox_Src': 'ess.ps.set_ess_source_select',
                                                             'evcs.ev1.set_evcs_max_current': 'evcs.ev1.set_evcs_max_current',
                                                             'Lox_Mode': 'evcs.ev1.set_evcs_mode',
                                                             'Pool_En': 'pool.pool.set_enable',
                                                             'consumer.wash.set_enable': 'consumer.wash.set_enable'},
                                                 'battery_only': {'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                                  'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                                  'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                                  'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                                  'Lox_Src': 'ess.ps.set_ess_source_select'}},
                                    'plant': {'aliases': {'Lox_Export': 'grid.meter.set_grid_export_power_limit',
                                                          'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                          'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                          'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                          'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                          'Lox_Src': 'ess.ps.set_ess_source_select',
                                                          'evcs.ev1.set_evcs_max_current': 'evcs.ev1.set_evcs_max_current',
                                                          'Lox_Mode': 'evcs.ev1.set_evcs_mode',
                                                          'Pool_En': 'pool.pool.set_enable',
                                                          'consumer.wash.set_enable': 'consumer.wash.set_enable'},
                                              'primary': {'Lox_Export': 'grid.meter.set_grid_export_power_limit',
                                                          'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                          'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                          'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                          'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                          'Lox_Src': 'ess.ps.set_ess_source_select',
                                                          'evcs.ev1.set_evcs_max_current': 'evcs.ev1.set_evcs_max_current',
                                                          'Lox_Mode': 'evcs.ev1.set_evcs_mode',
                                                          'Pool_En': 'pool.pool.set_enable',
                                                          'consumer.wash.set_enable': 'consumer.wash.set_enable'},
                                              'battery_only': {'Lox_Mode_B1': 'ess.b1.set_ess_mode',
                                                               'Lox_Soc': 'ess.b1.set_ess_target_soc',
                                                               'ess.b1.set_ess_min_soc': 'ess.b1.set_ess_min_soc',
                                                               'ess.b2.set_ess_min_soc': 'ess.b2.set_ess_min_soc',
                                                               'Lox_Src': 'ess.ps.set_ess_source_select'}}},
 'limit_power_bound_kw': {'two_inverters': [[3.0, 'Batterie b1'],
                                            [5.0, 'Live-Batterie'],
                                            [5.0, 'Live-Batterie'],
                                            [5.0, 'Live-Batterie'],
                                            [8.0, 'Wechselrichter inv1'],
                                            [5.0, 'Live-Batterie'],
                                            [5.0, 'Live-Batterie'],
                                            [5.0, 'Live-Batterie'],
                                            [5.0, 'Live-Batterie'],
                                            [5.0, 'Live-Batterie']],
                          'one_inverter': [[3.0, 'Batterie b1'],
                                           [5.0, 'Live-Batterie'],
                                           [5.0, 'Live-Batterie'],
                                           [5.0, 'Live-Batterie'],
                                           [8.0, 'Wechselrichter inv1'],
                                           [5.0, 'Live-Batterie'],
                                           [5.0, 'Live-Batterie'],
                                           [8.0, 'Wechselrichter inv1'],
                                           [5.0, 'Live-Batterie'],
                                           [5.0, 'Live-Batterie']]},
 'clamp_probe_value': [['error', 'set_ess_active_power erfordert die Force-Freigabe (max ±200 W).'],
                       ['ok', 'float', 100.0],
                       ['ok', 'float', -200.0],
                       ['error', 'set_ess_active_power außerhalb ±200 W (angegeben 200.5).'],
                       ['ok', 'float', -50.0],
                       ['ok', 'int', 0],
                       ['ok', 'int', 2],
                       ['error', 'set_ess_mode muss 0|1|2 sein (angegeben 3).'],
                       ['error', "set_ess_mode ungültig: 'x'"],
                       ['ok', 'float', 4000.0],
                       ['error',
                        'set_ess_charge_power_limit muss in 0…5000 W liegen (angegeben 6000).'],
                       ['error',
                        'set_ess_charge_power_limit muss in 0…5000 W liegen (angegeben -1).'],
                       ['ok', 'float', 3000.0],
                       ['error',
                        'set_ess_charge_power_limit muss in 0…3000 W liegen (angegeben 3001).'],
                       ['ok', 'float', 8000.0],
                       ['ok', 'float', 0.0],
                       ['error',
                        'set_grid_export_power_limit muss in 0…1e+06 W liegen (angegeben -5).'],
                       ['error',
                        'set_grid_export_power_limit muss in 0…1e+06 W liegen (angegeben 1e+12).'],
                       ['ok', 'float', 6.0],
                       ['error', 'set_evcs_max_current muss in 0…6 A liegen (angegeben 6.5).'],
                       ['ok', 'float', 4.0],
                       ['error', 'set_evcs_max_current muss in 0…4 A liegen (angegeben 5).'],
                       ['ok', 'float', 6.0],
                       ['ok', 'float', 6.0],
                       ['error', 'set_evcs_max_current muss in 0…6 A liegen (angegeben -1).'],
                       ['ok', 'float', 3.0],
                       ['ok', 'str', 'pv'],
                       ['error', 'set_evcs_mode muss off|pv|now sein (angegeben None).'],
                       ['error', "set_evcs_mode muss off|pv|now sein (angegeben 'fast')."],
                       ['ok', 'float', 1.0],
                       ['ok', 'float', 0.0],
                       ['error', 'set_ess_source_select muss 0 oder 1 sein (angegeben 2).'],
                       ['error', "set_ess_source_select ungültig: 'x'"],
                       ['error', 'Feld nicht als Schreibtest-Probe erlaubt: tv.generic.set_enable'],
                       ['error', 'Feld nicht als Schreibtest-Probe erlaubt: tv.generic.set_enable'],
                       ['error', 'Feld nicht als Schreibtest-Probe erlaubt: set_ess_target_soc'],
                       ['error',
                        'Feld nicht als Schreibtest-Probe erlaubt: sens_grid_power_active']],
 'extract_efm_meters': [{'name': 'Batterie',
                         'uuid': 'm_bat',
                         'role': 'battery',
                         'node_type': 'Storage',
                         'details_type': 'storage',
                         'power_address': 'Batterie',
                         'csv_stem': 'batterie',
                         'plant_field': 'sens_ess_power',
                         'room': '',
                         'category': ''},
                        {'name': 'Empty name',
                         'uuid': 'm_empty',
                         'role': 'consumer',
                         'node_type': 'Load',
                         'details_type': '',
                         'power_address': 'Empty name',
                         'csv_stem': 'empty_name',
                         'plant_field': '',
                         'room': '',
                         'category': ''},
                        {'name': 'Group empty',
                         'uuid': '',
                         'role': 'consumer',
                         'node_type': 'Load',
                         'details_type': '',
                         'power_address': 'Group empty',
                         'csv_stem': 'group_empty',
                         'plant_field': '',
                         'room': '',
                         'category': ''},
                        {'name': 'Netz 2',
                         'uuid': 'orphan4',
                         'role': 'grid',
                         'node_type': '',
                         'details_type': '',
                         'power_address': 'Netz 2',
                         'csv_stem': 'netz_2',
                         'plant_field': 'sens_grid_power_active',
                         'room': 'Keller',
                         'category': ''},
                        {'name': 'NoMeta',
                         'uuid': 'unknown_uuid',
                         'role': 'consumer',
                         'node_type': 'Load',
                         'details_type': '',
                         'power_address': 'NoMeta',
                         'csv_stem': 'nometa',
                         'plant_field': '',
                         'room': '',
                         'category': ''},
                        {'name': 'Rest',
                         'uuid': 'm_rest',
                         'role': 'residual',
                         'node_type': 'Load',
                         'details_type': '',
                         'power_address': 'Rest',
                         'csv_stem': 'rest',
                         'plant_field': '',
                         'room': '',
                         'category': ''},
                        {'name': 'Rest',
                         'uuid': 's1',
                         'role': 'residual',
                         'node_type': 'Rest',
                         'details_type': 'unidirectional',
                         'power_address': 'Rest',
                         'csv_stem': 'rest',
                         'plant_field': '',
                         'room': '',
                         'category': ''},
                        {'name': 'Rest 2',
                         'uuid': 's2',
                         'role': 'residual',
                         'node_type': 'Rest',
                         'details_type': '',
                         'power_address': 'Rest 2',
                         'csv_stem': 'rest_2',
                         'plant_field': '',
                         'room': 'Keller',
                         'category': ''},
                        {'name': 'Solar Dach',
                         'uuid': 'm_solar',
                         'role': 'pv',
                         'node_type': 'Weird',
                         'details_type': '',
                         'power_address': 'Solar Dach',
                         'csv_stem': 'solar_dach',
                         'plant_field': 'sens_pv_production_active',
                         'room': '',
                         'category': ''},
                        {'name': 'TV',
                         'uuid': '',
                         'role': 'consumer',
                         'node_type': 'Load',
                         'details_type': '',
                         'power_address': 'TV',
                         'csv_stem': 'tv',
                         'plant_field': '',
                         'room': '',
                         'category': ''},
                        {'name': 'Verbraucher 2: smart',
                         'uuid': 'm_wb',
                         'role': 'consumer',
                         'node_type': 'Load',
                         'details_type': '',
                         'power_address': 'Verbraucher 2: smart',
                         'csv_stem': 'smart',
                         'plant_field': '',
                         'room': '',
                         'category': 'Energie'},
                        {'name': 'Zähler Kochen',
                         'uuid': 'm_koch',
                         'role': 'consumer',
                         'node_type': 'Load',
                         'details_type': 'unidirectional',
                         'power_address': 'Zähler Kochen',
                         'csv_stem': 'kochen',
                         'plant_field': '',
                         'room': 'Keller',
                         'category': 'Energie'},
                        {'name': 'Zähler Kochen',
                         'uuid': 'orphan3',
                         'role': 'consumer',
                         'node_type': '',
                         'details_type': '',
                         'power_address': 'Zähler Kochen',
                         'csv_stem': 'kochen',
                         'plant_field': '',
                         'room': '',
                         'category': ''},
                        {'name': 'Zähler Netz',
                         'uuid': 'm_netz',
                         'role': 'grid',
                         'node_type': 'Grid',
                         'details_type': 'bidirectional',
                         'power_address': 'Zähler Netz',
                         'csv_stem': 'netz',
                         'plant_field': 'sens_grid_power_active',
                         'room': '',
                         'category': ''},
                        {'name': 'Zähler PV',
                         'uuid': 'm_pv',
                         'role': 'pv',
                         'node_type': 'Production',
                         'details_type': '',
                         'power_address': 'Zähler PV',
                         'csv_stem': 'pv',
                         'plant_field': 'sens_pv_production_active',
                         'room': '',
                         'category': ''},
                        {'name': 'Zähler Wärmepumpe',
                         'uuid': 'orphan1',
                         'role': 'consumer',
                         'node_type': '',
                         'details_type': 'x',
                         'power_address': 'Zähler Wärmepumpe',
                         'csv_stem': 'waermepumpe',
                         'plant_field': '',
                         'room': '',
                         'category': ''}],
 'propose_consumer_imports': [{'action': 'skip_plant',
                               'name': 'Batterie',
                               'uuid': 'm_bat',
                               'consumer_id': '',
                               'label': 'Batterie',
                               'power_address': 'Batterie',
                               'csv_stem': 'batterie',
                               'matched_id': '',
                               'plant_field': 'sens_ess_power'},
                              {'action': 'create',
                               'name': 'Empty name',
                               'uuid': 'm_empty',
                               'consumer_id': 'empty_name',
                               'label': 'Empty name',
                               'power_address': 'Empty name',
                               'csv_stem': 'empty_name',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'create',
                               'name': 'Group empty',
                               'uuid': '',
                               'consumer_id': 'group_empty',
                               'label': 'Group empty',
                               'power_address': 'Group empty',
                               'csv_stem': 'group_empty',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'skip_plant',
                               'name': 'Netz 2',
                               'uuid': 'orphan4',
                               'consumer_id': '',
                               'label': 'Netz 2',
                               'power_address': 'Netz 2',
                               'csv_stem': 'netz_2',
                               'matched_id': '',
                               'plant_field': 'sens_grid_power_active'},
                              {'action': 'create',
                               'name': 'NoMeta',
                               'uuid': 'unknown_uuid',
                               'consumer_id': 'nometa',
                               'label': 'NoMeta',
                               'power_address': 'NoMeta',
                               'csv_stem': 'nometa',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'skip_residual',
                               'name': 'Rest',
                               'uuid': 'm_rest',
                               'consumer_id': '',
                               'label': 'Rest',
                               'power_address': 'Rest',
                               'csv_stem': 'rest',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'skip_residual',
                               'name': 'Rest',
                               'uuid': 's1',
                               'consumer_id': '',
                               'label': 'Rest',
                               'power_address': 'Rest',
                               'csv_stem': 'rest',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'skip_residual',
                               'name': 'Rest 2',
                               'uuid': 's2',
                               'consumer_id': '',
                               'label': 'Rest 2',
                               'power_address': 'Rest 2',
                               'csv_stem': 'rest_2',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'skip_plant',
                               'name': 'Solar Dach',
                               'uuid': 'm_solar',
                               'consumer_id': '',
                               'label': 'Solar Dach',
                               'power_address': 'Solar Dach',
                               'csv_stem': 'solar_dach',
                               'matched_id': '',
                               'plant_field': 'sens_pv_production_active'},
                              {'action': 'create',
                               'name': 'TV',
                               'uuid': '',
                               'consumer_id': 'tv',
                               'label': 'TV',
                               'power_address': 'TV',
                               'csv_stem': 'tv',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'match',
                               'name': 'Verbraucher 2: smart',
                               'uuid': 'm_wb',
                               'consumer_id': 'wallbox',
                               'label': 'smart',
                               'power_address': 'Verbraucher 2: smart',
                               'csv_stem': 'smart',
                               'matched_id': 'wallbox',
                               'plant_field': ''},
                              {'action': 'create',
                               'name': 'Zähler Kochen',
                               'uuid': 'm_koch',
                               'consumer_id': 'kochen',
                               'label': 'Kochen',
                               'power_address': 'Zähler Kochen',
                               'csv_stem': 'kochen',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'match',
                               'name': 'Zähler Kochen',
                               'uuid': 'orphan3',
                               'consumer_id': 'kochen',
                               'label': 'Kochen',
                               'power_address': 'Zähler Kochen',
                               'csv_stem': 'kochen',
                               'matched_id': 'kochen',
                               'plant_field': ''},
                              {'action': 'skip_plant',
                               'name': 'Zähler Netz',
                               'uuid': 'm_netz',
                               'consumer_id': '',
                               'label': 'Netz',
                               'power_address': 'Zähler Netz',
                               'csv_stem': 'netz',
                               'matched_id': '',
                               'plant_field': 'sens_grid_power_active'},
                              {'action': 'skip_plant',
                               'name': 'Zähler PV',
                               'uuid': 'm_pv',
                               'consumer_id': '',
                               'label': 'PV',
                               'power_address': 'Zähler PV',
                               'csv_stem': 'pv',
                               'matched_id': '',
                               'plant_field': 'sens_pv_production_active'},
                              {'action': 'match',
                               'name': 'Zähler Wärmepumpe',
                               'uuid': 'orphan1',
                               'consumer_id': 'wp',
                               'label': 'wp',
                               'power_address': 'Zähler Wärmepumpe',
                               'csv_stem': 'waermepumpe',
                               'matched_id': 'wp',
                               'plant_field': ''},
                              {'action': 'skip_group',
                               'name': 'Gruppe',
                               'uuid': 'g',
                               'consumer_id': '',
                               'label': 'Gruppe',
                               'power_address': '',
                               'csv_stem': '',
                               'matched_id': '',
                               'plant_field': ''},
                              {'action': 'match',
                               'name': 'E-Auto',
                               'uuid': 'e',
                               'consumer_id': 'wallbox',
                               'label': 'smart',
                               'power_address': '',
                               'csv_stem': '',
                               'matched_id': 'wallbox',
                               'plant_field': ''},
                              {'action': 'match',
                               'name': 'Kochen',
                               'uuid': 'k2',
                               'consumer_id': 'kochen',
                               'label': 'Kochen',
                               'power_address': '',
                               'csv_stem': '',
                               'matched_id': 'kochen',
                               'plant_field': ''},
                              {'action': 'create',
                               'name': '',
                               'uuid': 'blank',
                               'consumer_id': 'eintrag',
                               'label': '',
                               'power_address': '',
                               'csv_stem': '',
                               'matched_id': '',
                               'plant_field': ''}],
 'apply_plant_power_suggestions': {'plain': {'plant': {'ehal_bindings': {'keep': 'K',
                                                                         'sens_ess_power': '',
                                                                         'sens_grid_power_active': '',
                                                                         'sens_grid_energy_import': '',
                                                                         'sens_grid_energy_export': '',
                                                                         'sens_pv_production_active': '',
                                                                         'sens_pv_energy': ''}}},
                                   'no_doc': {'plant': {'ehal_bindings': {'sens_ess_power': '',
                                                                          'sens_grid_power_active': '',
                                                                          'sens_grid_energy_import': '',
                                                                          'sens_grid_energy_export': '',
                                                                          'sens_pv_production_active': '',
                                                                          'sens_pv_energy': ''}}},
                                   'pair_list_bindings': {'plant': {'ehal_bindings': {'sens_ess_power': '',
                                                                                      'sens_grid_power_active': '',
                                                                                      'sens_grid_energy_import': '',
                                                                                      'sens_grid_energy_export': '',
                                                                                      'sens_pv_production_active': '',
                                                                                      'sens_pv_energy': ''}}},
                                   'nothing': {'a': 1}},
 'apply_typed_matches': {'list_profiles': {'house': {'profiles': {'live': {'id': 'live',
                                                                           'heating_enabled': True,
                                                                           'thermal': {'living_area_m2': 0.0,
                                                                                       'building_class': 3},
                                                                           'latitude': 48.0,
                                                                           'longitude': 16.0,
                                                                           'land': 'AT',
                                                                           'consumers': [{'id': 'kochen',
                                                                                          'label': 'Kochen',
                                                                                          'type': 'generic',
                                                                                          'nominal_power_kw': 1.0,
                                                                                          'id_locked': False,
                                                                                          'id_provisional_label': 'Kochen',
                                                                                          'ehal_bindings': {},
                                                                                          'earnie_role': 'known',
                                                                                          'use_profile_csv': False},
                                                                                         {'id': 'pool',
                                                                                          'label': 'Pool',
                                                                                          'type': 'thermal_rc',
                                                                                          'nominal_power_kw': 1.0,
                                                                                          'id_locked': False,
                                                                                          'id_provisional_label': 'Pool',
                                                                                          'ehal_bindings': {},
                                                                                          'thermal_rc': {'water_volume_liters': 1000.0,
                                                                                                         'setpoint_c': 28.0,
                                                                                                         'tolerance_c': 1.0,
                                                                                                         'heat_loss_kw_per_k': 0.02,
                                                                                                         'heating_efficiency': 0.99}},
                                                                                         {'id': 'waermepumpe',
                                                                                          'label': 'Wärmepumpe',
                                                                                          'type': 'thermal_annual',
                                                                                          'id_locked': False,
                                                                                          'id_provisional_label': 'Wärmepumpe',
                                                                                          'ehal_bindings': {},
                                                                                          'heat_source': {'type': 'heat_pump',
                                                                                                          'heat_pump_type': 'luft'},
                                                                                          'heating_surface_w_per_m2': 70.0,
                                                                                          'heating_power_kw': 3.5}]}},
                                                     'plant': {'ehal_bindings': {'sens_grid_power_active': 'Lox_Grid'}}},
                                           'report': {'matched_markers': [],
                                                      'skipped_markers': [],
                                                      'created_consumers': ['kochen',
                                                                            'pool',
                                                                            'waermepumpe'],
                                                      'plant_fields': ['sens_grid_power_active'],
                                                      'efm_created': [],
                                                      'efm_skipped_typed': [],
                                                      'efm_plant_filled': [],
                                                      'alarm_clock_bound': [],
                                                      'probed_present': [],
                                                      'probed_missing': [],
                                                      'profile_id': ''}},
                         'geo_set': {'house': {'profiles': {'live': {'latitude': 1.0,
                                                                     'longitude': 2.0,
                                                                     'land': 'DE',
                                                                     'consumers': [{'id': 'pool',
                                                                                    'type': 'thermal_rc',
                                                                                    'label': 'Pool',
                                                                                    'ehal_bindings': {}},
                                                                                   {'id': 'kochen',
                                                                                    'label': 'Kochen',
                                                                                    'type': 'generic',
                                                                                    'nominal_power_kw': 1.0,
                                                                                    'id_locked': False,
                                                                                    'id_provisional_label': 'Kochen',
                                                                                    'ehal_bindings': {},
                                                                                    'earnie_role': 'known',
                                                                                    'use_profile_csv': False},
                                                                                   {'id': 'waermepumpe',
                                                                                    'label': 'Wärmepumpe',
                                                                                    'type': 'thermal_annual',
                                                                                    'id_locked': False,
                                                                                    'id_provisional_label': 'Wärmepumpe',
                                                                                    'ehal_bindings': {},
                                                                                    'heat_source': {'type': 'heat_pump',
                                                                                                    'heat_pump_type': 'luft'},
                                                                                    'heating_surface_w_per_m2': 70.0,
                                                                                    'heating_power_kw': 3.5}],
                                                                     'heating_enabled': True,
                                                                     'thermal': {'living_area_m2': 0.0,
                                                                                 'building_class': 3}}},
                                               'plant': {'ehal_bindings': {'x': 'y',
                                                                           'sens_grid_power_active': 'Lox_Grid'}}},
                                     'report': {'matched_markers': [],
                                                'skipped_markers': [],
                                                'created_consumers': ['kochen', 'waermepumpe'],
                                                'plant_fields': ['sens_grid_power_active'],
                                                'efm_created': [],
                                                'efm_skipped_typed': [],
                                                'efm_plant_filled': [],
                                                'alarm_clock_bound': [],
                                                'probed_present': [],
                                                'probed_missing': [],
                                                'profile_id': ''}},
                         'no_consumers': {'profiles': {'live': {'consumers': []}},
                                          'plant': {'ehal_bindings': {'sens_grid_power_active': 'Lox_Grid'}}},
                         'nothing': {'profiles': {'live': {'consumers': []}}}},
 'merge_efm': {'typed_bound': {'house': {'profiles': {'live': {'consumers': [{'id': 'kochen',
                                                                              'type': 'generic',
                                                                              'ehal_bindings': {'kochen.generic.sens_power_act': 'Zähler '
                                                                                                                                 'Kochen',
                                                                                                'consumer.kochen.sens_power_act': '',
                                                                                                'sens_energy_total': ''},
                                                                              'label': 'Kochen'},
                                                                             {'id': 'tv',
                                                                              'ehal_bindings': {'consumer.tv.sens_power_act': '',
                                                                                                'sens_energy_total': ''},
                                                                              'label': 'TV'},
                                                                             {'id': 'empty_name',
                                                                              'label': 'Empty name',
                                                                              'type': 'generic',
                                                                              'id_locked': False,
                                                                              'id_provisional_label': 'Empty '
                                                                                                      'name',
                                                                              'nominal_power_kw': 1.0,
                                                                              'use_profile_csv': False,
                                                                              'earnie_role': 'known',
                                                                              'ehal_bindings': {'consumer.empty_name.sens_power_act': '',
                                                                                                'sens_energy_total': ''}},
                                                                             {'id': 'group_empty',
                                                                              'label': 'Group '
                                                                                       'empty',
                                                                              'type': 'generic',
                                                                              'id_locked': False,
                                                                              'id_provisional_label': 'Group '
                                                                                                      'empty',
                                                                              'nominal_power_kw': 1.0,
                                                                              'use_profile_csv': False,
                                                                              'earnie_role': 'known',
                                                                              'ehal_bindings': {'consumer.group_empty.sens_power_act': '',
                                                                                                'sens_energy_total': ''}},
                                                                             {'id': 'nometa',
                                                                              'label': 'NoMeta',
                                                                              'type': 'generic',
                                                                              'id_locked': False,
                                                                              'id_provisional_label': 'NoMeta',
                                                                              'nominal_power_kw': 1.0,
                                                                              'use_profile_csv': False,
                                                                              'earnie_role': 'known',
                                                                              'ehal_bindings': {'consumer.nometa.sens_power_act': '',
                                                                                                'sens_energy_total': ''}},
                                                                             {'id': 'smart',
                                                                              'label': 'smart',
                                                                              'type': 'generic',
                                                                              'id_locked': False,
                                                                              'id_provisional_label': 'smart',
                                                                              'nominal_power_kw': 1.0,
                                                                              'use_profile_csv': False,
                                                                              'earnie_role': 'known',
                                                                              'ehal_bindings': {'consumer.smart.sens_power_act': '',
                                                                                                'sens_energy_total': ''}},
                                                                             {'id': 'waermepumpe',
                                                                              'label': 'Wärmepumpe',
                                                                              'type': 'thermal_annual',
                                                                              'id_locked': False,
                                                                              'id_provisional_label': 'Wärmepumpe',
                                                                              'nominal_power_kw': 1.0,
                                                                              'use_profile_csv': False,
                                                                              'heat_source': {'type': 'heat_pump',
                                                                                              'heat_pump_type': 'luft'},
                                                                              'heating_surface_w_per_m2': 70.0,
                                                                              'ehal_bindings': {'heatpump.waermepumpe.sens_power_act': '',
                                                                                                'sens_energy_total': ''}}],
                                                               'heating_enabled': True,
                                                               'thermal': {'living_area_m2': 0.0,
                                                                           'building_class': 3}}},
                                         'plant': {'ehal_bindings': {'sens_grid_power_active': '',
                                                                     'sens_ess_power': '',
                                                                     'sens_pv_production_active': '',
                                                                     'sens_pv_energy': ''}}},
                               'report': {'matched_markers': [],
                                          'skipped_markers': [],
                                          'created_consumers': [],
                                          'plant_fields': [],
                                          'efm_created': ['empty_name',
                                                          'group_empty',
                                                          'nometa',
                                                          'smart',
                                                          'waermepumpe'],
                                          'efm_skipped_typed': [],
                                          'efm_plant_filled': ['sens_ess_power',
                                                               'sens_pv_production_active',
                                                               'sens_pv_production_active'],
                                          'alarm_clock_bound': [],
                                          'probed_present': [],
                                          'probed_missing': [],
                                          'profile_id': ''}},
               'empty': {'house': {'profiles': {'live': {'heating_enabled': True,
                                                         'thermal': {'living_area_m2': 0.0,
                                                                     'building_class': 3},
                                                         'consumers': [{'id': 'empty_name',
                                                                        'label': 'Empty name',
                                                                        'type': 'generic',
                                                                        'id_locked': False,
                                                                        'id_provisional_label': 'Empty '
                                                                                                'name',
                                                                        'nominal_power_kw': 1.0,
                                                                        'use_profile_csv': False,
                                                                        'earnie_role': 'known',
                                                                        'ehal_bindings': {'consumer.empty_name.sens_power_act': '',
                                                                                          'sens_energy_total': ''}},
                                                                       {'id': 'group_empty',
                                                                        'label': 'Group empty',
                                                                        'type': 'generic',
                                                                        'id_locked': False,
                                                                        'id_provisional_label': 'Group '
                                                                                                'empty',
                                                                        'nominal_power_kw': 1.0,
                                                                        'use_profile_csv': False,
                                                                        'earnie_role': 'known',
                                                                        'ehal_bindings': {'consumer.group_empty.sens_power_act': '',
                                                                                          'sens_energy_total': ''}},
                                                                       {'id': 'nometa',
                                                                        'label': 'NoMeta',
                                                                        'type': 'generic',
                                                                        'id_locked': False,
                                                                        'id_provisional_label': 'NoMeta',
                                                                        'nominal_power_kw': 1.0,
                                                                        'use_profile_csv': False,
                                                                        'earnie_role': 'known',
                                                                        'ehal_bindings': {'consumer.nometa.sens_power_act': '',
                                                                                          'sens_energy_total': ''}},
                                                                       {'id': 'tv',
                                                                        'label': 'TV',
                                                                        'type': 'generic',
                                                                        'id_locked': False,
                                                                        'id_provisional_label': 'TV',
                                                                        'nominal_power_kw': 1.0,
                                                                        'use_profile_csv': False,
                                                                        'earnie_role': 'known',
                                                                        'ehal_bindings': {'consumer.tv.sens_power_act': '',
                                                                                          'sens_energy_total': ''}},
                                                                       {'id': 'smart',
                                                                        'label': 'smart',
                                                                        'type': 'generic',
                                                                        'id_locked': False,
                                                                        'id_provisional_label': 'smart',
                                                                        'nominal_power_kw': 1.0,
                                                                        'use_profile_csv': False,
                                                                        'earnie_role': 'known',
                                                                        'ehal_bindings': {'consumer.smart.sens_power_act': '',
                                                                                          'sens_energy_total': ''}},
                                                                       {'id': 'kochen',
                                                                        'label': 'Kochen',
                                                                        'type': 'generic',
                                                                        'id_locked': False,
                                                                        'id_provisional_label': 'Kochen',
                                                                        'nominal_power_kw': 1.0,
                                                                        'use_profile_csv': False,
                                                                        'earnie_role': 'known',
                                                                        'ehal_bindings': {'consumer.kochen.sens_power_act': '',
                                                                                          'sens_energy_total': ''}},
                                                                       {'id': 'waermepumpe',
                                                                        'label': 'Wärmepumpe',
                                                                        'type': 'thermal_annual',
                                                                        'id_locked': False,
                                                                        'id_provisional_label': 'Wärmepumpe',
                                                                        'nominal_power_kw': 1.0,
                                                                        'use_profile_csv': False,
                                                                        'heat_source': {'type': 'heat_pump',
                                                                                        'heat_pump_type': 'luft'},
                                                                        'heating_surface_w_per_m2': 70.0,
                                                                        'ehal_bindings': {'heatpump.waermepumpe.sens_power_act': '',
                                                                                          'sens_energy_total': ''}}]}},
                                   'plant': {'ehal_bindings': {'sens_ess_power': '',
                                                               'sens_grid_power_active': '',
                                                               'sens_grid_energy_import': '',
                                                               'sens_grid_energy_export': '',
                                                               'sens_pv_production_active': '',
                                                               'sens_pv_energy': ''}}},
                         'report': {'matched_markers': [],
                                    'skipped_markers': [],
                                    'created_consumers': [],
                                    'plant_fields': [],
                                    'efm_created': ['empty_name',
                                                    'group_empty',
                                                    'nometa',
                                                    'tv',
                                                    'smart',
                                                    'kochen',
                                                    'waermepumpe'],
                                    'efm_skipped_typed': [],
                                    'efm_plant_filled': ['sens_ess_power',
                                                         'sens_grid_power_active',
                                                         'sens_pv_production_active',
                                                         'sens_grid_power_active',
                                                         'sens_pv_production_active'],
                                    'alarm_clock_bound': [],
                                    'probed_present': [],
                                    'probed_missing': [],
                                    'profile_id': ''}},
               'no_meters': {'profiles': {'live': {}}}},
 'collect_scoped_pv_live_from_bindings': {'full': {'inv.i1.sens_inv_power_pv': 0.0,
                                                   'pv.p1.sens_pv_production_active': 1200.5,
                                                   'pv.p3.sens_pv_production_active': 7.0},
                                          'calls': ['inv.i1.sens_inv_power_pv',
                                                    'inv.i3.sens_inv_power_pv',
                                                    'pv.p1.sens_pv_production_active',
                                                    'pv.p3.sens_pv_production_active',
                                                    'pv.p4.sens_pv_production_active'],
                                          'not_dict': {},
                                          'not_lists': {}},
 'inv_pv_coverage_complete': [[False, True, False, True, True, False, False, False],
                              [False, True, False, True, True, False, False, False],
                              [False, True, False, True, True, False, False, False],
                              [False, True, True, True, True, False, False, False],
                              [False, True, False, True, True, False, True, False]]}
