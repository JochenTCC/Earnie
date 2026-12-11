"""Characterization tests for the wave-3 group-B complexity splits (integrations/).

Inputs -> today's output, written against the unsplit code (complexity gate 15).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from ehal import EHAL_SCHEMA_VERSION
from ehal.ess_fields import ess_field
from ehal.inverter_fields import inv_field
from ehal.push_signals import pilot_id
from integrations import ehal_live_adapters as adapters
from integrations import ehal_live_ess_limits as limits
from integrations import ehal_live_startup as startup
from integrations import ehal_write_readback as readback
from integrations import ev_assignment_live as eal
from integrations import ha_flex_power as hfp
from integrations import loxone_adapter as lxa
from integrations import loxone_connectivity_base as lcb
from integrations import loxone_meter_energy as lme
from integrations import openems_adapter as oea
from integrations.ehal_live_records import SKIPPED_MESSAGE, build_ehal_write_records
from runtime_store import ehal_push_inbox as inbox


def _components(monkeypatch, doc, *, path="components.json"):
    monkeypatch.setattr(
        "runtime_store.persist_paths.resolve_components_json_path", lambda: path
    )
    if isinstance(doc, Exception):

        def _load(_path):
            raise doc

        monkeypatch.setattr("house_config.components_store.load_components_document", _load)
    else:
        monkeypatch.setattr(
            "house_config.components_store.load_components_document", lambda _path: doc
        )


# --------------------------------------------------------------- _standby_source_select_merker


def _standby(bid="ps1", **extra):
    bat = {
        "id": bid,
        "type": "powerstation",
        "role": "standby_backup",
        "backing": "physical",
        "ehal_bindings": {ess_field(bid, "set_ess_source_select"): f"Merker {bid}"},
    }
    bat.update(extra)
    return bat


def test_standby_merker_without_path_is_empty(monkeypatch):
    _components(monkeypatch, {"batteries": [_standby()]}, path="")
    assert adapters._standby_source_select_merker() == ""


def test_standby_merker_load_error_is_empty(monkeypatch):
    _components(monkeypatch, OSError("boom"))
    assert adapters._standby_source_select_merker() == ""


@pytest.mark.parametrize("doc", [None, [], {"batteries": "x"}, {}])
def test_standby_merker_bad_docs_are_empty(monkeypatch, doc):
    _components(monkeypatch, doc)
    assert adapters._standby_source_select_merker() == ""


def test_standby_merker_picks_the_first_physical_standby_with_address(monkeypatch):
    batteries = [
        {"id": "house", "type": "house"},
        _standby("ps_single", role="single_use"),
        _standby("ps_virtual", backing="virtual"),
        _standby("ps_nobacking", backing=""),
        _standby("ps_nobind", ehal_bindings="nope"),
        _standby("ps_empty", ehal_bindings={}),
        _standby("ps_ok"),
        _standby("ps_second"),
    ]
    _components(monkeypatch, {"batteries": batteries})
    assert adapters._standby_source_select_merker() == "Merker ps_ok"


def test_standby_merker_none_matching_is_empty(monkeypatch):
    _components(monkeypatch, {"batteries": [{"id": "house"}, _standby("p", role="")]})
    assert adapters._standby_source_select_merker() == ""


# --------------------------------------------------------------- _read_limit_from_address


class _LiveLimits:
    def __init__(self, *, openems=False, ha=False, loxone=False, network=False):
        self.is_openems_backend = lambda: openems
        self.is_ha_backend = lambda: ha
        self.is_loxone_backend = lambda: loxone
        self.is_ehal_network_backend = lambda: network
        self.raw = None
        self.exc = None
        self.loxone_client = SimpleNamespace(fetch_loxone_generic_value=self._fetch)
        self.get_ha_adapter = lambda: SimpleNamespace(cfg=SimpleNamespace(sign={}))

    def _fetch(self, addr):
        if self.exc is not None:
            raise self.exc
        return self.raw


def test_read_limit_empty_address(monkeypatch):
    monkeypatch.setattr(limits, "live", _LiveLimits(loxone=True))
    assert limits._read_limit_from_address("  ", "get_ess_soc_min") is None


def test_read_limit_openems_is_none(monkeypatch):
    monkeypatch.setattr(limits, "live", _LiveLimits(openems=True))
    assert limits._read_limit_from_address("a", "get_ess_soc_min") is None


def test_read_limit_ha_paths(monkeypatch):
    from integrations import ha_push_read

    monkeypatch.setattr(limits, "live", _LiveLimits(ha=True, network=True))
    monkeypatch.setattr(ha_push_read, "read_push_ehal_value", lambda *a, **k: -5.0)
    assert limits._read_limit_from_address("a", "get_ess_soc_min") == -5.0
    assert limits._read_limit_from_address("a", "get_ess_max_charge_power") == 0.0

    def _raise(*_a, **_k):
        raise ha_push_read.PushReadError("x")

    monkeypatch.setattr(ha_push_read, "read_push_ehal_value", _raise)
    assert limits._read_limit_from_address("a", "get_ess_soc_min") is None


@pytest.mark.parametrize(
    ("loxone", "network", "raw", "kind", "expected"),
    [
        (True, False, 12.0, "get_ess_soc_min", 12.0),
        (False, False, 12.0, "get_ess_soc_min", 12.0),
        (True, False, None, "unknown_kind_x", None),
        (True, False, "7", "unknown_kind_x", 7.0),
        (False, True, 12.0, "get_ess_soc_min", None),
    ],
)
def test_read_limit_loxone_paths(monkeypatch, loxone, network, raw, kind, expected):
    fake = _LiveLimits(loxone=loxone, network=network)
    fake.raw = raw
    monkeypatch.setattr(limits, "live", fake)
    assert limits._read_limit_from_address("a", kind) == expected


@pytest.mark.parametrize("exc", [OSError("x"), KeyError("k"), ValueError("v"), TypeError("t")])
def test_read_limit_errors_are_none(monkeypatch, exc):
    fake = _LiveLimits(loxone=True)
    fake.exc = exc
    monkeypatch.setattr(limits, "live", fake)
    assert limits._read_limit_from_address("a", "get_ess_soc_min") is None


def test_read_limit_unknown_kind_bad_raw_is_none(monkeypatch):
    fake = _LiveLimits(loxone=True)
    fake.raw = "abc"
    monkeypatch.setattr(limits, "live", fake)
    assert limits._read_limit_from_address("a", "unknown_kind_x") is None


# --------------------------------------------------------------- build_ehal_write_records


def test_write_records_all_branches():
    fields = {"a": 1.0, "b": 2.0, "c": 3.0, "d": 4.0}
    rows = build_ehal_write_records(
        fields,
        written_at="T",
        error={"failed_fields": ["c"], "message": "bad"},
        skipped=["b"],
        unconfigured=["a"],
        skipped_messages={"x": "y"},
    )
    assert rows == [
        {"field": "b", "value": 2.0, "success": False, "skipped": True,
         "written_at": "T", "message": SKIPPED_MESSAGE},
        {"field": "c", "value": 3.0, "success": False, "written_at": "T", "message": "bad"},
        {"field": "d", "value": 4.0, "success": True, "written_at": "T", "message": ""},
    ]


def test_write_records_error_without_failed_fields_fails_all():
    rows = build_ehal_write_records(
        {"a": 1.0, "b": 2.0},
        written_at="T",
        error={"message": None},
        skipped=["b"],
        skipped_messages={"b": "custom"},
    )
    assert rows == [
        {"field": "a", "value": 1.0, "success": False, "written_at": "T", "message": ""},
        {"field": "b", "value": 2.0, "success": False, "skipped": True,
         "written_at": "T", "message": "custom"},
    ]


def test_write_records_no_error():
    rows = build_ehal_write_records({"a": 1.0}, written_at="T", error=None)
    assert rows == [{"field": "a", "value": 1.0, "success": True, "written_at": "T", "message": ""}]


# --------------------------------------------------------------- _push_safe_setpoints_network


def _startup_live(monkeypatch, *, ha=True, telemetry=None, missing=False,
                  err_ess=None, err_evcs=None, err_inv=None):
    calls: list = []

    def _telemetry(_params):
        if missing:
            raise startup.StartupEssLimitsMissing("no limits")
        return telemetry

    def _ess(*a, **kw):
        calls.append(("ess", a, kw))
        return err_ess, ["ess-rec"]

    fake = SimpleNamespace(
        is_ha_backend=lambda: ha,
        config=SimpleNamespace(get_battery_params=lambda: {"p": 1}),
        _startup_ess_limit_telemetry=_telemetry,
        write_ess_setpoints_from_control=_ess,
        write_evcs_max_current_from_consumers=lambda c: (calls.append(("evcs", c)) and None)
        or (err_evcs, []),
        write_inv_ac_limits_from_plan=lambda **kw: (calls.append(("inv", kw)) and None)
        or (err_inv, []),
        clear_write_error=lambda: calls.append(("clear",)),
    )
    monkeypatch.setattr(startup, "live", fake)
    return calls


def _min_soc(monkeypatch, cycle):
    finished: list = []
    import integrations.ehal_live_ess_min_soc as ms

    monkeypatch.setattr(ms, "plan_startup_cycle_logged", lambda: cycle)
    monkeypatch.setattr(ms, "finish_from_ha_records", lambda c, r: finished.append((c, r)))
    return finished


def test_network_push_ok_without_telemetry_and_min_soc(monkeypatch, caplog):
    calls = _startup_live(monkeypatch, ha=False, telemetry=None)
    finished = _min_soc(monkeypatch, SimpleNamespace(write_pct=15.0))
    with caplog.at_level(logging.INFO, logger="integrations.ehal_live"):
        startup._push_safe_setpoints_network()
    assert calls == [
        ("ess", (0, 0.0), {"min_soc_pct": 15.0}),
        ("evcs", {}),
        ("inv", {"plant_curtail_kw": 0.0}),
        ("clear",),
    ]
    assert len(finished) == 1 and finished[0][1] == ["ess-rec"]
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs[0].endswith("an OpenEMS...")
    assert msgs[-1] == "Startup: sichere EHAL-Sollwerte an OpenEMS gesendet."


def test_network_push_with_telemetry_no_min_soc(monkeypatch):
    calls = _startup_live(monkeypatch, telemetry={"t": 1})
    finished = _min_soc(monkeypatch, None)
    startup._push_safe_setpoints_network()
    assert calls[0] == ("ess", (0, 0.0), {"telemetry": {"t": 1}})
    assert finished == []


def test_network_push_cycle_without_write_pct(monkeypatch):
    calls = _startup_live(monkeypatch, telemetry=None)
    _min_soc(monkeypatch, SimpleNamespace(write_pct=None))
    startup._push_safe_setpoints_network()
    assert calls[0] == ("ess", (0, 0.0), {})


def test_network_push_missing_limits_and_partial_failures(monkeypatch, caplog):
    calls = _startup_live(
        monkeypatch, missing=True, err_evcs={"message": ""}, err_inv={"message": "inv down"}
    )
    finished = _min_soc(monkeypatch, SimpleNamespace(write_pct=10.0))
    with caplog.at_level(logging.INFO, logger="integrations.ehal_live"):
        startup._push_safe_setpoints_network()
    assert [c[0] for c in calls] == ["evcs", "inv"]
    assert finished == []
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs[1] == "Startup: ESS-Sollwerte an HA nicht gesendet: no limits"
    assert msgs[-1] == (
        "Startup: sichere EHAL-Sollwerte an HA teilweise fehlgeschlagen: no limits; EVCS; inv down"
    )


def test_network_push_ess_error_message_fallback(monkeypatch, caplog):
    _startup_live(monkeypatch, telemetry=None, err_ess={})
    _min_soc(monkeypatch, None)
    with caplog.at_level(logging.ERROR, logger="integrations.ehal_live"):
        startup._push_safe_setpoints_network()
    assert caplog.records[-1].getMessage().endswith("fehlgeschlagen: ESS")


def test_network_push_inv_error_message_fallback(monkeypatch, caplog):
    _startup_live(monkeypatch, telemetry=None, err_inv={"message": None})
    _min_soc(monkeypatch, None)
    with caplog.at_level(logging.ERROR, logger="integrations.ehal_live"):
        startup._push_safe_setpoints_network()
    assert caplog.records[-1].getMessage().endswith("fehlgeschlagen: INV")


# --------------------------------------------------------------- _read_back_loxone


def _published(monkeypatch, *, fetched=True, qid="q1", records=None):
    import integrations.ehal_write as ew

    monkeypatch.setattr(ew, "published_fetched_at", lambda: "2026-01-01" if fetched else None)
    monkeypatch.setattr(ew, "load_published_records", lambda: dict(records or {}))
    monkeypatch.setattr(readback, "_publish_id_for_probe", lambda _f: qid)


def test_read_back_loxone_not_fetched(monkeypatch):
    _published(monkeypatch, fetched=False, records={"q1": {"value": 1}})
    assert readback._read_back_loxone("set_ess_target_soc") is None


def test_read_back_loxone_no_qid(monkeypatch):
    _published(monkeypatch, qid="", records={"q1": {"value": 1}})
    assert readback._read_back_loxone("set_ess_target_soc") is None


def test_read_back_loxone_no_record(monkeypatch):
    _published(monkeypatch, records={"other": {"value": 1}})
    assert readback._read_back_loxone("set_ess_target_soc") is None
    _published(monkeypatch, records={"q1": {}})
    assert readback._read_back_loxone("set_ess_target_soc") is None


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        ("set_ess_mode", "3", 3),
        ("set_ess_mode", "Automatik", 0),
        ("set_ess_mode", "weird", None),
        ("evcs.wb1.set_evcs_mode", "2", "now"),
        ("evcs.wb1.set_evcs_mode", 1.0, "pv"),
        ("evcs.wb1.set_evcs_mode", "0", "off"),
        ("evcs.wb1.set_evcs_mode", "7", None),
        ("evcs.wb1.set_evcs_mode", "x", None),
        ("evcs.wb1.set_evcs_mode", None, None),
        ("set_ess_target_soc", "55", 55.0),
        ("set_ess_target_soc", "abc", None),
        ("set_ess_target_soc", None, None),
        ("set_ess_charge_power_limit", "2.5", 2500.0),
        ("ess.bat1.set_ess_discharge_power_limit", 1.0, 1000.0),
        ("inv.wr1.set_inv_ac_power_limit", "0.5", 500.0),
        ("set_grid_export_power_limit", "4", 4000.0),
    ],
)
def test_read_back_loxone_values(monkeypatch, field, raw, expected):
    _published(monkeypatch, records={"q1": {"value": raw}})
    assert readback._read_back_loxone(field) == expected


def test_read_back_loxone_kw_without_spec_raises(monkeypatch):
    import ehal.field_registry as fr

    _published(monkeypatch, records={"q1": {"value": "1"}})
    monkeypatch.setattr(fr, "loxone_spec", lambda _k: None)
    with pytest.raises(KeyError, match="no loxone conversion for echo field"):
        readback._read_back_loxone("set_ess_charge_power_limit")


def test_read_back_loxone_kw_omitted_raises(monkeypatch):
    import ehal.field_registry as fr

    _published(monkeypatch, records={"q1": {"value": "1"}})
    monkeypatch.setattr(fr, "apply_loxone_read", lambda _v, _s: None)
    with pytest.raises(ValueError, match="loxone echo omitted for set_ess_charge_power_limit"):
        readback._read_back_loxone("set_ess_charge_power_limit")


# --------------------------------------------------------------- ev_assignment_live.tick


class _FakeEngine:
    instances: list = []

    def __init__(self, wallbox_specs, ev_specs, settings):
        self.specs = (wallbox_specs, ev_specs)
        self._assignments = {}
        self.result = _result()
        self.steps: list = []
        _FakeEngine.instances.append(self)

    def assignments(self):
        return dict(self._assignments)

    def free_wallboxes(self):
        return ["wb_free"]

    def step(self, stamp, plugged, ev_obs, picks, *, allow_test):
        self.steps.append((stamp, plugged, ev_obs, picks, allow_test))
        return self.result

    def snapshot(self, ev_obs):
        return [
            {"wallbox_id": "wb1", "status": "assigned", "ev_id": "car", "evidence": "plug",
             "note": "n"},
            {"wallbox_id": "wb2", "status": "free", "ev_id": "", "evidence": "", "note": ""},
        ]


@pytest.fixture
def tick_env(monkeypatch):
    from runtime_store import ev_assignments as store

    eal.reset_for_tests()
    _FakeEngine.instances = []
    env = SimpleNamespace(
        setup=([{"id": "car"}], {"wb1": {"id": "wb1"}}),
        specs=(["W1"], ["E1"]),
        live=[], snapshots=[], writes=[], wakes=[], required=[],
    )
    monkeypatch.setattr(eal, "AssignmentEngine", _FakeEngine)
    monkeypatch.setattr(eal, "_dynamic_setup", lambda: env.setup)
    monkeypatch.setattr(eal, "_specs", lambda evs, wbs: env.specs)
    monkeypatch.setattr(eal, "_read_wallbox_plugged", lambda w: True)
    monkeypatch.setattr(eal, "_read_ev", lambda ev: f"obs-{ev['id']}")
    monkeypatch.setattr(eal, "_picks", lambda: ["pick"])
    monkeypatch.setattr(eal, "_write_test", lambda w: env.writes.append(w))
    monkeypatch.setattr(
        "house_config.wallboxes.require_plug_signals", lambda w: env.required.append(w)
    )
    monkeypatch.setattr(
        store, "set_live_assignments",
        lambda a, free_wallbox_ids=None: env.live.append((a, free_wallbox_ids)),
    )
    monkeypatch.setattr(
        store, "write_assignments_snapshot",
        lambda rows, updated_at: env.snapshots.append((rows, updated_at)),
    )
    monkeypatch.setattr(
        "runtime_store.shadow.hooks.should_invoke_setpoint_writes", lambda: False
    )
    monkeypatch.setattr(
        "integrations.ehal_request_http.signal_optimize_request", lambda: env.wakes.append(1)
    )
    yield env
    eal.reset_for_tests()


def _result(*, writes=(), changed=False, assignment_changed=False):
    return SimpleNamespace(
        writes=list(writes), changed=changed, assignment_changed=assignment_changed
    )


def test_tick_without_evs_clears(tick_env):
    tick_env.setup = ([], {"wb1": {}})
    assert eal.tick() is None
    assert eal.engine() is None
    assert tick_env.live == [({}, None)]
    assert tick_env.required == [{"wb1": {}}]


def test_tick_runs_engine_logs_and_wakes(tick_env, caplog):
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    eal.tick(stamp)
    engine = _FakeEngine.instances[0]
    engine.result = _result(writes=["w1"], changed=True, assignment_changed=True)
    with caplog.at_level(logging.INFO, logger=eal.logger.name):
        result = eal.tick(stamp, wake=True)
    assert result is engine.result
    assert len(_FakeEngine.instances) == 1
    assert engine.steps[-1] == (stamp, {"wb1": True}, {"car": "obs-car"}, ["pick"], False)
    assert tick_env.writes == ["w1"]
    assert tick_env.live[-1] == ({}, ["wb_free"])
    assert tick_env.snapshots[-1][1] == stamp.isoformat()
    assert [r.getMessage() for r in caplog.records] == [
        "EV-Zuordnung wb1: assigned → car (plug) — n",
        "EV-Zuordnung wb2: free",
    ]
    assert tick_env.wakes == [1]


def test_tick_no_wake_without_flag_and_reconfig_warns(tick_env, caplog):
    _FakeEngine.instances = []
    eal.reset_for_tests()

    class _Eng(_FakeEngine):
        def step(self, *a, **k):
            return _result(changed=False, assignment_changed=True)

    import integrations.ev_assignment_live as mod

    mod.AssignmentEngine = _Eng  # restored by monkeypatch teardown of the attribute
    eal.tick()
    first = _FakeEngine.instances[0]
    first._assignments = {"wb1": "car"}
    tick_env.specs = (["W1", "W2"], ["E1"])
    with caplog.at_level(logging.WARNING, logger=eal.logger.name):
        eal.tick(wake=False)
    assert len(_FakeEngine.instances) == 2
    assert caplog.records[-1].getMessage() == (
        "EV-Zuordnung: Konfiguration geändert — Zuordnungen {'wb1': 'car'} verworfen."
    )
    assert tick_env.wakes == []
    assert tick_env.snapshots == []
    # Same config again: the engine is kept.
    eal.tick(wake=True)
    assert len(_FakeEngine.instances) == 2
    assert tick_env.wakes == [1]


def test_tick_reconfig_without_assignments_is_silent(tick_env, caplog):
    class _Eng(_FakeEngine):
        def step(self, *a, **k):
            return _result()

    eal.AssignmentEngine = _Eng
    eal.tick()
    tick_env.specs = (["W9"], ["E1"])
    with caplog.at_level(logging.WARNING, logger=eal.logger.name):
        eal.tick()
    assert len(_FakeEngine.instances) == 2
    assert not caplog.records


# --------------------------------------------------------------- read_ha_flex_chart_kw


_EV = {
    "id": "auto",
    "type": "ev",
    "nominal_power_kw": 11.0,
    "ehal_bindings": {"evcs.wb1.sens_evcs_active_power": "sensor.wb1_power"},
}
_DRYER = {
    "id": "trockner",
    "type": "generic",
    "nominal_power_kw": 2.0,
    "signal_type": "binary",
    "ehal_bindings": {"flex.trockner.sens_consumer_active": "binary_sensor.trockner"},
}
_HEAT = {
    "id": "wp",
    "type": "thermal_annual",
    "nominal_power_kw": 3.0,
    "signal_type": "binary",
    "ehal_bindings": {"flex.wp.sens_power_act": "sensor.wp_power"},
}
_EV2 = dict(_EV, id="auto2")


def test_flex_chart_kw_branches(caplog):
    dryer_qid = pilot_id("consumer", "trockner", "flex.trockner.sens_consumer_active", "generic")
    heat_qid = pilot_id("consumer", "wp", "flex.wp.sens_power_act", "thermal_annual")
    values = {
        "evcs.wb1.sens_evcs_active_power": (None, inbox.STATE_OK),
        dryer_qid: (1.0, inbox.STATE_DIGITAL_HELD),
        heat_qid: (2.0, inbox.STATE_LAST_KNOWN),
    }
    out = hfp.read_ha_flex_chart_kw(
        [_EV, _DRYER, _HEAT, {"id": "none", "type": "generic"}],
        read_value=lambda q: values.get(q, (None, inbox.STATE_READ_ERROR)),
        apply_sign=lambda v, _k: v,
    )
    assert out == {"trockner": 2.0}
    values[dryer_qid] = (0.2, inbox.STATE_LAST_KNOWN)
    values[heat_qid] = (-1500.0, inbox.STATE_OK)
    out = hfp.read_ha_flex_chart_kw(
        [_DRYER, _HEAT], read_value=lambda q: values[q], apply_sign=lambda v, _k: -v
    )
    assert out == {"wp": 1.5}
    values[dryer_qid] = (0.2, inbox.STATE_OK)
    out = hfp.read_ha_flex_chart_kw(
        [_DRYER, _HEAT], read_value=lambda q: values[q], apply_sign=lambda v, _k: v
    )
    assert out == {"trockner": 0.0, "wp": -1.5}
    with caplog.at_level(logging.WARNING, logger=hfp.logger.name):
        out = hfp.read_ha_flex_chart_kw(
            [_EV, _EV2, _DRYER], read_value=lambda q: values[q], apply_sign=lambda v, _k: v
        )
    assert out == {"trockner": 0.0}
    assert caplog.records[-1].getMessage() == (
        "HA consumer power: evcs.wb1.sens_evcs_active_power: auto, auto2 share one push "
        "signal; they get no power in the slot log."
    )


# --------------------------------------------------------------- loxone adapter writes


@pytest.fixture
def no_inv_map(monkeypatch):
    monkeypatch.setattr(lxa, "_inverter_limit_write_map", lambda: {})


def _lox(*, fail=(), **cfg):
    adapter = lxa.LoxoneAdapter(lxa.LoxoneConfig(adapter_id="lx", **cfg))
    calls: list = []

    def _write(marker, value, *, field=""):
        calls.append((marker, value, field))
        if marker in fail:
            return False, f"fail {marker}"
        return True, ""

    adapter._try_marker_write = _write
    return adapter, calls


_FULL_ESS = dict(
    charge_power_name="C",
    discharge_power_name="D",
    active_power_name="A",
    control_cmd_name="M",
    grid_export_limit_out_name="G",
    ess_source_select_name="S",
)


def _sp(**fields):
    return {"schema_version": EHAL_SCHEMA_VERSION, "ts": "2026-07-28T12:00:00Z",
            "adapter_id": "lx", **fields}


def _err_view(err):
    if err is None:
        return None
    return (err["failed_fields"], err["message"], err["retryable"])


def test_write_setpoints_all_ok(no_inv_map):
    adapter, calls = _lox(**_FULL_ESS)
    err = adapter.write_setpoints(
        _sp(
            set_ess_active_power=1000.0,
            set_ess_charge_power_limit=2000.0,
            set_ess_discharge_power_limit=3000.0,
            set_grid_export_power_limit=4000.0,
            set_ess_mode=1,
            set_ess_source_select=1,
        )
    )
    assert err is None
    assert adapter.last_write_error() is None
    assert [(c[0], c[2]) for c in calls] == [
        ("A", "set_ess_active_power"),
        ("C", "set_ess_charge_power_limit"),
        ("D", "set_ess_discharge_power_limit"),
        ("G", "grid.meter.set_grid_export_power_limit"),
        ("M", "set_ess_mode"),
        ("S", "set_ess_source_select"),
    ]
    assert [c[1] for c in calls] == [1.0, 2.0, 3.0, 4.0, 1.0, 1.0]


def test_write_setpoints_failures_in_order(no_inv_map):
    adapter, calls = _lox(fail=("A", "D", "G", "M", "S"), **_FULL_ESS)
    err = adapter.write_setpoints(
        _sp(
            set_ess_active_power=1000.0,
            set_ess_charge_power_limit=2000.0,
            set_ess_discharge_power_limit=3000.0,
            set_grid_export_power_limit=4000.0,
            set_ess_mode=1,
            set_ess_source_select=0,
        )
    )
    assert _err_view(err) == (
        [
            "set_ess_active_power",
            "set_ess_discharge_power_limit",
            "set_grid_export_power_limit",
            "set_ess_mode",
            "set_ess_source_select",
        ],
        "fail A; fail D; fail G; fail M; fail S",
        True,
    )
    assert calls[-1][1] == 0.0
    assert adapter.last_write_error() == err


def test_write_setpoints_skips_unwired(no_inv_map, caplog):
    adapter, calls = _lox(charge_power_name="C")
    with caplog.at_level(logging.WARNING, logger=lxa.logger.name):
        err = adapter.write_setpoints(
            _sp(
                set_ess_active_power=1000.0,
                set_ess_charge_power_limit=2000.0,
                set_grid_export_power_limit=4000.0,
                set_ess_mode=1,
                set_ess_source_select=1.0,
            )
        )
    assert err is None
    assert calls == []
    skipped = [r.getMessage().split(" ")[2] for r in caplog.records if "skipped" in r.getMessage()]
    assert skipped == [
        "set_ess_active_power",
        "set_ess_charge_power_limit",
        "set_grid_export_power_limit",
        "set_ess_mode",
        "set_ess_source_select",
    ]
    assert adapter.last_skipped_fields() == ["set_ess_charge_power_limit"]


def test_write_setpoints_invalid_and_evcs(no_inv_map):
    adapter, _calls = _lox(**_FULL_ESS)
    err = adapter.write_setpoints({"set_ess_mode": "bogus", "set_ess_active_power": 50})
    assert err["failed_fields"] == ["set_ess_active_power", "set_ess_mode"]
    assert err["message"].startswith("Invalid EHAL setpoint: ")
    assert err["retryable"] is False
    err = adapter.write_setpoints({"set_ess_mode": "bogus"})
    assert err["failed_fields"] == ["set_ess_mode"]
    with pytest.raises(ValueError, match="gehören an eine Wallbox"):
        adapter.write_setpoints(_sp(set_evcs_mode="pv"))


def test_write_setpoints_invalid_without_known_fields(no_inv_map, monkeypatch):
    from ehal import EhalValidationError

    def _bad(_raw):
        raise EhalValidationError("nope")

    monkeypatch.setattr(lxa, "validate_setpoint", _bad)
    adapter, _calls = _lox(**_FULL_ESS)
    err = adapter.write_setpoints({"x": 1})
    assert _err_view(err) == (
        ["set_ess_charge_power_limit"], "Invalid EHAL setpoint: nope", False
    )


def test_write_evcs_setpoints(no_inv_map):
    adapter, calls = _lox(
        fail=("cur2", "mode2"),
        evcs_markers=(("wb1", "cur1", "mode1"), ("wb2", "cur2", "mode2"), ("wb3", "", "")),
    )
    assert adapter.write_evcs_setpoints(
        "wb1", _sp(set_evcs_max_current=16, set_evcs_mode="pv"), voltage_v=230, phases=3
    ) is None
    assert calls == [
        ("cur1", 16.0, "evcs.wb1.set_evcs_max_current"),
        ("mode1", 1.0, "evcs.wb1.set_evcs_mode"),
    ]
    err = adapter.write_evcs_setpoints(
        "wb2", _sp(set_evcs_max_current=6, set_evcs_mode="now"), voltage_v=230, phases=1
    )
    assert _err_view(err) == (
        ["set_evcs_max_current", "set_evcs_mode"], "fail cur2; fail mode2", True
    )
    calls.clear()
    assert adapter.write_evcs_setpoints(
        "wb3", _sp(set_evcs_max_current=6, set_evcs_mode="off"), voltage_v=230, phases=1
    ) is None
    assert adapter.write_evcs_setpoints(
        "nope", _sp(set_evcs_max_current=6), voltage_v=230, phases=1
    ) is None
    assert calls == []


def test_write_evcs_setpoints_unsupported_mode(no_inv_map, monkeypatch):
    adapter, calls = _lox(evcs_markers=(("wb1", "cur1", "mode1"),))
    monkeypatch.setattr(lxa, "validate_setpoint", lambda raw: dict(raw))
    err = adapter.write_evcs_setpoints(
        "wb1", {"set_evcs_mode": " Turbo ", "set_evcs_max_current": 8}, voltage_v=230, phases=3
    )
    assert _err_view(err) == (["set_evcs_mode"], "Unsupported set_evcs_mode: ' Turbo '", True)
    assert calls == [("cur1", 8.0, "evcs.wb1.set_evcs_max_current")]
    err = adapter.write_evcs_setpoints(
        "wb1", {"set_evcs_mode": None}, voltage_v=230, phases=3
    )
    assert _err_view(err) == (["set_evcs_mode"], "Unsupported set_evcs_mode: None", True)


def test_write_evcs_setpoints_invalid(no_inv_map, monkeypatch):
    from ehal import EhalValidationError

    adapter, _calls = _lox(evcs_markers=(("wb1", "cur1", "mode1"),))
    err = adapter.write_evcs_setpoints(
        "wb1", {"set_evcs_mode": 5}, voltage_v=230, phases=3
    )
    assert err["failed_fields"] == ["set_evcs_mode"]
    assert err["retryable"] is False

    def _bad(_raw):
        raise EhalValidationError("nope")

    monkeypatch.setattr(lxa, "validate_setpoint", _bad)
    err = adapter.write_evcs_setpoints("wb1", {"x": 1}, voltage_v=230, phases=3)
    assert _err_view(err) == (["set_evcs_max_current"], "Invalid EHAL setpoint: nope", False)


# --------------------------------------------------------------- inverter limit maps


_INVERTERS = [
    "junk",
    {"id": ""},
    {"id": "wr_none"},
    {"id": "wr_bad_bind", "ehal_bindings": "x"},
    {"id": "wr_lox", "ehal_bindings": {inv_field("wr_lox", "set_inv_ac_power_limit"): "Merker WR"}},
    {"id": "wr_key", "ehal_bindings": {inv_field("wr_key", "set_inv_ac_power_limit"): ""}},
    {"id": "wr_oems", "ehal_bindings": {inv_field("wr_oems", "set_inv_ac_power_limit"): " pv0 / Limit "}},
    {"id": "wr_half", "ehal_bindings": {inv_field("wr_half", "set_inv_ac_power_limit"): "pv0/ "}},
]


def test_inverter_limit_write_map(monkeypatch):
    _components(monkeypatch, {"inverters": _INVERTERS})
    assert lxa._inverter_limit_write_map() == {
        "inv.wr_lox.set_inv_ac_power_limit": "Merker WR",
        "inv.wr_key.set_inv_ac_power_limit": "inv.wr_key.set_inv_ac_power_limit",
        "inv.wr_oems.set_inv_ac_power_limit": "pv0 / Limit",
        "inv.wr_half.set_inv_ac_power_limit": "pv0/",
    }


def test_openems_inv_limit_channels(monkeypatch):
    _components(monkeypatch, {"inverters": _INVERTERS})
    assert oea._openems_inv_limit_channels() == {
        "inv.wr_oems.set_inv_ac_power_limit": ("pv0", "Limit"),
    }


@pytest.mark.parametrize(
    ("doc", "path"),
    [
        ({"inverters": _INVERTERS}, ""),
        (RuntimeError("x"), "p"),
        (None, "p"),
        ({"inverters": "x"}, "p"),
        ({}, "p"),
    ],
)
def test_inverter_maps_empty_cases(monkeypatch, doc, path):
    _components(monkeypatch, doc, path=path)
    assert lxa._inverter_limit_write_map() == {}
    assert oea._openems_inv_limit_channels() == {}


# --------------------------------------------------------------- loxone connectivity predicates


@pytest.mark.parametrize(
    ("consumer", "expected"),
    [
        ({"type": "ev"}, True),
        ({}, False),
        ({"charging_schedule": "x"}, False),
        ({"charging_schedule": {"enabled": True}}, True),
        ({"charging_schedule": {"loxone": "x"}}, False),
        ({"charging_schedule": {"loxone": {"plugged_in_name": " "}}}, False),
        ({"charging_schedule": {"loxone": {"get_evcs_ready_by_time": "M"}}}, True),
        ({"charging_schedule": {"loxone": {"other": "M"}}}, False),
        ({"ehal_bindings": {"sens_evcs_connected": "M"}}, True),
        ({"ehal_bindings": {"set_evcs_mode": " "}}, False),
        ({"ehal_bindings": {"flex.x.sens_power_act": "M"}}, False),
        ({"ehal_bindings": {None: "M", "get_evcs_soc": "x"}}, True),
        ({"ehal_bindings": "x"}, False),
        ({"charging_schedule": {}, "ehal_bindings": {"set_evcs_max_current": "A"}}, True),
    ],
)
def test_is_ev_consumer(consumer, expected):
    assert lcb._is_ev_consumer(consumer) is expected


def test_consumers_for_live_reads(monkeypatch):
    profile = {
        "consumers": [
            "junk",
            {"id": " "},
            {"id": "a", "mark": True, "src": "profile"},
            {"id": "b", "mark": False},
            {"id": "c", "mark": True, "src": "profile"},
        ]
    }
    flex = [
        {"id": "a", "mark": True, "src": "flex"},
        {"id": ""},
        {"id": "b", "mark": True, "src": "flex"},
        {"id": "d", "mark": False},
        {"id": "e", "mark": True, "src": "flex"},
    ]
    monkeypatch.setattr(
        lcb.config.CONFIG, "get_resolved_runtime_settings", lambda: {"_house_profile": profile}
    )
    monkeypatch.setattr(lcb.config, "get_flexible_consumers", lambda: flex)
    monkeypatch.setattr(lcb, "_consumer_has_live_read_marker", lambda c: bool(c.get("mark")))
    out = lcb._consumers_for_live_reads()
    assert [(c["id"], c.get("src")) for c in out] == [
        ("a", "profile"), ("c", "profile"), ("b", "flex"), ("e", "flex"),
    ]


@pytest.mark.parametrize("resolved", [None, {}, {"_house_profile": "x"}, {"_house_profile": {}}])
def test_consumers_for_live_reads_without_profile(monkeypatch, resolved):
    monkeypatch.setattr(lcb.config.CONFIG, "get_resolved_runtime_settings", lambda: resolved)
    monkeypatch.setattr(lcb.config, "get_flexible_consumers", lambda: [{"id": "x", "mark": 1}])
    monkeypatch.setattr(lcb, "_consumer_has_live_read_marker", lambda c: bool(c.get("mark")))
    assert lcb._consumers_for_live_reads() == [{"id": "x", "mark": 1}]


# --------------------------------------------------------------- meter energy


def _counter(values):
    def read_counter(ehal_id, **_kwargs):
        return values.get(ehal_id)

    return read_counter


@pytest.mark.parametrize(
    ("bindings", "values", "expected"),
    [
        (None, {}, {}),
        ({"sens_pv_energy": "PV"}, {"sens_pv_energy": 5}, {"pv": {"total": 5.0}}),
        ({"sens_pv_energy": "PV"}, {}, {}),
        (
            {"sens_grid_energy_import": "I", "sens_grid_energy_export": "E"},
            {"grid.meter.sens_grid_energy_import": 1, "grid.meter.sens_grid_energy_export": 2},
            {"grid": {"total": 1.0, "total_neg": 2.0}},
        ),
        (
            {"sens_grid_energy_import": "I", "sens_grid_energy_export": "E"},
            {"grid.meter.sens_grid_energy_export": 2},
            {},
        ),
        (
            {"sens_grid_energy_import": "I", "sens_grid_energy_export": "E"},
            {"grid.meter.sens_grid_energy_import": 1},
            {"grid": {"total": 1.0}},
        ),
        (
            {"sens_grid_energy_import": "I", "sens_pv_energy": "P"},
            {"grid.meter.sens_grid_energy_import": 1, "grid.meter.sens_grid_energy_export": 2,
             "sens_pv_energy": 3},
            {"pv": {"total": 3.0}, "grid": {"total": 1.0}},
        ),
    ],
)
def test_read_plant_energy_readings(bindings, values, expected):
    plant = None if bindings is None else {"ehal_bindings": bindings}
    out = lme.read_plant_energy_readings(plant, read_counter=_counter(values))
    assert out == expected
    assert list(out) == list(expected)


def test_read_plant_energy_readings_passes_now():
    seen = []

    def read_counter(ehal_id, **kwargs):
        seen.append(kwargs)
        return 1.0

    lme.read_plant_energy_readings(
        {"ehal_bindings": {"sens_pv_energy": "P"}}, read_counter=read_counter, now="N"
    )
    assert seen == [{"now": "N"}]


def test_read_plant_energy_non_dict_bindings():
    assert lme.read_plant_energy_readings({"ehal_bindings": "x"}, read_counter=_counter({})) == {}


def _closed(**extra):
    base = {
        "pv_kw": 2.0,
        "grid_kw": 1.0,
        "grid_import_kw": 1.2,
        "grid_export_kw": 0.0,
        "flex_kw": {"wp": 1.0, "ev": 3.0},
        "sample_count": 30,
        "max_sample_gap_sec": 30,
    }
    base.update(extra)
    return base


def _overlay(closed, open_r, end_r, cfg=None):
    return lme.overlay_counter_on_closed(
        closed, open_readings=open_r, end_readings=end_r, dt_h=0.25, flex_meter_config=cfg
    )


def test_overlay_grid_implausible_and_order():
    out = _overlay(
        _closed(),
        {"pv": {"total": 100.501}, "grid": {"total": 10.001, "total_neg": 5.003}},
        {"pv": {"total": 101.002}, "grid": {"total": 500.003, "total_neg": 5.004}},
    )
    assert out["implausible_counters"] == ["grid"]
    assert out["pv_kw"] == 2.004 and out["pv_energy_kwh"] == 0.501
    assert out["grid_kw"] == 1.0
    assert out["ist_power_source"]["pv"] == "counter"
    assert out["ist_power_source"]["grid"] == "mean"


def test_overlay_grid_mismatch_bipolar_and_import_only():
    out = _overlay(
        _closed(),
        {"grid": {"total": 10.001, "total_neg": 5.003}},
        {"grid": {"total": 11.001, "total_neg": 5.004}},
    )
    assert out["mismatched_counters"] == {"grid": {"counter_kw": 3.996, "mean_kw": 1.0}}
    assert out["ist_power_source"]["grid"] == "mean"
    out = _overlay(
        _closed(grid_kw=-3.0, grid_import_kw=0.3), {"grid": {"total": 10.001}},
        {"grid": {"total": 10.076}},
    )
    assert "mismatched_counters" not in out
    assert out["grid_kw"] == 0.3 and out["grid_energy_kwh"] == 0.075
    out = _overlay(
        _closed(grid_export_kw=0.06, grid_import_kw=0.3),
        {"grid": {"total": 10.001}},
        {"grid": {"total": 10.076}},
    )
    assert out["grid_kw"] == 1.0
    assert out["ist_power_source"]["grid"] == "mean"
    out = _overlay(
        _closed(grid_export_kw=0.05, grid_import_kw=0.3),
        {"grid": {"total": 10.001}},
        {"grid": {"total": 10.076}},
    )
    assert out["ist_power_source"]["grid"] == "counter"


def test_overlay_coarse_both_channels_and_none_readings():
    out = _overlay(
        _closed(),
        {"pv": {"total": 100.0}, "grid": {"total": 10.0}},
        {"pv": {"total": 101.0}, "grid": {"total": 11.0}},
    )
    assert out["coarse_counters"] == ["pv", "grid"]
    out = _overlay(_closed(), None, None)
    assert out["ist_power_source"] == {
        "pv": "mean", "grid": "mean", "battery": "mean", "house": "mean",
        "baseload": "mean", "flex": {"wp": "mean", "ev": "mean"},
    }
    assert out["flex_kw"] == {"wp": 1.0, "ev": 3.0}


def test_overlay_flex_branches():
    open_r = {
        "flex": {
            "wp": {"total": 1.001},
            "ev": {"total": 1.001},
            "bad": "x",
            "missing": {"total": 1.001},
            "coarse": {"total": 1.0},
            "jump": {"total": 1.002},
            "back": {"total": 5.001},
            "bi": {"total": 1.001, "total_neg": 2.001},
            "new": {"total": 3.001},
        }
    }
    end_r = {
        "flex": {
            "wp": {"total": 1.252},
            "ev": {"total": 1.002},
            "bad": {"total": 2.0},
            "coarse": {"total": 2.0},
            "jump": {"total": 900.002},
            "back": {"total": 4.001},
            "bi": {"total": 1.501, "total_neg": 2.101},
            "new": {"total": 3.101},
        }
    }
    out = _overlay(_closed(), open_r, end_r, cfg={"bi": {"bidirectional": True}})
    assert out["flex_kw"] == {"wp": 1.004, "ev": 3.0, "bi": 1.6, "new": 0.4}
    assert out["flex_energy_kwh"] == {"wp": 0.251, "bi": 0.4, "new": 0.1}
    assert out["coarse_counters"] == ["flex:coarse"]
    assert out["implausible_counters"] == ["flex:jump"]
    assert out["mismatched_counters"] == {"flex:ev": {"counter_kw": 0.004, "mean_kw": 3.0}}
    assert out["ist_power_source"]["flex"] == {
        "wp": "counter", "ev": "mean", "bi": "counter", "new": "counter",
    }


def test_overlay_flex_without_dicts_and_without_energy():
    out = _overlay(_closed(), {"flex": "x"}, {"flex": {}})
    assert "flex_energy_kwh" not in out
    out = _overlay(
        _closed(flex_kw=None), {"flex": {"a": {"total": 1.001}}}, {"flex": {"a": {"total": 0.5}}}
    )
    assert out["flex_kw"] == {}
    assert out["ist_power_source"]["flex"] == {}
    assert "flex_energy_kwh" not in out
