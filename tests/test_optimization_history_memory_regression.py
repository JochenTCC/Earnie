"""Regression: the whole optimization history was parsed and kept in memory.

Found 2026-12-18 in the RAM study for the Earnie box: the daemon and the UI each held every
line of ``optimization_history.jsonl`` and its 12 monthly archives (about 100 MB per month of
history and process, over 1 GB after a year), and read everything again after each cycle.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import config
from runtime_store import capacity_peak_store
from runtime_store import optimization_history as oh

START = datetime(2026, 11, 1, tzinfo=timezone.utc)
DAYS = 40
PER_DAY = 96


def _line(instant: datetime, soc: float) -> str:
    entry = {
        "schema_version": 1,
        "written_at": instant.replace(tzinfo=None).isoformat(timespec="seconds"),
        "written_at_utc": instant.isoformat(timespec="seconds"),
        "soc_percent": soc,
        "reported_soc_percent": soc,
        "mode": 0,
    }
    return json.dumps(entry) + "\n"


def _moment(number: int) -> datetime:
    return START + timedelta(minutes=15 * number)


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """40 days: November in an archive, December in the active file."""
    active = tmp_path / oh.HISTORY_FILENAME
    archive = tmp_path / f"{oh.HISTORY_FILENAME}.2026-12-01_00-00-05"
    lines = [_line(_moment(i), float(i % 100)) for i in range(DAYS * PER_DAY)]
    archive.write_text("".join(lines[: 30 * PER_DAY]), encoding="utf-8", newline="\n")
    active.write_text("".join(lines[30 * PER_DAY :]), encoding="utf-8", newline="\n")
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(
        capacity_peak_store, "host_aware", lambda moment: moment.replace(tzinfo=timezone.utc)
    )
    monkeypatch.setattr(oh, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(oh, "HISTORY_FILE", str(active))
    oh._clear_jsonl_history_cache()
    yield active
    oh._clear_jsonl_history_cache()


@pytest.fixture
def parsed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts the history lines turned into rows."""
    calls = [0]
    original = oh._row_from_json_entry

    def _count(entry):
        calls[0] += 1
        return original(entry)

    monkeypatch.setattr(oh, "_row_from_json_entry", _count)
    return calls


def test_window_read_parses_only_the_window(history, parsed) -> None:
    start = _moment(35 * PER_DAY)
    entries = oh.load_replay_entries_between(start, start + timedelta(hours=6))

    assert [entry["soc_percent"] for entry in entries] == [
        float(i % 100) for i in range(35 * PER_DAY, 35 * PER_DAY + 24)
    ]
    assert parsed[0] == 24


def test_window_across_archive_and_active_file(history) -> None:
    edge = _moment(30 * PER_DAY)
    entries = oh.load_replay_entries_between(edge - timedelta(hours=1), edge + timedelta(hours=1))
    assert [entry["soc_percent"] for entry in entries] == [
        float(i % 100) for i in range(30 * PER_DAY - 4, 30 * PER_DAY + 4)
    ]


def test_earliest_entry_is_found_without_parsing_the_history(history, parsed) -> None:
    assert oh.earliest_replay_completed_at() == START
    assert parsed[0] == 0


def test_daemon_soc_check_reads_only_the_end_of_the_log(history, parsed) -> None:
    from live_cycle import inputs

    prev_soc, rows = inputs._load_soc_history()

    last = DAYS * PER_DAY - 1
    assert prev_soc == float(last % 100)
    assert rows[-1]["_raw"]["reported_soc_percent"] == float(last % 100)
    assert 8 <= len(rows) == parsed[0] <= 32


def test_daemon_soc_check_right_after_the_monthly_rotation(history) -> None:
    from live_cycle import inputs

    history.write_text(_line(_moment(30 * PER_DAY), 77.0), encoding="utf-8", newline="\n")
    prev_soc, rows = inputs._load_soc_history()
    assert prev_soc == 77.0
    assert len(rows) >= 8
    assert rows[-2]["soc_percent"] == float((30 * PER_DAY - 1) % 100)


def test_rows_kept_in_memory_are_bounded(history) -> None:
    oh.load_replay_entries_between(START, _moment(DAYS * PER_DAY))
    assert len(oh._ROW_CACHE) <= oh.ROW_CACHE_MAX
    assert oh.ROW_CACHE_MAX < 7 * PER_DAY


