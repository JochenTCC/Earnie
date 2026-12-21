"""Characterization tests for the wave-2 group C complexity splits (integrations/).

Inputs → today's outputs for functions whose branches the existing tests do not reach.
Pure-refactor guard: these must pass unchanged before and after the split.
"""
from __future__ import annotations

import logging
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from ehal.qualified_ids import qualified_consumer_id, qualified_plant_id
from integrations import ehal_debug_ha, ehal_debug_mapping, ehal_live, ehal_live_soc
from integrations import ehal_request_http, ehal_write_probes, loxone_connectivity_checks
from integrations import loxone_status_json, loxone_writes
from integrations.ha_adapter_core import HaHttpError
from integrations.ha_adapter_telemetry import HaTelemetryMixin


# --- ehal_debug_ha ---------------------------------------------------------------


@pytest.fixture
def debug_mapping_stubs(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {
        "live": [],
        "inverters": [],
        "pv": [],
    }
    monkeypatch.setattr(ehal_debug_mapping, "_all_live_consumers", lambda: state["live"])
    monkeypatch.setattr(ehal_debug_mapping, "_all_live_inverters", lambda: state["inverters"])
    monkeypatch.setattr(ehal_debug_mapping, "_all_live_pv_systems", lambda: state["pv"])
    monkeypatch.setattr(
        ehal_debug_mapping, "is_live_read_field", lambda f: str(f).startswith("sens_")
    )
    monkeypatch.setattr(
        ehal_debug_mapping,
        "live_read_consumer_field",
        lambda c, f: f"r.{c['id']}.{f}",
    )
    monkeypatch.setattr(
        ehal_debug_mapping,
        "live_write_consumer_field",
        lambda c, f: f"w.{c['id']}.{f}",
    )
    monkeypatch.setattr(
        ehal_debug_mapping, "_consumer_is_ev", lambda c: c.get("type") == "ev"
    )
    monkeypatch.setattr(
        ehal_debug_mapping,
        "canonicalize_live_display_field",
        lambda f: f"canon:{f}" if f and f != "drop" else "",
    )
    monkeypatch.setattr(
        "house_config.heating_rod_bindings.rod_binding_entities", lambda consumers: []
    )
    return state


def test_ha_entity_scoped_live_mapping_all_sections(debug_mapping_stubs):
    debug_mapping_stubs["live"] = [{"id": "wb"}, {"id": "other"}]
    debug_mapping_stubs["inverters"] = [
        {"ehal_bindings": {"inv.i1.sens_inv_power_pv": "sensor.inv", "inv.i1.x": ""}},
        {"ehal_bindings": None},
        {"ehal_bindings": ["not", "dict"]},
    ]
    debug_mapping_stubs["pv"] = [
        {"ehal_bindings": {"pv.p1.sens_pv_production_active": "sensor.pv"}},
        {},
    ]
    house = {
        "plant": {
            "ehal_bindings": {
                "sens_grid_power_active": "sensor.grid",
                "foo": " sensor.foo ",
                "empty": "",
            }
        },
        "profiles": {
            "p": {
                "consumers": [
                    {
                        "id": "wb",
                        "ehal_bindings": {
                            "sens_evcs_active_power": "sensor.a",
                            "set_evcs_max_current": "number.b",
                        },
                    },
                    {"id": "", "ehal_bindings": {"sens_x": "sensor.x"}},
                ]
            }
        },
    }
    out = ehal_debug_ha.ha_entity_scoped_live_mapping(house)
    assert list(out.items()) == [
        (qualified_plant_id("sens_grid_power_active"), "sensor.grid"),
        ("foo", "sensor.foo"),
        ("r.wb.sens_evcs_active_power", "sensor.a"),
        ("w.wb.set_evcs_max_current", "number.b"),
        ("inv.i1.sens_inv_power_pv", "sensor.inv"),
        ("pv.p1.sens_pv_production_active", "sensor.pv"),
    ]


def test_ha_entity_scoped_live_mapping_loads_house_and_plant_not_dict(
    debug_mapping_stubs, monkeypatch
):
    house = {"plant": "x", "profiles": []}
    monkeypatch.setattr("house_config.live_profile.load_house_profiles", lambda: house)
    debug_mapping_stubs["live"] = [{"id": "c1", "ehal_bindings": {"sens_p": "s.p"}}, {}]
    out = ehal_debug_ha.ha_entity_scoped_live_mapping()
    assert out == {"r.c1.sens_p": "s.p"}


def test_expand_ha_telemetry_for_live(debug_mapping_stubs):
    debug_mapping_stubs["live"] = [
        {"id": "car", "type": "ev"},
        {"id": "wp", "type": "heat"},
        {"id": "", "type": "ev"},
    ]
    grid_qid = qualified_plant_id("sens_grid_power_active")
    telemetry = {
        "sens_grid_power_active": 1.0,
        "sens_evcs_active_power": 2.0,
        "sens_ess_soc": 50,
        "sens_ev_connected": 1,
        grid_qid: 3.0,
    }
    out = ehal_debug_ha.expand_ha_telemetry_for_live(telemetry, {"profiles": []})
    assert list(out.items()) == [
        ("sens_ess_soc", 50),
        (grid_qid, 3.0),
        ("r.car.sens_evcs_active_power", 2.0),
        ("r.car.sens_ev_connected", 1),
    ]


def test_expand_ha_telemetry_for_live_no_ev(debug_mapping_stubs):
    debug_mapping_stubs["live"] = [{"id": "wp", "type": "heat"}]
    out = ehal_debug_ha.expand_ha_telemetry_for_live(
        {"sens_evcs_active_power": 2.0, "x": 1}, None
    )
    assert out == {"x": 1}


@pytest.fixture
def ha_push_read_stubs(monkeypatch):
    monkeypatch.setattr(
        "integrations.ha_push_read.load_house_components_for_ha",
        lambda: ("HOUSE", "COMPONENTS"),
    )
    monkeypatch.setattr(
        "integrations.ha_push_read.setpoint_qualified_ids",
        lambda h, c: {"set_ess_active_power": "ess.h.set_ess_active_power"},
    )
    monkeypatch.setattr(
        "integrations.ha_push_read.resolve_setpoint_qid",
        lambda field, qualified: qualified.get(field, ""),
    )


def test_expand_ha_writes_for_live_with_ev(debug_mapping_stubs, ha_push_read_stubs):
    debug_mapping_stubs["live"] = [
        {"id": "", "type": "ev"},
        {"id": "wp", "type": "heat"},
        {"id": "car", "type": "ev"},
        {"id": "car2", "type": "ev"},
    ]
    writes = [
        {"field": "set_evcs_max_current", "value": 6},
        {"field": "set_ess_active_power", "value": 1},
        {"field": "set_other", "value": 2},
        {"field": "ess.h.set_x", "value": 3},
        {"field": "drop", "value": 4},
        {"value": 5},
    ]
    out = ehal_debug_ha.expand_ha_writes_for_live(writes, {"profiles": []})
    assert out == [
        {"field": "w.car.set_evcs_max_current", "value": 6},
        {"field": "ess.h.set_ess_active_power", "value": 1},
        {"field": "canon:set_other", "value": 2},
        {"field": "canon:ess.h.set_x", "value": 3},
        {"field": "drop", "value": 4},
        {"value": 5},
    ]
    assert writes[0] == {"field": "set_evcs_max_current", "value": 6}


def test_expand_ha_writes_for_live_without_ev(debug_mapping_stubs, ha_push_read_stubs):
    debug_mapping_stubs["live"] = [{"id": "wp", "type": "heat"}]
    out = ehal_debug_ha.expand_ha_writes_for_live(
        [{"field": "set_evcs_mode", "value": 1}], None
    )
    assert out == [{"field": "canon:set_evcs_mode", "value": 1}]


# --- ehal_live_soc ---------------------------------------------------------------


def _backend(monkeypatch, *, loxone=False, network=False, openems=False, ha=False):
    monkeypatch.setattr(ehal_live, "is_loxone_backend", lambda: loxone)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: network)
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: openems)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: ha)


