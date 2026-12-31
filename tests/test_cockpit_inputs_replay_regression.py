"""Regression: Cockpit inputs are part of the recorded cycle, its replay and the support package."""
from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta

import pytest

from optimizer import charging_schedule
from runtime_store import cockpit_inputs as store
from runtime_store import cycle_recorder, recorder_replay
from runtime_store.push_read_replay import KIND_READY_BY_TIME, served_push_read
from settings import ehal_marker_resolve
from tests.test_recorder_replay import _cfg_with_battery, _sample_matrix

EV = {
    "id": "e_golf",
    "type": "ev",
    "charging_schedule": {
        "enabled": True,
        "target_soc_percent": 90,
        "weekday": {"ready_by_hour": 7},
        "weekend": {"ready_by_hour": 7},
    },
}
READY = store.ev_qid("e_golf", store.KIND_READY_BY)
LIMIT = store.ev_qid("e_golf", store.KIND_LIMIT_SOC)
FLOOR = store.ev_qid("e_golf", store.KIND_SOC_MIN_IMMEDIATE)


class _Stop(Exception):
    pass


def _record(now: datetime) -> dict:
    matrix = _sample_matrix(4, base=now.replace(tzinfo=None, minute=0, second=0))
    slots = [row["slot_datetime"].isoformat() for row in matrix]
    token = cycle_recorder.begin_cycle(
        optimization_matrix=matrix,
        planning_window={
            "start": now.isoformat(),
            "end": (now + timedelta(hours=24)).isoformat(),
            "horizon_hours": 24,
            "sunrise_anchor": slots[-1],
            "slot_datetimes": slots,
        },
        soc_percent=55.0,
        soc_percent_by_ess={"home": 55.0},
        targets={},
        timestamp=now,
    )
    assert cycle_recorder.finish_cycle(token, mode=0, target_power_kw=0.0)
    return cycle_recorder.read_segment_cycles(cycle_recorder.segment_path_for_day(now.date()))[-1]


def _seen_by(entry: dict, monkeypatch, now: datetime) -> dict:
    seen: dict = {}

    def probe(_entry, _config):
        from optimizer.absent_mode import cockpit_absence

        seen["deadline"], seen["from_input"] = charging_schedule.resolve_charging_deadline(EV, now, now)
        seen["limit"] = ehal_marker_resolve.resolve_get_evcs_limit_soc(EV)
        seen["floor"] = ehal_marker_resolve.resolve_get_evcs_soc_min_immediate(EV)
        seen["absence"] = cockpit_absence()
        raise _Stop

    monkeypatch.setattr(recorder_replay, "_prepare_replay_inputs", probe)
    with pytest.raises(_Stop):
        recorder_replay.replay_recorded_cycle(entry, recorder_root=cycle_recorder.recorder_dir())
    return seen


@pytest.fixture
def now(tmp_path, monkeypatch) -> datetime:
    _cfg_with_battery(tmp_path, monkeypatch)
    return datetime.now().astimezone().replace(microsecond=0)


@pytest.mark.parametrize("bound", [False, True], ids=["unbound", "ready_by_bound"])
def test_a_cycle_with_cockpit_exceptions_replays_with_the_same_values(now, monkeypatch, bound):
    if bound:
        monkeypatch.setattr(charging_schedule, "marker_get_evcs_ready_by_time", lambda _c: "alarm")
        monkeypatch.setattr(
            charging_schedule.ehal_live,
            "fetch_ready_by_time",
            lambda io: served_push_read(KIND_READY_BY_TIME, io)[1],
        )
    deadline = (now + timedelta(hours=3, minutes=17)).replace(second=0)
    until = now + timedelta(days=3)
    store.set_live_overlay({READY: deadline, LIMIT: 60, FLOOR: 60}, absence_until=until)
    entry = _record(now)
    store.set_live_overlay(None)

    seen = _seen_by(entry, monkeypatch, now)

    assert seen == {
        "deadline": deadline,
        "from_input": True,
        "limit": 60.0,
        "floor": 60.0,
        "absence": (until, None),
    }
    assert not store.overlay_installed()


def test_the_replay_gives_the_callers_values_back(now, monkeypatch):
    entry = _record(now)
    store.set_live_overlay({LIMIT: 45})
    assert _seen_by(entry, monkeypatch, now)["limit"] == 90.0
    assert store.cockpit_override(LIMIT) == 45


