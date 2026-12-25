"""Published setpoints are released in Silent mode and when no cycle completes any more.

Loxone and Home Assistant poll ``status.json`` and keep the last value. Before, a forced charge
stayed in place after the switch to Silent mode, also over a daemon restart, and for as long as
the daemon lived without completing a cycle (e.g. no battery SoC).
"""
from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

import config
from integrations import ehal_live, ehal_live_release
from integrations.ehal_live_release import RELEASE, SetpointRelease
from integrations.ehal_live_startup import StartupEssLimitsMissing
from integrations.ehal_write import clear_published_for_tests, load_published, write_field
from integrations.loxone_status_json import build_loxone_status_payload

MODE = "ess.house.set_ess_mode"
POWER = "ess.house.set_ess_active_power"
DISCHARGE = "ess.house.set_ess_discharge_power_limit"
EV = "evcs.ev.set_evcs_max_current"
ENABLE = "heatpump.wp.set_enable"
FORCED = {
    MODE: 1.0,
    POWER: -2500.0,
    DISCHARGE: 0.0,
    EV: 16.0,
    ENABLE: 0.0,
    "heatpump.wp.set_sg_ready_state": 3.0,
    "heatpump.wp.set_temperature_heat_storage_target": 52.0,
    "heatpump.wp.set_temperature_room_offset": 1.5,
    "ess.ps.set_ess_source_select": 1.0,
}
RELEASED = {
    MODE: 0.0,
    POWER: 0.0,
    DISCHARGE: 5000.0,
    EV: 16.0,
    ENABLE: 0.0,
    "heatpump.wp.set_sg_ready_state": 2.0,
    "heatpump.wp.set_temperature_heat_storage_target": 0.0,
    "heatpump.wp.set_temperature_room_offset": 0.0,
    "ess.ps.set_ess_source_select": 0.0,
}
MINUTE = 60.0


class Plant:
    """Backend, mode and battery writer of the test; the ledger is the real one."""

    def __init__(self) -> None:
        self.now = 0.0
        self.backend = "ha"
        self.silent = False
        self.limit_writes = 0

    def dispatch(self, release: SetpointRelease, values: dict[str, float]) -> None:
        with release.dispatching():
            for key, value in values.items():
                write_field(key, value)

    def write_limits(self, mode, target_power, *_args, **_kw):
        assert (mode, target_power) == (0, 0.0)
        self.limit_writes += 1
        write_field(DISCHARGE, 5000.0)
        return (None, []) if self.backend == "ha" else []


@pytest.fixture
def plant(tmp_path, monkeypatch) -> Plant:
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    clear_published_for_tests()
    state = Plant()
    real_get = config.get
    monkeypatch.setattr(
        config,
        "get",
        lambda key, *a, **kw: state.backend if key == "EHAL_BACKEND" else real_get(key, *a, **kw),
    )
    monkeypatch.setattr(ehal_live_release, "silent_now", lambda: state.silent)
    monkeypatch.setattr(ehal_live, "_startup_ess_limit_telemetry", lambda _params: None)
    monkeypatch.setattr(ehal_live, "write_ess_setpoints_from_control", state.write_limits)
    monkeypatch.setattr(ehal_live, "write_huawei_modbus_states", state.write_limits)
    yield state
    clear_published_for_tests()


@pytest.fixture
def release(plant) -> SetpointRelease:
    return SetpointRelease(clock=lambda: plant.now)


@pytest.mark.parametrize("backend", ["ha", "loxone"])
def test_silent_releases_the_last_setpoints_once(plant, release, backend) -> None:
    plant.backend = backend
    plant.dispatch(release, FORCED)
    release.tick()
    assert load_published() == FORCED, "nothing to release in Loud mode right after a cycle"
    plant.silent = True
    release.tick()
    release.tick()
    assert load_published() == RELEASED
    assert plant.limit_writes == 1


def test_silent_after_a_restart_releases_setpoints_that_are_still_open(plant, release) -> None:
    plant.dispatch(release, FORCED)
    plant.silent = True
    restarted = SetpointRelease(clock=lambda: plant.now)
    restarted.tick()
    assert load_published() == RELEASED
    SetpointRelease(clock=lambda: plant.now).tick()
    assert plant.limit_writes == 1, "a further restart does not release again"


