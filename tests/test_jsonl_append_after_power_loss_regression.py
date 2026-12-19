"""Regression: the first entry after a power loss was lost.

Found 2026-12-19 on the lab Raspberry Pi 5: the power cut left 396 NUL bytes without a line
end at the end of ``optimization_history.jsonl``. The next cycle was appended to that same
line, so its valid entry could not be read. ``cycle_stats.jsonl`` had the same damage.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import config
from runtime_store import capacity_peak_store, cycle_duration_stats, cycle_timing
from runtime_store import optimization_history as oh
from runtime_store import savings_ledger_store

# What a power cut leaves behind: allocated but never written, or cut off in the middle.
TORN_TAILS = [b"\0" * 396, b'{"schema_version": 1, "written_at": "2026-12-19T1']
TICK = datetime(2026, 12, 19, 16, 0)


def _entry(instant: datetime, soc: float) -> dict:
    return {
        "schema_version": 1,
        "written_at": instant.replace(tzinfo=None).isoformat(timespec="seconds"),
        "written_at_utc": instant.isoformat(timespec="seconds"),
        "soc_percent": soc,
        "mode": 0,
    }


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    active = tmp_path / oh.HISTORY_FILENAME
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(
        capacity_peak_store, "host_aware", lambda moment: moment.replace(tzinfo=timezone.utc)
    )
    monkeypatch.setattr(oh, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(oh, "HISTORY_FILE", str(active))
    oh._clear_jsonl_history_cache()
    yield active
    oh._clear_jsonl_history_cache()


def _socs_in_window() -> list[float]:
    now = datetime.now(timezone.utc)
    entries = oh.load_replay_entries_between(now - timedelta(days=2), now + timedelta(days=1))
    return [entry["soc_percent"] for entry in entries]


@pytest.mark.parametrize("tail", TORN_TAILS, ids=["nul", "cut_off"])
def test_first_cycle_after_a_power_loss_is_kept(history: Path, tail: bytes) -> None:
    before = datetime.now(timezone.utc) - timedelta(hours=1)
    history.write_bytes(json.dumps(_entry(before, 40.0)).encode() + b"\n" + tail)
    assert _socs_in_window() == [40.0]

    oh.append_production_run({"soc_percent": 41.0, "mode": 0})
    oh.append_production_run({"soc_percent": 42.0, "mode": 0})

    assert _socs_in_window() == [40.0, 41.0, 42.0]
    assert [oh.logged_soc_percent(row) for row in oh.recent_history_rows()] == [40.0, 41.0, 42.0]


def test_entry_already_glued_to_nul_bytes_is_read(history: Path) -> None:
    moment = datetime.now(timezone.utc) - timedelta(hours=1)
    history.write_bytes(b"\0" * 396 + json.dumps(_entry(moment, 41.0)).encode() + b"\n")

    assert _socs_in_window() == [41.0]
    assert [oh.logged_soc_percent(row) for row in oh.recent_history_rows()] == [41.0]


def test_lost_entry_is_reported(history: Path, caplog: pytest.LogCaptureFixture) -> None:
    history.write_bytes(b"\0" * 396 + b"\n")

    with caplog.at_level(logging.WARNING):
        assert _socs_in_window() == []

    assert "Zeile 1" in caplog.text


@pytest.mark.parametrize("tail", TORN_TAILS, ids=["nul", "cut_off"])
def test_cycle_stats_after_a_power_loss(tmp_path: Path, tail: bytes) -> None:
    path = tmp_path / "cycle_stats.jsonl"
    path.write_bytes(tail)

    cycle_duration_stats.append_record({"tick": TICK.isoformat()}, path=path)

    assert [row["tick"] for row in cycle_duration_stats.load_records(path)] == [TICK.isoformat()]


def test_cycle_stats_line_already_glued_to_nul_bytes(tmp_path: Path) -> None:
    path = tmp_path / "cycle_stats.jsonl"
    path.write_bytes(b"\0" * 396 + json.dumps({"tick": TICK.isoformat()}).encode() + b"\n")

    assert [row["tick"] for row in cycle_duration_stats.load_records(path)] == [TICK.isoformat()]


@pytest.mark.parametrize("tail", TORN_TAILS, ids=["nul", "cut_off"])
def test_other_logs_start_a_new_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tail: bytes
) -> None:
    ledger, slots, timing = (tmp_path / name for name in ("l.jsonl", "s.jsonl", "t.jsonl"))
    for path in (ledger, slots, timing):
        path.write_bytes(tail)
    monkeypatch.setattr(cycle_timing, "jsonl_path", lambda: timing)

    savings_ledger_store.append_row({"day_start": "x"}, str(ledger))
    savings_ledger_store.append_day_slots({"day_start": "x"}, str(slots))
    cycle_timing.CycleTimer._append_jsonl(None, {"day_start": "x"})

    for path in (ledger, slots, timing):
        assert path.read_bytes() == tail + b'\n{"day_start": "x"}\n'


def test_intact_log_gets_no_empty_line(tmp_path: Path) -> None:
    path = tmp_path / "l.jsonl"
    for day in ("a", "b"):
        savings_ledger_store.append_row({"day_start": day}, str(path))

    assert path.read_bytes() == b'{"day_start": "a"}\n{"day_start": "b"}\n'
