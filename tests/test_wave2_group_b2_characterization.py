"""Characterization tests for the wave-2 complexity split (group B2).

Inputs -> today's output for the branches of the split functions that the module
tests do not reach: ``house_config.known_chart_display``, ``house_config.migrate_inverters``,
``house_config.required_signal_activation``, ``house_config.scenario_resolution`` and
``house_config.tared_tariffs.collect_tared_load_errors``. Expected values were recorded
from the code before the split.
"""
from __future__ import annotations

import math
from datetime import datetime

import pytest

import data.consumption_profiles as consumption_profiles
from house_config import known_chart_display as kcd
from house_config import migrate_inverters as mi
from house_config import required_signal_activation as rsa
from house_config import scenario_resolution as sr
from house_config import tared_tariffs as tt
from runtime_store.data_model import CURRENT_DATA_MODEL, DATA_MODEL_KEY


def _outcome(fn, *args, **kwargs):
    try:
        return ("ok", fn(*args, **kwargs))
    except Exception as exc:  # noqa: BLE001 - characterization records any failure
        return ("raise", type(exc).__name__, str(exc))


# --- known_chart_display.apply_known_generic_to_chart_rows ------------------

_KNOWN_FIXED = [
    {"id": "wm", "label": "Waschen", "kw": 0.8},
    {"id": "dw", "name": "Spülen", "kw": 1.5},
    {"id": "off", "kw": 0.0},
    {"id": "tiny", "kw": 5e-7},
]


def _chart_rows() -> list[dict]:
    slot = "2026-12-01T10:00:00"
    return [
        {"Verbrauch-Prognose (kW)": 3.0},
        {"date": "not-a-date", "Verbrauch-Prognose (kW)": 3.0},
        {"slot_datetime": datetime(2026, 12, 1, 10), "Verbrauch-Prognose (kW)": 3.0},
        {"date": slot, "Verbrauch-Prognose (kW)": 1.0},
        {"date": slot, "Verbrauch-Prognose (kW)": None},
        {"date": slot, "Verbrauch-Prognose (kW)": -1.0},
        {"date": slot, "Verbrauch-Prognose (kW)": 3.0, "PV-Ist (kW)": 0.0},
        {"date": slot, "Verbrauch-Prognose (kW)": 3.0, "Ist Batterie-Leistung (kW)": 1.0},
        {
            "date": slot,
            "Verbrauch-Prognose (kW)": 3.0,
            "PV-Ist (kW)": math.nan,
            "Ist Batterie-Leistung (kW)": "x",
        },
        {"date": slot, "Verbrauch-Prognose (kW)": 3.0, "PV-Ist (kW)": None},
        {"date": slot, "Verbrauch-Prognose (kW)": 3.0, "Waschen (kW)": 0.5},
        {"date": slot, "Verbrauch-Prognose (kW)": 3.0, "Waschen (kW)": None},
        {"date": slot, "Verbrauch-Prognose (kW)": 0.0},
    ]


def _patch_known(monkeypatch, fixed):
    monkeypatch.setattr(kcd, "_known_fixed_for_chart", lambda profile: list(fixed))
    monkeypatch.setattr(
        consumption_profiles,
        "modeled_consumer_kw_at_datetime",
        lambda consumer, slot: consumer.get("kw"),
    )


def _run_known_chart(monkeypatch) -> dict:
    out: dict = {}
    _patch_known(monkeypatch, _KNOWN_FIXED)
    rows = _chart_rows()
    kcd.apply_known_generic_to_chart_rows(rows, house_profile={})
    # NaN never equals itself: replace it for the comparison.
    out["all"] = [
        {k: ("nan" if isinstance(v, float) and math.isnan(v) else v) for k, v in row.items()}
        for row in rows
    ]
    only_tiny = [{"date": "2026-12-01T10:00:00", "Verbrauch-Prognose (kW)": 3.0}]
    _patch_known(monkeypatch, [_KNOWN_FIXED[3]])
    kcd.apply_known_generic_to_chart_rows(only_tiny, house_profile={})
    out["only_tiny"] = only_tiny
    empty_rows: list[dict] = []
    kcd.apply_known_generic_to_chart_rows(empty_rows, house_profile={})
    out["empty_rows"] = empty_rows
    _patch_known(monkeypatch, [])
    no_fixed = _chart_rows()[3:4]
    kcd.apply_known_generic_to_chart_rows(no_fixed, house_profile={})
    out["no_fixed"] = no_fixed
    return out


def test_apply_known_generic_to_chart_rows(monkeypatch):
    assert _run_known_chart(monkeypatch) == _EXPECTED["known_chart"]


# --- migrate_inverters.migrate_components_inverters --------------------------

_INVERTER_DOCS = {
    "already": {
        "inverters": [{"id": "wr_main"}],
        "batteries": [{"id": "b1", "inverter_id": "wr_main"}],
        "pv_systems": [{"id": "pv1", "inverter_id": "wr_main"}],
    },
    "empty": {},
    "inverters_not_list": {"inverters": "x", "batteries": []},
    "kind_residue": {
        "inverters": [{"id": "wr_main"}, "bad", {"id": " "}],
        "batteries": [{"id": "b1", "kind": "battery_inverter", "inverter_id": "wr_main"}],
        "pv_systems": [{"id": "pv1", "inverter_id": "wr_main"}],
    },
    "full": {
        "x": 1,
        "batteries": [
            "bad",
            {"id": "b1", "kind": "battery_inverter"},
            {"id": "b2", "kind": "ISOLATED", "label": "Station"},
            {"kind": "isolated"},
            {"id": "ps", "type": "powerstation", "backing": "Virtual", "inverter_id": "q", "kind": "isolated"},
            {"id": "b3", "inverter_id": "wr_x"},
            {"id": "b4", "kind": None, "type": "Powerstation", "backing": "real"},
        ],
        "pv_systems": ["bad", {"id": "pv1"}, {"id": "pv2", "inverter_id": " "}, {"id": "pv3", "inverter_id": "wr_y"}],
    },
    "island_exists": {
        "inverters": [{"id": "wr_b2", "label": "own"}],
        "batteries": [{"id": "b2", "kind": "isolated"}],
    },
    "pv_only": {"pv_systems": [{"id": "pv1"}]},
    "has_inverters_missing_ids": {
        "inverters": [{"id": "wr_main"}],
        "batteries": [{"id": "b1"}],
    },
}


def _strip_model(doc):
    if isinstance(doc, dict) and DATA_MODEL_KEY in doc:
        doc = dict(doc)
        assert doc.pop(DATA_MODEL_KEY) == CURRENT_DATA_MODEL
    return doc