def test_an_older_recording_replays_without_cockpit_values_and_says_so(now, monkeypatch, caplog):
    entry = _record(now)
    del entry["start_state"]["cockpit_inputs"]
    with caplog.at_level("INFO"):
        seen = _seen_by(entry, monkeypatch, now)
    assert (seen["limit"], seen["floor"], seen["absence"]) == (90.0, None, (None, None))
    assert "recorded without Cockpit inputs" in caplog.text


@pytest.mark.parametrize("damaged", [
    {}, [], {"overrides": {}}, {"overrides": {LIMIT: 400}, "absence_until": None},
    {"overrides": {"ev.e_golf.unknown": 1}, "absence_until": None},
    {"overrides": {READY: "06:30"}, "absence_until": None},
])
def test_a_damaged_record_stops_the_replay(now, damaged):
    entry = _record(now)
    entry["start_state"]["cockpit_inputs"] = damaged
    with pytest.raises(ValueError, match="cockpit_inputs"):
        recorder_replay.replay_recorded_cycle(entry, recorder_root=cycle_recorder.recorder_dir())


def _package(tmp_path, monkeypatch, content: str) -> tuple[dict, str | None]:
    from runtime_store import debug_dump_archive

    runtime = tmp_path / "runtime"
    runtime.mkdir(exist_ok=True)
    (runtime / "optimization_history.jsonl").write_text("{}\n", encoding="utf-8")
    (runtime / store.FILENAME).write_text(content, encoding="utf-8")
    monkeypatch.setattr(debug_dump_archive, "resolve_output_dir", lambda: str(tmp_path / "out"))
    with zipfile.ZipFile(debug_dump_archive.write_debug_dump_zip()) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        name = "runtime/cockpit_inputs.json"
        packed = archive.read(name).decode("utf-8") if name in archive.namelist() else None
    assert (name in manifest["files"]["optional_present"]) == (packed is not None)
    return manifest, packed


@pytest.mark.parametrize("content", ['{"schema_version": 1, "signals": {}}', "{broken"])
def test_the_support_package_contains_the_inputs_file(now, tmp_path, monkeypatch, content):
    assert _package(tmp_path, monkeypatch, content)[1] == content


def _trip(trip_id: str, start_days: float, end_days: float) -> dict:
    current = datetime.now().astimezone()
    return {
        "id": trip_id,
        "label": f"Reise {trip_id}",
        "start": (current + timedelta(days=start_days)).isoformat(),
        "end": (current + timedelta(days=end_days)).isoformat(),
    }


def test_the_support_package_leaves_planned_trips_out(now, tmp_path, monkeypatch):
    running = _trip("running", -1, 1)
    state = {"schema_version": 2, "signals": {}, "trips": [running, _trip("planned", 5, 9)]}
    content = json.dumps(state)
    manifest, packed = _package(tmp_path, monkeypatch, content)
    assert json.loads(packed) == {**state, "trips": [running]}
    assert manifest["cockpit_inputs"] == {"planned_trips_left_out": 1}
    assert (tmp_path / "runtime" / store.FILENAME).read_text(encoding="utf-8") == content


def test_a_trip_without_a_readable_start_is_left_out(now, tmp_path, monkeypatch):
    broken = {**_trip("broken", 5, 9), "start": "demnächst"}
    content = json.dumps({"schema_version": 2, "signals": {}, "trips": [broken, "x"]})
    manifest, packed = _package(tmp_path, monkeypatch, content)
    assert json.loads(packed)["trips"] == []
    assert manifest["cockpit_inputs"] == {"planned_trips_left_out": 2}


def test_an_unreadable_file_with_trips_is_left_out(now, tmp_path, monkeypatch):
    content = json.dumps({"schema_version": 2, "signals": {}, "trips": [_trip("planned", 5, 9)]})
    manifest, packed = _package(tmp_path, monkeypatch, content[:-3])
    assert packed is None
    assert manifest["cockpit_inputs"] == {"left_out": "unreadable"}


def test_the_inputs_file_does_not_change_the_config_snapshot(now, tmp_path):
    before = cycle_recorder.compute_config_hash()
    (tmp_path / "runtime").mkdir(exist_ok=True)
    (tmp_path / "runtime" / store.FILENAME).write_text("{}", encoding="utf-8")
    assert cycle_recorder.compute_config_hash() == before
