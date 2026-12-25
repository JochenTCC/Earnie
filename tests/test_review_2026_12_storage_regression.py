"""Regression tests for the storage findings of the December 2026 review (STORE-2, 3, 5, 6, 8, 9, 11, EVSIM-6, 10)."""
from __future__ import annotations

import gc
import gzip
import hashlib
import json
import os
import weakref
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from runtime_store import cycle_recorder, debug_dump_archive, debug_dump_inputs
from runtime_store import recorder_config_pack as rcp
from runtime_store.recorder_replay_env import load_config_snapshot

SECRETS = ("sentinel-pw", "sentinel-user", "sentinel-url")
CONFIG = {
    "ehal": {
        "openems": {
            "base_url": "http://sentinel-user:sentinel-url@10.0.0.5:8084/rest",
            "username": "sentinel-user",
            "password": "sentinel-pw",
        }
    },
    "site": "Häuschen",
}


@pytest.fixture
def recorder(tmp_path, monkeypatch):
    root = tmp_path / "recorder"
    config = tmp_path / "config.json"
    config.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    csv = tmp_path / "cons_data.csv"
    csv.write_text("timestamp;total_kw\n2026-01-01 00:00:00;0.4\n", encoding="utf-8")
    files = [(str(config), "inputs/config.json"), (str(csv), "inputs/cons_data.csv")]
    monkeypatch.setattr(cycle_recorder, "recorder_dir", lambda: root)
    monkeypatch.setattr(debug_dump_inputs, "iter_input_files", lambda: files)
    return root


def _without_secrets(text: str) -> bool:
    return not any(secret in text for secret in SECRETS)


# --- STORE-2: secrets in the recorder's config snapshots ---


def test_store2_new_snapshot_is_compressed_and_holds_no_secret(recorder):
    cycle_recorder._ensure_config_snapshot("abc")
    (path,) = (recorder / "configs").iterdir()
    assert path.name == "abc.json.gz"
    files = load_config_snapshot(recorder, "abc")["files"]
    assert _without_secrets(json.dumps(files))
    openems = json.loads(files["inputs/config.json"])["ehal"]["openems"]
    assert openems["base_url"] == "http://<entfernt>@10.0.0.5:8084/rest", "host stays readable"
    assert files["inputs/cons_data.csv"].startswith("timestamp;total_kw\n")