def _run_migrate_inverters() -> dict:
    out: dict = {}
    for name, doc in _INVERTER_DOCS.items():
        new_doc, changed = mi.migrate_components_inverters(doc)
        out[name] = {"same_object": new_doc is doc, "changed": changed, "doc": _strip_model(new_doc)}
    return out


def test_migrate_components_inverters():
    assert _run_migrate_inverters() == _EXPECTED["migrate_inverters"]


# --- required_signal_activation ---------------------------------------------

_CONSUMERS = [
    {"id": "wp", "type": "heat_pump"},
    {"id": "wp2", "type": "heat_pump", "ehal_bindings": {"x": "y"}},
    {"id": "g", "type": "generic"},
    {"id": "car", "type": "ev"},
    {"id": "", "type": "heat_pump"},
    {"id": "pool", "type": "pool_filter"},
    "bad",
]

_HOUSES = {
    "dict_profiles": {
        "plant": {"ehal_bindings": {"sens_pv_production_active": "P", "other": "o"}},
        "profiles": {"a": {"consumers": _CONSUMERS}, "b": "bad", "c": {"label": "no consumers"}},
    },
    "list_profiles": {
        "plant": "bad",
        "profiles": [{"consumers": _CONSUMERS[:2]}, "bad", {"consumers": None}],
    },
    "no_profiles": {"plant": {}},
    "profiles_other": {"profiles": "x"},
    "not_dict": "bad",
    "empty": {},
}


def _run_activate_in_house() -> dict:
    return {name: rsa.activate_required_in_house(house) for name, house in _HOUSES.items()}


def test_activate_required_in_house():
    assert _run_activate_in_house() == _EXPECTED["activate_in_house"]


_MISSING_HOUSES = {
    "plant_missing": {"plant": {}},
    "plant_retired_pv": {
        "plant": {"ehal_bindings": {"sens_grid_power_active": "G", "sens_pv_production_active": "P"}},
    },
    "plant_ok": {"plant": {"ehal_bindings": {"sens_grid_power_active": "G"}}},
    "plant_bad_bindings": {"plant": {"ehal_bindings": "x"}},
    "plant_not_dict_consumer_missing": {
        "plant": "x",
        "profiles": {"a": "bad", "b": {"consumers": ["bad", {"id": "wp", "type": "heat_pump"}, {"id": "pool", "type": "pool_filter"}]}},
    },
    "list_profiles_ok": {
        "profiles": [{"consumers": [{"id": "car", "type": "ev"}, {"id": "", "type": "heat_pump"}]}, "bad"],
    },
    "profiles_none": {"profiles": None},
    "consumers_none": {"profiles": {"a": {"consumers": None}}},
    "generic_only": {"profiles": {"a": {"consumers": [{"id": "g", "type": "generic"}, {"id": "pool", "type": "pool", "ehal_bindings": {"consumer.pool.set_enable": "E"}}]}}},
}

_MISSING_COMPONENTS = {
    "empty": {},
    "wallbox_missing": {"wallboxes": ["bad", {"id": ""}, {"id": "wb1"}]},
    "wallbox_ok": {"wallboxes": [{"id": "wb1", "ehal_bindings": {"evcs.wb1.set_evcs_max_current": "A"}}]},
    "battery_missing": {
        "inverters": [{"id": "wr_main", "ac_connection": "grid_tied"}],
        "batteries": ["bad", {"id": ""}, {"id": "b1", "type": "house", "inverter_id": "wr_main"}],
    },
    "inverter_missing": {
        "inverters": ["bad", {"id": ""}, {"id": "wr_main", "control": "FULL"}],
        "pv_systems": [{"id": "pv1", "inverter_id": "wr_main"}],
    },
    "inverter_no_control": {"inverters": [{"id": "wr_main", "control": "none"}]},
}


def _run_pack_missing() -> dict:
    out: dict = {}
    for backend in ("loxone", "ha"):
        out[backend] = {
            "house": {
                name: rsa._house_missing_required(house) for name, house in _MISSING_HOUSES.items()
            },
            "components": {
                name: rsa._components_missing_required(comp, backend=backend)
                for name, comp in _MISSING_COMPONENTS.items()
            },
            "pack": [
                rsa.pack_missing_required(None, None, backend=backend),
                rsa.pack_missing_required({}, "x", backend=backend),
                rsa.pack_missing_required(
                    _MISSING_HOUSES["plant_ok"], _MISSING_COMPONENTS["wallbox_missing"], backend=backend
                ),
                rsa.pack_missing_required(
                    _MISSING_HOUSES["plant_missing"], _MISSING_COMPONENTS["empty"], backend=backend
                ),
            ],
        }
    return out


def test_pack_missing_required_branches():
    assert _run_pack_missing() == _EXPECTED["pack_missing"]


# --- scenario_resolution ---------------------------------------------------

_PROFILES_DOC = {
    "profiles": {
        "home": {"latitude": 47.5, "longitude": 9.7, "land": "AT"},
        "home_de": {"latitude": 52.5, "longitude": 13.4, "land": "DE", "timezone_name": "Europe/Berlin"},
    }
}


def _patch_scenario(monkeypatch, calls: list, *, flex=None):
    def rec(name, result=None):
        def _fn(*args, **kwargs):
            calls.append((name, args, kwargs))
            return result(*args, **kwargs) if callable(result) else result

        return _fn

    monkeypatch.setattr(sr, "load_components_document", rec("load_components", {"components": "loaded"}))
    monkeypatch.setattr(
        sr,
        "resolve_components_into_settings",
        rec("resolve_components", lambda out, comps: {**out, "_resolved": True}),
    )
    monkeypatch.setattr(sr, "load_house_profiles_document", rec("load_profiles", _PROFILES_DOC))
    monkeypatch.setattr(
        sr,
        "apply_scenario_heating_systems",
        rec("apply_heating", lambda profile, picks, by_id, **kw: {**profile, "_heating": dict(picks)}),
    )
    monkeypatch.setattr(sr, "heating_systems_by_id", rec("heating_by_id", {"hs": {}}))
    monkeypatch.setattr(sr, "foreign_reference_ids", rec("foreign_refs", ["f"]))
    monkeypatch.setattr(sr, "collect_planning_flex_consumers", rec("flex", flex))
    monkeypatch.setattr(sr, "_attach_tariffs", rec("attach_tariffs"))
    monkeypatch.setattr(sr, "_check_import_cap", rec("check_import_cap"))
    monkeypatch.setattr(sr, "resolve_export_tariff_id", rec("resolve_export", lambda tid: f"R:{tid}"))


