"""Regression: the smarthome stops repeating the ready-by time, the alarm itself is unchanged.

Live 2026-12-23: Loxone's AlarmClock output sent „Morgen, 07:00“ every 10 s until 17:47 and then
nothing for hours (20 such pauses of 2 to 17 h since November, many until midnight). The text
counted only while fresh, so the plan fell back to the house profile's ready-by time.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from optimizer.charging_schedule import parse_loxone_ready_by_time
from runtime_store import ehal_push_inbox as inbox

TZ = ZoneInfo("Europe/Vienna")
EID = "ev.e_auto.get_evcs_ready_by_time"


@pytest.fixture(autouse=True)
def _inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    inbox.reset_memory_for_tests()
    yield
    inbox.reset_memory_for_tests()


def _at(days: int, hour: int, minute: int = 0) -> datetime:
    """Local time ``days`` after a fixed Wednesday."""
    day = datetime(2026, 12, 23).date() + timedelta(days=days)
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def _deadline(now: datetime) -> datetime | None:
    return parse_loxone_ready_by_time(inbox.read_push_ready_by_time(EID, now=now), now)


@pytest.mark.parametrize(
    ("raw", "alarm"),
    [
        ("Morgen, 07:00", _at(1, 7)),
        ("Heute, 23:30", _at(0, 23, 30)),
        ("Freitag, 06:15", _at(2, 6, 15)),
        (str(int(_at(1, 7).timestamp())), _at(1, 7)),
    ],
)
def test_alarm_stays_valid_until_it_is_over(raw, alarm):
    inbox.record_push(EID, raw, now=_at(0, 17, 47))
    assert _deadline(_at(0, 21)) == alarm
    assert _deadline(alarm - timedelta(minutes=1)) == alarm
    assert inbox.read_push_ready_by_time(EID, now=alarm) is None


def test_alarm_survives_midnight_and_a_restart():
    inbox.record_push(EID, "Morgen, 07:00", now=_at(0, 17, 47))
    inbox.flush_inbox_now()
    inbox.reset_memory_for_tests()
    inbox.hydrate_memory_from_disk()
    assert _deadline(_at(1, 0, 15)) == _at(1, 7)


def test_a_new_push_replaces_the_held_alarm():
    inbox.record_push(EID, "Morgen, 07:00", now=_at(0, 17, 47))
    inbox.record_push(EID, "Morgen, 09:30", now=_at(0, 21))
    assert _deadline(_at(0, 23)) == _at(1, 9, 30)


@pytest.mark.parametrize("before", ["Morgen, 07:00", str(int(_at(1, 7).timestamp()))])
@pytest.mark.parametrize("raw", ["-", "0", "", " "])
def test_a_push_without_an_alarm_is_not_held(before, raw):
    inbox.record_push(EID, before, now=_at(0, 17, 47))
    assert inbox.record_push(EID, raw, now=_at(0, 18)) == "ok"
    assert inbox.read_push_ready_by_time(EID, now=_at(0, 21)) is None


@pytest.mark.parametrize("raw", ["0", ""])
def test_no_alarm_counts_at_once(raw):
    """A fresh 0 was read as a deadline at midnight, an empty value was rejected."""
    inbox.record_push(EID, str(int(_at(1, 7).timestamp())), now=_at(0, 17, 47))
    inbox.record_push(EID, raw, now=_at(0, 18))
    assert _deadline(_at(0, 18)) is None
    assert _deadline(_at(0, 18, 2)) is None


def test_an_empty_value_of_another_signal_is_still_rejected():
    assert inbox.record_push("ev.e_auto.get_evcs_limit_soc", "", now=_at(0, 18)) == "bad_raw"


def test_today_text_that_is_over_is_not_held_for_the_next_day():
    inbox.record_push(EID, "Heute, 07:00", now=_at(0, 7) + timedelta(seconds=5))
    assert inbox.read_push_ready_by_time(EID, now=_at(0, 12)) is None


@pytest.mark.parametrize("off", ["", "0", "-"])
@pytest.mark.parametrize("age", [timedelta(seconds=5), timedelta(minutes=2), timedelta(hours=1)])
def test_an_alarm_switched_off_does_not_come_back_when_the_push_ages(off, age):
    """Two minutes after a „-“ the held number was the alarm again."""
    inbox.record_push(EID, str(int(_at(1, 7).timestamp())), now=_at(0, 18))
    inbox.record_push(EID, off, now=_at(0, 18) + timedelta(seconds=10))
    assert _deadline(_at(0, 18) + timedelta(seconds=10) + age) is None


def test_on_home_assistant_silence_means_that_the_alarm_has_no_value(monkeypatch):
    """The HA carrier repeats a set alarm and sends nothing for an unavailable entity."""
    monkeypatch.setattr("config.get", lambda key, default=None: "ha" if key == "EHAL_BACKEND" else default)
    alarm = str(int(_at(5, 7).timestamp()))
    inbox.record_push(EID, alarm, now=_at(0, 17, 47))
    assert inbox.read_push_ready_by_time(EID, now=_at(0, 17, 48)) == float(alarm)
    assert inbox.read_push_ready_by_time(EID, now=_at(0, 21)) is None