def test_soc_address_empty_id(monkeypatch):
    _backend(monkeypatch, loxone=True)
    assert ehal_live_soc._soc_address_for_battery({"id": " "}) == ""


@pytest.mark.parametrize(
    "flags",
    [
        {"loxone": True, "network": True},
        {"loxone": False, "network": False},
        {"network": True, "ha": True},
    ],
)
def test_soc_address_qualified(monkeypatch, flags):
    _backend(monkeypatch, **flags)
    assert (
        ehal_live_soc._soc_address_for_battery({"id": "h", "ehal_bindings": {}})
        == "ess.h.sens_ess_soc"
    )


def test_soc_address_openems(monkeypatch):
    _backend(monkeypatch, network=True, openems=True)
    adapter = SimpleNamespace(cfg=SimpleNamespace(ess_component="ess7"))
    monkeypatch.setattr(ehal_live, "get_openems_adapter", lambda: adapter)
    monkeypatch.setattr(
        ehal_live, "_mappable_batteries_for_soc", lambda: [{"id": "h", "type": "house"}]
    )
    fn = ehal_live_soc._soc_address_for_battery
    assert fn({"id": "h", "ehal_bindings": {"ess.h.sens_ess_soc": "ess1/Soc"}}) == "ess1/Soc"
    assert fn({"id": "h", "ehal_bindings": {}}) == "ess7/Soc"
    assert fn({"id": "h", "ehal_bindings": "x"}) == "ess7/Soc"
    assert fn({"id": "other"}) == ""
    monkeypatch.setattr(ehal_live, "_mappable_batteries_for_soc", lambda: [])
    assert fn({"id": "h"}) == ""


def test_soc_address_other_network_backend(monkeypatch):
    _backend(monkeypatch, network=True)
    fn = ehal_live_soc._soc_address_for_battery
    assert fn({"id": "h", "ehal_bindings": None}) == ""
    assert fn({"id": "h", "ehal_bindings": {"ess.h.sens_ess_soc": " a "}}) == "a"
    assert fn({"id": "h", "ehal_bindings": {}}) == ""


def test_read_soc_empty_address(monkeypatch):
    _backend(monkeypatch, loxone=True)
    assert ehal_live_soc._read_soc_from_address("  ") is None


def test_read_soc_openems(monkeypatch):
    _backend(monkeypatch, network=True, openems=True)
    reads: list[tuple[str, str]] = []
    values = {("ess0", "Soc"): None, ("_sum", "EssSoc"): "42", ("ess0", "X"): None}

    class _Ad:
        def read_channel(self, comp, ch):
            reads.append((comp, ch))
            return values.get((comp, ch), 7)

    monkeypatch.setattr(ehal_live, "get_openems_adapter", lambda: _Ad())
    monkeypatch.setattr(
        ehal_live,
        "_openems_channel_parts",
        lambda addr: None if addr == "bad" else tuple(addr.split("/")),
    )
    fn = ehal_live_soc._read_soc_from_address
    assert fn("bad") is None
    assert fn("ess0/Soc") == 42.0
    assert fn("ess0/X") is None
    assert fn("ess1/Soc") == 7.0
    assert reads == [
        ("ess0", "Soc"),
        ("_sum", "EssSoc"),
        ("ess0", "X"),
        ("ess1", "Soc"),
    ]


