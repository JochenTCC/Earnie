"""Regression: the EU power archive was downloaded inside the cycle (backlog, found 2026-12-18).

A day with a stood-in country is kept for an hour only. The prefetch after the previous cycle
took an entry as fresh that expired before the next cycle read it, so the cycle itself
downloaded the archive and wrote its setpoints late.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pandas as pd
import pytest

from data import price_forecast_live as pfl
from runtime_store.cycle_duration_stats import EVENT_PRICE_FEATURE_REFRESH, collect_events
from runtime_store.planning_clock import cache_valid_until

DAY = date(2026, 12, 17)
START = 1_800_000_000.0
MINUTE = 60.0


@pytest.fixture
def archive(monkeypatch):
    """A fake clock and a fake archive that always lacks Denmark."""
    now = [START]
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(pfl, "_power_day_cache", {})
    frame = pd.DataFrame({"eu_wind_mw": [1.0]})
    with patch(
        "data.eu_market_features.fetch_eu_power_hourly_with_stand_in",
        return_value=(frame, ("dk",)),
    ) as fetch, patch("data.eu_market_features.load_country_shares"):
        yield now, fetch


def _at(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc)


def test_prefetch_renews_a_stand_in_day_that_expires_before_the_next_cycle(archive):
    now, fetch = archive
    pfl._cached_eu_power_day(DAY)

    # Prefetch 50 min later: still fresh now, expired when the next cycle reads it.
    now[0] += 50 * MINUTE
    next_read = _at(now[0]) + timedelta(minutes=14)
    with cache_valid_until(next_read):
        pfl._cached_eu_power_day(DAY)
    assert fetch.call_count == 2

    now[0] = next_read.timestamp()
    pfl._cached_eu_power_day(DAY)
    assert fetch.call_count == 2, "the cycle must not download the archive itself"


def test_prefetch_keeps_a_stand_in_day_that_outlives_the_next_cycle(archive):
    now, fetch = archive
    pfl._cached_eu_power_day(DAY)
    now[0] += 15 * MINUTE
    with cache_valid_until(_at(now[0]) + timedelta(minutes=14)):
        pfl._cached_eu_power_day(DAY)
    assert fetch.call_count == 1


def test_only_a_real_archive_download_is_reported(archive):
    with collect_events() as first:
        pfl._cached_eu_power_day(DAY)
    with collect_events() as second:
        pfl._cached_eu_power_day(DAY)
    assert EVENT_PRICE_FEATURE_REFRESH in first
    assert second == []
