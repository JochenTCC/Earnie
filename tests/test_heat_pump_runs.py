"""Heat pump starts and run lengths per day (HeatControl § 8.7, item *starts per day*)."""
from __future__ import annotations

from datetime import datetime

import pytest

from optimizer import heat_pump_runs as runs
from runtime_store import heat_pump_run_store as store

DAY = "2026-12-10"
NEXT = "2026-12-11"


def _book_day(powers: list[float], day: str = DAY, entry=None):
    closed = None
    for kw in powers:
        entry, closed_day = runs.book_closed_slot(entry, day, kw, 15.0)
        closed = closed_day or closed
    return entry, closed


def test_starts_and_runs_of_a_synthetic_day():
    # Runs of 1, 3 and 2 slots; 0.4 kW is below the threshold (standby, not a run).
    entry, _ = _book_day([0, 1.9, 0, 0.4, 1.3, 1.9, 1.9, 0, 0, 1.9, 1.9, 0])
    summary = runs.day_summary(entry, 15.0)
    assert summary.starts == 3
    assert summary.run_minutes == (15.0, 45.0, 30.0)
    assert summary.median_run_minutes == 30.0
    assert summary.as_dict() == {"day": DAY, "starts": 3, "runs": 3, "median_run_min": 30.0}


def test_a_new_day_closes_the_old_one_and_a_run_over_midnight_starts_once():
    entry, _ = _book_day([0, 1.9, 0, 1.9, 1.9])  # second run still going at midnight
    entry, closed = runs.book_closed_slot(entry, NEXT, 1.9, 15.0)
    assert closed is not None
    assert (closed.day, closed.starts, closed.run_minutes) == (DAY, 2, (15.0,))
    entry, _ = runs.book_closed_slot(entry, NEXT, 0.0, 15.0)
    today = runs.day_summary(entry, 15.0)
    # Not a start of the new day; its length (2 + 1 slots) is booked on the day it ends.
    assert (today.starts, today.run_minutes) == (0, (45.0,))


def test_a_slot_of_an_earlier_day_fails_loud():
    entry, _ = _book_day([1.9], day=NEXT)
    with pytest.raises(ValueError, match="nach einem Slot"):
        runs.book_closed_slot(entry, DAY, 0.0, 15.0)


def test_plan_inputs_count_a_run_not_yet_closed_and_hold_the_sent_target():
    now = datetime(2026, 12, 10, 8, 14)
    entry, _ = _book_day([0, 1.9, 0])  # one start in the closed slots, last slot off
    entry = runs.record_sent_target(entry, DAY, 38.0)
    entry = runs.mark_cycle_start(entry, DAY, 1.8, datetime(2026, 12, 10, 7, 59))
    inputs = runs.plan_run_inputs(entry, DAY, now)
    assert inputs.running_now
    assert inputs.starts_today == 2  # the run seen at the cycle start is today's second
    assert inputs.held_target_c == 38.0
    assert inputs.held_minutes == pytest.approx(15.0)


def test_no_hold_without_a_sent_target_or_when_the_heat_pump_stopped():
    now = datetime(2026, 12, 10, 8, 0)
    running_own_start = runs.mark_cycle_start(runs.new_entry(DAY), DAY, 1.9, now)
    assert runs.plan_run_inputs(running_own_start, DAY, now).held_target_c is None
    stopped = runs.mark_cycle_start(runs.record_sent_target(None, DAY, 38.0), DAY, 0.0, now)
    inputs = runs.plan_run_inputs(stopped, DAY, now)
    assert (inputs.running_now, inputs.held_target_c) == (False, None)


