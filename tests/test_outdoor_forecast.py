"""Open-Meteo-Außentemperatur-Prognose."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from data import outdoor_forecast as of
from data.solar_horizon import HorizonProfile
from tests.fixtures.site_weather import fixed_surface_weather


def test_required_forecast_days_short_horizon_same_day():
    start = datetime(2026, 7, 6, 14, 0, 0)
    with patch.object(of, "datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 7, 6, 14, 0, 0)
        mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
        assert of._required_forecast_days(start, 24) == 2


def test_required_forecast_days_sunset_horizon_spans_third_day():
    start = datetime(2026, 7, 6, 14, 0, 0)
    with patch.object(of, "datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 7, 6, 14, 0, 0)
        mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
        assert of._required_forecast_days(start, 40) == 3


def test_required_forecast_days_capped_at_api_maximum():
    start = datetime(2026, 7, 6, 12, 0, 0)
    with patch.object(of, "datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 7, 6, 12, 0, 0)
        mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
        assert of._required_forecast_days(start, 24 * 20) == 16


def _hourly_payload(start: datetime, hours: int) -> list[tuple[datetime, float]]:
    return [
        (start + timedelta(hours=offset), 20.0 + offset * 0.1)
        for offset in range(hours)
    ]


def test_map_to_horizon_40h_with_three_day_fetch():
    start = datetime(2026, 7, 6, 14, 0, 0)
    hourly = _hourly_payload(datetime(2026, 7, 6, 0, 0, 0), 72)

    vector = of._map_to_horizon(hourly, start, 40)

    assert len(vector) == 40
    assert vector[-1] == round(20.0 + 53 * 0.1, 3)


@pytest.fixture
def frozen_now():
    """Clock of the module at 2026-07-06 14:00, empty site cache; the mock moves the clock."""
    of._SITE_CACHE.clear()
    with patch.object(of, "datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 7, 6, 14, 0, 0)
        mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
        yield mock_dt
    of._SITE_CACHE.clear()


@pytest.fixture
def fetched_days(monkeypatch):
    """``forecast_days`` of every site request; each answer starts at local midnight today."""
    days: list[int] = []

    def _fetch(_lat, _lon, *, forecast_days):
        days.append(forecast_days)
        return fixed_surface_weather(
            of.datetime.now().replace(hour=0),
            24 * forecast_days,
            irradiance=lambda h: float(h),
            temperature=lambda h: 20.0 + h * 0.1,
        )

    monkeypatch.setattr(of, "_fetch_site_weather", _fetch)
    return days


def _temps(horizon: int, start: datetime = datetime(2026, 7, 6, 14)) -> list[float]:
    return of.get_hourly_outdoor_forecast_c(
        horizon=horizon, latitude=47.4, longitude=9.7, start=start
    )


def _tilted(horizon: int, *, tilt: float = 30.0, azimuth: float = 0.0, shading=None) -> list[float]:
    return of.get_hourly_tilted_irradiance_forecast_wm2(
        horizon=horizon, tilt_deg=tilt, azimuth_deg=azimuth, latitude=47.4, longitude=9.7,
        start=datetime(2026, 7, 6, 14), shading=shading,
    )


def test_one_request_serves_surfaces_horizons_and_temperature(frozen_now, fetched_days):
    wall = HorizonProfile(points=((-180.0, 60.0), (0.0, 60.0)))
    assert len(_temps(24)) == 24
    assert len(_temps(96)) == 96
    for tilt, azimuth in ((30.0, 0.0), (90.0, -90.0), (90.0, 90.0)):
        assert len(_tilted(40, tilt=tilt, azimuth=azimuth)) == 40
    assert len(_tilted(120, shading=wall)) == 120

    assert fetched_days == [7]


def test_site_is_fetched_again_after_35_minutes(frozen_now, fetched_days):
    _temps(24)
    frozen_now.now.return_value = datetime(2026, 7, 6, 14, 34)
    _temps(24)
    assert fetched_days == [7]
    frozen_now.now.return_value = datetime(2026, 7, 6, 14, 35)
    _temps(24)
    assert fetched_days == [7, 7]


def test_prefetch_refreshes_an_entry_that_expires_before_the_cycle(frozen_now, fetched_days):
    from runtime_store.planning_clock import cache_valid_until

    _temps(24)
    frozen_now.now.return_value = datetime(2026, 7, 6, 14, 29)
    with cache_valid_until(datetime(2026, 7, 6, 14, 36)):
        _temps(24)
    assert fetched_days == [7, 7]


def test_a_longer_horizon_extends_the_span_while_it_is_needed(frozen_now, fetched_days):
    _temps(24)
    _temps(24 * 9)
    _temps(24)
    assert fetched_days == [7, 10]
    # After the refresh the short caller already asks for the long span: no request in turns.
    frozen_now.now.return_value = datetime(2026, 7, 6, 14, 45)
    _temps(24)
    _temps(24 * 9)
    assert fetched_days == [7, 10, 10]
    # Nobody asks for the long span any more: one more long request, then 7 days again.
    for moment in (datetime(2026, 7, 6, 15, 30), datetime(2026, 7, 6, 16, 15)):
        frozen_now.now.return_value = moment
        _temps(24)
    assert fetched_days == [7, 10, 10, 10, 7]


def test_the_span_counts_from_the_day_of_the_request(frozen_now, fetched_days):
    frozen_now.now.return_value = datetime(2026, 7, 6, 23, 50)
    _temps(24)
    # Ten minutes later the seventh day from today is not in the stored answer.
    frozen_now.now.return_value = datetime(2026, 7, 7, 0, 5)
    assert len(_temps(24 * 7, start=datetime(2026, 7, 7))) == 24 * 7
    assert fetched_days == [7, 7]


def test_failed_request_is_not_stored(frozen_now, fetched_days, monkeypatch):
    working = of._fetch_site_weather

    def _down(*_a, **_k):
        raise OSError("Open-Meteo nicht erreichbar")

    monkeypatch.setattr(of, "_fetch_site_weather", _down)
    with pytest.raises(OSError):
        _temps(24)
    monkeypatch.setattr(of, "_fetch_site_weather", working)
    assert len(_temps(24)) == 24


VIENNA = "Europe/Vienna"


def _utc_payload(first_utc: str, temps: list[float | None], **irradiance) -> dict:
    """Open-Meteo answer from ``first_utc``; irradiance variables default to 0 W/m²."""
    first = datetime.fromisoformat(first_utc)
    hourly = {
        "time": [
            (first + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(len(temps))
        ],
        **{var: [0.0] * len(temps) for var in of.SITE_HOURLY_VARS},
    }
    return {"hourly": {**hourly, of.HOURLY_TEMP_VAR: temps, **irradiance}}


def _local(payload: dict, var: str = of.HOURLY_TEMP_VAR) -> list[tuple[datetime, float]]:
    weather = of._site_weather_from_payload(payload, 47.4, 9.7)
    return of._local_hourly(weather.stamps_utc, weather.series[var], timezone=VIENNA)


def test_fetch_requests_utc_with_one_past_day_and_one_extra_forecast_day():
    seen: dict = {}

    def _transport(_url, params, _timeout_s):
        seen.update(params)
        return of._ReplayedResponse(_utc_payload("2026-10-24T00:00", [1.0, 2.0]))

    with patch.object(of, "_shadow_transport", _transport):
        of._fetch_site_weather(47.4, 9.7, forecast_days=7)

    # A zone name would make Open-Meteo apply ONE fixed UTC offset to the whole response.
    assert seen["timezone"] == "UTC"
    # The first local hours of a day belong to the previous UTC day, the last ones to the
    # same UTC day: one past day and one extra forecast day keep the local range covered.
    assert seen["past_days"] == 1
    assert seen["forecast_days"] == 8
    assert seen["hourly"] == (
        "temperature_2m,shortwave_radiation,direct_normal_irradiance,diffuse_radiation,"
        "cloud_cover"
    )
    assert "tilt" not in seen and "azimuth" not in seen


@pytest.mark.parametrize("var", of.SITE_HOURLY_VARS)
def test_answer_with_a_missing_or_short_variable_fails_loud(var):
    payload = _utc_payload("2026-10-24T00:00", [1.0, 2.0])
    payload["hourly"][var] = [1.0]
    with pytest.raises(ValueError, match=var):
        of._site_weather_from_payload(payload, 47.4, 9.7)
    del payload["hourly"][var]
    with pytest.raises(ValueError, match=var):
        of._site_weather_from_payload(payload, 47.4, 9.7)


@pytest.fixture
def site_cache(monkeypatch):
    monkeypatch.setattr(of.config, "get", lambda key, **_kw: {"LATITUDE": 47.4, "LONGITUDE": 9.7}[key])
    of._SITE_CACHE.clear()

    def _hold(payload: dict) -> None:
        weather = of._site_weather_from_payload(payload, 47.4, 9.7)
        of._SITE_CACHE[(47.4, 9.7)] = of._CachedSite(datetime(2026, 10, 24), 7, weather, 2)

    yield _hold
    of._SITE_CACHE.clear()


_NOON = datetime(2026, 10, 24, 12, 20, tzinfo=timezone.utc)


def test_known_cloud_cover_comes_from_the_held_forecast(site_cache):
    clouds = [float(i) for i in range(24)]
    clouds[13] = None
    site_cache(_utc_payload("2026-10-24T00:00", [1.0] * 24, cloud_cover=clouds))
    assert of.known_cloud_cover_pct(_NOON) == {
        f"2026-10-24T{h}:00:00+00:00": float(h) for h in (12, 14, 15)
    }


def test_known_cloud_cover_never_fetches(site_cache):
    with patch.object(of, "_fetch_site_weather") as fetch:
        assert of.known_cloud_cover_pct(_NOON) == {}
    fetch.assert_not_called()


@pytest.mark.parametrize("clouds", [None, [50.0]])
def test_missing_cloud_cover_does_not_fail_the_weather(site_cache, clouds):
    payload = _utc_payload("2026-10-24T00:00", [1.0, 2.0])
    if clouds:
        payload["hourly"]["cloud_cover"] = clouds
    site_cache(payload)
    assert of.known_cloud_cover_pct(datetime(2026, 10, 24, tzinfo=timezone.utc)) == {}
    assert [value for _stamp, value in _local(payload)] == [1.0, 2.0]


def test_an_unfilled_hour_fails_only_for_the_reader_of_that_hour(monkeypatch):
    """The span is longer than most callers need: a gap on a later day, or in the irradiance,
    must not take the temperature of the next hours away."""
    payload = _utc_payload(
        "2026-07-06T00:00", [1.0, 2.0, 3.0, None], direct_normal_irradiance=[0.0, None, 0.0, 0.0]
    )
    weather = of._site_weather_from_payload(payload, 47.4, 9.7)
    monkeypatch.setattr(of, "_site_weather", lambda *_a: weather)
    monkeypatch.setattr(of.config, "get_planning_timezone", lambda: "UTC")
    start = datetime(2026, 7, 6)
    where = dict(latitude=47.4, longitude=9.7, start=start)

    assert of.get_hourly_outdoor_forecast_c(horizon=3, **where) == [1.0, 2.0, 3.0]
    with pytest.raises(ValueError, match="keine Temperatur für 2026-07-06T03"):
        of.get_hourly_outdoor_forecast_c(horizon=4, **where)
    surface = dict(tilt_deg=30.0, azimuth_deg=0.0, **where)
    assert of.get_hourly_tilted_irradiance_forecast_wm2(horizon=1, **surface) == [0.0]
    with pytest.raises(ValueError, match="keine Einstrahlung .*für 2026-07-06T01"):
        of.get_hourly_tilted_irradiance_forecast_wm2(horizon=2, **surface)


def test_forecast_days_with_utc_window_stay_within_the_api_maximum():
    assert of.utc_forecast_params(16)["forecast_days"] == 16


def test_utc_stamps_become_planning_wall_clock_per_timestamp_over_the_autumn_change():
    # 2026-10-25: CEST -> CET at 03:00 local; 00:00 UTC and 01:00 UTC are both 02:00 local.
    payload = _utc_payload("2026-10-24T21:00", [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    parsed = _local(payload)

    assert parsed == [
        (datetime(2026, 10, 24, 23), 0.0),
        (datetime(2026, 10, 25, 0), 1.0),
        (datetime(2026, 10, 25, 1), 2.0),
        (datetime(2026, 10, 25, 2), 3.5),  # repeated hour: mean of both
        (datetime(2026, 10, 25, 3), 5.0),
    ]


def test_utc_stamps_become_planning_wall_clock_per_timestamp_over_the_spring_change():
    # 2026-03-29: CET -> CEST at 02:00 local; 01:00 UTC is already 03:00 local.
    payload = _utc_payload("2026-03-28T23:00", [0.0, 1.0, 2.0])
    parsed = _local(payload)

    assert parsed == [
        (datetime(2026, 3, 29, 0), 0.0),
        (datetime(2026, 3, 29, 1), 1.0),
        (datetime(2026, 3, 29, 3), 2.0),
    ]


@pytest.mark.parametrize(
    ("day", "noon_utc_hour", "hours"),
    [(datetime(2026, 3, 29), 10, 24), (datetime(2026, 10, 25), 11, 24)],
    ids=["spring", "autumn"],
)
def test_irradiance_follows_the_sun_on_clock_change_days(monkeypatch, day, noon_utc_hour, hours):
    """The transposition runs on the UTC stamps; only its result moves to the wall clock."""
    first = day - timedelta(days=1)
    payload = _utc_payload(
        first.isoformat(), [5.0] * 72, direct_normal_irradiance=[600.0] * 72
    )
    weather = of._site_weather_from_payload(payload, 47.4, 9.7)
    monkeypatch.setattr(of, "_site_weather", lambda *_a: weather)
    monkeypatch.setattr(of.config, "get_planning_timezone", lambda: VIENNA)

    values = of.get_hourly_tilted_irradiance_forecast_wm2(
        horizon=hours, tilt_deg=30.0, azimuth_deg=0.0, latitude=47.4, longitude=9.7, start=day
    )
    by_utc = dict(zip(weather.stamps_utc, weather.tilted_wm2(30, 0, None)))

    # Local 12:00 is 10:00 UTC in CEST and 11:00 UTC in CET, on both sides of the change.
    assert values[12] == round(by_utc[day.replace(hour=noon_utc_hour)], 3) > 300.0
    # The first hour of the day still has the offset from before the change.
    before = timedelta(hours=1 if day.month == 3 else 2)
    assert values[0] == round(by_utc[day - before], 3)
    assert len(values) == hours


def test_map_to_horizon_skipped_spring_hour_takes_the_next_existing_hour():
    hourly = [
        (datetime(2026, 3, 29, 0), 0.0),
        (datetime(2026, 3, 29, 1), 1.0),
        (datetime(2026, 3, 29, 3), 2.0),
        (datetime(2026, 3, 29, 4), 3.0),
    ]
    with patch.object(of.config, "get_planning_timezone", return_value=VIENNA):
        vector = of._map_to_horizon(hourly, datetime(2026, 3, 29, 1), 4)

    assert vector == [1.0, 2.0, 2.0, 3.0]


def test_replay_serves_recorded_forecast_and_skips_the_network():
    recorded = {"values_c": [1.0, 2.0, 3.0, 4.0], "source": "open_meteo"}
    with of.replay_outdoor_forecast(recorded):
        with patch.object(of, "get_hourly_outdoor_forecast_c") as fetch:
            series, source = of.get_outdoor_forecast_with_fallback(
                horizon=2, fallback_ambient_c=9.0
            )
    fetch.assert_not_called()
    assert series == [1.0, 2.0]
    assert source == "open_meteo"


def test_replay_without_recorded_forecast_fails_loud():
    with of.replay_outdoor_forecast(None):
        with pytest.raises(ValueError, match="outdoor_forecast"):
            of.get_outdoor_forecast_with_fallback(horizon=2, fallback_ambient_c=9.0)


def test_open_cycle_keeps_the_longest_fetched_series():
    of.close_forecast_capture()
    of.open_forecast_capture()
    try:
        with patch.object(of, "get_hourly_outdoor_forecast_c", side_effect=[[8.0, 9.0], [8.0, 9.0, 10.0]]):
            of.get_outdoor_forecast_with_fallback(horizon=2, fallback_ambient_c=9.0)
            of.get_outdoor_forecast_with_fallback(horizon=3, fallback_ambient_c=9.0)
        bucket = of.close_forecast_capture()
    finally:
        of.close_forecast_capture()
    assert bucket == {"values_c": [8.0, 9.0, 10.0], "source": "open_meteo"}


def test_map_to_horizon_still_rejects_a_genuinely_missing_hour():
    hourly = [(datetime(2026, 7, 6, 10), 1.0), (datetime(2026, 7, 6, 12), 2.0)]
    with patch.object(of.config, "get_planning_timezone", return_value=VIENNA):
        with pytest.raises(ValueError, match="keine Temperatur"):
            of._map_to_horizon(hourly, datetime(2026, 7, 6, 10), 3)