def test_read_soc_openems_error_logged(monkeypatch, caplog):
    from integrations.openems_adapter import OpenemsHttpError

    _backend(monkeypatch, network=True, openems=True)

    class _Ad:
        def read_channel(self, comp, ch):
            raise OpenemsHttpError("down")

    monkeypatch.setattr(ehal_live, "get_openems_adapter", lambda: _Ad())
    monkeypatch.setattr(ehal_live, "_openems_channel_parts", lambda a: ("a", "b"))
    with caplog.at_level(logging.DEBUG, logger="integrations.ehal_live"):
        assert ehal_live_soc._read_soc_from_address("a/b") is None
    assert any("Per-ESS SoC read failed for a/b" in r.getMessage() for r in caplog.records)


def test_read_soc_ha(monkeypatch):
    from integrations.ha_push_read import PushReadError

    _backend(monkeypatch, network=True, ha=True)
    calls: list[tuple] = []
    monkeypatch.setattr(
        ehal_live,
        "get_ha_adapter",
        lambda: SimpleNamespace(cfg=SimpleNamespace(sign={"x": "invert"})),
    )

    def _read(addr, *, sign, adapter_field):
        calls.append((addr, sign, adapter_field))
        if addr == "missing":
            raise PushReadError("no")
        return 55

    monkeypatch.setattr("integrations.ha_push_read.read_push_ehal_value", _read)
    assert ehal_live_soc._read_soc_from_address("ess.h.sens_ess_soc") == 55.0
    assert ehal_live_soc._read_soc_from_address("missing") is None
    assert calls[0] == ("ess.h.sens_ess_soc", {"x": "invert"}, "ess.h.sens_ess_soc")
    monkeypatch.setattr(
        ehal_live, "get_ha_adapter", lambda: SimpleNamespace(cfg=SimpleNamespace())
    )
    assert ehal_live_soc._read_soc_from_address("a") == 55.0
    assert calls[-1] == ("a", {}, "a")


@pytest.mark.parametrize("flags", [{"loxone": True, "network": True}, {}])
def test_read_soc_loxone(monkeypatch, flags):
    _backend(monkeypatch, **flags)
    raw = {"v": "61"}
    monkeypatch.setattr(
        ehal_live.loxone_client, "fetch_loxone_generic_value", lambda a: raw["v"]
    )
    monkeypatch.setattr("ehal.field_registry.loxone_spec", lambda kind: "SPEC")
    monkeypatch.setattr(
        "ehal.field_registry.apply_loxone_read", lambda r, s: ("applied", r, s)
    )
    assert ehal_live_soc._read_soc_from_address("m") == ("applied", "61", "SPEC")
    monkeypatch.setattr("ehal.field_registry.loxone_spec", lambda kind: None)
    assert ehal_live_soc._read_soc_from_address("m") == 61.0
    raw["v"] = None
    assert ehal_live_soc._read_soc_from_address("m") is None
    raw["v"] = "abc"
    assert ehal_live_soc._read_soc_from_address("m") is None


def test_read_soc_unknown_network_backend(monkeypatch):
    _backend(monkeypatch, network=True)
    assert ehal_live_soc._read_soc_from_address("m") is None


# --- ehal_request_http.wait_for_optimize_or_timeout ------------------------------


def test_wait_zero_timeout_with_explicit_event():
    ev = threading.Event()
    assert ehal_request_http.wait_for_optimize_or_timeout(0, event=ev) is False
    ev.set()
    assert ehal_request_http.wait_for_optimize_or_timeout(-1, event=ev) is True
    assert ev.is_set()


def test_wait_zero_timeout_global_event():
    ehal_request_http.clear_optimize_request()
    assert ehal_request_http.wait_for_optimize_or_timeout(0) is False
    ehal_request_http.signal_optimize_request()
    assert ehal_request_http.wait_for_optimize_or_timeout(0) is True
    assert not ehal_request_http.optimize_request_event().is_set()


def test_wait_on_poll_failure_logged_and_event_cleared(caplog):
    ev = threading.Event()
    now = [0.0]
    sleeps: list[float] = []
    polls = [0]

    def _poll():
        polls[0] += 1
        if polls[0] == 1:
            raise RuntimeError("boom")
        ev.set()

    def _sleep(s):
        sleeps.append(s)
        now[0] += s

    with caplog.at_level(logging.ERROR):
        fired = ehal_request_http.wait_for_optimize_or_timeout(
            10,
            poll_interval_sec=0.1,
            sleep_fn=_sleep,
            event=ev,
            on_poll=_poll,
            clock_fn=lambda: now[0],
        )
    assert fired is True
    assert not ev.is_set()
    assert sleeps == [0.2]
    assert any("on_poll failed" in r.getMessage() for r in caplog.records)


def test_wait_global_event_fired_in_loop():
    ehal_request_http.clear_optimize_request()
    now = [0.0]

    def _sleep(s):
        now[0] += s
        ehal_request_http.signal_optimize_request()

    fired = ehal_request_http.wait_for_optimize_or_timeout(
        5, sleep_fn=_sleep, clock_fn=lambda: now[0]
    )
    assert fired is True
    assert not ehal_request_http.optimize_request_event().is_set()