_SCENARIO_CASES = [
    ("legacy_battery_id", {"battery_id": " b1 "}, {"components": {"c": 1}}, None),
    ("legacy_battery_id_empty", {"battery_id": None}, {"components": {"c": 1}}, None),
    ("legacy_battery_id_kept", {"battery_id": "b1", "battery_ids": ["b2"]}, {"components": {}}, None),
    ("legacy_battery_id_empty_list", {"battery_id": "b1", "battery_ids": []}, {"components": {}}, None),
    ("no_components", {}, {}, None),
    ("components_path", {"import_tariff_id": " t1 ", "export_tariff_id": "e1"}, {"components_path": "c.json"}, None),
    ("legacy_feed_in", {"k_push_cent": 7}, {"components": {}}, None),
    ("heating_without_profile", {"heating_system_ids": {"wp": "hs"}}, {"components": {}}, None),
    ("heating_bad", {"heating_system_ids": "x"}, {"components": {}}, None),
    ("unknown_profile", {"house_profile_id": "nope"}, {"components": {}}, None),
    (
        "profile_heating_flex",
        {"house_profile_id": " home ", "heating_system_ids": {"wp": "hs"}, "latitude": 1.0},
        {"components": {"k": 1}},
        [{"id": "flex"}],
    ),
    ("profile_de_no_flex", {"house_profile_id": "home_de"}, {"components": {}}, []),
    ("no_profile_geo_given", {"latitude": 1.0, "longitude": 2.0, "timezone_name": "UTC"}, {"components": {}}, None),
    ("no_profile_blank_tz", {"timezone_name": "  "}, {"components": {}}, None),
    (
        "user_fixed",
        {
            "import_tariff_id": "__user_fixed__",
            "export_tariff_id": "__user_fixed__",
            "user_import_cent_kwh": 30,
            "user_export_cent_kwh": 8,
        },
        {"components": {}},
        None,
    ),
    ("user_cent_keys_dropped", {"user_import_cent_kwh": 30, "user_export_cent_kwh": 8}, {"components": {}}, None),
]


def _run_resolve_scenario(monkeypatch) -> dict:
    out: dict = {}
    for name, settings, kwargs, flex in _SCENARIO_CASES:
        calls: list = []
        _patch_scenario(monkeypatch, calls, flex=flex)
        result = _outcome(
            sr.resolve_scenario_settings,
            dict(settings),
            raw_config={"r": 1},
            tariffs_path="t.json",
            house_profiles_path="hp.json",
            grid_fees_path="gf.json",
            **kwargs,
        )
        out[name] = {"result": result, "calls": calls}
    return out


def test_resolve_scenario_settings(monkeypatch):
    assert _run_resolve_scenario(monkeypatch) == _EXPECTED["resolve_scenario"]


_LIVE_DOCS = {
    "first": {"profiles": {"": {"id": " p_from_id "}, "x": "bad", "home": {}, "other": {}}},
    "skip_bad": {"profiles": {"x": "bad", "home": {}}},
    "none_usable": {"profiles": {"": {}, "y": "bad"}},
    "no_profiles": {},
}

_LIVE_SETTINGS = [
    ("heating", {"heating_system_ids": {"wp": "hs"}}, "first"),
    ("heating_empty", {"heating_system_ids": {}, "latitude": 1}, "first"),
    ("with_profile", {"house_profile_id": "home", "latitude": 1, "longitude": 2, "timezone_name": "UTC", "k": 1}, "first"),
    ("blank_profile", {"house_profile_id": "  ", "latitude": 1}, "first"),
    ("none_profile", {"house_profile_id": None}, "skip_bad"),
    ("missing_first", {}, "first"),
    ("none_usable", {}, "none_usable"),
    ("no_profiles", {}, "no_profiles"),
]


def _run_prepare_live(monkeypatch) -> dict:
    out: dict = {}
    for name, settings, doc_name in _LIVE_SETTINGS:
        calls: list = []

        def _load(path, _doc=_LIVE_DOCS[doc_name], _calls=calls):
            _calls.append(path)
            return _doc

        monkeypatch.setattr(sr, "load_house_profiles_document", _load)
        original = dict(settings)
        result = _outcome(sr._prepare_live_scenario_settings, settings, house_profiles_path="hp.json")
        out[name] = {"result": result, "calls": calls, "input_unchanged": settings == original}
    return out


def test_prepare_live_scenario_settings(monkeypatch):
    assert _run_prepare_live(monkeypatch) == _EXPECTED["prepare_live"]


# --- tared_tariffs.collect_tared_load_errors -------------------------------


def _err(message: str) -> tt.TaredLoadError:
    return tt._restore_load_error(message, "FILE_INVALID", {})


def _patch_tared(monkeypatch, calls: list, fail: set[str]):
    def _name(path):
        if path is None:
            return None
        return str(path).replace("\\", "/").rsplit("/", 1)[-1]

    def load_tariff_set(path, user):
        calls.append(("tariffs", _name(path), _name(user)))
        if "tariffs" in fail:
            raise _err("tariffs bad")

    def load_grid_fees(path, user):
        calls.append(("grid", _name(path), _name(user)))
        if "grid" in fail:
            raise _err("grid bad")
        return "CATALOG"

    def pricing_context_for_profile(profile_id, profile):
        calls.append(("context", profile_id))
        if profile.get("fail_context"):
            raise _err(f"context {profile_id}")

    def profile_grid_fee(profile_id, profile, catalog):
        calls.append(("grid_fee", profile_id, catalog))
        if profile.get("fail_fee"):
            raise _err(f"fee {profile_id}")

    monkeypatch.setattr(tt, "load_tariff_set", load_tariff_set)
    monkeypatch.setattr(tt, "load_grid_fees", load_grid_fees)
    monkeypatch.setattr(tt, "pricing_context_for_profile", pricing_context_for_profile)
    monkeypatch.setattr(tt, "profile_grid_fee", profile_grid_fee)


