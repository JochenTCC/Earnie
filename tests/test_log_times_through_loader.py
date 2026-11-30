"""Log times through the real readers: repeated autumn hour and a host in another zone.

Backlog (2026-11-30, group G1):
- The replay loader wrote a naive ``completed_at`` into the entry and ``strip_metadata`` dropped
  ``written_at_utc``, so a cycle logged in the repeated autumn hour got no slot in either pass
  (history chart, cost analysis). The savings ledger put both passes on one ``slot_start``
  (``ZoneInfo`` keys ignore ``fold``) and the rebuild dropped ``written_at_utc``.
- Earnie writes naive host-clock times; the chart path read them as planning-local, so on a
  ``TZ=UTC`` host for a plant in Europe/Vienna every history slot was 1-2 h off.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import config
from runtime_store import capacity_peak_store
from runtime_store import optimization_history as oh
from runtime_store import savings_ledger_daemon as hook
from runtime_store import savings_ledger_store as store
from runtime_store.history_chart_rows import _index_entries_by_slot
from runtime_store.history_timeline import quarter_hour_slots_between
from runtime_store.slot_ist_powers import IST_SOURCE_MEAN, index_closed_intervals_by_start, resolve_ist_snapshot

VIENNA = ZoneInfo("Europe/Vienna")
# 2026-10-25: clocks go back from 03:00 CEST to 02:00 CET.
FIRST_PASS_UTC = datetime(2026, 10, 25, 0, 30, 5, tzinfo=timezone.utc)  # 02:30 +02:00
SECOND_PASS_UTC = datetime(2026, 10, 25, 1, 30, 5, tzinfo=timezone.utc)  # 02:30 +01:00


@pytest.fixture
def history_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(oh, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(oh, "HISTORY_FILE", str(tmp_path / oh.HISTORY_FILENAME))
    oh._clear_jsonl_history_cache()
    yield tmp_path / oh.HISTORY_FILENAME
    oh._clear_jsonl_history_cache()


def _host(monkeypatch, zone: ZoneInfo | timezone) -> None:
    monkeypatch.setattr(capacity_peak_store, "host_aware", lambda moment: moment.replace(tzinfo=zone))


def _log_entry(instant: datetime | None, naive: str, label: str, price: float) -> dict:
    """An entry as the daemon writes it (``stamp_payload``): naive host clock plus the instant."""
    entry = {
        "written_at": naive,
        "label": label,
        "mode": 0,
        "market_price_cent": price,
        "epex_price_cent": price - 10.0,
        "k_push_act": price / 10.0,
        "closed_interval": None,
    }
    if instant is not None:
        entry["written_at_utc"] = instant.isoformat(timespec="seconds")
    return entry


def _write(path, entries: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry) + "\n")


def _slots_0230() -> list[datetime]:
    start = datetime(2026, 10, 25, 2, 0, tzinfo=VIENNA)
    slots = quarter_hour_slots_between(start, start + timedelta(hours=2))
    return [s for s in slots if s.hour == 2 and s.minute == 30]


def _loaded(start: datetime, end: datetime) -> list[dict]:
    return oh.load_replay_entries_between(start, end)


def test_history_chart_keeps_both_passes_through_the_loader(history_file, monkeypatch):
    _host(monkeypatch, VIENNA)
    _write(
        history_file,
        [
            _log_entry(FIRST_PASS_UTC, "2026-10-25T02:30:05", "first", 30.0),
            _log_entry(SECOND_PASS_UTC, "2026-10-25T02:30:05", "second", 40.0),
        ],
    )
    night = datetime(2026, 10, 25, 1, 0, tzinfo=VIENNA)
    entries = _loaded(night, night + timedelta(hours=4))

    by_slot = _index_entries_by_slot(entries)
    slots = _slots_0230()

    assert len(slots) == 2
    assert [by_slot[s]["label"] for s in slots if s in by_slot] == ["first", "second"]


def test_cost_analysis_keeps_both_passes_through_the_loader(history_file, monkeypatch):
    from ui.consumer_cost_analysis_data import _entries_by_slot

    _host(monkeypatch, VIENNA)
    _write(
        history_file,
        [
            _log_entry(FIRST_PASS_UTC, "2026-10-25T02:30:05", "first", 30.0),
            _log_entry(SECOND_PASS_UTC, "2026-10-25T02:30:05", "second", 40.0),
        ],
    )
    night = datetime(2026, 10, 25, 1, 0, tzinfo=VIENNA)

    by_slot = _entries_by_slot(_loaded(night, night + timedelta(hours=4)))

    assert sorted(entry["label"] for entry in by_slot.values()) == ["first", "second"]


def _closed(instant: datetime | None, naive: str, pv_kw: float) -> dict:
    closed = {"interval_start": naive, "pv_kw": pv_kw, "sample_count": 60, "soc_percent": 50.0}
    if instant is not None:
        closed["interval_start_utc"] = instant.isoformat(timespec="seconds")
    return closed


def test_ledger_books_both_passes_with_their_own_prices(monkeypatch):
    _host(monkeypatch, VIENNA)
    first = FIRST_PASS_UTC.replace(second=0)
    second = SECOND_PASS_UTC.replace(second=0)
    entries = [
        _log_entry(FIRST_PASS_UTC, "2026-10-25T02:30:05", "first", 30.0),
        {**_log_entry(FIRST_PASS_UTC + timedelta(minutes=15), "2026-10-25T02:45:05", "x", 31.0),
         "closed_interval": _closed(first, "2026-10-25T02:30:00", 1.0)},
        _log_entry(SECOND_PASS_UTC, "2026-10-25T02:30:05", "second", 40.0),
        {**_log_entry(SECOND_PASS_UTC + timedelta(minutes=15), "2026-10-25T02:45:05", "y", 41.0),
         "closed_interval": _closed(second, "2026-10-25T02:30:00", 2.0)},
    ]

    inputs = store.ledger_inputs_from_entries(entries, "Europe/Vienna", batteries=[])

    assert len(inputs) == 2
    assert inputs[0].slot_start < inputs[1].slot_start
    assert [inp.k_push_cent for inp in inputs] == [3.0, 4.0]


def test_ledger_rebuild_keeps_the_instant_of_each_entry(tmp_path, monkeypatch):
    from scripts import build_savings_ledger as cli

    _host(monkeypatch, VIENNA)
    path = tmp_path / oh.HISTORY_FILENAME
    _write(
        path,
        [
            _log_entry(FIRST_PASS_UTC, "2026-10-25T02:30:05", "first", 30.0),
            _log_entry(SECOND_PASS_UTC, "2026-10-25T02:30:05", "second", 40.0),
        ],
    )

    entries, bad = cli.read_entries(
        [str(path)], datetime(2026, 10, 24, tzinfo=VIENNA), "Europe/Vienna"
    )

    assert bad == []
    assert [store.log_entry_time(entry) for entry in entries] == [
        FIRST_PASS_UTC,
        SECOND_PASS_UTC,
    ]


def test_live_ledger_hook_keeps_both_passes_apart(monkeypatch):
    _host(monkeypatch, VIENNA)
    naive = "2026-10-25T02:30:00"

    first = hook._closed_slot_start(_closed(FIRST_PASS_UTC.replace(second=0), naive, 1.0), "Europe/Vienna")
    second = hook._closed_slot_start(_closed(SECOND_PASS_UTC.replace(second=0), naive, 2.0), "Europe/Vienna")

    assert first < second
    assert second - first == timedelta(hours=1)


# --- host clock in another zone than the planning zone --------------------------------


def test_history_chart_reads_naive_log_times_as_host_clock(history_file, monkeypatch):
    """Old entries (no ``written_at_utc``) on a ``TZ=UTC`` host: 10:00 host is 11:00 Vienna."""
    _host(monkeypatch, timezone.utc)
    _write(history_file, [_log_entry(None, "2026-11-24T10:00:05", "old", 30.0)])
    slot = datetime(2026, 11, 24, 11, 0, tzinfo=VIENNA)

    entries = _loaded(slot, slot + timedelta(minutes=15))
    by_slot = _index_entries_by_slot(entries)

    assert [entry["label"] for entry in entries] == ["old"]
    assert list(by_slot) == [slot]


def test_history_chart_reads_the_instant_of_new_entries_on_a_utc_host(history_file, monkeypatch):
    _host(monkeypatch, timezone.utc)
    instant = datetime(2026, 11, 24, 10, 0, 5, tzinfo=timezone.utc)
    _write(history_file, [_log_entry(instant, "2026-11-24T10:00:05", "new", 30.0)])
    slot = datetime(2026, 11, 24, 11, 0, tzinfo=VIENNA)

    by_slot = _index_entries_by_slot(_loaded(slot, slot + timedelta(minutes=15)))

    assert [entry["label"] for entry in by_slot.values()] == ["new"]
    assert list(by_slot) == [slot]


def test_closed_interval_without_instant_is_read_as_host_clock(monkeypatch):
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    _host(monkeypatch, timezone.utc)
    closed_by = index_closed_intervals_by_start(
        [{"closed_interval": _closed(None, "2026-11-24T10:00:00", 1.5)}]
    )

    snapshot, source = resolve_ist_snapshot(
        datetime(2026, 11, 24, 11, 0, tzinfo=VIENNA), None, closed_by
    )

    assert source == IST_SOURCE_MEAN
    assert snapshot["pv_kw"] == 1.5


def test_history_table_shows_planning_local_times_on_a_utc_host(history_file, monkeypatch):
    _host(monkeypatch, timezone.utc)
    _write(history_file, [_log_entry(None, "2026-11-24T10:00:05", "old", 30.0)])

    df = oh.load_optimization_history(days_back=None)

    assert df.iloc[0]["completed_at"] == datetime(2026, 11, 24, 11, 0, 5)