def test_store2_snapshot_written_before_the_fix_is_cleaned_in_the_package(recorder, tmp_path):
    configs = recorder / "configs"
    configs.mkdir(parents=True)
    old = {"schema": 1, "files": {"inputs/config.json": json.dumps(CONFIG, ensure_ascii=False)}}
    (configs / "old.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    (configs / "cut.json").write_text(json.dumps(old, ensure_ascii=False)[:-9], encoding="utf-8")
    day = datetime.now()
    for name in ("old", "cut"):
        entry = {"timestamp": day.isoformat(timespec="seconds"), "config_hash": name}
        cycle_recorder._append_cycle_line(entry, day=day.date())

    target = tmp_path / "dump.zip"
    with zipfile.ZipFile(target, "w") as archive:
        debug_dump_archive._write_recorder_to_zip(archive, {}, runtime_base=str(tmp_path))
    out = debug_dump_archive.extract_dump_to_dir(target, tmp_path / "out")
    texts = [p.read_bytes().decode("utf-8", "replace") for p in out.rglob("*.json")]
    assert texts and all(_without_secrets(text) for text in texts)
    snapshot = load_config_snapshot(out / "recorder", "old")
    assert json.loads(snapshot["files"]["inputs/config.json"])["site"] == "Häuschen"
    assert not (out / "recorder" / "configs" / "cut.json").exists(), "cannot be checked: left out"


def test_store2_file_without_a_secret_keeps_its_text():
    from runtime_store.secret_redaction import redact_file_text

    text = '{"url": "http://10.0.0.5:8084/a@b",\n   "x": 1}'
    assert redact_file_text("inputs/x.json", text) == text
    assert "geheim" not in redact_file_text("inputs/x.json", '{"password": "geheim"')


def test_store2_old_snapshot_still_counts_as_the_one_in_use(recorder):
    configs = recorder / "configs"
    configs.mkdir(parents=True)
    (configs / "abc.json").write_text("{}", encoding="utf-8")
    cycle_recorder._ensure_config_snapshot("abc")
    assert [p.name for p in configs.iterdir()] == ["abc.json"]


# --- STORE-5: failed cycles keep nothing in memory ---


def test_store5_a_cycle_that_never_finishes_is_released(recorder, monkeypatch):
    monkeypatch.setattr(cycle_recorder, "is_recorder_enabled", lambda: True)
    monkeypatch.setattr(cycle_recorder, "_collect_start_state", lambda **_kw: {})
    refs = []
    for _ in range(5):
        token = cycle_recorder.begin_cycle(
            optimization_matrix=[{"hour": 0}], planning_window={"start": "2026-01-01"}
        )
        refs.append(weakref.ref(token))
    del token
    gc.collect()
    assert [ref() for ref in refs] == [None] * 5


# --- STORE-6: a power cut while a cycle was appended ---


def _member(index: int) -> bytes:
    filler = hashlib.shake_256(bytes([index])).hexdigest(2000)
    return gzip.compress((json.dumps({"n": index, "x": filler}) + "\n").encode("utf-8"))


@pytest.mark.parametrize("cut", [4, 15, 200, -4])
def test_store6_a_torn_entry_costs_only_itself(tmp_path, cut):
    path = tmp_path / "cycles_2026-12-01.jsonl.gz"
    path.write_bytes(_member(0) + _member(1)[:cut] + _member(2) + _member(3))
    entries, damaged = cycle_recorder.read_segment(path)
    assert [entry["n"] for entry in entries] == [0, 2, 3]
    assert damaged == 1
    xz, length = rcp.compress_segment_xz(path)
    assert xz and length == sum(len(gzip.decompress(_member(i))) for i in (0, 2, 3))


def test_store6_the_other_days_stay_in_the_package(recorder):
    recorder.mkdir()
    day = datetime.now().date()
    path = cycle_recorder.segment_path_for_day(day)
    entry = {"timestamp": f"{day}T10:00:00", "config_hash": "x"}
    path.write_bytes(gzip.compress((json.dumps(entry) + "\n").encode()) + _member(1)[:200])
    payload = cycle_recorder.collect_recorder_dump_payload(recorder_root=recorder)
    assert payload["manifest"]["cycle_count"] == 1
    assert payload["manifest"]["damaged_parts"] == 1


# --- STORE-3, 8, EVSIM-6: state files survive a crash while they are written ---


def _writers(tmp_path: Path, monkeypatch):
    import optimizer
    from data import cons_data_store, profile_manager
    from runtime_store import capacity_peak_store, heat_pump_run_store
    from settings import system_settings

    monkeypatch.setattr(optimizer, "CONSUMER_STATE_FILE", str(tmp_path / "state.json"))
    frame = pd.DataFrame({"Month": [1], "Consumption": [0.4]})
    return {
        "state.json": lambda: optimizer._save_consumer_state({"delivered": {"car": 5.0}}),
        "peak.json": lambda: capacity_peak_store._save(str(tmp_path / "peak.json"), {}),
        "hp.json": lambda: heat_pump_run_store._save({}, str(tmp_path / "hp.json")),
        "profile.csv": lambda: profile_manager._write_profile_csv(frame, str(tmp_path / "profile.csv")),
        "meta.json": lambda: cons_data_store._write_json_atomic(str(tmp_path / "meta.json"), {}),
        "local.json": lambda: system_settings.write_silent_mode_to_local_settings(
            str(tmp_path / "local.json"), True
        ),
    }


@pytest.mark.parametrize(
    "name", ["state.json", "peak.json", "hp.json", "profile.csv", "meta.json", "local.json"]
)
def test_store3_state_reaches_the_disk_before_it_replaces_the_old_file(tmp_path, monkeypatch, name):
    write = _writers(tmp_path, monkeypatch)[name]
    order: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (order.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (order.append("replace"), real_replace(a, b))[1])
    write()
    assert order[:2] == ["fsync", "replace"]

    before = (tmp_path / name).read_bytes()

    def power_cut(_fd):
        raise OSError("power cut")

    monkeypatch.setattr(os, "fsync", power_cut)
    with pytest.raises(OSError, match="power cut"):
        write()
    assert (tmp_path / name).read_bytes() == before


def test_evsim6_a_damaged_consumer_state_is_named(tmp_path, monkeypatch, caplog):
    import optimizer

    state = tmp_path / "state.json"
    state.write_text('{"delivered": {"car": 5', encoding="utf-8")
    monkeypatch.setattr(optimizer, "CONSUMER_STATE_FILE", str(state))
    assert optimizer._load_consumer_state()["delivered"] == {}
    assert "state.json" in caplog.text and "geht verloren" in caplog.text
    caplog.clear()
    monkeypatch.setattr("runtime_store.persist_paths.consumer_state_file", lambda: str(state))
    from optimizer import charging_resolve

    assert charging_resolve._load_plug_cycle_fulfilled_flags() == {}
    assert "nicht lesbar" in caplog.text


def test_evsim10_a_damaged_reserve_file_does_not_stop_the_cycles(tmp_path, monkeypatch, caplog):
    from runtime_store import powerstation_reserves as reserves

    path = tmp_path / "powerstation_reserves.json"
    path.write_text('{"ps": {"state": "sta', encoding="utf-8")
    monkeypatch.setattr(reserves, "_path", lambda: str(path))
    assert reserves.load_reserve_states() == {}
    (kept,) = tmp_path.glob("powerstation_reserves.json.broken-*")
    assert "beschädigt" in caplog.text and kept.name in caplog.text
    reserves.save_reserve_states({"ps": {"state": "standby"}})
    assert reserves.load_reserve_states() == {"ps": {"state": "standby"}}


# --- STORE-11: bytes that are no UTF-8 ---


def test_store11_unreadable_bytes_do_not_stop_the_recording(tmp_path, monkeypatch):
    from data import cons_data_store

    pending = tmp_path / "pending.json"
    pending.write_bytes(b"\xff\xfe\x00")
    monkeypatch.setattr(cons_data_store, "PENDING_STATE_FILE", str(pending))
    cons_data_store.record_live_sample(total_kw=0.4, pv_kwh_interval=0.0)
    assert len(json.loads(pending.read_text(encoding="utf-8"))["samples"]) == 1
    assert len(list(tmp_path.glob("pending.json.unreadable-*"))) == 1
    (tmp_path / "cons.meta.json").write_bytes(b"\xff\xfe\x00")
    assert cons_data_store.load_cons_data_meta(str(tmp_path / "cons.csv")) is None


# --- STORE-9: the scenario explorer around the end of a month ---


@pytest.mark.parametrize(
    ("newest_day", "end"),
    [
        ("2026-10-30", "2026-09-30"),
        ("2026-10-31", "2026-09-30"),
        ("2026-11-01", "2026-09-30"),
        ("2026-11-02", "2026-10-31"),
    ],
)
def test_store9_the_month_counts_once_the_plan_can_look_past_it(monkeypatch, newest_day, end):
    from data import data_loader

    bounds = (pd.Timestamp("2025-01-01").date(), pd.Timestamp(newest_day).date())
    monkeypatch.setattr("data.cons_data_season_mirror.is_season_mirror_enabled", lambda: False)
    monkeypatch.setattr("data.profile_manager.get_cons_data_date_bounds", lambda: bounds)
    assert data_loader.resolve_simulation_window()[1] == pd.Timestamp(end)


def test_store9_the_mirrored_window_does_not_take_the_running_day():
    from data.cons_data_season_mirror import wall_clock_simulation_window

    assert wall_clock_simulation_window(now=pd.Timestamp("2026-10-31 10:00"))[1] == pd.Timestamp("2026-09-30")
    assert wall_clock_simulation_window(now=pd.Timestamp("2026-11-01 00:30"))[1] == pd.Timestamp("2026-10-31")
