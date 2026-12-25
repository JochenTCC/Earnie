"""Fewer SD-card writes and less RAM (review December 2026, W1 to W8, R2)."""
from __future__ import annotations

import gzip
import json
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from runtime_store import (
    ehal_push_inbox,
    idle_drain_learner,
    live_optimization_debug,
    loxone_callback_status,
    memory_trim,
    version_track,
)
from runtime_store import power_interval_sampler as sampler
from runtime_store.daemon_heartbeat import STALE_AFTER_SEC
from runtime_store.deferred_state import DEFERRED_SAVE_SEC, DeferredState
from runtime_store.signal_thread import HEARTBEAT_INTERVAL_SEC

ROOT = Path(__file__).resolve().parents[1]
_POWER = {"pv": 2.0, "grid": -0.5, "battery": 0.5, "house": 1.0}


class _File:
    """Counts the writes of a state file; the clock only moves when told."""

    def __init__(self) -> None:
        self.at = 1000.0
        self.writes = 0
        self.state = DeferredState(read=self._read, write=self._write, clock=lambda: self.at)

    def _read(self, path: str) -> dict:
        target = Path(path)
        return json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}

    def _write(self, path: str, data: dict) -> None:
        self.writes += 1
        Path(path).write_text(json.dumps(data), encoding="utf-8")


def test_w1_heartbeat_once_a_minute_and_never_stale():
    assert HEARTBEAT_INTERVAL_SEC == 60.0
    assert HEARTBEAT_INTERVAL_SEC * 2 < STALE_AFTER_SEC


def test_w2_state_waits_for_the_next_write(tmp_path):
    file, path = _File(), str(tmp_path / "state.json")
    file.state.save(path, {"n": 0}, now=False)
    assert file.writes == 1  # the first one: a new file
    for n in range(1, 10):
        file.at += 30.0
        file.state.save(path, {"n": n}, now=False)
    assert file.writes == 1 and file.state.load(path) == {"n": 9}
    file.at += DEFERRED_SAVE_SEC
    file.state.save(path, {"n": 10}, now=False)
    assert file.writes == 2 and json.loads(Path(path).read_text(encoding="utf-8")) == {"n": 10}
    file.state.save(path, {"n": 11}, now=True)
    assert file.writes == 3


def test_w2_a_file_changed_by_someone_else_wins(tmp_path):
    file, path = _File(), str(tmp_path / "state.json")
    file.state.save(path, {"n": 1}, now=True)
    file.state.save(path, {"n": 2}, now=False)
    Path(path).write_text('{"n": 777}', encoding="utf-8")
    assert file.state.load(path) == {"n": 777}
    Path(path).unlink()
    assert file.state.load(path) == {}


def test_w2_the_caller_cannot_change_the_state_in_memory(tmp_path):
    file, path = _File(), str(tmp_path / "state.json")
    file.state.save(path, {"samples": [1]}, now=True)
    file.state.load(path)["samples"].append(2)
    assert file.state.load(path) == {"samples": [1]}


@pytest.fixture
def sampler_writes(monkeypatch):
    writes: list[str] = []
    real = sampler._write_state

    def counted(path, data):
        writes.append(path)
        real(path, data)

    monkeypatch.setattr(sampler, "_STATE", DeferredState(read=sampler._read_state, write=counted))
    return writes


def test_w2_sampler_writes_a_slot_a_few_times_not_every_tick(tmp_path, sampler_writes):
    path = str(tmp_path / "sampler.json")
    start = datetime(2026, 1, 15, 12, 0)

    def tick(at: datetime) -> bool:
        return sampler.tick(
            now=at,
            state_path=path,
            read_plant=lambda: dict(_POWER),
            read_soc=lambda: 50.0,
            read_flex_chart=dict,
            read_energy=lambda: {"grid": {"total": 100.0}},
            read_soc_by_id=dict,
        )

    assert all(tick(start + timedelta(seconds=30 * n)) for n in range(30))
    assert len(sampler_writes) == 1
    assert sampler.latest_sample(state_path=path)["ts"] == "2026-01-15T12:14:30"

    closed = sampler.finalize_closed_interval(
        start, state_path=path, read_energy=lambda: None, now=start + timedelta(minutes=15)
    )
    assert closed["sample_count"] == 30
    assert len(sampler_writes) == 2  # the closed slot is on disk at once
    assert json.loads(Path(path).read_text(encoding="utf-8"))["samples"] == []

    assert tick(start + timedelta(minutes=15, seconds=10))
    assert len(sampler_writes) == 3  # so are the counters the new slot starts with