def _run_collect_tared(monkeypatch, tmp_path) -> dict:
    files = {}
    for name in ("tariffs.json", "user_tariffs.json", "grid_fees.json", "user_grid_fees.json"):
        path = tmp_path / name
        path.write_text("{}", encoding="utf-8")
        files[name] = str(path)
    missing = str(tmp_path / "missing.json")
    profiles = {
        1: {"fail_context": True},
        "bad": "x",
        "ok": {},
        "fee": {"fail_fee": True},
        "both": {"fail_context": True, "fail_fee": True},
    }
    cases = {
        "minimal": ({"tariffs_path": files["tariffs.json"]}, set()),
        "user_missing": (
            {"tariffs_path": files["tariffs.json"], "user_tariffs_path": missing, "grid_fees_path": missing},
            {"tariffs"},
        ),
        "user_empty": (
            {"tariffs_path": files["tariffs.json"], "user_tariffs_path": "", "grid_fees_path": ""},
            set(),
        ),
        "all_files": (
            {
                "tariffs_path": files["tariffs.json"],
                "user_tariffs_path": files["user_tariffs.json"],
                "grid_fees_path": files["grid_fees.json"],
                "user_grid_fees_path": files["user_grid_fees.json"],
                "profiles": profiles,
            },
            set(),
        ),
        "grid_no_user": (
            {
                "tariffs_path": files["tariffs.json"],
                "grid_fees_path": files["grid_fees.json"],
                "user_grid_fees_path": missing,
                "profiles": profiles,
            },
            {"tariffs"},
        ),
        "grid_fails": (
            {
                "tariffs_path": files["tariffs.json"],
                "grid_fees_path": files["grid_fees.json"],
                "profiles": profiles,
            },
            {"grid"},
        ),
        "no_grid_profiles": ({"tariffs_path": files["tariffs.json"], "profiles": profiles}, set()),
        "profiles_empty": ({"tariffs_path": files["tariffs.json"], "profiles": {}}, set()),
    }
    out: dict = {}
    for name, (kwargs, fail) in cases.items():
        calls: list = []
        _patch_tared(monkeypatch, calls, fail)
        errors = tt.collect_tared_load_errors(**kwargs)
        out[name] = {"errors": errors, "calls": calls}
    return out


def test_collect_tared_load_errors(monkeypatch, tmp_path):
    assert _run_collect_tared(monkeypatch, tmp_path) == _EXPECTED["collect_tared"]


def _record() -> dict:  # pragma: no cover - used once to record _EXPECTED
    import tempfile
    from pathlib import Path

    recorded: dict = {}
    with pytest.MonkeyPatch.context() as mp:
        recorded["known_chart"] = _run_known_chart(mp)
    recorded["migrate_inverters"] = _run_migrate_inverters()
    recorded["activate_in_house"] = _run_activate_in_house()
    recorded["pack_missing"] = _run_pack_missing()
    with pytest.MonkeyPatch.context() as mp:
        recorded["resolve_scenario"] = _run_resolve_scenario(mp)
    with pytest.MonkeyPatch.context() as mp:
        recorded["prepare_live"] = _run_prepare_live(mp)
    with pytest.MonkeyPatch.context() as mp, tempfile.TemporaryDirectory() as tmp:
        recorded["collect_tared"] = _run_collect_tared(mp, Path(tmp))
    return recorded