def test_store_books_closed_slots_and_reports_the_day(tmp_path):
    path = str(tmp_path / "heat_pump_runs.json")
    for minute, kw in ((0, 0.0), (15, 1.9), (30, 1.9), (45, 0.0)):
        store.book_closed_interval(
            {"interval_start": f"{DAY}T07:{minute:02d}:00", "flex_kw": {"wp": kw, "ev": 11.0}},
            ["wp"],
            slot_minutes=15.0,
            path=path,
        )
    metrics = store.day_metrics("wp", datetime(2026, 12, 10, 8, 0), 15.0, path=path)
    assert metrics["today"] == {"day": DAY, "starts": 1, "runs": 1, "median_run_min": 30.0}
    finished = store.book_closed_interval(
        {"interval_start": f"{NEXT}T00:00:00", "flex_kw": {"wp": 0.0}},
        ["wp"],
        slot_minutes=15.0,
        path=path,
    )
    assert finished["wp"].starts == 1
    metrics = store.day_metrics("wp", datetime(2026, 12, 11, 0, 5), 15.0, path=path)
    assert metrics["previous_day"]["starts"] == 1
    assert metrics["today"]["starts"] == 0
    assert "ev" not in store.load(path)


def test_store_skips_a_heat_pump_without_a_measurement(tmp_path):
    path = str(tmp_path / "heat_pump_runs.json")
    store.book_closed_interval(
        {"interval_start": f"{DAY}T07:00:00", "flex_kw": {}}, ["wp"], slot_minutes=15.0, path=path
    )
    assert store.load(path) == {}


def test_an_open_run_of_the_old_day_is_no_start_of_the_new_day():
    """Review finding: an early start at 23:59 plans the new day while the run started in the
    old day's last slot, which closes only later and is booked on the old day."""
    entry = None
    for minute, kw in ((15, 0.0), (30, 0.0)):
        entry, _ = runs.book_closed_slot(
            entry, DAY, kw, 15.0, slot_end=datetime(2026, 12, 10, 23, minute + 15)
        )
    entry = runs.mark_cycle_start(entry, NEXT, 1.9, datetime(2026, 12, 11, 0, 0))
    inputs = runs.plan_run_inputs(entry, NEXT, datetime(2026, 12, 11, 0, 0))
    assert inputs.running_now
    assert inputs.starts_today == 0
    # The same open run in a slot of today is a start of today.
    entry, _ = runs.book_closed_slot(
        entry, NEXT, 0.0, 15.0, slot_end=datetime(2026, 12, 11, 0, 15)
    )
    assert runs.plan_run_inputs(entry, NEXT, datetime(2026, 12, 11, 0, 30)).starts_today == 1


def test_a_missing_reading_ends_the_run_state_loud(tmp_path, caplog):
    path = str(tmp_path / "heat_pump_runs.json")
    store.mark_cycle_start({"wp": 1.9}, datetime(2026, 12, 10, 8, 0), path=path)
    store.record_sent_targets({"wp": 36.0}, datetime(2026, 12, 10, 8, 0), path=path)
    store.mark_cycle_start({"wp": None}, datetime(2026, 12, 10, 8, 15), path=path)
    inputs = store.plan_run_inputs("wp", datetime(2026, 12, 10, 8, 15), path=path)
    assert (inputs.running_now, inputs.held_target_c) == (False, None)
    assert "keine Leistung beim Zyklusstart" in caplog.text
    store.mark_cycle_start({"gas": None}, datetime(2026, 12, 10, 8, 15), path=path)
    assert "gas" not in store.load(path)


def test_a_slot_without_a_reading_is_not_booked_as_a_stop(tmp_path, caplog):
    path = str(tmp_path / "heat_pump_runs.json")
    for minute, kw in ((0, 1.9), (15, None), (30, 1.9)):
        store.book_closed_interval(
            {"interval_start": f"{DAY}T07:{minute:02d}:00", "flex_kw": {"wp": kw}},
            ["wp"],
            slot_minutes=15.0,
            path=path,
        )
    assert store.load(path)["wp"]["starts"] == 1
    assert "keine Leistung für den Slot" in caplog.text


def test_a_broken_run_file_fails_loud_and_names_the_way_out(tmp_path):
    path = tmp_path / "heat_pump_runs.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="Datei löschen"):
        store.load(str(path))