def test_wait_stop_and_timeout():
    ev = threading.Event()
    now = [0.0]
    sleeps: list[float] = []

    def _sleep(s):
        sleeps.append(s)
        now[0] += s

    stops = iter([False, True])
    assert (
        ehal_request_http.wait_for_optimize_or_timeout(
            10, sleep_fn=_sleep, event=ev, clock_fn=lambda: now[0], stop_fn=lambda: next(stops)
        )
        is False
    )
    assert sleeps == [1.0]
    sleeps.clear()
    now[0] = 0.0
    assert (
        ehal_request_http.wait_for_optimize_or_timeout(
            2.5, poll_interval_sec=1.0, sleep_fn=_sleep, event=ev, clock_fn=lambda: now[0]
        )
        is False
    )
    assert sleeps == [1.0, 1.0, 0.5]


# --- ehal_write_probes -----------------------------------------------------------


@pytest.fixture
def probe_stubs(monkeypatch):
    calls: list[tuple] = []
    results: dict[str, Any] = {}

    class _Adapter:
        cfg = SimpleNamespace(adapter_id="A1")

        def write_setpoints(self, sp):
            calls.append(("adapter.write_setpoints", sp))
            return results.get("adapter")

    adapter = _Adapter()
    monkeypatch.setattr(
        ehal_write_probes,
        "live",
        SimpleNamespace(ehal_live=SimpleNamespace(get_adapter=lambda: adapter)),
    )
    monkeypatch.setattr(ehal_write_probes, "canonical_probe_field", lambda f: f"c:{f}")
    monkeypatch.setattr(
        ehal_write_probes,
        "probe_kind",
        lambda f: "set_evcs_mode" if str(f).startswith("evcs") else "k",
    )
    monkeypatch.setattr(
        "ehal.ess_fields.is_ess_entity_scoped_field", lambda n: n.startswith("c:ess")
    )
    monkeypatch.setattr(
        "ehal.inverter_fields.is_inv_entity_scoped_field", lambda n: n.startswith("c:inv")
    )
    monkeypatch.setattr(
        "ehal.flex_fields.flex_field_kind", lambda n: "set_enable" if "flex" in n else ""
    )

    def _plan(fields):
        calls.append(("plan", dict(fields)))
        if "plan" in results:
            raise results["plan"]
        return ["PLAN"]

    def _check(fields):
        calls.append(("check_flex", dict(fields)))

    def _setpoint(values, *, adapter_id):
        out = {"schema_version": 1, "ts": "t", "adapter_id": adapter_id}
        out.update({k: v for k, v in values.items() if k != "skip"})
        return out

    def _writer(name):
        def _w(fields, **kw):
            calls.append((name, dict(fields), kw))
            return results.get(name)

        return _w

    monkeypatch.setattr(ehal_write_probes, "_plan_evcs_probes", _plan)
    monkeypatch.setattr(ehal_write_probes, "_check_flex_bindings", _check)
    monkeypatch.setattr(ehal_write_probes, "build_probes_setpoint", _setpoint)
    monkeypatch.setattr(ehal_write_probes, "_write_entity_scoped_probes", _writer("entity"))
    monkeypatch.setattr(ehal_write_probes, "_write_flex_enable_probes", _writer("flex"))
    monkeypatch.setattr(ehal_write_probes, "_write_evcs_probes", _writer("evcs"))
    return calls, results


_ALL_PROBES = {
    "evcs.wb.set_evcs_mode": 1,
    "ess.h.set_x": "2",
    "inv.i.set_y": 3,
    "flex.wp.set_enable": "1",
    "plain": 4.5,
}


def test_dispatch_probe_writes_all_groups(probe_stubs):
    calls, _ = probe_stubs
    assert ehal_write_probes._dispatch_probe_writes(dict(_ALL_PROBES)) is None
    assert calls == [
        ("plan", {"evcs.wb.set_evcs_mode": 1}),
        ("check_flex", {"c:flex.wp.set_enable": 1.0}),
        (
            "adapter.write_setpoints",
            {"schema_version": 1, "ts": "t", "adapter_id": "A1", "plain": 4.5},
        ),
        ("entity", {"c:ess.h.set_x": 2.0, "c:inv.i.set_y": 3.0}, {}),
        ("flex", {"c:flex.wp.set_enable": 1.0}, {}),
        ("evcs", {"evcs.wb.set_evcs_mode": 1}, {"plan": ["PLAN"]}),
    ]


@pytest.mark.parametrize(
    "failing, expected_last",
    [("adapter", "adapter.write_setpoints"), ("entity", "entity"), ("flex", "flex")],
)
def test_dispatch_probe_writes_stops_at_first_error(probe_stubs, failing, expected_last):
    calls, results = probe_stubs
    results[failing] = "ERR"
    assert ehal_write_probes._dispatch_probe_writes(dict(_ALL_PROBES)) == "ERR"
    assert calls[-1][0] == expected_last


def test_dispatch_probe_writes_empty_payload_and_no_groups(probe_stubs):
    calls, _ = probe_stubs
    assert ehal_write_probes._dispatch_probe_writes({"skip": 1}) is None
    assert calls == []
    assert ehal_write_probes._dispatch_probe_writes({}) is None
    assert calls == []


def test_dispatch_probe_writes_evcs_only_error(probe_stubs):
    calls, results = probe_stubs
    results["evcs"] = "EV-ERR"
    assert ehal_write_probes._dispatch_probe_writes({"evcs.a": 6}) == "EV-ERR"
    assert [c[0] for c in calls] == ["plan", "evcs"]


