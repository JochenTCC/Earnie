"""Regression: „Fertig um“ in the repeated autumn DST hour was lost (review of 2026-12-12).

Two times in one zone compare by wall clock in Python. In the second pass of the repeated hour
the first occurrence of a time inside that hour looked like the future although it had passed.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from optimizer import cockpit_inputs_resolve as rule
from runtime_store import cockpit_inputs as store
from ui.cockpit_inputs_panel import next_deadline

TZ = ZoneInfo("Europe/Vienna")
READY = store.ev_qid("e_golf", store.KIND_READY_BY)


def _utc(moment: datetime) -> str:
    return moment.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M")


def test_ready_by_set_in_the_second_pass_wins():
    now = datetime(2027, 10, 31, 2, 10, tzinfo=TZ, fold=1)
    deadline = next_deadline(time(2, 30), now)
    assert deadline.timestamp() - now.timestamp() == timedelta(minutes=20).total_seconds()

    state = store.set_cockpit(store.empty_state(), READY, deadline, now=now, expires_at=deadline)
    winner = rule.winning_cockpit_value(state, READY, now)
    assert winner is not None and winner.timestamp() == deadline.timestamp()


@pytest.mark.parametrize(
    ("clock", "now", "expected_utc"),
    [
        # First pass, later in the same pass.
        (time(2, 30), datetime(2027, 10, 31, 2, 10, tzinfo=TZ), "2027-10-31 00:30"),
        # First pass, already over there: the second pass comes next, not the next day.
        (time(2, 30), datetime(2027, 10, 31, 2, 50, tzinfo=TZ), "2027-10-31 01:30"),
        # Second pass, over: next day.
        (time(2, 30), datetime(2027, 10, 31, 2, 50, tzinfo=TZ, fold=1), "2027-11-01 01:30"),
        # After the spring gap a skipped time belongs to the next day.
        (time(2, 30), datetime(2027, 3, 28, 3, 10, tzinfo=TZ), "2027-03-29 00:30"),
        # Ordinary days.
        (time(6, 30), datetime(2026, 12, 14, 18, 0, tzinfo=TZ), "2026-12-15 05:30"),
        (time(18, 0), datetime(2026, 12, 14, 18, 0, tzinfo=TZ), "2026-12-15 17:00"),
    ],
)
def test_next_deadline(clock, now, expected_utc):
    assert _utc(next_deadline(clock, now)) == expected_utc


def test_set_cockpit_rejects_an_end_that_passed_in_the_first_pass():
    now = datetime(2027, 10, 31, 2, 10, tzinfo=TZ, fold=1)
    passed = datetime(2027, 10, 31, 2, 30, tzinfo=TZ, fold=0)
    with pytest.raises(ValueError, match="nicht in der Zukunft"):
        store.set_cockpit(store.empty_state(), READY, passed, now=now, expires_at=passed)


def test_set_cockpit_accepts_the_second_pass_from_the_first():
    now = datetime(2027, 10, 31, 2, 50, tzinfo=TZ)
    end = datetime(2027, 10, 31, 2, 30, tzinfo=TZ, fold=1)
    state = store.set_cockpit(store.empty_state(), READY, end, now=now, expires_at=end)
    assert rule.winning_cockpit_value(state, READY, now) is not None
