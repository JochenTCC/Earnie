"""The next month near a month boundary is taken in the planning time zone."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from freezegun import freeze_time

import config
from ui.pages.scenario_editor_tariffs import _next_month_in_planning_tz


@pytest.mark.parametrize(
    "utc_now,expected",
    [
        (datetime(2026, 10, 31, 22, 30, tzinfo=timezone.utc), (2026, 11)),
        (datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc), (2026, 12)),
        (datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc), (2027, 2)),
    ],
)
def test_te5_next_month_in_the_planning_time_zone(monkeypatch, utc_now, expected):
    monkeypatch.setattr(config.CONFIG, "PLANNING_TIMEZONE", "Europe/Vienna")
    with freeze_time(utc_now):
        assert _next_month_in_planning_tz() == expected