def test_dispatch_probe_writes_validation_errors(probe_stubs):
    calls, results = probe_stubs
    results["plan"] = ValueError("bad charger")
    with pytest.raises(ehal_write_probes.WriteTestBatchError, match="bad charger") as ei:
        ehal_write_probes._dispatch_probe_writes(dict(_ALL_PROBES))
    assert isinstance(ei.value.__cause__, ValueError)
    assert [c[0] for c in calls] == ["plan"]
    original = ehal_write_probes.WriteTestBatchError("as is")
    results["plan"] = original
    with pytest.raises(ehal_write_probes.WriteTestBatchError) as ei2:
        ehal_write_probes._dispatch_probe_writes(dict(_ALL_PROBES))
    assert ei2.value is original


def test_publish_id_for_probe(monkeypatch):
    consumers = [
        {"id": "wp", "type": "heat"},
        {"id": "car", "type": "ev"},
    ]
    monkeypatch.setattr(ehal_debug_mapping, "_all_live_consumers", lambda: consumers)
    monkeypatch.setattr(
        ehal_debug_mapping, "_consumer_type_for_qualified_id", lambda c: f"T{c['type']}"
    )
    monkeypatch.setattr(
        ehal_debug_mapping, "_consumer_is_ev", lambda c: c.get("type") == "ev"
    )
    monkeypatch.setattr(ehal_write_probes, "canonical_probe_field", lambda f: f"canon:{f}")
    fn = ehal_write_probes._publish_id_for_probe
    assert fn("") == ""
    assert fn("  ") == ""
    assert fn("ess.house.set_ess_active_power") == "ess.house.set_ess_active_power"
    plant = sorted(ehal_debug_mapping.PLANT_LIVE_WRITE_FIELDS)[0]
    assert fn(plant) == qualified_plant_id(plant)
    assert fn(f"grid.meter.{plant}") == qualified_plant_id(f"grid.meter.{plant}")
    assert fn("evcs.wb.set_evcs_mode") == "evcs.wb.set_evcs_mode"
    assert fn("flex.wp.set_enable") == "canon:flex.wp.set_enable"
    assert fn("foo") == "canon:foo"
    assert fn("evcs.x") == "canon:evcs.x"
    assert fn("unknown:set_evcs_mode") == qualified_consumer_id(
        "unknown", "ev", "set_evcs_mode"
    )
    assert fn("unknown:set_enable") == qualified_consumer_id("unknown", "", "set_enable")
    assert fn(":set_enable") == ":set_enable"
    assert fn("unknown:") == "unknown:"
    assert fn(" wp :set_enable") == qualified_consumer_id("wp", "Theat", "set_enable")
    assert fn("car:set_enable") == qualified_consumer_id("car", "ev", "set_enable")
    assert fn("wp:set_evcs_max_current") == qualified_consumer_id(
        "wp", "ev", "set_evcs_max_current"
    )


# --- ha_adapter_telemetry --------------------------------------------------------


class _TelemetryStub(HaTelemetryMixin):
    def __init__(self, qids: dict[str, tuple[str, str]], push_read_qids=None):
        self._qids = qids
        self.cfg = SimpleNamespace(sign={"s": "x"}, push_read_qids=push_read_qids or {})

    def _push_qid_for_kind(self, kind):
        return self._qids.get(kind)


def test_read_push_optional_fields(monkeypatch):
    from ehal.field_catalog import TELEMETRY_OPTIONAL_HA
    from integrations.ha_adapter_core import _NONNEG_TELEMETRY
    from integrations.ha_push_read import PushReadError

    qids = {name: (f"k_{name}", f"q_{name}") for name in TELEMETRY_OPTIONAL_HA}
    failing = {TELEMETRY_OPTIONAL_HA[-1]}
    calls: list[tuple] = []

    def _read(qid, *, sign, adapter_field):
        calls.append((qid, sign, adapter_field))
        if qid in {f"q_{n}" for n in failing}:
            raise PushReadError("x")
        return -5.0

    monkeypatch.setattr("integrations.ha_push_read.read_push_ehal_value", _read)
    stub = _TelemetryStub(qids)
    doc: dict[str, Any] = {"pre": 1}
    stub._read_push_optional_fields(doc)
    expected: dict[str, Any] = {"pre": 1}
    for name in TELEMETRY_OPTIONAL_HA:
        if name == "sens_ess_power" or name in failing:
            continue
        nonneg = name in _NONNEG_TELEMETRY or name == "sens_power_consumers"
        expected[name] = 0.0 if nonneg else -5.0
    assert list(doc.items()) == list(expected.items())
    assert [c[0] for c in calls] == [
        f"q_{n}" for n in TELEMETRY_OPTIONAL_HA if n != "sens_ess_power"
    ]
    assert calls[0][1] == {"s": "x"}


def test_read_push_optional_fields_unresolved_and_consumers_failing(monkeypatch):
    from integrations.ha_push_read import PushReadError

    def _read(qid, *, sign, adapter_field):
        raise PushReadError("x")

    monkeypatch.setattr("integrations.ha_push_read.read_push_ehal_value", _read)
    doc: dict[str, Any] = {}
    _TelemetryStub({"sens_power_consumers": ("k", "q")})._read_push_optional_fields(doc)
    assert doc == {}
    monkeypatch.setattr(
        "integrations.ha_push_read.read_push_ehal_value",
        lambda qid, *, sign, adapter_field: 3.0,
    )
    _TelemetryStub({"sens_power_consumers": ("k", "q"), "sens_ess_power": ("k2", "q2")})._read_push_optional_fields(doc)
    assert doc == {"sens_power_consumers": 3.0}
    doc2: dict[str, Any] = {}
    _TelemetryStub({})._read_push_optional_fields(doc2)
    assert doc2 == {}


