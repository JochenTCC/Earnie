"""Cloud cover on its way from the site forecast through the plan snapshot to the Cockpit."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from live_cycle import persist
from ui import cockpit_demo_house as house
from ui.cockpit_status import cloud_pct_at, status_facts_from_snapshot

NOW = datetime(2026, 12, 21, 13, 40, tzinfo=timezone(timedelta(hours=1)))
_BY_HOUR = {"2026-12-21T12:00:00+00:00": 20.0, "2026-12-21T13:00:00+00:00": 90.0}


def test_the_nearest_hour_counts():
    assert cloud_pct_at(_BY_HOUR, NOW) == 90.0
    assert cloud_pct_at(_BY_HOUR, NOW - timedelta(minutes=20)) == 20.0


@pytest.mark.parametrize("by_hour, now", [({}, NOW), (_BY_HOUR, NOW + timedelta(hours=3))])
def test_no_value_nearby_is_not_known(by_hour, now):
    assert cloud_pct_at(by_hour, now) is None


@pytest.mark.parametrize("snapshot, expected", [
    ({"cloud_cover_pct": _BY_HOUR, "simulation_rows": []}, 90.0),
    ({"simulation_rows": []}, None),  # snapshot of an older version
    (None, None),
])
def test_facts_carry_the_cloud_cover(snapshot, expected):
    facts = status_facts_from_snapshot(snapshot, [], now=NOW, connected=True, absent=False, fresh=True)
    assert facts.cloud_pct == expected


def test_a_failing_read_costs_only_the_sky(monkeypatch):
    def _broken(_now):
        raise RuntimeError("boom")

    monkeypatch.setattr("data.outdoor_forecast.known_cloud_cover_pct", _broken)
    assert persist._known_cloud_cover() == {}


def test_the_example_house_has_a_sunny_and_a_dull_day():
    assert house.CLOUD_PCT[0] < 25 and house.CLOUD_PCT[1] >= 80