def test_w2_idle_drain_writes_only_what_it_learned(tmp_path, monkeypatch):
    writes: list[dict] = []
    real = idle_drain_learner._write_state

    def counted(path, state):
        writes.append(state)
        real(path, state)

    monkeypatch.setattr(
        idle_drain_learner, "_STATE", DeferredState(read=idle_drain_learner._read_state, write=counted)
    )
    start = datetime(2026, 1, 15, 1, 0)

    def observe(minute: float, soc: float):
        return idle_drain_learner.observe_sample(
            {"ts": (start + timedelta(minutes=minute)).isoformat(), "soc_percent": soc, "battery_kw": 0.0},
            battery_id="b", capacity_kwh=10.0, hold_power_kw=0.1, floor_soc_pct=10.0,
            state_path=str(tmp_path / "idle.json"),
        )

    for minute in range(10):
        observe(minute, 60.0)
    assert len(writes) == 1
    observe(10, 59.0)
    for minute in range(11, 70):
        observe(minute, 59.0)
    assert len(writes) == 2
    assert observe(70, 58.0) is not None
    assert len(writes) == 3 and len(writes[-1]["episodes"]) == 1


def test_w3_push_inbox_is_written_every_ten_seconds():
    from runtime_store.push_signal_state import DEFAULT_REPEAT_S

    assert ehal_push_inbox.INBOX_FLUSH_INTERVAL_S == 10.0
    # A repeated value read from the file never looks missing (limit: 3 repeats).
    assert ehal_push_inbox.INBOX_FLUSH_INTERVAL_S + DEFAULT_REPEAT_S < 3 * DEFAULT_REPEAT_S


def test_w3_callback_status_once_a_minute_and_at_once_when_it_says_something_new(monkeypatch, tmp_path):
    path = tmp_path / "callback.json"
    monkeypatch.setattr(loxone_callback_status, "_callback_path", lambda: str(path))
    writes: list[dict] = []
    real = loxone_callback_status._write
    monkeypatch.setattr(
        loxone_callback_status, "_write", lambda target, payload: (writes.append(payload), real(target, payload))
    )
    clock = [100.0]
    monkeypatch.setattr(loxone_callback_status.time, "monotonic", lambda: clock[0])
    record = loxone_callback_status.record_loxone_callback
    for _ in range(5):
        record("10.0.0.1")
        clock[0] += 5.0
    assert len(writes) == 1
    record("10.0.0.1", status_json=True)  # first proof that the hub polls
    assert len(writes) == 2
    record("10.0.0.1", status_json=True)
    newest = loxone_callback_status.load_loxone_callback_status()
    assert len(writes) == 2 and newest["status_json_ts"] >= writes[-1]["status_json_ts"]
    record("10.0.0.2")
    assert len(writes) == 3
    clock[0] += 61.0
    record("10.0.0.2")
    assert len(writes) == 4


def test_w5_daily_is_the_default_and_loses_no_hour(monkeypatch, tmp_path):
    from data import cons_data_store as store

    monkeypatch.setattr(store.config, "get_scenario_explorer_conf", dict)
    assert store.get_write_mode() == "daily"
    for name in ("example", "minimal"):
        pack = json.loads((ROOT / f"share/config/config.{name}.json").read_text(encoding="utf-8"))
        assert '"cons_data_write_mode": "daily"' in json.dumps(pack)

    monkeypatch.setattr(store, "PENDING_STATE_FILE", str(tmp_path / "pending.json"))
    written: list[list] = []
    monkeypatch.setattr(store, "append_measured_hours", written.append)
    start = datetime(2026, 1, 15)
    for slot in range(96 + 4):
        store.record_and_maybe_flush(
            total_kw=1.0, pv_kwh_interval=0.0, sample_time=start + timedelta(minutes=15 * slot)
        )
    assert [len(rows) for rows in written] == [24]


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    monkeypatch.setattr(live_optimization_debug, "runtime_path", lambda name: str(tmp_path / name))
    return tmp_path