def test_scoped_pv_live(monkeypatch):
    from integrations.ha_push_read import PushReadError

    checks: list[tuple] = []
    reads: list[tuple] = []

    def _read(qid, *, sign, adapter_field):
        reads.append((qid, adapter_field))
        if qid == "q_fail":
            raise PushReadError("x")
        if qid == "q_neg":
            return -3
        return 1500

    def _check(field, value, reference_kw, *, what):
        checks.append((field, value, reference_kw, what))

    monkeypatch.setattr("integrations.ha_push_read.read_push_ehal_value", _read)
    monkeypatch.setattr("integrations.power_plausibility.check_power_w", _check)
    monkeypatch.setattr(
        "integrations.power_plausibility.inverter_pv_reference_kw",
        lambda inv, pvs: (inv["id"], len(pvs)),
    )
    monkeypatch.setattr(
        "integrations.power_plausibility.pv_system_reference_kw", lambda pv: pv["id"]
    )
    fields = [
        "inv.i1.sens_inv_power_pv",
        "pv.p1.sens_pv_production_active",
        "pv.p2.sens_pv_production_active",
        "missing",
        "fail",
        "unref",
    ]
    monkeypatch.setattr(
        "integrations.pv_attribution.collect_scoped_pv_live_from_bindings",
        lambda components, *, read_value: {f: read_value(f) for f in fields},
    )
    qids = {
        "inv.i1.sens_inv_power_pv": "q_inv",
        "pv.p1.sens_pv_production_active": "q_neg",
        "pv.p2.sens_pv_production_active": "q_p2",
        "fail": "q_fail",
        "unref": "q_unref",
    }
    stub = _TelemetryStub({}, push_read_qids=qids)
    components = {
        "inverters": [{"id": " i1 "}, {"id": ""}, "x"],
        "pv_systems": [{"id": "p1"}, {"id": ""}, "y", {"id": "p2"}],
    }
    out = stub._scoped_pv_live(components)
    assert out == {
        "inv.i1.sens_inv_power_pv": 1500.0,
        "pv.p1.sens_pv_production_active": 0.0,
        "pv.p2.sens_pv_production_active": 1500.0,
        "missing": None,
        "fail": None,
        "unref": 1500.0,
    }
    inv_what = "the inverter's PV input / AC rating / attached kWp"
    assert checks == [
        ("inv.i1.sens_inv_power_pv", 1500.0, (" i1 ", 3), inv_what),
        ("pv.p1.sens_pv_production_active", 0.0, "p1", "the PV system's kWp"),
        ("pv.p2.sens_pv_production_active", 1500.0, "p2", "the PV system's kWp"),
        ("unref", 1500.0, None, ""),
    ]
    assert reads[0] == ("q_inv", "inv.i1.sens_inv_power_pv")


def test_scoped_pv_live_implausible_raises(monkeypatch):
    from integrations.power_plausibility import ImplausiblePowerError

    def _check(field, value, reference_kw, *, what):
        raise ImplausiblePowerError("too big")

    monkeypatch.setattr(
        "integrations.ha_push_read.read_push_ehal_value",
        lambda qid, *, sign, adapter_field: 1.0,
    )
    monkeypatch.setattr("integrations.power_plausibility.check_power_w", _check)
    monkeypatch.setattr(
        "integrations.pv_attribution.collect_scoped_pv_live_from_bindings",
        lambda components, *, read_value: {"f": read_value("f")},
    )
    stub = _TelemetryStub({}, push_read_qids={"f": "q"})
    with pytest.raises(HaHttpError, match="too big"):
        stub._scoped_pv_live({})


# --- loxone_connectivity_checks --------------------------------------------------


@pytest.fixture
def components_doc(monkeypatch):
    state: dict[str, Any] = {
        "doc": None,
        "path": "/tmp/components.json",
        "raise": False,
        "pushable": True,
    }

    def _load(path):
        if state["raise"]:
            raise OSError("broken")
        return state["doc"]

    monkeypatch.setattr(
        "runtime_store.persist_paths.resolve_components_json_path", lambda: state["path"]
    )
    monkeypatch.setattr("house_config.components_store.load_components_document", _load)
    monkeypatch.setattr(
        "ehal.loxone_push_source.is_pushable_kind",
        lambda kind: state["pushable"] and kind != "sens_inv_power_pv"
        and kind != "sens_ess_power",
    )
    monkeypatch.setattr(
        ehal_debug_mapping, "INVERTER_LIVE_READ_KINDS", ("sens_inv_power_ac", "sens_inv_power_pv")
    )
    monkeypatch.setattr(
        ehal_debug_mapping, "BATTERY_ESS_LIVE_READ_KINDS", ("sens_ess_soc", "sens_ess_power")
    )
    monkeypatch.setattr(
        "house_config.powerstation.ehal_mappable_batteries",
        lambda raw: [b for b in raw if isinstance(b, dict)],
    )
    return state


_ENTITY_CASES = [
    (
        "pv",
        "pv_systems",
        loxone_connectivity_checks._append_pv_system_read_checks,
        ("sens_pv_production_active",),
    ),
    (
        "inv",
        "inverters",
        loxone_connectivity_checks._append_inverter_read_checks,
        ("sens_inv_power_ac", "sens_inv_power_pv"),
    ),
    (
        "ess",
        "batteries",
        loxone_connectivity_checks._append_battery_ess_read_checks,
        ("sens_ess_soc", "sens_ess_power"),
    ),
]


