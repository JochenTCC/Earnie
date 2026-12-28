"""When the weather forecasts are fetched again, and what a failed request leaves in use."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pandas as pd
import pytest
import requests

from data import outdoor_forecast as of
from data import price_forecast_live as pfl
from opendata import open_meteo
from opendata.refresh import RefreshPolicy, refresh_due
from runtime_store.planning_clock import cache_valid_until
from tests.fixtures.site_weather import fixed_surface_weather

POLICY = RefreshPolicy(
    max_age_s=100.0, max_fallback_age_s=500.0, retry_ahead_s=50.0, retry_in_use_s=80.0
)
START = datetime(2026, 7, 6, 0, 0)
RUN_INTERVAL = timedelta(hours=3)
RUN_DELAY = timedelta(minutes=88)


@pytest.mark.parametrize(
    ("fetched_at", "now", "needed_until", "run_usable_at", "reason"),
    [
        (None, 1000.0, None, None, "empty"),
        (1000.0, 1099.0, None, None, None),
        (1000.0, 1100.0, None, None, "max_age"),
        (1000.0, 1050.0, 1100.0, None, "max_age"),
        (1000.0, 1050.0, 1020.0, None, None),
        (1000.0, 1050.0, None, 1040.0, "new_run"),
        (1000.0, 1050.0, None, 1050.0, "new_run"),
        (1000.0, 1050.0, None, 1051.0, None),
        (1000.0, 1050.0, 1090.0, 1060.0, None),
        (1000.0, 1050.0, None, 1000.0, None),
    ],
)
def test_refresh_due(fetched_at, now, needed_until, run_usable_at, reason):
    due = refresh_due(
        fetched_at, now, POLICY, needed_until=needed_until, run_usable_at=run_usable_at
    )
    assert due == reason


def test_policy_limits_after_a_failure():
    assert POLICY.usable_after_failure(1000.0, 1499.0)
    assert not POLICY.usable_after_failure(1000.0, 1500.0)
    assert not POLICY.retry_pending(None, 1000.0, ahead=True)
    assert POLICY.retry_pending(1000.0, 1049.0, ahead=True)
    assert not POLICY.retry_pending(1000.0, 1050.0, ahead=True)
    assert POLICY.retry_pending(1000.0, 1079.0, ahead=False)
    assert not POLICY.retry_pending(1000.0, 1080.0, ahead=False)


class _MetaSession:
    def __init__(self, payload) -> None:
        self.payload = payload
        self.urls: list[str] = []

    def get_json(self, url, _params):
        self.urls.append(url)
        return self.payload


def test_model_run_from_the_published_metadata():
    session = _MetaSession(
        {
            "last_run_initialisation_time": 1798383600,
            "last_run_availability_time": 1798388893,
            "update_interval_seconds": 10800,
        }
    )
    run = open_meteo.model_run(session, open_meteo.MODEL_ICON_D2)
    assert session.urls == ["https://api.open-meteo.com/data/dwd_icon_d2/static/meta.json"]
    assert run.usable_at == 1798388893 + 600
    assert run.next_expected_at == 1798388893 + 600 + 10800


@pytest.mark.parametrize("payload", [{}, [], None, {"last_run_availability_time": None}])
def test_incomplete_run_metadata_fails_loud(payload):
    with pytest.raises(ValueError, match="dwd_icon_d2"):
        open_meteo.model_run(_MetaSession(payload), open_meteo.MODEL_ICON_D2)


class _Site:
    """Weather service with a movable clock; counts forecast and metadata requests."""

    def __init__(self, clock) -> None:
        self.clock = clock
        self.fetches: list[datetime] = []
        self.meta_requests = 0
        self.error: Exception | None = None
        self.meta_error: Exception | None = None

    @property
    def now(self) -> datetime:
        return self.clock.now.return_value

    @now.setter
    def now(self, moment: datetime) -> None:
        self.clock.now.return_value = moment

    def fetch(self, _lat, _lon, *, forecast_days):
        self.fetches.append(self.now)
        if self.error is not None:
            raise self.error
        base = float(len(self.fetches))
        return fixed_surface_weather(
            self.now.replace(hour=0, minute=0),
            24 * forecast_days,
            irradiance=lambda _h: base,
            temperature=lambda _h: base,
        )

    def model_run(self, _session, _model):
        self.meta_requests += 1
        if self.meta_error is not None:
            raise self.meta_error
        available = START - timedelta(days=1) + RUN_DELAY
        while available + RUN_INTERVAL <= self.now:
            available += RUN_INTERVAL
        return open_meteo.ModelRun(
            available_at=available.timestamp(), interval_s=RUN_INTERVAL.total_seconds()
        )

    def read(self, horizon: int = 24) -> float:
        return of.get_hourly_outdoor_forecast_c(
            horizon=horizon, latitude=47.4, longitude=9.7, start=self.now
        )[0]

    def prefetch(self, needed_until: datetime) -> float:
        with cache_valid_until(needed_until):
            return self.read()


@pytest.fixture
def site(monkeypatch):
    of._SITE_CACHE.clear()
    monkeypatch.setattr(of, "_model_run_watch", of._ModelRunWatch())
    with patch.object(of, "datetime") as clock:
        clock.now.return_value = START
        clock.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
        service = _Site(clock)
        monkeypatch.setattr(of, "_fetch_site_weather", service.fetch)
        monkeypatch.setattr(of.open_meteo, "model_run", service.model_run)
        yield service
    of._SITE_CACHE.clear()


def _forecast_ages_over_a_day(site) -> list[timedelta]:
    ages = []
    for index in range(96):
        start = START + timedelta(minutes=15 * index)
        site.now = start
        site.read()
        ages.append(site.now - site.fetches[-1])
        site.now = start + timedelta(minutes=1, seconds=30)
        site.prefetch(start + timedelta(minutes=17))
    return ages


def test_a_normal_day_stays_within_35_requests(site):
    ages = _forecast_ages_over_a_day(site)
    assert 24 <= len(site.fetches) <= 35
    assert max(ages) <= timedelta(minutes=60)
    assert site.meta_requests <= 12


def test_only_the_prefetch_loads_after_the_first_cycle(site):
    _forecast_ages_over_a_day(site)
    assert all(moment.minute % 15 == 1 for moment in site.fetches[1:])


def test_every_model_run_is_fetched_within_a_cycle(site):
    _forecast_ages_over_a_day(site)
    usable = START + RUN_DELAY + timedelta(minutes=10)
    while usable + timedelta(minutes=16) < START + timedelta(days=1):
        assert any(usable <= at <= usable + timedelta(minutes=16) for at in site.fetches), usable
        usable += RUN_INTERVAL


def test_missing_run_metadata_leaves_the_age_limit_and_warns_once(site, caplog):
    site.meta_error = requests.ConnectionError("down")
    with caplog.at_level(logging.WARNING, logger="data.outdoor_forecast"):
        ages = _forecast_ages_over_a_day(site)
    assert len(site.fetches) == 24
    assert max(ages) <= timedelta(minutes=60)
    assert [r for r in caplog.records if "Laufzeiten" in r.getMessage()] == caplog.records[:1]


def test_reads_outside_the_prefetch_never_ask_for_the_model_run(site):
    site.read()
    site.now = START + timedelta(minutes=50)
    site.read()
    assert site.meta_requests == 0


def test_failed_request_uses_the_stored_forecast_and_names_its_age(site, caplog):
    first = site.read()
    site.error = requests.HTTPError("503")
    site.now = START + timedelta(hours=1, minutes=30)
    with caplog.at_level(logging.WARNING, logger="data.outdoor_forecast"):
        assert site.read() == first
    assert "90 min" in caplog.text and "503" in caplog.text


@pytest.mark.parametrize(("ahead", "wait"), [(True, 10), (False, 30)])
def test_next_attempt_follows_after_the_wait(site, ahead, wait):
    def _read():
        return site.prefetch(site.now + timedelta(minutes=1)) if ahead else site.read()

    site.read()
    site.error = requests.HTTPError("503")
    failed = START + timedelta(hours=2)
    for minutes in (0, 5, wait - 1):
        site.now = failed + timedelta(minutes=minutes)
        _read()
    assert len(site.fetches) == 2
    site.error = None
    site.now = failed + timedelta(minutes=wait)
    assert _read() == 3.0


def test_during_an_outage_only_the_prefetch_tries_again(site):
    site.read()
    site.error = requests.HTTPError("503")
    for index in range(4, 23):
        start = START + timedelta(minutes=15 * index)
        site.now = start + timedelta(minutes=1)
        site.prefetch(start + timedelta(minutes=17))
        before = len(site.fetches)
        site.now = start + timedelta(minutes=14, seconds=30)
        site.read()
        assert len(site.fetches) == before
    assert len(site.fetches) == 1 + 19


def test_stored_forecast_older_than_six_hours_is_not_used(site):
    first = site.read()
    site.error = requests.HTTPError("503")
    site.now = START + timedelta(hours=5, minutes=55)
    assert site.read() == first
    site.now = START + timedelta(hours=6)
    with pytest.raises(requests.HTTPError):
        site.read()


def test_failed_request_for_a_longer_span_is_not_covered_up(site):
    site.read()
    site.error = requests.HTTPError("503")
    with pytest.raises(requests.HTTPError):
        site.read(horizon=24 * 9)
    assert site.read() == 1.0


DAY = date(2026, 7, 6)
NEXT_DAY = date(2026, 7, 7)


class _Feed:
    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None

    def __call__(self) -> pd.DataFrame:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return pd.DataFrame({"v": [self.calls]})


@pytest.fixture
def eu_clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(pfl.time, "time", lambda: now[0])
    pfl._feature_input_cache.clear()
    yield now
    pfl._feature_input_cache.clear()


def _eu(feed, kind=pfl.KIND_FORECAST_WEATHER, end=NEXT_DAY) -> int:
    return int(pfl._cached_feature_input(kind, DAY, end, feed)["v"].iloc[0])


def test_eu_weather_is_fetched_after_three_hours_or_for_another_span(eu_clock):
    feed = _Feed()
    assert _eu(feed) == 1
    eu_clock[0] += 3 * 3600 - 1
    assert _eu(feed) == 1
    assert _eu(feed, end=date(2026, 7, 8)) == 2
    eu_clock[0] += 1
    assert _eu(feed) == 3


def test_eu_weather_failure_uses_the_stored_forecast_up_to_six_hours(eu_clock, caplog):
    feed = _Feed()
    _eu(feed)
    feed.error = requests.HTTPError("503")
    eu_clock[0] += 4 * 3600
    with caplog.at_level(logging.WARNING, logger="data.price_forecast_live"):
        assert _eu(feed) == 1
        assert _eu(feed) == 1
    assert feed.calls == 2
    assert len(caplog.records) == 1 and "240 min" in caplog.text
    eu_clock[0] += 1799
    assert _eu(feed) == 1
    assert feed.calls == 2
    eu_clock[0] += 1
    assert _eu(feed) == 1
    assert feed.calls == 3
    eu_clock[0] += 2 * 3600
    with pytest.raises(requests.HTTPError):
        _eu(feed)


def _hourly_eu(first: date, days: int) -> pd.DataFrame:
    index = pd.date_range(first, periods=24 * days, freq="h", tz="Europe/Vienna")
    return pd.DataFrame({"v": range(24 * days)}, index=index)


def _down() -> pd.DataFrame:
    raise requests.HTTPError("503")


def _read_span(first: date, stop: date, fetch) -> pd.DataFrame:
    return pfl._cached_feature_input(pfl.KIND_FORECAST_WEATHER, first, stop, fetch)


def test_eu_weather_failure_uses_a_stored_forecast_that_covers_the_span(eu_clock):
    _read_span(DAY, date(2026, 7, 9), lambda: _hourly_eu(DAY, 3))
    eu_clock[0] += 600
    for _ in range(2):
        frame = _read_span(NEXT_DAY, date(2026, 7, 8), _down)
        assert list(frame["v"]) == list(range(24, 48))
    with pytest.raises(requests.HTTPError):
        _read_span(NEXT_DAY, date(2026, 7, 10), _down)
    eu_clock[0] += 6 * 3600
    with pytest.raises(requests.HTTPError):
        _read_span(NEXT_DAY, date(2026, 7, 8), _down)


@pytest.mark.parametrize("kind", [pfl.KIND_ARCHIVE_WEATHER, pfl.KIND_ARCHIVE_POWER])
def test_archive_inputs_keep_45_minutes_and_fail_loud(eu_clock, kind):
    feed = _Feed()
    _eu(feed, kind)
    eu_clock[0] += 45 * 60 - 1
    assert _eu(feed, kind) == 1
    feed.error = requests.HTTPError("503")
    eu_clock[0] += 1
    with pytest.raises(requests.HTTPError):
        _eu(feed, kind)