_EXPECTED: dict = {'known_chart': {'all': [{'Verbrauch-Prognose (kW)': 3.0},
                         {'date': 'not-a-date', 'Verbrauch-Prognose (kW)': 3.0},
                         {'slot_datetime': datetime(2026, 12, 1, 10, 0),
                          'Verbrauch-Prognose (kW)': 0.7,
                          'Waschen (kW)': 0.8,
                          'Spülen (kW)': 1.5,
                          'tiny (kW)': 0.0},
                         {'date': '2026-12-01T10:00:00',
                          'Verbrauch-Prognose (kW)': 0.0,
                          'Waschen (kW)': 0.8,
                          'Spülen (kW)': 0.2},
                         {'date': '2026-12-01T10:00:00', 'Verbrauch-Prognose (kW)': None},
                         {'date': '2026-12-01T10:00:00', 'Verbrauch-Prognose (kW)': -1.0},
                         {'date': '2026-12-01T10:00:00', 'Verbrauch-Prognose (kW)': 3.0, 'PV-Ist (kW)': 0.0},
                         {'date': '2026-12-01T10:00:00',
                          'Verbrauch-Prognose (kW)': 3.0,
                          'Ist Batterie-Leistung (kW)': 1.0},
                         {'date': '2026-12-01T10:00:00',
                          'Verbrauch-Prognose (kW)': 0.7,
                          'PV-Ist (kW)': 'nan',
                          'Ist Batterie-Leistung (kW)': 'x',
                          'Waschen (kW)': 0.8,
                          'Spülen (kW)': 1.5,
                          'tiny (kW)': 0.0},
                         {'date': '2026-12-01T10:00:00',
                          'Verbrauch-Prognose (kW)': 0.7,
                          'PV-Ist (kW)': None,
                          'Waschen (kW)': 0.8,
                          'Spülen (kW)': 1.5,
                          'tiny (kW)': 0.0},
                         {'date': '2026-12-01T10:00:00',
                          'Verbrauch-Prognose (kW)': 1.5,
                          'Waschen (kW)': 0.5,
                          'Spülen (kW)': 1.5,
                          'tiny (kW)': 0.0},
                         {'date': '2026-12-01T10:00:00',
                          'Verbrauch-Prognose (kW)': 0.7,
                          'Waschen (kW)': 0.8,
                          'Spülen (kW)': 1.5,
                          'tiny (kW)': 0.0},
                         {'date': '2026-12-01T10:00:00', 'Verbrauch-Prognose (kW)': 0.0}],
                 'only_tiny': [{'date': '2026-12-01T10:00:00',
                                'Verbrauch-Prognose (kW)': 3.0,
                                'tiny (kW)': 0.0}],
                 'empty_rows': [],
                 'no_fixed': [{'date': '2026-12-01T10:00:00', 'Verbrauch-Prognose (kW)': 1.0}]},
 'migrate_inverters': {'already': {'same_object': True,
                                   'changed': False,
                                   'doc': {'inverters': [{'id': 'wr_main'}],
                                           'batteries': [{'id': 'b1', 'inverter_id': 'wr_main'}],
                                           'pv_systems': [{'id': 'pv1', 'inverter_id': 'wr_main'}]}},
                       'empty': {'same_object': False,
                                 'changed': True,
                                 'doc': {'inverters': [{'id': 'wr_main',
                                                        'label': 'Haupt-Wechselrichter',
                                                        'type': 'hybrid',
                                                        'ac_connection': 'grid_tied',
                                                        'control': 'full',
                                                        'ehal_bindings': {}}],
                                         'batteries': [],
                                         'pv_systems': []}},
                       'inverters_not_list': {'same_object': False,
                                              'changed': True,
                                              'doc': {'inverters': [{'id': 'wr_main',
                                                                     'label': 'Haupt-Wechselrichter',
                                                                     'type': 'hybrid',
                                                                     'ac_connection': 'grid_tied',
                                                                     'control': 'full',
                                                                     'ehal_bindings': {}}],
                                                      'batteries': [],
                                                      'pv_systems': []}},
                       'kind_residue': {'same_object': False,
                                        'changed': True,
                                        'doc': {'inverters': [{'id': 'wr_main'}, {'id': ' '}],
                                                'batteries': [{'id': 'b1', 'inverter_id': 'wr_main'}],
                                                'pv_systems': [{'id': 'pv1', 'inverter_id': 'wr_main'}]}},
                       'full': {'same_object': False,
                                'changed': True,
                                'doc': {'x': 1,
                                        'batteries': [{'id': 'b1', 'inverter_id': 'wr_main'},
                                                      {'id': 'b2',
                                                       'label': 'Station',
                                                       'inverter_id': 'wr_b2'},
                                                      {'inverter_id': 'wr_island_2'},
                                                      {'id': 'ps',
                                                       'type': 'powerstation',
                                                       'backing': 'Virtual'},
                                                      {'id': 'b3', 'inverter_id': 'wr_x'},
                                                      {'id': 'b4',
                                                       'type': 'Powerstation',
                                                       'backing': 'real',
                                                       'inverter_id': 'wr_main'}],
                                        'pv_systems': [{'id': 'pv1', 'inverter_id': 'wr_main'},
                                                       {'id': 'pv2', 'inverter_id': 'wr_main'},
                                                       {'id': 'pv3', 'inverter_id': 'wr_y'}],
                                        'inverters': [{'id': 'wr_main',
                                                       'label': 'Haupt-Wechselrichter',
                                                       'type': 'hybrid',
                                                       'ac_connection': 'grid_tied',
                                                       'control': 'full',
                                                       'ehal_bindings': {}},
                                                      {'id': 'wr_b2',
                                                       'label': 'Powerstation-WR Station',
                                                       'type': 'hybrid',
                                                       'ac_connection': 'island',
                                                       'control': 'full',
                                                       'owned_by': 'b2',
                                                       'ehal_bindings': {}},
                                                      {'id': 'wr_island_2',
                                                       'label': 'Powerstation-WR ',
                                                       'type': 'hybrid',
                                                       'ac_connection': 'island',
                                                       'control': 'full',
                                                       'owned_by': '',
                                                       'ehal_bindings': {}}]}},
                       'island_exists': {'same_object': False,
                                         'changed': True,
                                         'doc': {'inverters': [{'id': 'wr_b2', 'label': 'own'},
                                                               {'id': 'wr_main',
                                                                'label': 'Haupt-Wechselrichter',
                                                                'type': 'hybrid',
                                                                'ac_connection': 'grid_tied',
                                                                'control': 'full',
                                                                'ehal_bindings': {}}],
                                                 'batteries': [{'id': 'b2', 'inverter_id': 'wr_b2'}],
                                                 'pv_systems': []}},
                       'pv_only': {'same_object': False,
                                   'changed': True,
                                   'doc': {'pv_systems': [{'id': 'pv1', 'inverter_id': 'wr_main'}],
                                           'inverters': [{'id': 'wr_main',
                                                          'label': 'Haupt-Wechselrichter',
                                                          'type': 'hybrid',
                                                          'ac_connection': 'grid_tied',
                                                          'control': 'full',
                                                          'ehal_bindings': {}}],
                                           'batteries': []}},
                       'has_inverters_missing_ids': {'same_object': False,
                                                     'changed': True,
                                                     'doc': {'inverters': [{'id': 'wr_main'}],
                                                             'batteries': [{'id': 'b1',
                                                                            'inverter_id': 'wr_main'}],
                                                             'pv_systems': []}}},
 'activate_in_house': {'dict_profiles': {'plant': {'ehal_bindings': {'other': 'o',
                                                                     'sens_grid_power_active': ''}},
                                         'profiles': {'a': {'consumers': [{'id': 'wp', 'type': 'heat_pump'},
                                                                          {'id': 'wp2',
                                                                           'type': 'heat_pump',
                                                                           'ehal_bindings': {'x': 'y'}},
                                                                          {'id': 'g', 'type': 'generic'},
                                                                          {'id': 'car', 'type': 'ev'},
                                                                          {'id': '', 'type': 'heat_pump'},
                                                                          {'id': 'pool',
                                                                           'type': 'pool_filter',
                                                                           'ehal_bindings': {'consumer.pool.set_enable': ''}},
                                                                          'bad']},
                                                      'b': 'bad',
                                                      'c': {'label': 'no consumers', 'consumers': []}}},
                       'list_profiles': {'plant': 'bad',
                                         'profiles': [{'consumers': [{'id': 'wp', 'type': 'heat_pump'},
                                                                     {'id': 'wp2',
                                                                      'type': 'heat_pump',
                                                                      'ehal_bindings': {'x': 'y'}}]},
                                                      'bad', {'consumers': []}]},
                       'no_profiles': {'plant': {'ehal_bindings': {'sens_grid_power_active': ''}}},
                       'profiles_other': {'profiles': 'x'},
                       'not_dict': {},
                       'empty': {}},
 'pack_missing': {'loxone': {'house': {'plant_missing': True,
                                       'plant_retired_pv': True,
                                       'plant_ok': False,
                                       'plant_bad_bindings': True,
                                       'plant_not_dict_consumer_missing': True,
                                       'list_profiles_ok': False,
                                       'profiles_none': False,
                                       'consumers_none': False,
                                       'generic_only': False},
                             'components': {'empty': False,
                                            'wallbox_missing': True,
                                            'wallbox_ok': False,
                                            'battery_missing': True,
                                            'inverter_missing': True,
                                            'inverter_no_control': False},
                             'pack': [False, False, True, True]},
                  'ha': {'house': {'plant_missing': True,
                                   'plant_retired_pv': True,
                                   'plant_ok': False,
                                   'plant_bad_bindings': True,
                                   'plant_not_dict_consumer_missing': True,
                                   'list_profiles_ok': False,
                                   'profiles_none': False,
                                   'consumers_none': False,
                                   'generic_only': False},
                         'components': {'empty': False,
                                        'wallbox_missing': True,
                                        'wallbox_ok': False,
                                        'battery_missing': True,
                                        'inverter_missing': True,
                                        'inverter_no_control': False},
                         'pack': [False, False, True, True]}},
 'resolve_scenario': {'legacy_battery_id': {'result': ('ok',
                                                       {'battery_ids': ['b1'],
                                                        '_resolved': True,
                                                        'latitude': 48.2,
                                                        'longitude': 16.37,
                                                        'timezone_name': 'Europe/Vienna'}),
                                            'calls': [('resolve_components',
                                                       ({'battery_ids': ['b1']}, {'c': 1}), {}),
                                                      ('attach_tariffs',
                                                       ({'battery_ids': ['b1'],
                                                         '_resolved': True,
                                                         'latitude': 48.2,
                                                         'longitude': 16.37,
                                                         'timezone_name': 'Europe/Vienna'},),
                                                       {'tariffs_path': 't.json',
                                                        'grid_fees_path': 'gf.json',
                                                        'import_tariff_id': None,
                                                        'export_tariff_id': None,
                                                        'user_cents': {},
                                                        'profile': None}),
                                                      ('check_import_cap',
                                                       ({'battery_ids': ['b1'],
                                                         '_resolved': True,
                                                         'latitude': 48.2,
                                                         'longitude': 16.37,
                                                         'timezone_name': 'Europe/Vienna'},),
                                                       {})]},
                      'legacy_battery_id_empty': {'result': ('ok',
                                                             {'battery_ids': [],
                                                              '_resolved': True,
                                                              'latitude': 48.2,
                                                              'longitude': 16.37,
                                                              'timezone_name': 'Europe/Vienna'}),
                                                  'calls': [('resolve_components',
                                                             ({'battery_ids': []}, {'c': 1}), {}),
                                                            ('attach_tariffs',
                                                             ({'battery_ids': [],
                                                               '_resolved': True,
                                                               'latitude': 48.2,
                                                               'longitude': 16.37,
                                                               'timezone_name': 'Europe/Vienna'},),
                                                             {'tariffs_path': 't.json',
                                                              'grid_fees_path': 'gf.json',
                                                              'import_tariff_id': None,
                                                              'export_tariff_id': None,
                                                              'user_cents': {},
                                                              'profile': None}),
                                                            ('check_import_cap',
                                                             ({'battery_ids': [],
                                                               '_resolved': True,
                                                               'latitude': 48.2,
                                                               'longitude': 16.37,
                                                               'timezone_name': 'Europe/Vienna'},),
                                                             {})]},
                      'legacy_battery_id_kept': {'result': ('ok',
                                                            {'battery_ids': ['b2'],
                                                             '_resolved': True,
                                                             'latitude': 48.2,
                                                             'longitude': 16.37,
                                                             'timezone_name': 'Europe/Vienna'}),
                                                 'calls': [('resolve_components',
                                                            ({'battery_ids': ['b2']}, {}), {}),
                                                           ('attach_tariffs',
                                                            ({'battery_ids': ['b2'],
                                                              '_resolved': True,
                                                              'latitude': 48.2,
                                                              'longitude': 16.37,
                                                              'timezone_name': 'Europe/Vienna'},),
                                                            {'tariffs_path': 't.json',
                                                             'grid_fees_path': 'gf.json',
                                                             'import_tariff_id': None,
                                                             'export_tariff_id': None,
                                                             'user_cents': {},
                                                             'profile': None}),
                                                           ('check_import_cap',
                                                            ({'battery_ids': ['b2'],
                                                              '_resolved': True,
                                                              'latitude': 48.2,
                                                              'longitude': 16.37,
                                                              'timezone_name': 'Europe/Vienna'},),
                                                            {})]},
                      'legacy_battery_id_empty_list': {'result': ('ok',
                                                                  {'battery_ids': ['b1'],
                                                                   '_resolved': True,
                                                                   'latitude': 48.2,
                                                                   'longitude': 16.37,
                                                                   'timezone_name': 'Europe/Vienna'}),
                                                       'calls': [('resolve_components',
                                                                  ({'battery_ids': ['b1']}, {}), {}),
                                                                 ('attach_tariffs',
                                                                  ({'battery_ids': ['b1'],
                                                                    '_resolved': True,
                                                                    'latitude': 48.2,
                                                                    'longitude': 16.37,
                                                                    'timezone_name': 'Europe/Vienna'},),
                                                                  {'tariffs_path': 't.json',
                                                                   'grid_fees_path': 'gf.json',
                                                                   'import_tariff_id': None,
                                                                   'export_tariff_id': None,
                                                                   'user_cents': {},
                                                                   'profile': None}),
                                                                 ('check_import_cap',
                                                                  ({'battery_ids': ['b1'],
                                                                    '_resolved': True,
                                                                    'latitude': 48.2,
                                                                    'longitude': 16.37,
                                                                    'timezone_name': 'Europe/Vienna'},),
                                                                  {})]},
                      'no_components': {'result': ('raise', 'ValueError',
                                                   'components_path oder components erforderlich.'),
                                        'calls': []},
                      'components_path': {'result': ('ok',
                                                     {'_resolved': True,
                                                      'latitude': 48.2,
                                                      'longitude': 16.37,
                                                      'timezone_name': 'Europe/Vienna'}),
                                          'calls': [('load_components', ('c.json',), {}),
                                                    ('resolve_components',
                                                     ({'import_tariff_id': ' t1 ', 'export_tariff_id': 'e1'},
                                                      {'components': 'loaded'}),
                                                     {}),
                                                    ('resolve_export', ('e1',), {}),
                                                    ('attach_tariffs',
                                                     ({'_resolved': True,
                                                       'latitude': 48.2,
                                                       'longitude': 16.37,
                                                       'timezone_name': 'Europe/Vienna'},),
                                                     {'tariffs_path': 't.json',
                                                      'grid_fees_path': 'gf.json',
                                                      'import_tariff_id': 't1',
                                                      'export_tariff_id': 'R:e1',
                                                      'user_cents': {},
                                                      'profile': None}),
                                                    ('check_import_cap',
                                                     ({'_resolved': True,
                                                       'latitude': 48.2,
                                                       'longitude': 16.37,
                                                       'timezone_name': 'Europe/Vienna'},),
                                                     {})]},
                      'legacy_feed_in': {'result': ('raise', 'ValueError',
                                                    'Szenario-Einstellungen k_push_cent werden nicht mehr '
                                                    'unterstützt — Einspeisetarif über export_tariff_id '
                                                    'wählen (z. B. Eigener Festpreis); Konfiguration '
                                                    'migrieren: Streamlit-Seite „Konfigurations-Migration“ '
                                                    'oder python -m scripts.migrate_config --config-dir '
                                                    '<config>.'),
                                         'calls': [('resolve_components', ({'k_push_cent': 7}, {}), {})]},
                      'heating_without_profile': {'result': ('raise', 'ValueError',
                                                             'Szenario: heating_system_ids ohne '
                                                             'house_profile_id.'),
                                                  'calls': [('resolve_components',
                                                             ({'heating_system_ids': {'wp': 'hs'}}, {}),
                                                             {})]},
                      'heating_bad': {'result': ('raise', 'ValueError',
                                                 'Szenario: heating_system_ids muss ein Objekt sein.'),
                                      'calls': [('resolve_components', ({'heating_system_ids': 'x'}, {}),
                                                 {})]},
                      'unknown_profile': {'result': ('raise', 'ValueError',
                                                     "Unbekannte house_profile_id 'nope'."),
                                          'calls': [('resolve_components', ({'house_profile_id': 'nope'}, {}),
                                                     {}),
                                                    ('load_profiles', ('hp.json',), {})]},
                      'profile_heating_flex': {'result': ('ok',
                                                          {'latitude': 47.5,
                                                           '_resolved': True,
                                                           '_house_profile': {'latitude': 47.5,
                                                                              'longitude': 9.7,
                                                                              'land': 'AT',
                                                                              '_heating': {'wp': 'hs'}},
                                                           'longitude': 9.7,
                                                           'timezone_name': 'Europe/Vienna',
                                                           '_planning_flex_consumers': [{'id': 'flex'}]}),
                                               'calls': [('resolve_components',
                                                          ({'house_profile_id': ' home ',
                                                            'heating_system_ids': {'wp': 'hs'},
                                                            'latitude': 1.0},
                                                           {'k': 1}),
                                                          {}),
                                                         ('load_profiles', ('hp.json',), {}),
                                                         ('heating_by_id', ({'k': 1},), {}),
                                                         ('foreign_refs',
                                                          ({'profiles': {'home': {'latitude': 47.5,
                                                                                  'longitude': 9.7,
                                                                                  'land': 'AT'},
                                                                         'home_de': {'latitude': 52.5,
                                                                                     'longitude': 13.4,
                                                                                     'land': 'DE',
                                                                                     'timezone_name': 'Europe/Berlin'}}},
                                                           'home'),
                                                          {}),
                                                         ('apply_heating',
                                                          ({'latitude': 47.5, 'longitude': 9.7, 'land': 'AT'},
                                                           {'wp': 'hs'}, {'hs': {}}),
                                                          {'label': "Szenario (Hausprofil 'home')",
                                                           'foreign_references': ['f']}),
                                                         ('flex',
                                                          ({'latitude': 47.5,
                                                            'longitude': 9.7,
                                                            'land': 'AT',
                                                            '_heating': {'wp': 'hs'}},),
                                                          {}),
                                                         ('attach_tariffs',
                                                          ({'latitude': 47.5,
                                                            '_resolved': True,
                                                            '_house_profile': {'latitude': 47.5,
                                                                               'longitude': 9.7,
                                                                               'land': 'AT',
                                                                               '_heating': {'wp': 'hs'}},
                                                            'longitude': 9.7,
                                                            'timezone_name': 'Europe/Vienna',
                                                            '_planning_flex_consumers': [{'id': 'flex'}]},),
                                                          {'tariffs_path': 't.json',
                                                           'grid_fees_path': 'gf.json',
                                                           'import_tariff_id': None,
                                                           'export_tariff_id': None,
                                                           'user_cents': {},
                                                           'profile': {'latitude': 47.5,
                                                                       'longitude': 9.7,
                                                                       'land': 'AT',
                                                                       '_heating': {'wp': 'hs'}}}),
                                                         ('check_import_cap',
                                                          ({'latitude': 47.5,
                                                            '_resolved': True,
                                                            '_house_profile': {'latitude': 47.5,
                                                                               'longitude': 9.7,
                                                                               'land': 'AT',
                                                                               '_heating': {'wp': 'hs'}},
                                                            'longitude': 9.7,
                                                            'timezone_name': 'Europe/Vienna',
                                                            '_planning_flex_consumers': [{'id': 'flex'}]},),
                                                          {})]},
                      'profile_de_no_flex': {'result': ('ok',
                                                        {'_resolved': True,
                                                         '_house_profile': {'latitude': 52.5,
                                                                            'longitude': 13.4,
                                                                            'land': 'DE',
                                                                            'timezone_name': 'Europe/Berlin'},
                                                         'latitude': 52.5,
                                                         'longitude': 13.4,
                                                         'timezone_name': 'Europe/Berlin'}),
                                             'calls': [('resolve_components',
                                                        ({'house_profile_id': 'home_de'}, {}), {}),
                                                       ('load_profiles', ('hp.json',), {}),
                                                       ('flex',
                                                        ({'latitude': 52.5,
                                                          'longitude': 13.4,
                                                          'land': 'DE',
                                                          'timezone_name': 'Europe/Berlin'},),
                                                        {}),
                                                       ('attach_tariffs',
                                                        ({'_resolved': True,
                                                          '_house_profile': {'latitude': 52.5,
                                                                             'longitude': 13.4,
                                                                             'land': 'DE',
                                                                             'timezone_name': 'Europe/Berlin'},
                                                          'latitude': 52.5,
                                                          'longitude': 13.4,
                                                          'timezone_name': 'Europe/Berlin'},),
                                                        {'tariffs_path': 't.json',
                                                         'grid_fees_path': 'gf.json',
                                                         'import_tariff_id': None,
                                                         'export_tariff_id': None,
                                                         'user_cents': {},
                                                         'profile': {'latitude': 52.5,
                                                                     'longitude': 13.4,
                                                                     'land': 'DE',
                                                                     'timezone_name': 'Europe/Berlin'}}),
                                                       ('check_import_cap',
                                                        ({'_resolved': True,
                                                          '_house_profile': {'latitude': 52.5,
                                                                             'longitude': 13.4,
                                                                             'land': 'DE',
                                                                             'timezone_name': 'Europe/Berlin'},
                                                          'latitude': 52.5,
                                                          'longitude': 13.4,
                                                          'timezone_name': 'Europe/Berlin'},),
                                                        {})]},
                      'no_profile_geo_given': {'result': ('ok',
                                                          {'latitude': 1.0,
                                                           'longitude': 2.0,
                                                           'timezone_name': 'UTC',
                                                           '_resolved': True}),
                                               'calls': [('resolve_components',
                                                          ({'latitude': 1.0,
                                                            'longitude': 2.0,
                                                            'timezone_name': 'UTC'},
                                                           {}),
                                                          {}),
                                                         ('attach_tariffs',
                                                          ({'latitude': 1.0,
                                                            'longitude': 2.0,
                                                            'timezone_name': 'UTC',
                                                            '_resolved': True},),
                                                          {'tariffs_path': 't.json',
                                                           'grid_fees_path': 'gf.json',
                                                           'import_tariff_id': None,
                                                           'export_tariff_id': None,
                                                           'user_cents': {},
                                                           'profile': None}),
                                                         ('check_import_cap',
                                                          ({'latitude': 1.0,
                                                            'longitude': 2.0,
                                                            'timezone_name': 'UTC',
                                                            '_resolved': True},),
                                                          {})]},
                      'no_profile_blank_tz': {'result': ('ok',
                                                         {'timezone_name': 'Europe/Vienna',
                                                          '_resolved': True,
                                                          'latitude': 48.2,
                                                          'longitude': 16.37}),
                                              'calls': [('resolve_components', ({'timezone_name': '  '}, {}),
                                                         {}),
                                                        ('attach_tariffs',
                                                         ({'timezone_name': 'Europe/Vienna',
                                                           '_resolved': True,
                                                           'latitude': 48.2,
                                                           'longitude': 16.37},),
                                                         {'tariffs_path': 't.json',
                                                          'grid_fees_path': 'gf.json',
                                                          'import_tariff_id': None,
                                                          'export_tariff_id': None,
                                                          'user_cents': {},
                                                          'profile': None}),
                                                        ('check_import_cap',
                                                         ({'timezone_name': 'Europe/Vienna',
                                                           '_resolved': True,
                                                           'latitude': 48.2,
                                                           'longitude': 16.37},),
                                                         {})]},
                      'user_fixed': {'result': ('ok',
                                                {'_resolved': True,
                                                 'latitude': 48.2,
                                                 'longitude': 16.37,
                                                 'timezone_name': 'Europe/Vienna'}),
                                     'calls': [('resolve_components',
                                                ({'import_tariff_id': '__user_fixed__',
                                                  'export_tariff_id': '__user_fixed__',
                                                  'user_import_cent_kwh': 30,
                                                  'user_export_cent_kwh': 8},
                                                 {}),
                                                {}),
                                               ('resolve_export', ('__user_fixed__',), {}),
                                               ('attach_tariffs',
                                                ({'_resolved': True,
                                                  'latitude': 48.2,
                                                  'longitude': 16.37,
                                                  'timezone_name': 'Europe/Vienna'},),
                                                {'tariffs_path': 't.json',
                                                 'grid_fees_path': 'gf.json',
                                                 'import_tariff_id': '__user_fixed__',
                                                 'export_tariff_id': 'R:__user_fixed__',
                                                 'user_cents': {'import': 30.0},
                                                 'profile': None}),
                                               ('check_import_cap',
                                                ({'_resolved': True,
                                                  'latitude': 48.2,
                                                  'longitude': 16.37,
                                                  'timezone_name': 'Europe/Vienna'},),
                                                {})]},
                      'user_cent_keys_dropped': {'result': ('ok',
                                                            {'_resolved': True,
                                                             'latitude': 48.2,
                                                             'longitude': 16.37,
                                                             'timezone_name': 'Europe/Vienna'}),
                                                 'calls': [('resolve_components',
                                                            ({'user_import_cent_kwh': 30,
                                                              'user_export_cent_kwh': 8},
                                                             {}),
                                                            {}),
                                                           ('attach_tariffs',
                                                            ({'_resolved': True,
                                                              'latitude': 48.2,
                                                              'longitude': 16.37,
                                                              'timezone_name': 'Europe/Vienna'},),
                                                            {'tariffs_path': 't.json',
                                                             'grid_fees_path': 'gf.json',
                                                             'import_tariff_id': None,
                                                             'export_tariff_id': None,
                                                             'user_cents': {},
                                                             'profile': None}),
                                                           ('check_import_cap',
                                                            ({'_resolved': True,
                                                              'latitude': 48.2,
                                                              'longitude': 16.37,
                                                              'timezone_name': 'Europe/Vienna'},),
                                                            {})]}},
 'prepare_live': {'heating': {'result': ('raise', 'ValueError',
                                         'Live-Szenario: heating_system_ids ist nicht erlaubt — Live rechnet '
                                         'immer mit dem Referenz-Heizsystem des Hausprofils '
                                         '(Hauskonfigurator).'),
                              'calls': [],
                              'input_unchanged': True},
                  'heating_empty': {'result': ('ok',
                                               {'heating_system_ids': {},
                                                'latitude': 1,
                                                'house_profile_id': 'p_from_id'}),
                                    'calls': ['hp.json'],
                                    'input_unchanged': True},
                  'with_profile': {'result': ('ok', {'house_profile_id': 'home', 'k': 1}),
                                   'calls': [],
                                   'input_unchanged': True},
                  'blank_profile': {'result': ('ok', {'house_profile_id': 'p_from_id', 'latitude': 1}),
                                    'calls': ['hp.json'],
                                    'input_unchanged': True},
                  'none_profile': {'result': ('ok', {'house_profile_id': 'home'}),
                                   'calls': ['hp.json'],
                                   'input_unchanged': True},
                  'missing_first': {'result': ('ok', {'house_profile_id': 'p_from_id'}),
                                    'calls': ['hp.json'],
                                    'input_unchanged': True},
                  'none_usable': {'result': ('ok', {}), 'calls': ['hp.json'], 'input_unchanged': True},
                  'no_profiles': {'result': ('ok', {}), 'calls': ['hp.json'], 'input_unchanged': True}},
 'collect_tared': {'minimal': {'errors': [], 'calls': [('tariffs', 'tariffs.json', None)]},
                   'user_missing': {'errors': ['tariffs bad'], 'calls': [('tariffs', 'tariffs.json', None)]},
                   'user_empty': {'errors': [], 'calls': [('tariffs', 'tariffs.json', None)]},
                   'all_files': {'errors': ['context 1', 'fee fee', 'context both', 'fee both'],
                                 'calls': [('tariffs', 'tariffs.json', 'user_tariffs.json'),
                                           ('grid', 'grid_fees.json', 'user_grid_fees.json'),
                                           ('context', '1'), ('grid_fee', '1', 'CATALOG'), ('context', 'ok'),
                                           ('grid_fee', 'ok', 'CATALOG'), ('context', 'fee'),
                                           ('grid_fee', 'fee', 'CATALOG'), ('context', 'both'),
                                           ('grid_fee', 'both', 'CATALOG')]},
                   'grid_no_user': {'errors': ['tariffs bad', 'context 1', 'fee fee', 'context both',
                                               'fee both'],
                                    'calls': [('tariffs', 'tariffs.json', None),
                                              ('grid', 'grid_fees.json', None), ('context', '1'),
                                              ('grid_fee', '1', 'CATALOG'), ('context', 'ok'),
                                              ('grid_fee', 'ok', 'CATALOG'), ('context', 'fee'),
                                              ('grid_fee', 'fee', 'CATALOG'), ('context', 'both'),
                                              ('grid_fee', 'both', 'CATALOG')]},
                   'grid_fails': {'errors': ['grid bad', 'context 1', 'context both'],
                                  'calls': [('tariffs', 'tariffs.json', None),
                                            ('grid', 'grid_fees.json', None), ('context', '1'),
                                            ('context', 'ok'), ('context', 'fee'), ('context', 'both')]},
                   'no_grid_profiles': {'errors': ['context 1', 'context both'],
                                        'calls': [('tariffs', 'tariffs.json', None), ('context', '1'),
                                                  ('context', 'ok'), ('context', 'fee'),
                                                  ('context', 'both')]},
                   'profiles_empty': {'errors': [], 'calls': [('tariffs', 'tariffs.json', None)]}}}
