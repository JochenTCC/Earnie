"""Regression: a recorded cycle holds every forecast hour and pushed value the cycle planned with."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

import config
import main as main_module
from data import consumer_targets, outdoor_forecast
from optimizer import thermal_targets
from optimizer.thermal_targets import thermal_horizon_hours_from_slots, thermal_rc_horizon_hours
from runtime_store import cycle_recorder, ehal_push_inbox, push_read_replay
from runtime_store.recorder_replay import replay_recorded_cycle
from tests.main_run_harness import patch_main_run
from tests.test_recorder_replay import _cfg_with_battery, _sample_matrix

POOL = {
    "id": "pool",
    "name": "Pool",
    "type": "thermal_rc",
    "nominal_power_kw": 2.0,
    "daily_target_source": "thermal",
    "daily_target_kwh": 0.0,
    "min_on_quarterhours": 1,
    "allowed_modes": [0, 1, 2],
    "thermal_control": {
        "enabled": True,
        "mode": "active",
        "setpoint_c": 36.0,
        "tolerance_c": 1.0,
        "water_volume_liters": 1000.0,
        "heat_loss_kw_per_k": 0.05,
        "heating_efficiency": 1.0,
    },
}
READINGS = {"actual_c": 35.5, "ambient_c": 4.0, "setpoint_c": 36.0, "tolerance_c": 1.0}


@pytest.fixture
def matrix() -> list[dict]:
    now = datetime.now()
    start = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    rows = _sample_matrix(5, base=start)
    for index, row in enumerate(rows):
        slot = start + timedelta(minutes=15 * index)
        row.update(slot_datetime=slot, hour=slot.hour, date=slot.date())
    return rows


@pytest.fixture
def live(tmp_path, monkeypatch, matrix):
    _cfg_with_battery(tmp_path, monkeypatch)
    real = {
        "targets": consumer_targets.resolve_consumer_daily_targets,
        "begin": cycle_recorder.begin_cycle,
        "finish": cycle_recorder.finish_cycle,
        "prepare": main_module.optimizer.prepare_optimization_matrix,
    }
    patch_main_run(monkeypatch)
    monkeypatch.setattr(config, "require_runtime_params_loaded", lambda: None)
    monkeypatch.setattr(consumer_targets, "resolve_consumer_daily_targets", real["targets"])
    monkeypatch.setattr(cycle_recorder, "begin_cycle", real["begin"])
    monkeypatch.setattr(cycle_recorder, "finish_cycle", real["finish"])
    monkeypatch.setattr(main_module.optimizer, "prepare_optimization_matrix", real["prepare"])
    monkeypatch.setattr(
        main_module.profile_manager, "build_live_planning_matrix", lambda _m, _w: matrix
    )
    monkeypatch.setattr(config, "get_flexible_consumers", lambda **_: [dict(POOL)])
    monkeypatch.setattr(
        main_module.ehal_live, "consumers_with_live_nominal_power", lambda: [dict(POOL)]
    )
    monkeypatch.setattr(
        thermal_targets.ehal_live, "fetch_thermal_readings", lambda _consumer: dict(READINGS)
    )
    monkeypatch.setattr(
        outdoor_forecast,
        "get_hourly_outdoor_forecast_c",
        lambda *, horizon=24, start=None, **_: [float(hour) for hour in range(horizon)],
    )
    yield monkeypatch
    cycle_recorder.reset_for_tests()


def _recorded() -> dict:
    segments = cycle_recorder.list_segment_paths()
    return cycle_recorder.read_segment_cycles(segments[-1])[-1]


def test_a_window_with_a_started_hour_replays(live, matrix):
    hours = thermal_rc_horizon_hours(matrix)
    assert hours > thermal_horizon_hours_from_slots(len(matrix)), "precondition of the bug"

    assert main_module.main() is True
    entry = _recorded()

    assert entry["start_state"]["outdoor_forecast"] == {
        "values_c": [float(hour) for hour in range(hours)],
        "source": "open_meteo",
    }
    result = replay_recorded_cycle(entry, recorder_root=cycle_recorder.recorder_dir())
    assert result.timestamp == entry["timestamp"]


def test_a_pushed_value_read_only_for_the_targets_is_recorded(live):
    signal = "pool.pool.sens_temperature_test"
    recording = []

    def readings(_consumer):
        recording.append(True)
        value, _state = ehal_push_inbox.read_push_value(signal)
        return {**READINGS, "actual_c": 35.5 if value is None else value}

    live.setattr(cycle_recorder, "_collect_thermal_readings", lambda: {"pool": dict(READINGS)})
    live.setattr(thermal_targets.ehal_live, "fetch_thermal_readings", readings)

    assert main_module.main() is True

    assert len(recording) == 1, "the plan is computed once per cycle"
    assert signal in _recorded()["start_state"]["push_reads"]["value"]


@pytest.mark.parametrize("broken", ["resolve_consumers", "prepare_plan_inputs"])
def test_a_failed_cycle_leaves_no_capture_open(live, broken):
    def fail(*_a, **_k):
        raise RuntimeError("stop")

    live.setattr(main_module, broken, fail)
    with pytest.raises(RuntimeError, match="stop"):
        main_module.main()
    assert outdoor_forecast.close_forecast_capture() is None
    assert push_read_replay.close_push_read_capture() is None


def test_a_cycle_without_a_forecast_read_does_not_take_over_the_last_one(live):
    assert main_module.main() is True
    live.setattr(config, "get_flexible_consumers", lambda **_: [])
    live.setattr(main_module.ehal_live, "consumers_with_live_nominal_power", lambda: [])
    assert main_module.main() is True
    assert _recorded()["start_state"]["outdoor_forecast"] is None
