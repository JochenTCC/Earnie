"""The repeated autumn hour in the log: both passes of 02:xx keep their own slot.

Backlog (review 2026-11-28, runtime_store 2 / ui 16; decision 2026-11-30): the log stored
naive local times, so the two passes of 02:00-02:59 on the autumn DST night could not be told
apart. The chart and the cost analysis merged both passes into one slot (the later won) and
left the other empty; the closed-interval index and the sampler mixed the samples of both
passes. New entries carry the instant (``written_at_utc``, ``ts_utc``,
``interval_start_utc``); old naive times inside that hour get no slot.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import config
from runtime_store import capacity_peak_store
from runtime_store import power_interval_sampler as sampler
from runtime_store.history_chart_rows import _index_entries_by_slot
from runtime_store.history_timeline import quarter_hour_slots_between
from runtime_store.slot_ist_powers import (
    IST_SOURCE_MEAN,
    index_closed_intervals_by_start,
    resolve_ist_snapshot,
)

VIENNA = ZoneInfo("Europe/Vienna")
# 2026-10-25: clocks go back from 03:00 CEST to 02:00 CET.
FIRST_PASS_UTC = datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc)  # 02:30 +02:00
SECOND_PASS_UTC = datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc)  # 02:30 +01:00


@pytest.fixture(autouse=True)
def _vienna(monkeypatch):
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(
        capacity_peak_store, "host_aware", lambda moment: moment.replace(tzinfo=VIENNA)
    )


def _entry(instant: datetime | None, label: str) -> dict:
    entry = {"written_at": "2026-10-25T02:30:00", "label": label}
    if instant is not None:
        entry["written_at_utc"] = instant.isoformat(timespec="seconds")
    return entry


def _night_slots() -> tuple[datetime, ...]:
    start = datetime(2026, 10, 25, 2, 0, tzinfo=VIENNA)
    return quarter_hour_slots_between(start, start + timedelta(hours=2))


def test_history_keeps_both_passes_of_the_repeated_hour():
    by_slot = _index_entries_by_slot(
        [_entry(FIRST_PASS_UTC, "first"), _entry(SECOND_PASS_UTC, "second")]
    )
    slots = [s for s in _night_slots() if s.hour == 2 and s.minute == 30]

    assert len(slots) == 2
    assert [by_slot[s]["label"] for s in slots] == ["first", "second"]


def test_old_naive_entry_inside_the_repeated_hour_gets_no_slot():
    from runtime_store.history_chart_rows import log_entry_slot

    assert log_entry_slot(_entry(None, "old")) is None
    outside = {"written_at": "2026-10-25T03:30:00"}
    assert log_entry_slot(outside) is not None


def test_cost_analysis_keeps_both_passes():
    from ui.consumer_cost_analysis_data import _entries_by_slot

    by_slot = _entries_by_slot([_entry(FIRST_PASS_UTC, "first"), _entry(SECOND_PASS_UTC, "second")])

    assert sorted(entry["label"] for entry in by_slot.values()) == ["first", "second"]


def _closed(instant: datetime, pv_kw: float) -> dict:
    return {
        "closed_interval": {
            "interval_start": "2026-10-25T02:30:00",
            "interval_start_utc": instant.isoformat(timespec="seconds"),
            "pv_kw": pv_kw,
            "sample_count": 60,
        }
    }


def test_closed_intervals_of_both_passes_stay_apart():
    closed_by = index_closed_intervals_by_start(
        [_closed(FIRST_PASS_UTC, 1.0), _closed(SECOND_PASS_UTC, 2.0)]
    )
    slots = [s for s in _night_slots() if s.hour == 2 and s.minute == 30]

    resolved = [resolve_ist_snapshot(s, None, closed_by) for s in slots]

    assert [source for _snap, source in resolved] == [IST_SOURCE_MEAN, IST_SOURCE_MEAN]
    assert [snap["pv_kw"] for snap, _source in resolved] == [1.0, 2.0]


def test_ledger_reads_old_and_new_closed_intervals_together():
    from runtime_store.savings_ledger_store import ledger_inputs_from_entries

    old = {"closed_interval": {"interval_start": "2026-10-24T10:00:00", "pv_kw": 1.0}}
    inputs = ledger_inputs_from_entries(
        [old, _closed(SECOND_PASS_UTC, 2.0)], "Europe/Vienna", batteries=[]
    )

    assert len(inputs) == 2


def _snapshot(pv_kw: float) -> dict:
    return {"pv_kw": pv_kw, "grid_kw": 0.0, "battery_kw": 0.0, "house_kw": 0.5}


def test_sampler_closes_the_second_pass_with_its_own_samples(tmp_path):
    """The first pass of 02:00 was not closed (skipped cycle): its samples still lay in the
    buffer when the second pass closed and were averaged into it."""
    path = str(tmp_path / "sampler.json")
    for minute, pv in ((5, 1.0), (10, 1.0)):
        sampler.note_decision_sample(
            _snapshot(pv), now=datetime(2026, 10, 25, 2, minute), state_path=path
        )
    for minute, pv in ((5, 3.0), (10, 3.0)):
        sampler.note_decision_sample(
            _snapshot(pv), now=datetime(2026, 10, 25, 2, minute, fold=1), state_path=path
        )

    closed = sampler.finalize_closed_interval(
        datetime(2026, 10, 25, 2, 0),
        state_path=path,
        read_energy=lambda: None,
        now=datetime(2026, 10, 25, 2, 15, fold=1),
    )

    assert closed is not None
    assert closed["pv_kw"] == pytest.approx(3.0)
    assert closed["sample_count"] == 2
    assert closed["interval_start_utc"] == "2026-10-25T01:00:00+00:00"


def test_history_entries_carry_the_instant():
    from runtime_store.file_metadata import stamp_payload

    stamped = stamp_payload({"mode": 1}, schema_version=1)

    assert datetime.fromisoformat(stamped["written_at_utc"]).utcoffset() == timedelta(0)


def test_ledger_rebuild_in_another_zone_keeps_the_slots_of_new_entries(monkeypatch):
    """Backlog (ui review): a ledger rebuild on a machine in another zone than the producing
    host was off by the zone difference. Entries with the instant do not depend on the host."""
    from runtime_store.savings_ledger_store import ledger_inputs_from_entries

    entry = {
        "written_at": "2026-11-20T09:00:05",
        "written_at_utc": "2026-11-20T08:00:05+00:00",
        "closed_interval": {
            "interval_start": "2026-11-20T08:45:00",
            "interval_start_utc": "2026-11-20T07:45:00+00:00",
            "pv_kw": 1.0,
        },
    }

    def slots():
        return [
            item.slot_start
            for item in ledger_inputs_from_entries([entry], "Europe/Vienna", batteries=[])
        ]

    vienna = slots()
    monkeypatch.setattr(
        capacity_peak_store, "host_aware", lambda moment: moment.replace(tzinfo=timezone.utc)
    )

    assert slots() == vienna == [datetime(2026, 11, 20, 8, 45, tzinfo=VIENNA)]