@pytest.mark.parametrize("backend", ["ha", "loxone"])
def test_no_completed_cycle_releases_after_20_minutes(plant, release, backend) -> None:
    plant.backend = backend
    plant.dispatch(release, FORCED)
    plant.now = 20 * MINUTE
    release.tick()
    assert load_published() == FORCED
    plant.now = 20 * MINUTE + 10
    release.tick()
    plant.now = 90 * MINUTE
    release.tick()
    assert load_published() == RELEASED
    assert plant.limit_writes == 1


def test_the_next_completed_cycle_takes_over_and_restarts_the_time(plant, release) -> None:
    plant.dispatch(release, FORCED)
    plant.now = 21 * MINUTE
    release.tick()
    plant.dispatch(release, FORCED)
    plant.now = 40 * MINUTE
    release.tick()
    assert load_published() == FORCED
    plant.now = 42 * MINUTE
    release.tick()
    assert load_published() == RELEASED


def test_a_cycle_that_fails_while_writing_does_not_restart_the_time(plant, release) -> None:
    plant.dispatch(release, FORCED)
    plant.now = 15 * MINUTE
    with pytest.raises(OSError), release.dispatching():
        raise OSError("hub")
    plant.now = 21 * MINUTE
    release.tick()
    assert load_published() == RELEASED


def test_no_release_while_a_cycle_writes(plant, release) -> None:
    plant.dispatch(release, FORCED)
    plant.now = 21 * MINUTE
    with release.dispatching():
        release.tick()
        assert load_published() == FORCED


def test_missing_live_limits_do_not_block_the_release_of_the_forced_power(plant, release, monkeypatch) -> None:
    def missing(_params):
        raise StartupEssLimitsMissing("no live limits")

    monkeypatch.setattr(ehal_live, "_startup_ess_limit_telemetry", missing)
    plant.dispatch(release, FORCED)
    plant.now = 21 * MINUTE
    release.tick()
    assert load_published() == {**RELEASED, DISCHARGE: 0.0}


def test_a_failed_release_is_tried_again_after_a_minute(plant, release, monkeypatch) -> None:
    plant.dispatch(release, FORCED)
    plant.now = 21 * MINUTE
    with monkeypatch.context() as patch:
        patch.setattr(ehal_live, "write_ess_setpoints_from_control", lambda *_a, **_kw: ("error", []))
        with pytest.raises(RuntimeError):
            release.tick()
    release.tick()
    assert plant.limit_writes == 0
    plant.now += 61
    release.tick()
    assert load_published() == RELEASED


def test_openems_and_an_empty_ledger_are_left_alone(plant, release) -> None:
    plant.now = 21 * MINUTE
    release.tick()
    assert load_published() == {}
    plant.dispatch(release, FORCED)
    plant.backend = "openems"
    plant.now = 60 * MINUTE
    release.tick()
    assert load_published() == FORCED


def test_an_idle_powerstation_stops_charging(plant, release, monkeypatch) -> None:
    monkeypatch.setattr("optimizer.powerstation_writes._physical_powerstation_ids", lambda: ["ps"])
    charge = "ess.ps.set_ess_charge_power_limit"
    plant.dispatch(release, {charge: 800.0, "ess.house.set_ess_charge_power_limit": 4000.0})
    plant.silent = True
    release.tick()
    assert load_published()[charge] == 0.0
    assert load_published()["ess.house.set_ess_charge_power_limit"] == 4000.0


# --- Home Assistant in Silent mode: status.json ends with the heartbeat --------------------------------


@pytest.fixture
def shared_release(plant, monkeypatch):
    """The instance ``status.json`` uses, with the test's clock."""
    monkeypatch.setattr(RELEASE, "_clock", lambda: plant.now)
    for name, value in (("_last_dispatch", 0.0), ("_released", False), ("_retry_at", 0.0), ("_served", 0)):
        monkeypatch.setattr(RELEASE, name, value)
    return RELEASE


def _setpoints() -> dict[str, float]:
    payload = build_loxone_status_payload(loxone_sent={}, consumers=[], plant_io_index={}, now_ts=1.0)
    payload.pop("heartbeat_earnie")
    return payload


def test_ha_reads_the_released_setpoints_before_they_go_away(plant, shared_release, monkeypatch) -> None:
    start = ehal_live_release._utc_now()
    plant.dispatch(shared_release, FORCED)
    assert _setpoints() == FORCED
    plant.silent = True
    assert _setpoints() == FORCED, "the release comes with the next tick"
    shared_release.tick()
    for _ in range(6):
        assert _setpoints() == RELEASED, "polls within the first minute"
    monkeypatch.setattr(ehal_live_release, "_utc_now", lambda: start + timedelta(minutes=2))
    assert _setpoints() == RELEASED
    assert _setpoints() == {}
    plant.silent = False
    assert _setpoints() == RELEASED