def test_w6_snapshot_is_compressed_and_the_old_file_is_read_until_then(runtime):
    plain = runtime / "live_optimization_debug.json"
    packed = runtime / "live_optimization_debug.json.gz"
    plain.write_text(json.dumps({"simulation_rows": [1]}), encoding="utf-8")
    assert live_optimization_debug.load_debug_snapshot()["simulation_rows"] == [1]
    rows = [{"hour": n, "k_act": 0.25, "expected_p_act": 0.4} for n in range(500)]
    live_optimization_debug.save_debug_snapshot({"simulation_rows": rows})
    assert not plain.exists()
    assert packed.stat().st_size < 0.1 * len(json.dumps(rows, indent=2))
    assert live_optimization_debug.load_debug_snapshot()["simulation_rows"] == rows


@pytest.mark.parametrize(
    "content",
    [b"", b"no gzip", gzip.compress(b'{"a": 1}' * 50, mtime=0)[:-20]],
    ids=["empty", "no gzip", "cut"],
)
def test_w6_a_broken_snapshot_is_no_snapshot(runtime, caplog, content):
    (runtime / "live_optimization_debug.json.gz").write_bytes(content)
    assert live_optimization_debug.load_debug_snapshot() is None
    assert "fehlgeschlagen" in caplog.text


def test_w6_the_support_package_keeps_the_plain_file(tmp_path):
    from runtime_store.debug_dump_archive import _copy_runtime_file_if_present

    (tmp_path / "live_optimization_debug.json.gz").write_bytes(gzip.compress(b'{"a": 1}'))
    with zipfile.ZipFile(tmp_path / "dump.zip", "w") as archive:
        name = _copy_runtime_file_if_present(
            archive, "live_optimization_debug.json", runtime_base=str(tmp_path)
        )
        assert name == "runtime/live_optimization_debug.json"
        assert archive.read(name) == b'{"a": 1}'


def test_w7_the_version_file_is_written_only_when_it_changes(monkeypatch, tmp_path):
    path = tmp_path / "last_run_version"
    monkeypatch.setattr(version_track, "last_run_version_path", lambda: str(path))
    writes: list[str] = []
    real = version_track._write_stored
    monkeypatch.setattr(version_track, "_write_stored", lambda v: (writes.append(v), real(v)))
    for version in ("2.8.0", "2.8.0", "2.9.0"):
        version_track.check_and_record_version(version)
    assert writes == ["2.8.0", "2.9.0"]


@pytest.mark.parametrize("name", ["loxberry_productive", "proxmox_productive", "earnie-box"])
def test_w8_docker_logs_are_limited(name):
    compose = yaml.safe_load((ROOT / f"docker/compose/{name}.yml").read_text(encoding="utf-8"))
    for service in compose["services"].values():
        assert service["logging"]["options"]["max-size"]


def test_r2_freed_memory_goes_back_after_each_cycle(monkeypatch):
    import main

    assert main.release_free_memory is memory_trim.release_free_memory
    monkeypatch.setattr(memory_trim.sys, "platform", "win32")
    assert memory_trim.release_free_memory() is False
    monkeypatch.setattr(memory_trim.sys, "platform", "linux")
    monkeypatch.setattr(memory_trim.ctypes, "CDLL", lambda _name: object())
    assert memory_trim.release_free_memory() is False
    called: list[int] = []

    class Glibc:
        malloc_trim = staticmethod(called.append)

    monkeypatch.setattr(memory_trim.ctypes, "CDLL", lambda _name: Glibc)
    assert memory_trim.release_free_memory() is True and called == [0]
