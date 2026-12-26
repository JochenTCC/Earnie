"""Characterization tests for the wave-3 complexity splits, group E (runtime_store).

Inputs -> today's outputs, written before the splits (internal doc complexity-gate-15 § 3.4).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from runtime_store import bootstrap, dotenv_io, main_daemon, persist_paths
from runtime_store import loxone_push_shadow_feed as shadow_feed
from runtime_store import migrate_v4
from runtime_store import pv_forecast_compare_view as pfc
from runtime_store import recorder_config_pack, registry_entitlement
from runtime_store import savings_ledger as sl
from runtime_store.migration.steps import (
    ha_pull_removal,
    heat_source,
    loxone_binding_names,
    retire_plant_pv_binding,
    scenario_feed_in,
    wallboxes,
)


# --- ha_pull_removal -------------------------------------------------------------


@pytest.mark.parametrize(
    ("house", "expected"),
    [
        (None, False),
        ({}, False),
        ({"plant": {"ehal_bindings": {"a": "sensor.x"}}}, True),
        ({"plant": {"ehal_bindings": {"a": "Earnie_X"}}}, False),
        ({"profiles": "bad"}, False),
        ({"profiles": ("x", {"consumers": [{"ehal_bindings": {"k": "sensor.y"}}]})}, True),
        ({"profiles": {"a": {"consumers": [1, {"ehal_bindings": {"k": "switch.z"}}]}}}, True),
        ({"profiles": [{"consumers": None}, {"consumers": [{"ehal_bindings": {"k": ""}}]}]}, False),
    ],
)
def test_house_has_ha_entity_ids(house, expected):
    assert ha_pull_removal._house_has_ha_entity_ids(house) is expected


def test_clear_house_ha_entity_ids_dict_and_list_profiles():
    house = {
        "plant": {"ehal_bindings": {"a": "sensor.x", "b": " Lox ", "": "q"}},
        "profiles": {
            "p": {"consumers": [1, {"ehal_bindings": {"k": "sensor.y"}}, {"id": "n"}]},
            "q": "keep",
        },
    }
    out = ha_pull_removal._clear_house_ha_entity_ids(house)
    assert out == {
        "plant": {"ehal_bindings": {"a": "", "b": "Lox"}},
        "profiles": {
            "p": {"consumers": [1, {"ehal_bindings": {"k": ""}}, {"id": "n"}]},
            "q": "keep",
        },
    }
    assert house["plant"]["ehal_bindings"]["a"] == "sensor.x"
    listed = ha_pull_removal._clear_house_ha_entity_ids(
        {"plant": {"x": 1}, "profiles": [{"consumers": None}, 3]}
    )
    assert listed == {"plant": {"x": 1}, "profiles": [{"consumers": []}, 3]}


# --- heat_source -----------------------------------------------------------------


def test_iter_thermal_consumers_shapes():
    th = {"type": "thermal_annual", "id": "c"}
    assert list(heat_source._iter_thermal_consumers(None)) == []
    assert list(heat_source._iter_thermal_consumers({"profiles": "x"})) == []
    house = {"profiles": {"a": {"id": "A", "consumers": [th, {"type": "ev"}, 2]}, "b": 5}}
    assert list(heat_source._iter_thermal_consumers(house)) == [("A", th)]
    house = {"profiles": [{"consumers": [th]}, None, {"id": "", "consumers": None}]}
    assert list(heat_source._iter_thermal_consumers(house)) == [("?", th)]


# --- loxone_binding_names --------------------------------------------------------


@pytest.mark.parametrize(
    ("house", "expected"),
    [
        (None, False),
        ({"plant": {"ehal_bindings": {"a": " x "}}}, True),
        ({"plant": {"ehal_bindings": {"a": " "}}}, False),
        ({"profiles": ({"consumers": [{"ehal_bindings": {"a": "x"}}]},)}, False),
        ({"profiles": "abc"}, False),
        ({"profiles": [3, {"consumers": [{"ehal_bindings": {"a": "x"}}]}]}, True),
        ({"profiles": {"p": {"consumers": [None, {"ehal_bindings": {"a": "x"}}]}}}, True),
        ({"profiles": {"p": {"consumers": [{"ehal_bindings": {"a": ""}}]}}}, False),
    ],
)
def test_house_has_names(house, expected):
    assert loxone_binding_names._house_has_names(house) is expected


# --- retire_plant_pv_binding -----------------------------------------------------


@pytest.mark.parametrize(
    ("components", "expected"),
    [
        (None, False),
        ({"inverters": [1, {"id": " "}]}, False),
        ({"inverters": [{"id": "w"}], "pv_systems": [{"inverter_id": "x"}]}, False),
        ({"inverters": [{"id": "w"}], "pv_systems": [5, {"inverter_id": " w "}]}, True),
        (
            {
                "inverters": [{"id": "w", "ehal_bindings": {"inv.w.sens_inv_power_pv": ""}}],
                "pv_systems": [{"inverter_id": "w"}],
            },
            False,
        ),
        (
            {"inverters": [{"id": "w", "ehal_bindings": []}], "pv_systems": [{"inverter_id": "w"}]},
            True,
        ),
    ],
)
def test_missing_inv_pv_for_attached(components, expected):
    assert retire_plant_pv_binding._missing_inv_pv_for_attached(components) is expected


def _grid_tied(iid):
    return {"id": iid, "ac_connection": "grid_tied", "kind": "hybrid"}


def test_copy_plant_to_sole_inv_paths(monkeypatch):
    import integrations.pv_attribution as pa

    monkeypatch.setattr(
        pa, "grid_tied_inverters_with_pv", lambda invs, pvs: [i for i in invs if i.get("pv")]
    )
    comps = {"inverters": [{"id": "a"}, {"id": "b"}]}
    out, blocker = retire_plant_pv_binding._copy_plant_to_sole_inv(comps, "Addr")
    assert out is comps and "es gibt 0 netzgekoppelte" in blocker.message_de
    comps = {"inverters": [{"id": "a", "pv": 1, "ehal_bindings": {"inv.a.sens_inv_power_pv": "X"}}]}
    out, blocker = retire_plant_pv_binding._copy_plant_to_sole_inv(comps, "Addr")
    assert out is comps and "kollidiert" in blocker.message_de
    comps = {
        "inverters": [
            7,
            {"id": "z"},
            {"id": " a ", "pv": 1, "ehal_bindings": {"inv.a.sens_inv_power_pv": "Addr", "o": 1}},
        ]
    }
    out, blocker = retire_plant_pv_binding._copy_plant_to_sole_inv(comps, "Addr")
    assert blocker is None
    assert out["inverters"] == [
        7,
        {"id": "z"},
        {"id": " a ", "pv": 1, "ehal_bindings": {"inv.a.sens_inv_power_pv": "Addr", "o": 1}},
    ]
    comps = {"inverters": [{"id": "a", "pv": 1}]}
    out, blocker = retire_plant_pv_binding._copy_plant_to_sole_inv(comps, "Addr")
    assert blocker is None
    assert out == {"inverters": [{"id": "a", "pv": 1, "ehal_bindings": {"inv.a.sens_inv_power_pv": "Addr"}}]}
    assert "ehal_bindings" not in comps["inverters"][0]


# --- scenario_feed_in ------------------------------------------------------------


def test_questions_for_choices_and_defaults():
    docs = {
        "config.json": {"live_scenario_id": "live"},
        "tariffs.json": {
            "export_tariffs": [{"id": "e1"}, {"id": "e1"}],
            "import_tariffs": [{"id": "i1"}],
        },
        "user_tariffs.json": {"import_tariffs": [{"id": "i2"}, "x"]},
        "backtesting_scenarios.json": {
            "scenarios": [
                {"id": "live", "settings": {"import_tariff_id": "i2", "k_push_cent": 8}},
                {"id": "s2", "label": "Zwei", "settings": {"feed_in_mode": "fixed", "k_push_cent": 7.5}},
                {"id": "s3", "settings": {"feed_in_mode": "Spot", "export_tariff_id": "e1",
                                          "monthly_fixed_feed_in_rates": {}}},
                {"id": "s4", "settings": {"monthly_fixed_feed_in_rates": {}, "k_push_cent": 1}},
            ]
        },
    }
    questions = scenario_feed_in.questions_for(docs)
    summary = [(q.id, q.choices, q.default) for q in questions]
    assert summary == [
        ("dm5.scenario_feed_in.export_tariff_id:live", ("__user_fixed__", "e1"), "__user_fixed__"),
        ("dm5.scenario_feed_in.export_tariff_id:s2", ("__user_fixed__", "e1"), "__user_fixed__"),
        ("dm5.scenario_feed_in.import_tariff_id:s2", ("i1", "i2"), "i2"),
        ("dm5.scenario_feed_in.import_tariff_id:s3", ("i1", "i2"), "i2"),
        ("dm5.scenario_feed_in.export_tariff_id:s4", ("__user_fixed__", "e1"), None),
        ("dm5.scenario_feed_in.import_tariff_id:s4", ("i1", "i2"), "i2"),
    ]
    assert "Szenario „Zwei“" in questions[1].prompt_de
    assert "feed_in_mode=fixed, k_push_cent=7.5" in questions[1].prompt_de


# --- wallboxes -------------------------------------------------------------------


def test_rewrite_ev_strips_legacy_keys():
    box = {"id": "car", "phases": 3, "min_current_a": 6.0, "max_current_a": 16.0}
    consumer = {
        "id": "car",
        "nominal_power_kw": 11,
        "min_power_kw": 4,
        "charging_schedule": {
            "nominal_power_voltage_v": 230,
            "keep": 1,
            "loxone": {"nominal_power_phases": 3},
        },
        "ehal_bindings": {"evcs.car.set_evcs_max_current": "X", "ev.car.sens_ev_soc": "S"},
    }
    wallboxes._rewrite_ev(consumer, box)
    assert consumer == {
        "id": "car",
        "charging_schedule": {"keep": 1},
        "ehal_bindings": {"ev.car.sens_ev_soc": "S"},
        "phases": 3,
        "min_current_a": 6.0,
        "max_current_a": 16.0,
        "wallbox_assignment": {"mode": "fixed", "wallbox_id": "car"},
    }
    consumer = {
        "id": "car",
        "charging_schedule": {"loxone": {"nominal_power_phases": 3, "x": 1}},
        "ehal_bindings": {"evcs.car.set_evcs_max_current": "X"},
    }
    wallboxes._rewrite_ev(consumer, box)
    assert consumer["charging_schedule"] == {"loxone": {"x": 1}}
    assert "ehal_bindings" not in consumer
    consumer = {"id": "car", "charging_schedule": "x", "ehal_bindings": None}
    wallboxes._rewrite_ev(consumer, box)
    assert consumer["charging_schedule"] == "x" and consumer["ehal_bindings"] is None


def _ev(cid, kw=11.0):
    return {"id": cid, "type": "ev", "nominal_power_kw": kw, "min_power_kw": 1.4}


def test_wallboxes_apply_blockers_and_shared_ev():
    res = wallboxes.apply({"house_profiles.json": {}}, {})
    assert "components.json fehlt" in res.blockers[0].message_de
    res = wallboxes.apply({"components.json": {"wallboxes": {"a": 1}}}, {})
    assert "muss ein Array" in res.blockers[0].message_de
    house = {
        "profiles": {
            "a": {"id": "a", "consumers": [_ev("car")]},
            "b": {"id": "b", "inactive_consumers": [_ev("car")]},
        }
    }
    docs = {"house_profiles.json": house, "components.json": {"wallboxes": [3]}}
    res = wallboxes.apply(docs, {})
    assert res.blockers == ()
    boxes = res.docs["components.json"]["wallboxes"]
    assert boxes[0] == 3 and [b["id"] for b in boxes[1:]] == ["car"]
    house["profiles"]["b"]["inactive_consumers"] = [_ev("car", kw=7.0)]
    res = wallboxes.apply(docs, {})
    assert "Hausprofil 'b'" in res.blockers[0].message_de
    done = {"id": "car", "type": "ev", "wallbox_assignment": {"mode": "fixed"}}
    docs = {
        "house_profiles.json": {"earnie_data_model": 6, "profiles": [{"consumers": [done]}]},
        "components.json": {"earnie_data_model": 6},
        "config.json": {"earnie_data_model": 6, "ehal": {"backend": "openems", "openems": {}}},
    }
    res = wallboxes.apply(docs, {})
    assert res.changed_files == () and res.blockers == ()
    docs["config.json"]["ehal"]["openems"]["evcs_component"] = "evcs3"
    docs["components.json"]["wallboxes"] = [{"id": "w1"}, {"id": "w2"}]
    res = wallboxes.apply(docs, {})
    assert "evcs3" in res.blockers[0].message_de


# --- migrate_v4 ------------------------------------------------------------------


def test_migrate_plant_ess_no_flat_and_nested_plants():
    house_out, comp_out, changed = migrate_v4.migrate_plant_ess_to_components(
        {"plant": {}}, {"batteries": [{"id": "b"}]}
    )
    assert changed is False and house_out["earnie_data_model"] == 6
    assert comp_out["batteries"] == [{"id": "b", "ehal_bindings": {}, "inverter_id": "wr_main"}]
    house = {
        "plant": {"ehal_bindings": {"sens_ess_soc": "A", "x": "keep"}},
        "profiles": [{"plant": {"ehal_bindings": {"sens_ess_soc": "A", "set_ess_active_power": "old"}}}],
    }
    comps = {"batteries": [{"id": " b ", "ehal_bindings": {"ess.b.set_ess_active_power": "old"}}]}
    house_out, comp_out, changed = migrate_v4.migrate_plant_ess_to_components(house, comps)
    assert changed is True
    assert comp_out["batteries"][0]["ehal_bindings"] == {
        "ess.b.set_ess_active_power": "old",
        "ess.b.sens_ess_soc": "A",
    }
    assert house_out["plant"]["ehal_bindings"] == {"x": "keep"}
    assert house_out["profiles"][0]["plant"]["ehal_bindings"] == {}
    # Different names for one signal are refused, no longer decided by the order.
    for profile_bindings in ({"sens_ess_soc": "B"}, {"set_ess_active_power": "P"}):
        house["plant"]["ehal_bindings"] = {"sens_ess_soc": "A"}
        house["profiles"][0]["plant"]["ehal_bindings"] = profile_bindings
        with pytest.raises(migrate_v4.MigrateV4Error, match="doppelt zugeordnet"):
            migrate_v4.migrate_plant_ess_to_components(house, comps)
    with pytest.raises(migrate_v4.MigrateV4Error, match="no batteries"):
        migrate_v4.migrate_plant_ess_to_components(
            {"plant": {"ehal_bindings": {"sens_ess_soc": "A"}}}, {"batteries": "x"}, label="L"
        )


# --- pv_forecast_compare_view ----------------------------------------------------


def _run_line(source, system, fetched, kwh):
    return json.dumps({"source": source, "system_id": system, "fetched_at": fetched, "kwh": kwh})


def test_series_by_source_sums_systems_and_gaps(tmp_path):
    assert pfc.series_by_source(tmp_path / "missing.jsonl", []) == {}
    with pytest.raises(pfc.PvForecastCompareError, match="fehlt"):
        pfc.series_by_source(tmp_path / "missing.jsonl", [datetime(2026, 6, 1, 10, tzinfo=timezone.utc)])
    path = tmp_path / "runs.jsonl"
    path.write_text(
        "\n".join(
            [
                _run_line("b", "s1", "2026-06-01T08:00:00Z", {"2026-06-01T10:00Z": 1.25}),
                _run_line("a", "s1", "2026-06-01T08:00:00Z",
                          {"2026-06-01T10:00Z": 1.0, "2026-06-01T11:00Z": 2.0}),
                _run_line("a", "s2", "2026-06-01T09:00:00Z",
                          {"2026-06-01T10:00Z": 0.3333, "2026-06-01T11:00Z": None}),
                _run_line("a", "s2", "2026-06-01T10:30:00Z", {"2026-06-01T11:00Z": 5.0}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    hours = [datetime(2026, 6, 1, h, tzinfo=timezone.utc) for h in (11, 10, 10, 9)]
    assert pfc.series_by_source(path, hours) == {
        "a": {"2026-06-01T09:00Z": None, "2026-06-01T10:00Z": 1.333, "2026-06-01T11:00Z": 7.0},
        "b": {"2026-06-01T09:00Z": None, "2026-06-01T10:00Z": 1.25, "2026-06-01T11:00Z": None},
    }


# --- loxone_push_shadow_feed -----------------------------------------------------


@pytest.fixture
def shadow_record(monkeypatch):
    import runtime_store.shadow.hooks as hooks
    import runtime_store.shadow.mode as mode

    state = {"shadow": True, "record": None, "raise": False}

    def lookup(key, log_missing):
        assert key == "loxone:io:vi1" and log_missing is False
        if state["raise"]:
            raise RuntimeError("boom")
        return state["record"]

    monkeypatch.setattr(mode, "is_shadow_mode", lambda: state["shadow"])
    monkeypatch.setattr(hooks, "lookup_record", lookup)
    return state


def test_inbox_row_from_shadow_feed(shadow_record):
    src = shadow_feed.SHADOW_FEED_SOURCE
    shadow_record["shadow"] = False
    assert shadow_feed._inbox_row_from_shadow_feed("vi1") is None
    shadow_record["shadow"] = True
    shadow_record["raise"] = True
    assert shadow_feed._inbox_row_from_shadow_feed("vi1") is None
    shadow_record["raise"] = False
    assert shadow_feed._inbox_row_from_shadow_feed("vi1") is None
    shadow_record["record"] = {"ok": True, "payload": {"LL": {"value": " "}}}
    assert shadow_feed._inbox_row_from_shadow_feed("vi1") is None
    shadow_record["record"] = {"ok": False, "payload": None, "ts": "T0"}
    assert shadow_feed._inbox_row_from_shadow_feed("vi1") == {
        "value": None, "raw": "", "parse_ok": False, "last_ts": "T0", "count": 1, "source": src,
    }
    shadow_record["record"] = {"ok": True, "payload": " 2,5 ", "ts": "T1"}
    assert shadow_feed._inbox_row_from_shadow_feed("vi1") == {
        "value": 2.5, "raw": "2,5", "parse_ok": True, "last_ts": "T1", "count": 1, "source": src,
    }
    shadow_record["record"] = {
        "ok": True,
        "ts": "T2",
        "payload": {"LL": {"value": "abc", "changed_ts": "C", "change_ema_s": None}},
    }
    assert shadow_feed._inbox_row_from_shadow_feed("vi1") == {
        "value": None, "raw": "abc", "parse_ok": False, "last_ts": "T2", "count": 1,
        "source": src, "changed_ts": "C",
    }
    shadow_record["record"] = {"payload": {"LL": {"value": 3, "change_ema_s": 4.0}}}
    row = shadow_feed._inbox_row_from_shadow_feed("vi1")
    assert row["value"] == 3.0 and row["change_ema_s"] == 4.0 and row["last_ts"]
    assert list(row) == ["value", "raw", "parse_ok", "last_ts", "count", "source", "change_ema_s"]


# --- registry_entitlement --------------------------------------------------------


def test_verify_sig_for_status_branches(monkeypatch, tmp_path):
    re_ = registry_entitlement
    verify = re_._verify_sig_for_status
    ed = re_.SIG_ALG_ED25519
    hm = re_.SIG_ALG_HMAC
    assert verify({"sig_alg": "x"}, secret=None, public_key_path=None) == (False, "unsupported sig_alg: x")
    monkeypatch.setattr(re_, "bundled_registry_pubkey_path", lambda: None)
    assert verify({"sig_alg": ed}, secret=None, public_key_path=None) == (False, "Ed25519 public key not found")
    key = tmp_path / "k.pem"
    assert verify({"sig_alg": ed}, secret=None, public_key_path=str(key)) == (False, "Ed25519 public key not found")
    key.write_text("x", encoding="utf-8")

    def bad_load(path):
        raise ValueError("nope")

    monkeypatch.setattr(re_, "load_ed25519_public_key", bad_load)
    assert verify({"sig_alg": ed}, secret=None, public_key_path=str(key)) == (
        False, "Ed25519 public key load error: nope")
    monkeypatch.setattr(re_, "load_ed25519_public_key", lambda path: "PUB")
    monkeypatch.setattr(re_, "verify_entitlement_ed25519", lambda data, pub: data.get("good", False))
    assert verify({"sig_alg": ed}, secret=None, public_key_path=str(key)) == (False, "Ed25519 signature mismatch")
    assert verify({"sig_alg": f" {ed} ", "good": True}, secret=None, public_key_path=str(key)) == (True, "")
    monkeypatch.setattr(re_, "read_env", lambda name: "" if name == "REGISTRY_DEV_SECRET" else "?")
    assert verify({"sig_alg": hm}, secret=None, public_key_path=None) == (
        False, "EARNIE_REGISTRY_DEV_SECRET not set")
    monkeypatch.setattr(re_, "verify_entitlement_sig", lambda data, sec: sec == "s")
    assert verify({"sig_alg": hm}, secret="t", public_key_path=None) == (False, "HMAC mismatch")
    assert verify({"sig_alg": hm}, secret="s", public_key_path=None) == (True, "")
    monkeypatch.setattr(re_, "read_env", lambda name: "s")
    assert verify({"sig_alg": hm}, secret=None, public_key_path=None) == (True, "")


# --- recorder_config_pack --------------------------------------------------------


def test_expand_packed_configs_invalid_shapes(tmp_path):
    pack = tmp_path / recorder_config_pack.PACK_FILENAME
    pack.write_text(json.dumps([1]), encoding="utf-8")
    with pytest.raises(recorder_config_pack.ConfigPackError, match="None"):
        recorder_config_pack.expand_packed_configs(tmp_path)
    pack.write_text(json.dumps({"format": 1, "lines": [], "snapshots": []}), encoding="utf-8")
    with pytest.raises(recorder_config_pack.ConfigPackError, match="invalid config pack shape"):
        recorder_config_pack.expand_packed_configs(tmp_path)
    pack.write_text(json.dumps({"format": 1, "lines": [], "snapshots": {}}), encoding="utf-8")
    assert recorder_config_pack.expand_packed_configs(tmp_path) == 0
    assert not pack.exists() and (tmp_path / "configs").is_dir()


# --- savings_ledger.close_day ----------------------------------------------------


_T0 = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)


def _slot(i, *, counted=True, imp=1.0, k=30.0, skip=None):
    return {
        "slot_start": (_T0 + timedelta(minutes=15 * i)).isoformat(),
        "counted": counted,
        "skip_reason": skip,
        "cost_with_eur": 0.1 * i,
        "cost_without_eur": 0.25 * i,
        "import_kwh_with": imp,
        "import_kwh_without": 2 * imp,
        "export_kwh_with": 0.5,
        "export_kwh_without": 0.25,
        "k_act_cent": k + i,
        "flex_planned_kwh": {"c": 0.1 * i},
        "flex_delivered_kwh": {},
    }


def _state(slots, *, soc=55.0, prev=0.2, v=1, closed=0):
    return sl.LedgerState(
        savings_v=v,
        chain_start=_T0 + timedelta(minutes=15),
        chain_start_reason="first",
        shadow_soc=50.123,
        day_start=_T0,
        day_end=_T0 + timedelta(hours=2),
        last_slot_start=None,
        soc_actual_end=soc,
        prev_correction_eur=prev,
        slots=tuple(slots),
        days_closed=closed,
    )


_BAT = {"battery_capacity_kwh": 10, "efficiency": 0.9}


def _brief(row):
    keys = ("p_ref_cent", "p_ref_basis", "soc_correction_eur", "soc_correction_prev_eur",
            "saving_adjusted_eur", "slots_skipped", "coverage", "incomplete")
    return {k: row[k] for k in keys}


def test_close_day_bases():
    slots = [_slot(2), _slot(3, imp=3.0), _slot(4, counted=False, skip="error")]
    row = sl.close_day(_state(slots), _BAT, app_version="v")
    assert row == {
        "savings_v": 1, "chain_start": "2026-06-01T00:15:00+00:00",
        "day_start": "2026-06-01T00:00:00+00:00", "day_end": "2026-06-01T02:00:00+00:00",
        "slots_total": 8, "slots_present": 2,
        "slots_skipped": {"before_chain": 1, "error": 1, "no_cycle": 4}, "errors": 1,
        "coverage": 0.25, "incomplete": True, "cost_with_eur": 0.5, "cost_without_eur": 1.25,
        "saving_eur": 0.75, "soc_actual_end_pct": 55.0, "soc_shadow_end_pct": 50.12,
        "p_ref_cent": 32.75, "p_ref_basis": "import_weighted", "soc_correction_eur": 0.1437,
        "soc_correction_prev_eur": 0.2, "saving_adjusted_eur": 0.6937, "import_kwh_with": 4.0,
        "import_kwh_without": 8.0, "export_kwh_with": 1.0, "export_kwh_without": 0.5,
        "flex_planned_kwh": {"c": 0.5}, "flex_delivered_kwh": {}, "app_version": "v",
        "chain_start_reason": "first",
    }
    assert list(row)[-1] == "chain_start_reason"
    row = sl.close_day(_state([_slot(2, imp=0.0), _slot(3, imp=0.0)], closed=1), _BAT, app_version="v")
    assert row["p_ref_basis"] == "time_mean" and row["p_ref_cent"] == 32.5
    assert "chain_start_reason" not in row
    row = sl.close_day(_state([_slot(2)], soc=None, prev=None), _BAT, app_version="v")
    assert (row["p_ref_basis"], row["soc_correction_eur"], row["p_ref_cent"]) == ("carried", 0.0, 32.0)
    row = sl.close_day(_state([], prev=0.3), _BAT, app_version="v")
    assert (row["p_ref_basis"], row["soc_correction_eur"], row["p_ref_cent"]) == ("carried", 0.3, None)
    assert row["coverage"] == 0.0
    row = sl.close_day(_state([_slot(2)], v=2), None, app_version="v")
    assert _brief(row)["p_ref_basis"] == "no_battery"
    assert (row["p_ref_cent"], row["soc_correction_eur"], row["soc_correction_prev_eur"]) == (None, 0.0, 0.0)
    with pytest.raises(ValueError, match="savings_v >= 2"):
        sl.close_day(_state([_slot(2)], v=1), None, app_version="v")


# --- persist_paths.resolve_dotenv_path -------------------------------------------


@pytest.fixture
def dotenv_env(monkeypatch):
    import runtime_store.cloud_demo as cloud_demo

    state = {"session": None, "env": "", "addon": "", "explicit": False, "cfg": None, "files": set()}
    monkeypatch.setattr(cloud_demo, "get_session_env_root", lambda: state["session"])
    monkeypatch.setattr(persist_paths, "config_dir", lambda: "CFGDIR")
    monkeypatch.setattr(persist_paths, "read_env", lambda name: state["env"] if name == "DOTENV_PATH" else "")
    monkeypatch.setattr(persist_paths, "addon_config_dotenv_path", lambda: state["addon"])
    monkeypatch.setattr(persist_paths, "_preferred_dotenv", lambda: "PREF")
    monkeypatch.setattr(persist_paths, "_env_path_explicit", lambda: state["explicit"])
    monkeypatch.setattr(persist_paths, "_config_directory_from_env", lambda: state["cfg"])
    monkeypatch.setattr(persist_paths, "_LEGACY_DOTENV", "LEG")
    monkeypatch.setattr(persist_paths, "_LEGACY_DOTENV_IN_CONFIG", "LEGCFG")
    monkeypatch.setattr(persist_paths.os.path, "isfile", lambda p: p in state["files"])
    return state


_CO = os.path.join("CD", ".env")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"session": "S"}, os.path.join("CFGDIR", ".env")),
        ({"env": "E"}, "E"),
        ({"addon": "A"}, "A"),
        ({"explicit": True, "files": {"PREF", "LEG"}}, "PREF"),
        ({"explicit": True, "files": {"LEG"}}, "LEG"),
        ({"explicit": True}, "PREF"),
        ({"cfg": "CD", "files": {_CO, "PREF"}}, _CO),
        ({"cfg": "CD"}, _CO),
        ({"cfg": "CD", "files": {"PREF"}}, "PREF"),
        ({"cfg": "CD", "files": {"LEGCFG"}}, "LEGCFG"),
        ({"files": {"LEG", "LEGCFG"}}, "LEG"),
        ({"files": {"LEGCFG"}}, "LEGCFG"),
        ({}, "PREF"),
    ],
)
def test_resolve_dotenv_path_order(dotenv_env, overrides, expected):
    dotenv_env.update(overrides)
    assert persist_paths.resolve_dotenv_path() == expected


def test_resolve_dotenv_path_cfg_dir_without_any_file(dotenv_env, monkeypatch):
    # co-located missing, preferred/legacy-in-config present -> later branches decide
    dotenv_env.update({"cfg": "CD", "files": {"LEG", "LEGCFG"}})
    assert persist_paths.resolve_dotenv_path() == "LEG"


# --- dotenv_io._atomic_write_dotenv ----------------------------------------------


@pytest.fixture
def dotenv_target(tmp_path, monkeypatch):
    import runtime_store.shadow.mode as mode

    path = tmp_path / "sub" / ".env"
    monkeypatch.setattr(mode, "is_shadow_config_readonly", lambda: False)
    monkeypatch.setattr(dotenv_io, "resolve_dotenv_path", lambda: str(path))
    return path


def test_atomic_write_dotenv_new_and_replace(dotenv_target):
    assert dotenv_io._atomic_write_dotenv("A=1\n") == str(dotenv_target)
    assert dotenv_target.read_text(encoding="utf-8") == "A=1\n"
    assert dotenv_io._atomic_write_dotenv("B=2\n") == str(dotenv_target)
    assert dotenv_target.read_text(encoding="utf-8") == "B=2\n"
    assert not Path(f"{dotenv_target}.tmp").exists()


def test_atomic_write_dotenv_shadow_readonly(dotenv_target, monkeypatch):
    import runtime_store.shadow.mode as mode
    from runtime_store.shadow.errors import ConfigReadOnlyError

    monkeypatch.setattr(mode, "is_shadow_config_readonly", lambda: True)
    with pytest.raises(ConfigReadOnlyError, match="schreibgeschützt"):
        dotenv_io._atomic_write_dotenv("A=1\n")


def _read_hook(monkeypatch, bad_calls):
    """``bad_calls``: path -> set of 1-based read numbers that return garbage."""
    real = dotenv_io._read_text_file
    seen: dict[str, int] = {}

    def fake(path):
        seen[path] = seen.get(path, 0) + 1
        if seen[path] in bad_calls.get(path, ()):
            return "garbled"
        return real(path)

    monkeypatch.setattr(dotenv_io, "_read_text_file", fake)


def test_atomic_write_dotenv_tmp_mismatch_keeps_old(dotenv_target, monkeypatch):
    dotenv_target.parent.mkdir()
    dotenv_target.write_text("OLD=1\n", encoding="utf-8")
    _read_hook(monkeypatch, {f"{dotenv_target}.tmp": {1}})
    with pytest.raises(OSError, match="Temporäre .env-Datei unvollständig"):
        dotenv_io._atomic_write_dotenv("NEW=1\n")
    assert dotenv_target.read_text(encoding="utf-8") == "OLD=1\n"
    assert not Path(f"{dotenv_target}.tmp").exists()


def test_atomic_write_dotenv_final_mismatch_restores(dotenv_target, monkeypatch):
    dotenv_target.parent.mkdir()
    dotenv_target.write_text("OLD=1\n", encoding="utf-8")
    _read_hook(monkeypatch, {str(dotenv_target): {2}})
    with pytest.raises(OSError, match="Der vorherige Inhalt wurde wiederhergestellt"):
        dotenv_io._atomic_write_dotenv("NEW=1\n")
    assert dotenv_target.read_text(encoding="utf-8") == "OLD=1\n"


def test_atomic_write_dotenv_final_mismatch_without_backup(dotenv_target, monkeypatch):
    _read_hook(monkeypatch, {str(dotenv_target): {1}})
    with pytest.raises(OSError, match=r"^Die .env-Datei konnte nicht zuverlässig geschrieben werden\.$"):
        dotenv_io._atomic_write_dotenv("NEW=1\n")
    assert dotenv_target.read_text(encoding="utf-8") == "NEW=1\n"


def test_atomic_write_dotenv_replace_error_restores(dotenv_target, monkeypatch):
    dotenv_target.parent.mkdir()
    dotenv_target.write_text("OLD=1\n", encoding="utf-8")
    calls = []

    def bad_replace(src, dst):
        calls.append((src, dst))
        Path(dst).write_text("HALF", encoding="utf-8")
        raise PermissionError("locked")

    monkeypatch.setattr(dotenv_io.os, "replace", bad_replace)
    with pytest.raises(OSError, match="locked") as info:
        dotenv_io._atomic_write_dotenv("NEW=1\n")
    assert type(info.value) is OSError
    assert dotenv_target.read_text(encoding="utf-8") == "OLD=1\n"
    assert not Path(f"{dotenv_target}.tmp").exists()


# --- main_daemon.start -----------------------------------------------------------


@pytest.fixture
def no_migration_block(monkeypatch):
    import runtime_store.migration.gate as gate

    state = {"block": False}
    monkeypatch.setattr(gate, "plan_for_active_config", lambda: "PLAN")
    monkeypatch.setattr(gate, "migration_blocks_normal_startup", lambda plan: state["block"])
    monkeypatch.setattr(gate, "daemon_refuse_message", lambda plan: f"refused {plan}")
    return state


def test_start_refuses_on_migration_block(no_migration_block):
    no_migration_block["block"] = True
    with pytest.raises(main_daemon.DaemonError, match="refused PLAN"):
        main_daemon.start()


def test_start_running_and_missing_main(no_migration_block, monkeypatch, tmp_path):
    monkeypatch.setattr(main_daemon, "status", lambda: main_daemon.DaemonStatus("running", None, "L"))
    with pytest.raises(main_daemon.DaemonError, match=r"^main.py läuft bereits$"):
        main_daemon.start()
    monkeypatch.setattr(main_daemon, "status", lambda: main_daemon.DaemonStatus("stopped", None, "L"))
    monkeypatch.setattr(main_daemon, "project_root", lambda: tmp_path)
    with pytest.raises(main_daemon.DaemonError, match="main.py nicht gefunden"):
        main_daemon.start()


def test_start_stdio_error_and_popen_kwargs(no_migration_block, monkeypatch, tmp_path):
    (tmp_path / "main.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(main_daemon, "status", lambda: main_daemon.DaemonStatus("stopped", None, "L"))
    monkeypatch.setattr(main_daemon, "project_root", lambda: tmp_path)

    def bad_stdio():
        raise OSError("disk")

    monkeypatch.setattr(main_daemon, "_open_daemon_stdio", bad_stdio)
    with pytest.raises(main_daemon.DaemonError, match="stdio-Log konnte nicht geöffnet werden.*disk"):
        main_daemon.start()

    class _Stdio:
        closed = False

        def close(self):
            self.closed = True

    class _Proc:
        returncode = 3

        def poll(self):
            return 3

    stdio = _Stdio()
    seen = {}

    def fake_popen(args, **kwargs):
        seen["args"] = args
        seen["kwargs"] = kwargs
        return _Proc()

    monkeypatch.setattr(main_daemon, "_open_daemon_stdio", lambda: stdio)
    monkeypatch.setattr(main_daemon, "_subprocess_env", lambda: {"E": "1"})
    monkeypatch.setattr(main_daemon, "python_executable", lambda: "PY")
    monkeypatch.setattr(main_daemon.subprocess, "Popen", fake_popen)
    with pytest.raises(main_daemon.DaemonError):
        main_daemon.start(wait_sec=0.0)
    assert stdio.closed
    assert seen["args"] == ["PY", str(tmp_path / "main.py")]
    kwargs = seen["kwargs"]
    assert list(kwargs)[:5] == ["cwd", "env", "stdin", "stdout", "stderr"]
    assert kwargs["stdout"] is stdio and kwargs["env"] == {"E": "1"}
    if sys.platform == "win32":
        assert kwargs["creationflags"] == (
            main_daemon.subprocess.CREATE_NEW_PROCESS_GROUP | main_daemon.subprocess.CREATE_NO_WINDOW
        )
    else:
        assert kwargs["start_new_session"] is True


def test_start_lock_without_heartbeat_and_no_lock(no_migration_block, monkeypatch, tmp_path):
    (tmp_path / "main.py").write_text("", encoding="utf-8")
    statuses = []

    def fake_status():
        return statuses.pop(0) if statuses else main_daemon.DaemonStatus("stopped", None, "L")

    class _Proc:
        returncode = None

        def poll(self):
            return None

    class _Stdio:
        def close(self):
            pass

    monkeypatch.setattr(main_daemon, "status", fake_status)
    monkeypatch.setattr(main_daemon, "project_root", lambda: tmp_path)
    monkeypatch.setattr(main_daemon, "_open_daemon_stdio", lambda: _Stdio())
    monkeypatch.setattr(main_daemon.subprocess, "Popen", lambda args, **kw: _Proc())
    monkeypatch.setattr(main_daemon, "_heartbeat_since", lambda ts: False)
    clock = iter([0.0, 1.0])
    monkeypatch.setattr(main_daemon.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(main_daemon.time, "sleep", lambda s: None)
    statuses[:] = [main_daemon.DaemonStatus("stopped", None, "L"), main_daemon.DaemonStatus("running", 9, "L")]
    assert main_daemon.start(wait_sec=0.0).pid == 9
    clock = iter([0.0, 1.0])
    monkeypatch.setattr(main_daemon.time, "monotonic", lambda: next(clock))
    with pytest.raises(main_daemon.DaemonError, match="innerhalb von 0s gesetzt"):
        main_daemon.start(wait_sec=0.0)


# --- bootstrap._bootstrap_config_pack_artifacts ----------------------------------


_PACK_STEPS = [
    ("_bootstrap_config_example", "config.example.json"),
    ("_bootstrap_config_schema", "config.schema.json"),
    ("_bootstrap_config_json", "resolve_config_json_path"),
    ("_bootstrap_backtesting_scenarios_example", "backtesting_scenarios.example.json"),
    ("_bootstrap_backtesting_scenarios_schema", "backtesting_scenarios.schema.json"),
    ("_bootstrap_backtesting_scenarios_json", "resolve_backtesting_scenarios_json_path"),
    ("_bootstrap_tariffs_example", "tariffs.example.json"),
    ("_bootstrap_tariffs_schema", "tariffs.schema.json"),
    ("_bootstrap_tariffs_json", "resolve_tariffs_json_path"),
    ("_bootstrap_grid_fees_json", "resolve_grid_fees_json_path"),
    ("_bootstrap_house_profiles_example", "house_profiles.example.json"),
    ("_bootstrap_house_profiles_schema", "house_profiles.schema.json"),
    ("_bootstrap_house_profiles_json", "resolve_house_profiles_json_path"),
    ("_bootstrap_components_example", "components.example.json"),
    ("_bootstrap_components_schema", "components.schema.json"),
    ("_bootstrap_components_json", "resolve_components_json_path"),
    ("_bootstrap_deviation_rules_example", "deviation_rules.example.json"),
    ("_bootstrap_deviation_rules_schema", "deviation_rules.schema.json"),
    ("_bootstrap_deviation_rules_json", "resolve_deviation_rules_json_path"),
]


@pytest.mark.parametrize("pattern", [0, 1, 2])
def test_bootstrap_config_pack_artifacts_order(monkeypatch, pattern):
    calls: list[str] = []
    monkeypatch.setattr(bootstrap, "config_path", lambda name: f"cfg/{name}")
    expected: list[str] = []
    for index, (fn_name, target) in enumerate(_PACK_STEPS):
        created = (index + pattern) % 3 != 0 if pattern else True

        def step(fn_name=fn_name, created=created):
            calls.append(fn_name)
            return created

        monkeypatch.setattr(bootstrap, fn_name, step)
        if target.startswith("resolve_"):
            monkeypatch.setattr(bootstrap, target, lambda target=target: f"res/{target}")
            path = f"res/{target}"
        else:
            path = f"cfg/{target}"
        if created:
            expected.append(path)
    created, config_new = bootstrap._bootstrap_config_pack_artifacts()
    assert calls == [name for name, _ in _PACK_STEPS]
    assert created == expected
    assert config_new is ((2 + pattern) % 3 != 0 if pattern else True)