def test_new_cycle_is_seen_without_reading_old_lines_again(history, parsed) -> None:
    now = _moment(DAYS * PER_DAY)
    window = (now - timedelta(hours=2), now + timedelta(hours=1))
    assert len(oh.load_replay_entries_between(*window)) == 8
    with open(history, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(_line(now, 12.0))
    parsed[0] = 0

    entries = oh.load_replay_entries_between(*window)

    assert len(entries) == 9
    assert entries[-1]["soc_percent"] == 12.0
    assert parsed[0] == 1


def test_rewritten_file_is_not_answered_from_the_row_cache(history) -> None:
    start = _moment(30 * PER_DAY)
    window = (start, start + timedelta(minutes=15))
    assert oh.load_replay_entries_between(*window)[0]["soc_percent"] == 80.0
    text = history.read_text(encoding="utf-8")
    first, rest = text.split("\n", 1)
    history.write_text(first.replace("80.0", "81.0") + "\n" + rest + _line(_moment(DAYS * PER_DAY), 1.0), encoding="utf-8", newline="\n")
    assert oh.earliest_replay_completed_at() == START  # another reader notices the change first
    assert oh.load_replay_entries_between(*window)[0]["soc_percent"] == 81.0


def test_half_written_last_line_is_picked_up_once_complete(history) -> None:
    now = _moment(DAYS * PER_DAY)
    window = (now, now + timedelta(hours=1))
    line = _line(now, 33.0)
    with open(history, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line[:60])
    assert oh.load_replay_entries_between(*window) == []
    with open(history, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line[60:])
    assert [entry["soc_percent"] for entry in oh.load_replay_entries_between(*window)] == [33.0]


def test_rotation_keeps_all_entries(history) -> None:
    window = (START, _moment(DAYS * PER_DAY))
    assert len(oh.load_replay_entries_between(*window)) == DAYS * PER_DAY
    history.rename(history.with_name(f"{oh.HISTORY_FILENAME}.2027-01-01_00-00-05"))
    history.write_text(_line(_moment(DAYS * PER_DAY), 5.0), encoding="utf-8", newline="\n")
    later = (START, _moment(DAYS * PER_DAY + 1))
    entries = oh.load_replay_entries_between(*later)
    assert len(entries) == DAYS * PER_DAY + 1
    assert entries[-1]["soc_percent"] == 5.0


def test_rewritten_file_is_indexed_again(history) -> None:
    start = _moment(35 * PER_DAY)
    window = (start, start + timedelta(minutes=15))
    assert oh.load_replay_entries_between(*window)[0]["soc_percent"] == 60.0
    text = history.read_text(encoding="utf-8")
    history.write_text(_line(_moment(30 * PER_DAY), 1.0) + text, encoding="utf-8", newline="\n")
    assert [e["soc_percent"] for e in oh.load_replay_entries_between(*window)] == [60.0]


def test_long_window_is_read_day_by_day(history, monkeypatch) -> None:
    original = oh.load_replay_entries_between
    sizes: list[int] = []

    def _load(start, end):
        entries = original(start, end)
        sizes.append(len(entries))
        return entries

    monkeypatch.setattr(oh, "load_replay_entries_between", _load)
    start, end = _moment(10 * PER_DAY + 3), _moment(38 * PER_DAY + 7)
    entries = list(oh.iter_replay_entries_between(start, end))
    assert entries == original(start, end)
    assert max(sizes) == PER_DAY


def _cost_line(instant: datetime) -> str:
    """One cycle with the closed interval of the quarter hour before it."""
    before = instant - timedelta(minutes=15)
    entry = {
        "schema_version": 1,
        "written_at": instant.replace(tzinfo=None).isoformat(timespec="seconds"),
        "written_at_utc": instant.isoformat(timespec="seconds"),
        "consumption_snapshot": {"pv_kw": 0.0, "grid_kw": 9.0, "house_kw": 9.0},
        "market_price_cent": 30.0,
        "closed_interval": {
            "interval_start_utc": before.isoformat(timespec="seconds"),
            "interval_start": before.replace(tzinfo=None).isoformat(timespec="seconds"),
            "sample_count": 30,
            "pv_kw": 0.0,
            "grid_kw": 1.0 + before.hour,
            "house_kw": 1.0 + before.hour,
            "battery_kw": 0.0,
            "soc_start_percent": 1.0 + before.hour,
        },
    }
    return json.dumps(entry) + "\n"


@pytest.fixture
def cost_history(history, monkeypatch):
    from runtime_store import appliance_schedules

    monkeypatch.setattr(appliance_schedules, "load_schedules", lambda: {})
    for path in history.parent.glob(f"{oh.HISTORY_FILENAME}.*"):
        path.unlink()
    lines = [_cost_line(_moment(i)) for i in range(5 * PER_DAY)]
    history.write_text("".join(lines), encoding="utf-8", newline="\n")
    return history


def test_cost_analysis_works_day_by_day_with_the_same_result(cost_history, monkeypatch) -> None:
    """The page loaded the whole log at once; each slot still gets its closed interval."""
    from ui import consumer_cost_analysis_data as data

    original = oh.load_replay_entries_between
    sizes: list[int] = []

    def _load(start, end):
        entries = original(start, end)
        sizes.append(len(entries))
        return entries

    monkeypatch.setattr(oh, "load_replay_entries_between", _load)
    series = data.build_cost_analysis_series(now=_moment(5 * PER_DAY), consumers=[])

    assert series is not None
    assert [slot.slot_start for slot in series.slots] == [_moment(i) for i in range(5 * PER_DAY)]
    # Closed interval of every slot, also across midnight; only the last one is still open.
    assert [slot.soc_start_percent for slot in series.slots[:-1]] == [
        1.0 + _moment(i).hour for i in range(5 * PER_DAY - 1)
    ]
    assert max(sizes) <= PER_DAY + 8


def test_cost_day_cache_rebuilds_only_the_running_day(cost_history, parsed) -> None:
    from ui import consumer_cost_analysis_data as data

    cache = data.CostDayCache()
    first = data.build_cost_analysis_series(
        now=_moment(5 * PER_DAY), consumers=[], day_cache=cache
    )
    with open(cost_history, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(_cost_line(_moment(5 * PER_DAY)))
    parsed[0] = 0
    second = data.build_cost_analysis_series(
        now=_moment(5 * PER_DAY + 1), consumers=[], day_cache=cache
    )

    assert first is not None and second is not None
    assert len(second.slots) == len(first.slots) + 1
    assert second.slots[-2].soc_start_percent == 24.0  # the interval closed by the new cycle
    assert parsed[0] <= PER_DAY + 8
