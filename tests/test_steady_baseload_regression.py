"""Base load the plan starts with while the grid meter is late (``steady_baseload_kw``).

Found 2026-12-25 on a live site: the car started to charge, the grid meter followed about 50 s
later, and a cycle in between planned the current slot with a base load of 0.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from data import live_consumption as lc
from live_cycle import inputs
from runtime_store import power_interval_sampler as sampler

_NOW = datetime(2026, 1, 1, 17, 29, 28, tzinfo=timezone.utc)


def _snapshot(house: float, **devices: float) -> dict:
    return lc.build_consumption_snapshot(
        {"house": house, "pv": 0.0, "grid": house, "battery": 0.0}, devices
    )


def _samples(*rows: tuple[float, float], **others: float) -> list[dict]:
    return [_snapshot(house, car=car, **others) for house, car in rows]


_CAR_OFF = [(0.65, 0.0)] * 8
_CAR_ON = [(2.15, 1.49)] * 8


def test_a_car_that_starts_does_not_empty_the_base_load():
    late = _samples(*_CAR_OFF, (0.64, 1.49))
    assert _snapshot(0.64, car=1.49)["baseload_kw"] == 0.0  # what the plan got before
    assert lc.steady_baseload_kw(_snapshot(0.64, car=1.49), late) == pytest.approx(0.65)


def test_a_car_that_stops_does_not_fill_the_base_load():
    assert _snapshot(2.14, car=0.0)["baseload_kw"] == 2.14
    assert lc.steady_baseload_kw(_snapshot(2.14, car=0.0), _samples(*_CAR_ON)) == pytest.approx(0.66)


def test_a_load_that_stays_reaches_the_plan():
    oven = _samples(*[(0.6, 0.0)] * 4, *[(2.6, 0.0)] * 5)
    assert lc.steady_baseload_kw(_snapshot(2.6, car=0.0), oven) == pytest.approx(2.6)


def test_devices_that_always_take_more_than_the_house_keep_the_forecast():
    """A heat pump without a meter counts with its nominal power."""
    assert lc.steady_baseload_kw(_snapshot(1.5, car=1.9), _samples(*[(1.5, 1.9)] * 8)) is None
    assert lc.steady_baseload_kw(_snapshot(1.5, car=1.9), []) is None


def test_a_small_minus_is_meter_tolerance():
    assert lc.steady_baseload_kw(_snapshot(1.4, car=1.5), []) == 0.0


def test_a_device_without_a_meter_does_not_hide_the_samples():
    """The samples hold measured devices only; the cycle lists the others with 0 kW."""
    now = _snapshot(0.64, car=1.49, unmeasured=0.0)
    assert lc.steady_baseload_kw(now, _samples(*_CAR_OFF)) == pytest.approx(0.65)


def test_samples_without_a_running_device_are_not_compared():
    now = _snapshot(3.0, car=0.0, pool=2.5)
    assert lc.steady_baseload_kw(now, _samples(*[(3.0, 0.0)] * 8)) == pytest.approx(0.5)


def test_samples_of_a_meter_outage_do_not_empty_the_base_load():
    """All meters at exactly 0 is an outage, not a house without load (review 2026-12-25)."""
    outage = _samples(*[(0.0, 0.0)] * 6)
    assert lc.steady_baseload_kw(_snapshot(2.0, car=0.0), outage) == pytest.approx(2.0)


def test_without_devices_the_reading_of_now_counts():
    assert lc.steady_baseload_kw(_snapshot(2.0), _samples(*_CAR_OFF)) == 2.0


def _note(tmp_path, seconds_ago: float, snapshot: dict) -> str:
    path = str(tmp_path / "sampler.json")
    sampler.note_decision_sample(
        snapshot, now=_NOW - timedelta(seconds=seconds_ago), state_path=path
    )
    return path


def test_recent_samples_leave_out_old_and_future_ones(tmp_path):
    for ago in (400, 200, 10, -30):
        path = _note(tmp_path, ago, _snapshot(float(ago)))
    recent = sampler.recent_samples(300, now=_NOW, state_path=path)
    assert [s["house_kw"] for s in recent] == [200.0, 10.0]


def test_a_cycle_that_closes_the_slot_first_still_sees_the_last_minutes(tmp_path):
    """Review 2026-12-25: without early start the close dropped every sample before the plan."""
    end = _NOW.replace(minute=30, second=0)
    path = str(tmp_path / "sampler.json")
    for ago in range(840, 0, -30):
        sampler.note_decision_sample(
            _snapshot(2.15, car=1.49), now=end - timedelta(seconds=ago), state_path=path
        )
    sampler.finalize_closed_interval(
        end - timedelta(minutes=15),
        state_path=path,
        read_energy=lambda: None,
        now=end + timedelta(seconds=2),
    )
    assert sampler.latest_sample(state_path=path) is None  # the closed slot stays closed
    recent = sampler.recent_samples(
        lc.STEADY_BASELOAD_WINDOW_SEC, now=end + timedelta(seconds=3), state_path=path
    )
    assert len(recent) == 9
    assert lc.steady_baseload_kw(_snapshot(2.14, car=0.0), recent) == pytest.approx(0.66)


@pytest.mark.parametrize("house, car, samples, expected", [
    (0.64, 1.49, _CAR_OFF, 0.65),
    (2.14, 0.0, _CAR_ON, 0.66),
    (1.0, 1.9, [(1.0, 1.9)] * 8, 0.4),  # the forecast
])
def test_the_cycle_plans_with_the_steady_base_load(monkeypatch, caplog, house, car, samples, expected):
    power = {"house": house, "pv": 0.0, "grid": house, "battery": 0.0}
    monkeypatch.setattr(inputs.ehal_live, "read_live_power_kw", lambda: power)
    monkeypatch.setattr(inputs.ehal_live, "is_ehal_network_backend", lambda: False)
    monkeypatch.setattr(inputs.ehal_live, "fetch_flexible_consumers_live_kw", lambda: {"car": car})
    monkeypatch.setattr(sampler, "recent_samples", lambda _sec: _samples(*samples))
    monkeypatch.setattr(lc.config, "get_flexible_consumers", lambda *_a, **_k: [{"id": "car"}])
    matrix = [{"expected_p_act": 0.4, "expected_p_pv": 0.0, "expected_flex_kw": {}}]
    with caplog.at_level(logging.INFO, logger="main"):
        _power, _flex, planned = inputs._apply_live_snapshot(matrix)
    assert planned[0]["expected_p_act"] == pytest.approx(expected)
    assert planned[0]["expected_p_total"] == pytest.approx(expected + car)
    assert "Grundlast" in caplog.text