@pytest.mark.parametrize("pushable", [True, False])
@pytest.mark.parametrize("ns, key, fn, kinds", _ENTITY_CASES)
def test_entity_read_checks(components_doc, ns, key, fn, kinds, pushable):
    components_doc["pushable"] = pushable
    components_doc["doc"] = {
        key: [
            "junk",
            {"id": ""},
            {
                "id": " e1 ",
                "ehal_bindings": {f"{ns}.e1.{k}": f" M_{k} " for k in kinds},
            },
            {"id": "e2", "ehal_bindings": {f"{ns}.e2.{k}": "" for k in kinds}},
            {"id": "e3", "ehal_bindings": "notdict"},
            {"id": "e4"},
            {"id": "e5", "ehal_bindings": {}},
        ]
    }
    checks: list = [("pre", "x", {})]
    fn(checks)
    expected = [("pre", "x", {})]
    expected += [(f"{ns}.e1.{k}", f"M_{k}", {}) for k in kinds]
    if pushable:
        expected += [
            (f"{ns}.e2.{k}", f"{ns}.e2.{k}", {})
            for k in kinds
            if k not in ("sens_inv_power_pv", "sens_ess_power")
        ]
    assert checks == expected


@pytest.mark.parametrize("ns, key, fn, kinds", _ENTITY_CASES)
def test_entity_read_checks_no_doc(components_doc, ns, key, fn, kinds):
    checks: list = []
    components_doc["path"] = ""
    fn(checks)
    components_doc["path"] = "/tmp/c.json"
    components_doc["raise"] = True
    fn(checks)
    components_doc["raise"] = False
    components_doc["doc"] = None
    fn(checks)
    components_doc["doc"] = {key: "notalist"}
    fn(checks)
    components_doc["doc"] = {}
    fn(checks)
    assert checks == []


# --- loxone_status_json._consumer_status_keys -------------------------------------


@pytest.fixture
def status_markers(monkeypatch):
    monkeypatch.setattr(
        loxone_status_json, "marker_set_evcs_max_current", lambda c: c.get("m_cur", "")
    )
    monkeypatch.setattr(
        loxone_status_json, "marker_set_evcs_mode", lambda c: c.get("m_mode", "")
    )
    monkeypatch.setattr(
        loxone_status_json, "marker_flex_enable", lambda c: c.get("m_en", "")
    )


def test_consumer_status_keys(status_markers):
    sent = {
        "Cur": 16,
        "Mode": 2,
        "En_WP": 1,
        "flex.dish.Earnie_Verbraucher_Freigabe": 0,
        "Earnie_Pool_Filter_Freigabe": 1,
    }
    consumers = [
        "junk",
        {"id": ""},
        {"id": "car", "type": "ev", "m_cur": "Cur", "m_mode": "Mode"},
        {"id": "car2", "type": "ev", "m_cur": "Absent", "m_mode": ""},
        {"id": "sched", "charging_schedule": {"enabled": True}, "m_cur": "Cur"},
        {"id": "wp", "type": "heat", "m_en": "En_WP"},
        {"id": "dish", "type": "dish", "m_en": "Earnie_Dish"},
        {"id": "dry", "type": "dry", "m_en": "Earnie_Dry"},
        {"id": "nomark", "type": "dry"},
        {"id": "pool_filter", "m_en": "Earnie_Pool_Filter_Freigabe"},
    ]
    out = loxone_status_json._consumer_status_keys(sent, consumers)
    assert list(out.items()) == [
        (qualified_consumer_id("car", "ev", "set_evcs_max_current"), 16.0),
        (qualified_consumer_id("car", "ev", "set_evcs_mode"), 2.0),
        (qualified_consumer_id("sched", "ev", "set_evcs_max_current"), 16.0),
        (qualified_consumer_id("wp", "heat", "set_enable"), 1.0),
        (qualified_consumer_id("dish", "dish", "set_enable"), 0.0),
        (qualified_consumer_id("pool_filter", "thermal_rc", "set_enable"), 1.0),
    ]


# --- loxone_writes ---------------------------------------------------------------


@pytest.fixture
def flex_publish_stubs(monkeypatch):
    published: list[tuple] = []
    for name, key in (
        ("marker_set_evcs_max_current", "cur"),
        ("marker_set_evcs_mode", "mode"),
        ("marker_flex_enable", "en"),
        ("marker_set_sg_ready_state", "sg"),
        ("marker_set_store_target", "store"),
    ):
        monkeypatch.setattr(loxone_writes, name, lambda c, _k=key: c.get(_k, ""))
    monkeypatch.setattr(
        ehal_debug_mapping, "_consumer_type_for_qualified_id", lambda c: "heat"
    )

    def _pub(qid, value, *, io_name=""):
        published.append((qid, value, io_name))
        return (qid, value, io_name)

    monkeypatch.setattr(loxone_writes, "_publish_setpoint_traced", _pub)
    return published


