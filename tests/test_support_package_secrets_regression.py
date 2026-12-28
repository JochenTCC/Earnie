"""Regression tests: a support package holds no credentials (found in the December 2026 review)."""
from __future__ import annotations

import json
import zipfile
from datetime import datetime

import pytest

from runtime_store import cycle_recorder, debug_dump_archive, debug_dump_inputs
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


def test_new_snapshot_holds_no_secret(recorder):
    cycle_recorder._ensure_config_snapshot("abc")
    (path,) = (recorder / "configs").iterdir()
    assert path.name == "abc.json"
    files = load_config_snapshot(recorder, "abc")["files"]
    assert _without_secrets(json.dumps(files))
    openems = json.loads(files["inputs/config.json"])["ehal"]["openems"]
    assert openems["base_url"] == "http://<entfernt>@10.0.0.5:8084/rest", "host stays readable"
    assert files["inputs/cons_data.csv"].startswith("timestamp;total_kw\n")


def test_snapshot_written_before_the_fix_is_cleaned_in_the_package(recorder, tmp_path):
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
    manifest: dict = {}
    with zipfile.ZipFile(target, "w") as archive:
        debug_dump_archive._write_recorder_to_zip(archive, manifest, runtime_base=str(tmp_path))
    out = debug_dump_archive.extract_dump_to_dir(target, tmp_path / "out")
    texts = [p.read_bytes().decode("utf-8", "replace") for p in out.rglob("*.json")]
    assert texts and all(_without_secrets(text) for text in texts)
    snapshot = load_config_snapshot(out / "recorder", "old")
    assert json.loads(snapshot["files"]["inputs/config.json"])["site"] == "Häuschen"
    assert not (out / "recorder" / "configs" / "cut.json").exists(), "cannot be checked: left out"
    assert manifest["recorder"]["configs_pack"]["unreadable_snapshot_count"] == 1


def test_config_files_of_the_package_hold_no_user_name(recorder, tmp_path):
    target = tmp_path / "dump.zip"
    with zipfile.ZipFile(target, "w") as archive:
        debug_dump_inputs.write_inputs_to_zip(archive)
    with zipfile.ZipFile(target) as archive:
        assert _without_secrets(archive.read("inputs/config.json").decode("utf-8"))


def test_file_without_a_secret_keeps_its_text():
    from runtime_store.secret_redaction import redact_file_text

    text = '{"url": "http://10.0.0.5:8084/a@b",\n   "x": 1}'
    assert redact_file_text("inputs/x.json", text) == text
    assert "geheim" not in redact_file_text("inputs/x.json", '{"password": "geheim"')
