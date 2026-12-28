"""Regression: a ready-by time in Loxone seconds (since 2009-01-01) gave no deadline.

Found in a code review 2026-12-23: the docs prefer the numeric next entry of the AlarmClock, but
the parser knew only Unix time, hour of day and HHMM. The plan then used the house profile's
time, while Live Read showed the right one.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from integrations.loxone_client import LOXONE_EPOCH_TO_UNIX, format_ready_by_display
from optimizer.charging_schedule import parse_loxone_ready_by_time
from runtime_store import ehal_push_inbox as inbox

TZ = ZoneInfo("Europe/Vienna")
EID = "ev.e_auto.get_evcs_ready_by_time"
NOW = datetime(2026, 12, 23, 18, 0, tzinfo=TZ)
ALARM = datetime(2026, 12, 24, 7, 0, tzinfo=TZ)
LOXONE_SECONDS = int(ALARM.timestamp()) - LOXONE_EPOCH_TO_UNIX


@pytest.fixture(autouse=True)
def _inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    inbox.reset_memory_for_tests()
    yield
    inbox.reset_memory_for_tests()


@pytest.mark.parametrize("raw", [LOXONE_SECONDS, float(LOXONE_SECONDS), str(LOXONE_SECONDS)])
def test_loxone_seconds_give_the_same_deadline_as_unix_time(raw):
    assert parse_loxone_ready_by_time(ALARM.timestamp(), NOW) == ALARM
    assert parse_loxone_ready_by_time(raw, NOW) == ALARM


def test_naive_reference_gives_a_naive_deadline():
    deadline = parse_loxone_ready_by_time(LOXONE_SECONDS, NOW.replace(tzinfo=None))
    assert deadline == ALARM.replace(tzinfo=None)


@pytest.mark.parametrize("age", [timedelta(seconds=5), timedelta(hours=3)])
def test_pushed_loxone_seconds_count_fresh_and_held(age):
    assert inbox.record_push(EID, str(LOXONE_SECONDS), now=NOW) in ("new", "ok")
    now = NOW + age
    assert parse_loxone_ready_by_time(inbox.read_push_ready_by_time(EID, now=now), now) == ALARM


def test_plan_and_live_read_show_the_same_time():
    shown = format_ready_by_display(float(LOXONE_SECONDS))
    assert f"(unix {int(ALARM.timestamp())})" in shown


@pytest.mark.parametrize("raw", [2400, 5000, 1_000_000])
def test_other_numbers_are_still_no_time(raw):
    assert parse_loxone_ready_by_time(raw, NOW) is None
