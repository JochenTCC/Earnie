"""Characterization tests for the complexity wave 1 (group A): current behaviour, pinned.

Covers branches the existing tests leave open in ``data.modeled_temperatures``,
``data.pv_snow.build_groups`` and ``opendata.http.Session.get_json``.
"""
from __future__ import annotations

import pytest
import requests

import config
from data import modeled_temperatures as mt
from data import pv_snow
from opendata import http

# --- data.modeled_temperatures._location_and_timezone ---------------------


@pytest.fixture
def no_config(monkeypatch):
    monkeypatch.setattr(config, "CONFIG", None, raising=False)


@pytest.fixture
def with_config(monkeypatch):
    monkeypatch.setattr(config, "CONFIG", {"x": 1}, raising=False)
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Berlin")


def test_location_skips_non_dicts_and_unknown_types(no_config):
    profile = {
        "consumers": [
            "junk",
            {"type": "battery", "latitude": 1.0, "longitude": 2.0},
            {"type": "thermal_rc", "thermal_rc": {"latitude": 47, "longitude": "13.5"}},
        ]
    }
    assert mt._location_and_timezone(profile) == (47.0, 13.5, "Europe/Vienna")


def test_location_thermal_rc_flat_with_config_timezone(with_config):
    profile = {"consumers": [{"type": "thermal_rc", "latitude": 1, "longitude": 2}]}
    assert mt._location_and_timezone(profile) == (1.0, 2.0, "Europe/Berlin")


def test_location_thermal_rc_own_timezone(no_config):
    profile = {
        "consumers": [
            {"type": "thermal_rc", "latitude": 1, "longitude": 2, "timezone_name": "UTC"}
        ]
    }
    assert mt._location_and_timezone(profile) == (1.0, 2.0, "UTC")


def test_location_thermal_annual_without_coords_falls_to_next(with_config):
    profile = {
        "consumers": [
            {"type": "thermal_annual", "thermal": {"latitude": 1.0}},
            {"type": "thermal_rc", "thermal_rc": {"longitude": 2.0}},
            {
                "type": "thermal_annual",
                "thermal": {"latitude": 3, "longitude": 4, "timezone_name": "Asia/Tokyo"},
            },
        ]
    }
    assert mt._location_and_timezone(profile) == (3.0, 4.0, "Asia/Tokyo")


def test_location_thermal_annual_flat_and_config(with_config):
    profile = {"consumers": [{"type": "thermal_annual", "latitude": 5, "longitude": 6}]}
    assert mt._location_and_timezone(profile) == (5.0, 6.0, "Europe/Berlin")


def test_location_none_without_coords(no_config):
    assert mt._location_and_timezone({"consumers": [{"type": "thermal_rc"}]}) is None
    assert mt._location_and_timezone({}) is None


# --- data.modeled_temperatures.build_modeled_temperature_series -----------


@pytest.fixture
def stubbed_climate(monkeypatch):
    calls: dict[str, list] = {"climate": [], "house": [], "pool": []}
    result = {"climate": ([1.0, 2.0], "T", "W", "G"), "house": ([20.0], [40.0]), "pool": {}}

    def _climate(profile, thermal_annual, lat, lon, timezone, *, hours):
        calls["climate"].append((thermal_annual, lat, lon, timezone, hours))
        return result["climate"]

    def _house(consumer, *, hours, hourly_temperature_c, hourly_collector_wm2=None,
               hourly_solar_gain_kw=None):
        calls["house"].append(
            (consumer["id"], hours, hourly_temperature_c, hourly_collector_wm2,
             hourly_solar_gain_kw)
        )
        return result["house"]

    def _pool(consumer, ambient, *, hours):
        calls["pool"].append((consumer.get("id"), list(ambient), hours))
        return result["pool"].get(consumer.get("id"))

    monkeypatch.setattr(mt, "_climate_for_temperature_chart", _climate)
    monkeypatch.setattr(mt, "_house_year_temps", _house)
    monkeypatch.setattr(mt, "_pool_temps", _pool)
    return calls, result