def test_ha_that_was_offline_still_gets_the_release(plant, shared_release, monkeypatch) -> None:
    start = ehal_live_release._utc_now()
    plant.dispatch(shared_release, FORCED)
    plant.silent = True
    shared_release.tick()
    monkeypatch.setattr(ehal_live_release, "_utc_now", lambda: start + timedelta(hours=5))
    assert [_setpoints() for _ in range(5)] == [RELEASED] * 4 + [{}]


# --- Loxone in Silent mode: only what was really sent ----------------------------------------------------


def _loxone_payload() -> dict[str, float]:
    return build_loxone_status_payload(
        loxone_sent={"Earnie_Batterie_Sollleistung": -1.5, "Earnie_WM_Freigabe": 1.0},
        consumers=[{"id": "wm", "type": "generic", "flex_enable": "Earnie_WM_Freigabe"}],
        plant_io_index={"Earnie_Batterie_Sollleistung": "set_ess_active_power"},
        now_ts=1.0,
    )


def test_loxone_in_silent_gets_no_planned_and_no_default_values(plant) -> None:
    plant.backend = "loxone"
    assert _loxone_payload()["set_ess_active_power"] == -1.5
    plant.silent = True
    assert _loxone_payload() == {"heartbeat_earnie": 1}, "a missing key, not 0: 0 would block an enable"


def test_loxone_in_silent_keeps_the_released_setpoints(plant, release) -> None:
    plant.backend = "loxone"
    plant.dispatch(release, FORCED)
    plant.silent = True
    release.tick()
    assert _loxone_payload() == {"heartbeat_earnie": 1, **RELEASED}


# --- wiring --------------------------------------------------------------------------------------------


def test_silent_counts_as_soon_as_it_is_saved(tmp_path, monkeypatch) -> None:
    path = tmp_path / "local_settings.json"
    path.write_text(json.dumps({"silent_mode": True}), encoding="utf-8")
    fake = SimpleNamespace(is_loxone_silent_mode=lambda: False, LOCAL_SETTINGS_JSON_PATH=str(path))
    monkeypatch.setattr(ehal_live, "config", fake)
    assert ehal_live_release.silent_now() is True


def test_the_signal_thread_checks_the_release_also_while_sampling_is_off() -> None:
    import main as main_module

    thread = main_module._make_signal_thread()
    assert main_module._release_setpoints_when_due in thread._always


def test_the_cycle_reports_its_setpoint_writes(plant, monkeypatch) -> None:
    from live_cycle import writes

    monkeypatch.setattr(RELEASE, "_released", True)
    monkeypatch.setattr("runtime_store.shadow.hooks.should_invoke_setpoint_writes", lambda **_kw: True)
    monkeypatch.setattr(writes, "_write_network_setpoints", lambda *_a: [])
    writes.dispatch_setpoints(SimpleNamespace(export_cap=None), None, None, None)
    assert RELEASE._released is False


# --- setup gates ---------------------------------------------------------------------------------------


@pytest.fixture
def gate(monkeypatch):
    import main as main_module

    waits: list[float] = []
    monkeypatch.setattr(main_module.time, "sleep", waits.append)
    thread = SimpleNamespace(ensure_running=lambda: False, pause_sampling=lambda: None)
    return main_module, thread, waits


def test_an_error_in_a_setup_gate_does_not_end_the_daemon(gate, monkeypatch, caplog) -> None:
    main_module, thread, waits = gate
    answers = iter([ValueError("house_profiles.json"), None])

    def closed():
        answer = next(answers)
        if answer is not None:
            raise answer
        return None

    monkeypatch.setattr(main_module, "_closed_setup_gate", closed)
    assert main_module._setup_gates_open(thread, {}) is False
    assert waits == [60]
    assert "house_profiles.json" in caplog.text
    assert main_module._setup_gates_open(thread, {}) is True


def test_an_error_while_the_config_is_reloaded_does_not_end_the_daemon(gate, monkeypatch) -> None:
    main_module, thread, _waits = gate
    monkeypatch.setattr(main_module, "_closed_setup_gate", lambda: ("planning_offline", "UI %s, %s s"))
    monkeypatch.setattr(main_module.config, "get_ui_streamlit_port", lambda: 8501)

    def broken() -> None:
        raise ValueError("config.json")

    monkeypatch.setattr(main_module.config, "reinit_config", broken)
    assert main_module._setup_gates_open(thread, {}) is False