def test_publish_flexible_consumer_outputs_order_and_kinds(flex_publish_stubs):
    consumer = {
        "id": "c1",
        "cur": "M_cur",
        "mode": "M_mode",
        "en": "M_en",
        "sg": "M_sg",
        "store": "M_store",
    }
    values = {
        "M_store": "45",
        " ": 1,
        "M_en": 1,
        "unknown": 3,
        " M_cur ": 16,
        "M_mode": 2,
        "M_sg": 3,
    }
    records = loxone_writes._publish_flexible_consumer_outputs(consumer, values)
    expected = [
        (qualified_consumer_id("c1", "heat", "set_temperature_heat_storage_target"), 45.0, "M_store"),
        (qualified_consumer_id("c1", "heat", "set_enable"), 1.0, "M_en"),
        (qualified_consumer_id("c1", "heat", "set_evcs_max_current"), 16.0, "M_cur"),
        (qualified_consumer_id("c1", "heat", "set_evcs_mode"), 2.0, "M_mode"),
        (qualified_consumer_id("c1", "heat", "set_sg_ready_state"), 3.0, "M_sg"),
    ]
    assert flex_publish_stubs == expected
    assert records == expected
    flex_publish_stubs.clear()
    loxone_writes._publish_flexible_consumer_outputs(
        consumer, values, kinds=frozenset({"set_enable", "set_sg_ready_state"})
    )
    assert [p[2] for p in flex_publish_stubs] == ["M_en", "M_sg"]


def test_publish_flexible_consumer_outputs_same_marker_first_kind_wins(flex_publish_stubs):
    consumer = {"id": "c1", "cur": "", "mode": "M", "en": "M", "sg": "M", "store": "M"}
    loxone_writes._publish_flexible_consumer_outputs(consumer, {"M": 1, "": 2})
    assert flex_publish_stubs == [
        (qualified_consumer_id("c1", "heat", "set_evcs_mode"), 1.0, "M")
    ]


def test_publish_flexible_consumer_outputs_guards(flex_publish_stubs):
    assert loxone_writes._publish_flexible_consumer_outputs({"id": " "}, {"M": 1}) == []
    assert loxone_writes._publish_flexible_consumer_outputs({"id": "c"}, {}) == []
    assert loxone_writes._publish_flexible_consumer_outputs({"id": "c"}, {"M": 1}) == []
    assert flex_publish_stubs == []


def test_build_sent_loxone_snapshot(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(loxone_writes, "_ess_battery_params", lambda bp, cfg: {"bp": bp})
    monkeypatch.setattr(
        "integrations.ehal_debug_mapping.has_mappable_live_batteries", lambda: 1
    )
    wired = {
        "set_ess_active_power": "M_act",
        "set_ess_mode": "M_mode",
        "set_ess_charge_power_limit": "M_chg",
        "set_ess_target_soc": "",
    }
    monkeypatch.setattr(
        "house_config.ess_bindings.resolve_primary_ess_binding", lambda kind: wired.get(kind, "")
    )
    kind_values = [
        ("set_ess_active_power", None),
        ("set_ess_mode", None),
        ("set_ess_charge_power_limit", "2.5"),
        ("set_ess_target_soc", 50),
        ("set_unknown", 1),
        ("set_ess_mode", 3),
    ]

    def _kv(mode, p, soc, bp, *, automatik_discharge_cap_kw):
        calls.append(("kv", mode, p, soc, bp, automatik_discharge_cap_kw))
        return list(kind_values)

    monkeypatch.setattr(loxone_writes, "ess_c1_kind_values", _kv)

    def _exchange(kind, w, extra, *, has_batteries):
        calls.append(("ex", kind, w, has_batteries))
        return "" if kind == "set_ess_charge_power_limit" else f"ess.h.{kind}"

    monkeypatch.setattr(loxone_writes, "_ess_c1_exchange_field", _exchange)
    monkeypatch.setattr(
        loxone_writes, "_export_cap_marker_and_value", lambda cap: None if cap is None else ("M_exp", cap)
    )
    monkeypatch.setattr(
        loxone_writes.config, "get_flexible_consumers", lambda optimizer_only: [{"id": "f"}]
    )

    def _flex(consumer, powers, contexts, snapshot, pv_follow, *, send):
        calls.append(("flex", consumer["id"], powers, contexts, pv_follow, send))
        snapshot["flex_M"] = 1.0
        return []

    monkeypatch.setattr(loxone_writes, "_write_flexible_consumer_output", _flex)
    snap = loxone_writes.build_sent_loxone_snapshot(
        2, 1.5, 60.0, {"f": 1.0}, None, {"f": 1}, export_cap_kw=4.0,
        automatik_discharge_cap_kw=3.0, battery_params={"x": 1},
    )
    assert list(snap.items()) == [
        ("ess.h.set_ess_active_power", 0.0),
        ("M_chg", 2.5),
        ("ess.h.set_ess_mode", 3.0),
        ("M_exp", 4.0),
        ("flex_M", 1.0),
    ]
    assert calls == [
        ("kv", 2, 1.5, 60.0, {"bp": {"x": 1}}, 3.0),
        ("ex", "set_ess_active_power", "M_act", True),
        ("ex", "set_ess_charge_power_limit", "M_chg", True),
        ("ex", "set_ess_mode", "M_mode", True),
        ("flex", "f", {"f": 1.0}, {}, {"f": 1}, False),
    ]
    calls.clear()
    snap = loxone_writes.build_sent_loxone_snapshot(2, 1.5, 60.0, {}, {"c": {}}, export_cap_kw=None)
    assert "M_exp" not in snap
    assert calls[-1][3] == {"c": {}}
    snap = loxone_writes.build_sent_loxone_snapshot(2, 1.5, 60.0, {}, None)
    assert "M_exp" not in snap
    kind_values.clear()
    snap = loxone_writes.build_sent_loxone_snapshot(2, 1.5, 60.0, {}, None, export_cap_kw=4.0)
    assert snap == {"flex_M": 1.0}