def _profile():
    return {
        "consumers": [
            {
                "id": "wp",
                "type": "thermal_annual",
                "thermal": {"target_temp_c": 20.5, "latitude": 1, "longitude": 2,
                            "timezone_name": "UTC"},
            },
            {"id": "p1", "type": "thermal_rc", "label": "Garten"},
            {"type": "thermal_rc"},
            {"id": "p3", "type": "thermal_rc"},
        ]
    }


def test_series_all_parts_in_key_order(stubbed_climate):
    calls, result = stubbed_climate
    result["pool"] = {"p1": [10.0], None: [11.0], "p3": []}
    series, labels = mt.build_modeled_temperature_series(_profile(), hours=3)
    assert list(series) == [
        mt.TEMP_HOUSE_SETPOINT, mt.TEMP_AMBIENT, mt.TEMP_HOUSE, mt.TEMP_HEAT_STORAGE,
        "pool_p1", "pool_pool_1",
    ]
    assert series == {
        mt.TEMP_HOUSE_SETPOINT: [20.5] * 3,
        mt.TEMP_AMBIENT: [1.0, 2.0],
        mt.TEMP_HOUSE: [20.0],
        mt.TEMP_HEAT_STORAGE: [40.0],
        "pool_p1": [10.0],
        "pool_pool_1": [11.0],
    }
    assert list(labels) == list(series)
    assert labels["pool_p1"] == "Garten"
    assert labels["pool_pool_1"] == "Pool"
    assert calls["climate"][0][1:] == (1.0, 2.0, "UTC", 3)
    assert calls["house"] == [("wp", 3, "T", "W", "G")]
    assert [c[0] for c in calls["pool"]] == ["p1", None, "p3"]


def test_series_empty_ambient_still_runs_house_but_no_pools(stubbed_climate):
    calls, result = stubbed_climate
    result["climate"] = ([], "T", None, None)
    result["house"] = ([], None)
    series, labels = mt.build_modeled_temperature_series(_profile(), hours=2)
    assert series == {mt.TEMP_HOUSE_SETPOINT: [20.5, 20.5]}
    assert list(labels) == [mt.TEMP_HOUSE_SETPOINT]
    assert len(calls["house"]) == 1
    assert calls["pool"] == []


def test_series_store_without_house(stubbed_climate):
    _calls, result = stubbed_climate
    result["house"] = (None, [30.0])
    series, _labels = mt.build_modeled_temperature_series(_profile(), hours=1)
    assert list(series) == [
        mt.TEMP_HOUSE_SETPOINT, mt.TEMP_AMBIENT, mt.TEMP_HEAT_STORAGE,
    ]


def test_series_no_temp_series_skips_house(stubbed_climate):
    calls, result = stubbed_climate
    result["climate"] = (None, None, None, None)
    series, _labels = mt.build_modeled_temperature_series(_profile(), hours=1)
    assert list(series) == [mt.TEMP_HOUSE_SETPOINT]
    assert calls["house"] == []


def test_series_pool_only_profile(stubbed_climate):
    calls, result = stubbed_climate
    result["pool"] = {"p": [5.0]}
    profile = {"consumers": [{"id": "p", "type": "thermal_rc", "latitude": 1,
                              "longitude": 2, "timezone_name": "UTC", "name": "Becken"}]}
    series, labels = mt.build_modeled_temperature_series(profile, hours=1)
    assert series == {mt.TEMP_AMBIENT: [1.0, 2.0], "pool_p": [5.0]}
    assert labels == {mt.TEMP_AMBIENT: "Außentemperatur", "pool_p": "Becken"}
    assert calls["climate"][0][0] is None
    assert calls["house"] == []


