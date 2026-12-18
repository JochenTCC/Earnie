"""Repeat of the OpenEMS REST setpoints between two cycles (REST timeout 60 s)."""
from __future__ import annotations

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

import main as main_module
from ehal import EHAL_SCHEMA_VERSION
from integrations import ehal_live, ehal_live_adapters
from integrations.openems_adapter import OpenemsAdapter, OpenemsConfig, OpenemsHttpError
from integrations.openems_setpoint_hold import MAX_HOLD_SEC, SetpointHold
from runtime_store.signal_thread import SignalThread

EQUALS = "ess0/SetActivePowerEquals"
CHARGE = "ess0/SetActivePowerGreaterOrEquals"
DISCHARGE = "ess0/SetActivePowerLessOrEquals"


class _Edge:
    """Records the POSTs; ``status`` per address, ``None`` = no answer."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, int | None]] = []
        self.status: dict[str, int | None] = {}

    def post(self, url, *, json, **_kwargs):
        import requests

        address = url.split("/rest/channel/")[1]
        status = self.status.get(address, 200)
        if status is None:
            raise requests.ConnectionError("no answer")
        self.posts.append((address, json["value"]))
        response = MagicMock()
        response.status_code = status
        return response

    def take(self) -> list[tuple[str, int | None]]:
        posts, self.posts = self.posts, []
        return posts


@pytest.fixture
def edge():
    edge = _Edge()
    with patch("integrations.openems_adapter.requests.Session.post", side_effect=edge.post):
        yield edge


@pytest.fixture
def clock():
    return [1000.0]


@pytest.fixture
def adapter(clock):
    adapter = OpenemsAdapter(
        OpenemsConfig(
            base_url="http://edge:8084",
            username="x",
            password="admin",
            adapter_id="box",
            evcs_channels=(("auto", "evcs0", "SetChargePowerLimit"),),
        )
    )
    adapter._hold = SetpointHold(clock=lambda: clock[0])
    return adapter


def _ess(active_w: float | None, limit_w: float = 5000.0) -> dict:
    doc = {
        "schema_version": EHAL_SCHEMA_VERSION,
        "ts": "2026-12-18T12:00:00Z",
        "adapter_id": "box",
        "set_ess_charge_power_limit": limit_w,
        "set_ess_discharge_power_limit": limit_w,
        "set_ess_mode": 0,
    }
    if active_w is not None:
        doc["set_ess_active_power"] = active_w
    return doc


def test_setpoints_are_repeated_until_the_next_write(edge, adapter):
    assert adapter.write_setpoints(_ess(3000.0)) is None
    first = edge.take()
    assert sorted(first) == sorted([(EQUALS, 3000), (CHARGE, -5000), (DISCHARGE, 5000)])
    for _ in range(3):
        assert adapter.refresh_setpoints() == 3
        assert sorted(edge.take()) == sorted(first)

    adapter.write_setpoints(_ess(-1500.0))
    edge.take()
    adapter.refresh_setpoints()
    assert (EQUALS, -1500) in edge.take()


def test_wallbox_limit_is_repeated(edge, adapter):
    doc = {
        "schema_version": EHAL_SCHEMA_VERSION,
        "ts": "2026-12-18T12:00:00Z",
        "adapter_id": "box",
        "set_evcs_max_current": 16.0,
    }
    assert adapter.write_evcs_setpoints("auto", doc, voltage_v=230, phases=3) is None
    edge.take()
    adapter.refresh_setpoints()
    assert edge.take() == [("evcs0/SetChargePowerLimit", 11040)]


def test_automatik_withdraws_the_forced_power_at_once(edge, adapter):
    """An old SetActivePowerEquals beats the new limits in OpenEMS (seen 2026-12-18)."""
    adapter.write_setpoints(_ess(3000.0))
    edge.take()
    assert adapter.write_setpoints(_ess(None, 1000.0)) is None
    assert edge.take()[0] == (EQUALS, None)
    adapter.refresh_setpoints()
    assert sorted(edge.take()) == sorted([(CHARGE, -1000), (DISCHARGE, 1000)])
    adapter.write_setpoints(_ess(None, 1000.0))
    assert EQUALS not in [address for address, _ in edge.take()]


def test_a_failed_write_does_not_keep_the_old_value(edge, adapter):
    adapter.write_setpoints(_ess(3000.0))
    edge.status[EQUALS] = 500
    assert adapter.write_setpoints(_ess(-2000.0)) is not None
    edge.status.clear()
    edge.take()
    adapter.refresh_setpoints()
    assert EQUALS not in [address for address, _ in edge.take()]


def test_a_failed_repeat_is_tried_again(edge, adapter):
    adapter.write_setpoints(_ess(3000.0))
    edge.take()
    edge.status[EQUALS] = 500
    with pytest.raises(OpenemsHttpError):
        adapter.refresh_setpoints()
    assert {CHARGE, DISCHARGE} <= {address for address, _ in edge.take()}
    edge.status = {EQUALS: None, CHARGE: None, DISCHARGE: None}
    with pytest.raises(OpenemsHttpError):
        adapter.refresh_setpoints()
    edge.status.clear()
    edge.take()
    assert adapter.refresh_setpoints() == 3


def test_an_old_plan_is_not_held_forever(edge, adapter, clock, caplog):
    adapter.write_setpoints(_ess(3000.0))
    clock[0] += MAX_HOLD_SEC - 1
    assert adapter.refresh_setpoints() == 3
    clock[0] += 2
    edge.take()
    assert adapter.refresh_setpoints() == 0
    assert edge.take() == []
    assert "nicht erneuert" in caplog.text


def test_shadow_repeats_nothing(edge, adapter):
    with patch("runtime_store.shadow.hooks.block_write_if_shadow", return_value=True):
        adapter.write_setpoints(_ess(3000.0))
        assert adapter.refresh_setpoints() == 0
    assert edge.posts == []


def test_a_write_waits_for_a_running_repeat(adapter):
    """The repeat must not send an old value after the new one."""
    sent: list[int | None] = []
    in_repeat, go_on = threading.Event(), threading.Event()

    def post(component, channel, value):
        if threading.current_thread().name == "repeat":
            in_repeat.set()
            assert go_on.wait(5)
        sent.append(value)
        return True

    with patch.object(adapter, "_post_channel", side_effect=post):
        adapter.write_channel("ess0", "SetActivePowerEquals", 3000)
        repeat = threading.Thread(target=adapter.refresh_setpoints, name="repeat")
        write = threading.Thread(
            target=adapter.write_channel, args=("ess0", "SetActivePowerEquals", -2000)
        )
        repeat.start()
        assert in_repeat.wait(5)
        write.start()
        write.join(0.2)
        assert write.is_alive()
        go_on.set()
        repeat.join(5)
        write.join(5)
    assert sent == [3000, 3000, -2000]


# -- daemon wiring -----------------------------------------------------------------------


@pytest.fixture
def backend(monkeypatch, adapter, tmp_path):
    settings = tmp_path / "local_settings.json"
    settings.write_text('{"silent_mode": false}', encoding="utf-8")
    config = MagicMock(LOCAL_SETTINGS_JSON_PATH=str(settings))
    config.is_loxone_silent_mode.return_value = False
    monkeypatch.setattr(ehal_live, "config", config)
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "get_openems_adapter", lambda: adapter)
    return settings


def test_silent_mode_stops_the_repeat_before_the_next_cycle(edge, adapter, backend):
    adapter.write_setpoints(_ess(3000.0))
    assert ehal_live_adapters.refresh_openems_setpoints() == 3
    backend.write_text(json.dumps({"silent_mode": True}), encoding="utf-8")
    edge.take()
    assert ehal_live_adapters.refresh_openems_setpoints() == 0
    backend.write_text(json.dumps({"silent_mode": False}), encoding="utf-8")
    assert ehal_live_adapters.refresh_openems_setpoints() == 0
    assert edge.take() == []


def test_other_backends_are_left_alone(monkeypatch):
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    monkeypatch.setattr(
        ehal_live, "get_openems_adapter", lambda: pytest.fail("no OpenEMS adapter wanted")
    )
    assert ehal_live_adapters.refresh_openems_setpoints() == 0


def test_the_signal_thread_repeats_even_when_the_sample_fails(edge, adapter, backend):
    adapter.write_setpoints(_ess(3000.0))
    edge.take()
    thread = main_module._make_signal_thread()
    assert thread._sample_interval < 60
    with patch.object(thread, "_sample", side_effect=RuntimeError("read failed")):
        thread._sample_once()
        assert edge.take() == []  # a setup gate holds the daemon
        thread.resume_sampling()
        thread._sample_once()
    assert (EQUALS, 3000) in edge.take()


def test_before_sample_runs_ahead_of_the_sample():
    order: list[str] = []
    thread = SignalThread(
        sample=lambda: order.append("sample"),
        before_sample=(lambda: order.append("before"),),
        heartbeat=lambda: None,
        sample_interval_sec=30,
    )
    thread.resume_sampling()
    thread._sample_once()
    assert order == ["before", "sample"]


def test_switching_the_backend_away_and_back_revives_nothing(edge, adapter, backend, monkeypatch):
    monkeypatch.setattr(ehal_live_adapters, "_openems_adapter", adapter)
    adapter.write_setpoints(_ess(3000.0))
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    ehal_live_adapters.refresh_openems_setpoints()
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: True)
    edge.take()
    assert ehal_live_adapters.refresh_openems_setpoints() == 0


# -- values the plan no longer covers ------------------------------------------------------

EVCS = "evcs0/SetChargePowerLimit"


def _network_cycle(monkeypatch, *, ess=None, testing=frozenset()):
    """``_write_network_setpoints`` with only the ESS write (``None`` = read-only battery)."""
    from live_cycle import writes

    def write_ess(*_args, **_kwargs):
        return (None if ess is None else ehal_live.get_openems_adapter().write_setpoints(ess)), []

    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "write_ess_setpoints_from_control", write_ess)
    monkeypatch.setattr(ehal_live, "write_evcs_max_current_from_consumers", lambda *_a: (None, []))
    monkeypatch.setattr(ehal_live, "write_inv_ac_limits_from_plan", lambda **_k: (None, []))
    monkeypatch.setattr(ehal_live, "clear_write_error", lambda: None)
    monkeypatch.setattr(writes.ev_assignment_live, "write_unassigned_wallboxes", lambda: (None, []))
    monkeypatch.setattr(writes.ev_assignment_live, "testing_charger_ids", lambda: set(testing))
    prepared = MagicMock(min_soc_cycle=None, optimization_matrix=[])
    writes._write_network_setpoints(MagicMock(), MagicMock(), prepared)


def test_a_battery_set_to_read_only_is_released_by_the_next_cycle(
    edge, adapter, backend, monkeypatch
):
    _network_cycle(monkeypatch, ess=_ess(3000.0))
    assert adapter.refresh_setpoints() == 3
    edge.take()
    _network_cycle(monkeypatch)
    assert sorted(edge.take()) == sorted([(EQUALS, None), (CHARGE, None), (DISCHARGE, None)])
    assert adapter.refresh_setpoints() == 0


def test_a_cycle_keeps_what_it_wrote_and_a_running_test_charge(
    edge, adapter, backend, monkeypatch
):
    adapter.write_channel("evcs0", "SetChargePowerLimit", 4140)
    _network_cycle(monkeypatch, ess=_ess(3000.0), testing={"auto"})
    assert (EVCS, None) not in edge.take()
    assert adapter.refresh_setpoints() == 4
    edge.take()
    _network_cycle(monkeypatch, ess=_ess(3000.0))
    assert (EVCS, None) in edge.take()


@pytest.fixture
def dynamic_wallbox(adapter, backend, monkeypatch):
    """One wallbox ``auto`` open to dynamic cars, plug state under the test's control."""
    from integrations import ev_assignment_live as eal
    from optimizer.ev_assignment import AssignmentEngine, EvObservation, EvSpec, WallboxSpec

    wallbox = {"id": "auto", "voltage_v": 230, "phases": 3, "ehal_bindings": {}}
    specs = (
        [WallboxSpec(id="auto", test_current_a=6.0)],
        [EvSpec(id="car", wallbox_ids=("auto",), has_plug_sensor=True, has_power_sensor=True)],
    )
    state = {"plugged": True, "evs": [{"id": "car"}]}
    eal.reset_for_tests()
    monkeypatch.setattr(eal, "_dynamic_setup", lambda: (state["evs"], {"auto": wallbox}))
    monkeypatch.setattr(eal, "_specs", lambda *_a: specs)
    monkeypatch.setattr(eal, "_charger_id", lambda w: w["id"])
    monkeypatch.setattr(eal, "_read_wallbox_plugged", lambda _w: state["plugged"])
    monkeypatch.setattr(eal, "_read_ev", lambda _ev: EvObservation(False, 0.0, False))
    monkeypatch.setattr(eal, "_picks", lambda: [])
    monkeypatch.setattr("house_config.wallboxes.require_plug_signals", lambda _w: None)
    monkeypatch.setattr("runtime_store.ev_assignments.set_live_assignments", lambda *_a, **_k: None)
    monkeypatch.setattr(eal, "_publish_changed_snapshot", lambda *_a: None)
    monkeypatch.setattr(
        "runtime_store.shadow.hooks.should_invoke_setpoint_writes", lambda **_k: True
    )
    eal._engine = AssignmentEngine(*specs)
    eal._spec_key = (tuple(specs[0]), tuple(specs[1]))
    eal._wallboxes = {"auto": wallbox}
    yield eal, state
    eal.reset_for_tests()


def test_an_unplugged_car_takes_its_current_along(edge, adapter, dynamic_wallbox):
    from optimizer.ev_assignment import STATUS_ASSIGNED

    eal, state = dynamic_wallbox
    eal._engine.states["auto"].status = STATUS_ASSIGNED
    eal._engine.states["auto"].ev_id = "car"
    adapter.write_channel("evcs0", "SetChargePowerLimit", 11040)
    eal.tick()
    assert adapter.refresh_setpoints() == 1
    edge.take()
    state["plugged"] = False
    eal.tick()
    assert edge.take() == [(EVCS, None)]
    assert adapter.refresh_setpoints() == 0


def test_a_dropped_test_charge_is_not_repeated(edge, adapter, dynamic_wallbox):
    from optimizer.ev_assignment import STATUS_TESTING

    eal, state = dynamic_wallbox
    eal._engine.states["auto"].status = STATUS_TESTING
    assert eal.testing_charger_ids() == {"auto"}
    adapter.write_channel("evcs0", "SetChargePowerLimit", 4140)
    edge.take()
    state["evs"] = []  # the last dynamic car was removed from the configuration
    eal.tick()
    assert edge.take() == [(EVCS, None)]
