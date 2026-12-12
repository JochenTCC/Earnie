"""Cockpit demo mode (P7): switch, example day file, generator."""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import generate_cockpit_demo_day as generator
from ui import cockpit_cards as cards
from ui import cockpit_demo as demo
from ui.cockpit_status import SLOT, cockpit_status

TZ = ZoneInfo("Europe/Vienna")


@pytest.mark.parametrize("raw, expected", [(None, False), ("", False), ("0", False), ("1", True)])
def test_switch(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(demo.ENV, raising=False)
    else:
        monkeypatch.setenv(demo.ENV, raw)
    assert demo.active() is expected


def test_switch_rejects_other_values(monkeypatch):
    monkeypatch.setenv(demo.ENV, "ja")
    with pytest.raises(ValueError, match="EARNIE_COCKPIT_DEMO"):
        demo.active()


def test_committed_file_matches_generator():
    assert demo.DAY_PATH.read_text(encoding="utf-8") == generator.render()


def test_example_day_at_fixed_clock_today():
    day = demo.load_day(date(2027, 1, 14), TZ)
    assert day.now == datetime(2027, 1, 14, 17, 30, tzinfo=TZ)
    assert day.planned_at == datetime(2027, 1, 14, 17, 15, tzinfo=TZ)
    assert day.slots[0].start == day.now
    assert day.slots[-1].start == datetime(2027, 1, 15, 23, 45, tzinfo=TZ)
    assert day.savings_euro == 312.0
    assert day.savings_since.date() == date(2026, 4, 9)
    assert [ev["id"] for ev in day.evs] == ["familienauto"]
    assert day.ev_live["familienauto"].soc_percent == 35.0


def test_example_day_tells_the_story():
    day = demo.load_day(date(2027, 1, 14), TZ)
    facts = day.facts(absent=False)
    assert cockpit_status(facts).rule == "battery_supplies"
    assert cockpit_status(day.facts(absent=True)).rule == "absent"
    steps = [cards.step_label(s, day.now) for s in cards.next_steps(facts)]
    assert any("Wärmepumpe" in s for s in steps) or any("lädt" in s for s in steps), steps
    assert cards.pv_days(facts).tomorrow_kwh > 0
    ev_slots = [s for s in facts.slots if s.ev_kw > 0]
    assert ev_slots[0].start.hour == 1
    assert ev_slots[-1].start < day.now.replace(hour=7) + timedelta(days=1)


@pytest.mark.parametrize("today, count", [(date(2027, 3, 27), 118), (date(2027, 10, 30), 122)])
def test_dst_night_keeps_the_clock_times(today, count):
    """The story is told in clock times; in spring the skipped hour has no slot."""
    day = demo.load_day(today, TZ)
    utc = [s.start.astimezone(ZoneInfo("UTC")) for s in day.slots]
    assert all(b > a for a, b in zip(utc, utc[1:]))
    assert len(day.slots) == count
    tomorrow = today + timedelta(days=1)
    assert day.slots[-1].start == datetime.combine(tomorrow, time(23, 45), tzinfo=TZ)
    ev = [s for s in day.slots if s.ev_kw > 0]
    assert (ev[0].start.hour, ev[0].start.minute) == (1, 0)


def test_broken_file_is_named(tmp_path):
    raw = json.loads(demo.DAY_PATH.read_text(encoding="utf-8"))
    del raw["power_kw"]
    path = tmp_path / "beispiel.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="beispiel.json"):
        demo.load_day(date(2027, 1, 14), TZ, path)


def test_first_slot_must_hold_the_clock(tmp_path):
    raw = json.loads(demo.DAY_PATH.read_text(encoding="utf-8"))
    raw["slots_start_clock"] = "18:00"
    path = tmp_path / "beispiel.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="Demo-Uhrzeit"):
        demo.load_day(date(2027, 1, 14), TZ, path)


def test_file_holds_no_device_bindings():
    """The example EV is a plain consumer: nothing in it points at a real plant."""
    raw = json.loads(demo.DAY_PATH.read_text(encoding="utf-8"))
    assert set(raw["evs"][0]) == {
        "id", "type", "name", "plugged", "soc_percent", "capacity_kwh", "charging_schedule"
    }
