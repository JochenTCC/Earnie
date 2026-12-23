"""Regression: Live downloads that ran in the wrong place or too often (backlog, found 2026-12-22).

- After a failed EU feature load the retry fell into a regular cycle: the prefetch an hour later
  started seconds before the back-off ended and skipped the load, so the next cycle did it and
  wrote its setpoints up to 162 s late.
- The site weather was requested after every cycle: an entry valid for 30 min always counted as
  expired two cycles later, because the prefetch adds the start and read margin.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from data import outdoor_forecast as of
from data import price_forecast_live as pfl
from data.live_prefetch import READ_MARGIN_SEC
from optimizer.start_scheduler import LEAD_MAX_SEC, LEAD_MIN_SEC
from runtime_store.planning_clock import cache_valid_until
from tests.fixtures.site_weather import fixed_surface_weather

MINUTE = 60.0
TICK = 1_800_000_000.0
QUARTER = 15 * MINUTE
# The prefetch runs right after the commit at the tick.
PREFETCH_DELAY = 27.0


def _valid_until(tick: float, lead: float) -> datetime:
    """What ``prefetch_live_inputs`` asks for after the cycle of ``tick``."""
    return datetime.fromtimestamp(tick + QUARTER - lead + READ_MARGIN_SEC, timezone.utc)


@pytest.fixture
def feature_loads(monkeypatch):
    """Fake clocks; the first EU feature load fails, later ones succeed."""
    now = [TICK]
    loads: list[float] = []
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(pfl, "_feature_failure_clock", lambda: now[0] - TICK)
    monkeypatch.setattr(pfl, "_feature_failure_until", {})
    monkeypatch.setattr(pfl, "_archive_covers_slot_range", lambda _slots: False)

    def _build(slots):
        loads.append(now[0])
        if len(loads) == 1:
            now[0] += 30.0  # read timeout
            raise OSError("ReadTimeout")
        return pd.DataFrame({"eu_wind_mw": [1.0]}, index=slots[:1])

    monkeypatch.setattr(pfl, "_build_forecast_feature_frame", _build)
    return now, loads


def _load():
    return pfl.build_live_feature_frame_for_slots([datetime(2027, 1, 15, 12)])


def test_prefetch_retries_a_failed_load_whose_pause_ends_before_the_next_cycle(feature_loads):
    now, loads = feature_loads
    lead = 33.0
    now[0] = TICK + PREFETCH_DELAY
    with cache_valid_until(_valid_until(TICK, lead)):
        assert _load() is None
    assert len(loads) == 1

    for quarter in range(1, 6):
        tick = TICK + quarter * QUARTER
        now[0] = tick - lead
        assert _load() is None
        assert len(loads) == 1, f"cycle {quarter} must not load the EU features itself"
        now[0] = tick + PREFETCH_DELAY
        with cache_valid_until(_valid_until(tick, lead)):
            frame = _load()
        if frame is not None:
            break
    # The pause of an hour holds for two more prefetches; the one before its end retries.
    assert quarter == 3
    assert loads[1:] == [tick + PREFETCH_DELAY]


@pytest.mark.parametrize("lead", [LEAD_MIN_SEC, 33.0, LEAD_MAX_SEC])
def test_site_weather_is_requested_every_second_cycle_and_never_inside_one(monkeypatch, lead):
    now = [TICK]
    requests: list[float] = []

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(now[0], tz)

    def _fetch(_lat, _lon, *, forecast_days):
        requests.append(now[0])
        return fixed_surface_weather(
            _Clock.now().replace(hour=0, minute=0, second=0),
            24 * forecast_days,
            irradiance=lambda _h: 0.0,
            temperature=lambda _h: 5.0,
        )

    monkeypatch.setattr(of, "datetime", _Clock)
    monkeypatch.setattr(of, "_fetch_site_weather", _fetch)
    monkeypatch.setattr(of, "_SITE_CACHE", {})
    monkeypatch.setattr(time, "time", lambda: now[0])

    def _read():
        of._site_weather(47.4, 9.7, _Clock.now(), 24)

    for quarter in range(8):
        tick = TICK + quarter * QUARTER
        if quarter:
            now[0] = tick - lead
            before = len(requests)
            _read()
            assert len(requests) == before, "the cycle must not fetch the weather itself"
        now[0] = tick + PREFETCH_DELAY
        with cache_valid_until(_valid_until(tick, lead)):
            _read()
    gaps = [round((b - a) / MINUTE) for a, b in zip(requests, requests[1:])]
    assert gaps == [30, 30, 30]
