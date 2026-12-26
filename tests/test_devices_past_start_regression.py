"""Regression (backlog 2026-12-25): "Geräte" offered start times in the past when the plan was old.

Last cycle 09:00, daemon down, page opened at 12:10: "Sofort" and the cheapest start were 09:00.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import config
from optimizer.appliance_recommendation import drop_ended_slots, recommend_start_times
from runtime_store import appliance_schedules
from ui.pages import page_devices

_TZ_NAME = "Europe/Vienna"
_TZ = ZoneInfo(_TZ_NAME)
_PLAN_START = datetime(2026, 12, 25, 9, 0, tzinfo=_TZ)


def _matrix(start: datetime = _PLAN_START, slots: int = 32) -> list[dict]:
    """Quarter-hour plan whose first hour (the past one) is the cheapest."""
    first = start.astimezone(timezone.utc)
    return [
        {
            "slot_datetime": (first + timedelta(minutes=15 * i)).astimezone(start.tzinfo),
            "k_act": 5.0 if i < 4 else 30.0,
            "k_push_act": 4.0,
            "expected_p_pv": 0.0,
            "expected_p_act": 0.5,
        }
        for i in range(slots)
    ]


def test_old_plan_offers_the_current_slot_first():
    now = datetime(2026, 12, 25, 12, 10, tzinfo=_TZ)
    slots = drop_ended_slots(_matrix(), now=now, timezone_name=_TZ_NAME)
    rec = recommend_start_times(slots, 2.0, 1.0, horizon_h=4)
    assert rec.immediate.start_datetime == datetime(2026, 12, 25, 12, 0, tzinfo=_TZ)
    assert rec.cheapest.start_datetime >= rec.immediate.start_datetime


def test_slot_ends_exactly_now_is_dropped_and_expired_plan_is_empty():
    at_quarter = datetime(2026, 12, 25, 12, 15, tzinfo=_TZ)
    slots = drop_ended_slots(_matrix(), now=at_quarter, timezone_name=_TZ_NAME)
    assert slots[0]["slot_datetime"] == at_quarter
    after_plan = _PLAN_START + timedelta(hours=9)
    assert drop_ended_slots(_matrix(), now=after_plan, timezone_name=_TZ_NAME) == []


def test_repeated_autumn_hour_is_compared_in_real_time():
    """02:10 the second time: the first 02:00 slot is over although the wall clock agrees."""
    matrix = _matrix(datetime(2026, 10, 25, 1, 0, tzinfo=_TZ))
    now = datetime(2026, 10, 25, 2, 10, fold=1, tzinfo=_TZ)
    first = drop_ended_slots(matrix, now=now, timezone_name=_TZ_NAME)[0]["slot_datetime"]
    assert first.astimezone(timezone.utc) == datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc)


@pytest.fixture
def page_at_1210(monkeypatch):
    """The page's data path with a 09:00 snapshot at 12:10; returns the shown warnings."""
    now = datetime(2026, 12, 25, 12, 10, tzinfo=_TZ)
    warnings: list[str] = []
    monkeypatch.setattr(config, "get_planning_timezone", lambda: _TZ_NAME)
    monkeypatch.setattr(page_devices, "planning_now", lambda tz=None: now, raising=False)
    monkeypatch.setattr(page_devices.st, "warning", warnings.append)
    monkeypatch.setattr(page_devices.st, "caption", lambda *_a, **_k: None)

    def _snapshot(slots: int) -> None:
        matrix = [
            {**row, "slot_datetime": row["slot_datetime"].isoformat()}
            for row in _matrix(slots=slots)
        ]
        monkeypatch.setattr(
            page_devices,
            "load_live_display_snapshot",
            lambda: {"completed_at": "2026-12-25T09:00:30", "planning_matrix": matrix},
        )

    return _snapshot, warnings


def test_page_passes_only_upcoming_slots(page_at_1210):
    set_snapshot, _warnings = page_at_1210
    set_snapshot(32)
    matrix = page_devices._load_planning_matrix()
    assert matrix[0]["slot_datetime"] == datetime(2026, 12, 25, 12, 0, tzinfo=_TZ)


def test_page_says_so_when_the_whole_plan_is_over(page_at_1210):
    set_snapshot, warnings = page_at_1210
    set_snapshot(8)
    assert page_devices._load_planning_matrix() is None
    assert any("vollständig abgelaufen" in text for text in warnings)


def test_ticking_an_expired_start_on_an_open_page_says_so(page_at_1210, monkeypatch):
    """Page left open since 09:00: the plan would expire at once and vanish silently."""
    _set_snapshot, warnings = page_at_1210
    rec = recommend_start_times(_matrix(), 2.0, 1.0, horizon_h=4)
    key = page_devices._plan_checkbox_key("wm", 0)
    state = {key: True}
    monkeypatch.setattr(page_devices.st, "session_state", state)
    page_devices._on_plan_checkbox_change("wm", 0, rec, 2.0, 1.0)
    assert appliance_schedules.load_schedules() == {}
    assert state[key] is False
    assert any("bereits vorbei" in text for text in warnings)