def test_series_without_location_has_no_climate(stubbed_climate, no_config):
    calls, _result = stubbed_climate
    profile = {"consumers": [{"id": "wp", "type": "thermal_annual", "thermal": {}}]}
    series, _labels = mt.build_modeled_temperature_series(profile, hours=1)
    assert series == {mt.TEMP_HOUSE_SETPOINT: [21.5]}
    assert calls["climate"] == [] and calls["house"] == []


# --- data.pv_snow.build_groups ---------------------------------------------


def test_inverter_group_without_inverter_reading_is_unmeasured():
    systems = [
        {"id": "a", "pv_kwp": 4.0, "inverter_id": "inv"},
        {"id": "b", "pv_kwp": 3.0, "inverter_id": "inv"},
    ]
    groups = pv_snow.build_groups(
        ["a"], pv_systems=systems, raw_kw={"a": 1.0, "b": 2.0}, scoped_live_w={}
    )
    assert len(groups) == 1
    g = groups[0]
    assert (g.planes, g.measured_kw, g.expected_kw, g.kwp) == (["a"], None, 1.0, 4.0)
    assert g.source == pv_snow._inv_key("inv")


# --- opendata.http.Session.get_json ----------------------------------------


class _Resp:
    def __init__(self, status, body=None, headers=None, json_exc=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self._json_exc = json_exc

    def json(self):
        if self._json_exc is not None:
            raise self._json_exc
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


def _session(items, sleeps):
    calls = []

    def transport(url, params, timeout_s):
        calls.append(timeout_s)
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    session = http.Session(timeout_s=5.0, transport=transport, attempts=3, base_wait_s=1.0)
    return session, calls


def test_generic_request_exception_is_retried(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(http.time, "sleep", sleeps.append)
    session, calls = _session([requests.RequestException("boom"), _Resp(200, {"v": 1})], sleeps)
    assert session.get_json("https://x.example/a", {}) == {"v": 1}
    assert calls == [5.0, 5.0]
    assert sleeps == [1.0]


def test_invalid_json_retried_with_retry_after_of_that_response(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(http.time, "sleep", sleeps.append)
    bad = _Resp(200, headers={"Retry-After": "4"}, json_exc=requests.JSONDecodeError("x", "y", 0))
    session, _calls = _session([bad, _Resp(200, [1])], sleeps)
    assert session.get_json("https://x.example/a", {}, timeout_s=2) == [1]
    assert sleeps == [4.0]


def test_all_attempts_failing_raise_the_last_error(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(http.time, "sleep", sleeps.append)
    last = requests.RequestException("third")
    session, _calls = _session(
        [_Resp(503), requests.RequestException("second"), last], sleeps
    )
    with pytest.raises(requests.RequestException) as info:
        session.get_json("https://x.example/a", {})
    assert info.value is last
    assert sleeps == [1.0, 2.0]


def test_http_error_with_retry_status_from_raise_for_status_is_retried(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(http.time, "sleep", sleeps.append)

    class _Odd(_Resp):
        def raise_for_status(self):
            raise requests.HTTPError("odd", response=_Resp(503, headers={"Retry-After": "9"}))

    session, _calls = _session([_Odd(200), _Resp(200, "ok")], sleeps)
    assert session.get_json("https://x.example/a", {}) == "ok"
    assert sleeps == [9.0]


def test_http_error_without_response_is_raised(monkeypatch):
    class _NoResp(_Resp):
        def raise_for_status(self):
            raise requests.HTTPError("nores")

    session, _calls = _session([_NoResp(200)], [])
    with pytest.raises(requests.HTTPError, match="nores"):
        session.get_json("https://x.example/a", {})


def test_budget_caps_timeout_and_stops_when_spent(monkeypatch):
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    session, calls = _session([_Resp(200, 1)], [])
    with http.fetch_budget(3.0):
        assert session.get_json("https://x.example/a", {}) == 1
    assert calls[0] <= 3.0
    session2, calls2 = _session([], [])
    with http.fetch_budget(0.0):
        with pytest.raises(http.FetchBudgetExceeded):
            session2.get_json("https://x.example/a", {})
    assert calls2 == []
