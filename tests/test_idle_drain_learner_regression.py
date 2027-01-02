"""Regression: the learned idle drain counts the whole hold time, not only fast drops of the reading."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta

import pytest

from runtime_store import idle_drain_learner as learner

T0 = datetime(2026, 12, 1, 0, 0)
CAPACITY_KWH = 15.0


def _observe(path, minute: float, soc: float, kw: float = 0.0, **overrides):
    params = {"battery_id": "haus", "capacity_kwh": CAPACITY_KWH, "hold_power_kw": 0.1, "floor_soc_pct": 5.0}
    params.update(overrides)
    return learner.observe_sample(
        {"ts": (T0 + timedelta(minutes=minute)).isoformat(), "soc_percent": soc, "battery_kw": kw},
        state_path=str(path),
        **params,
    )


def _run(path, hours: float, drain_at, *, blip_every_min: int | None = None, soc: float = 90.0, **overrides):
    start = soc
    for minute in range(int(hours * 60) + 1):
        kw = 0.3 if blip_every_min and minute % blip_every_min == 0 else 0.0
        _observe(path, minute, math.floor(soc), kw, **overrides)
        soc -= drain_at(minute / 60.0) / 60.0 / CAPACITY_KWH * 100.0
    return (start - soc) / 100.0 * CAPACITY_KWH / hours


def _learned(path):
    return learner.learned_idle_drain(str(path))


def test_slow_phases_count_as_much_as_fast_ones(tmp_path):
    path = tmp_path / "l.json"
    true_kw = _run(path, 96, lambda hour: 0.16 if int(hour) // 6 % 2 == 0 else 0.03, blip_every_min=90)
    assert true_kw == pytest.approx(0.095, abs=0.001)
    assert _learned(path)["drain_kw"] == pytest.approx(true_kw, abs=0.012)


def test_a_battery_that_keeps_its_charge_is_learned_as_no_drain(tmp_path):
    path = tmp_path / "l.json"
    _run(path, 30, lambda _hour: 0.0)
    assert _learned(path)["drain_kw"] == 0.0


def test_no_value_before_enough_hold_time(tmp_path):
    path = tmp_path / "l.json"
    _run(path, 20, lambda _hour: 0.15)
    result = _learned(path)
    assert result["drain_kw"] is None
    assert result["hold_hours"] == pytest.approx(19.9, abs=0.1)


def test_charge_discharge_and_the_minutes_after_it_do_not_count(tmp_path):
    path = tmp_path / "l.json"
    for minute in range(61):
        _observe(path, minute, 50.0 - minute // 10, kw=1.0)
    for minute in range(61, 65):
        _observe(path, minute, 43.0)
    assert _learned(path)["hold_hours"] == 0.0
    for minute in range(65, 126):
        _observe(path, minute, 43.0)
    assert _learned(path)["hold_hours"] == pytest.approx(59 / 60, abs=0.01)


def test_hold_time_at_the_minimum_soc_does_not_count(tmp_path):
    path = tmp_path / "l.json"
    for minute in range(121):
        _observe(path, minute, 12.0, floor_soc_pct=11.0)
    assert _learned(path)["hold_hours"] == 0.0
    for minute in range(121, 242):
        _observe(path, minute, 12.0, floor_soc_pct=10.0)
    assert _learned(path)["hold_hours"] > 1.9


def test_a_gap_in_the_samples_is_no_hold_time(tmp_path):
    path = tmp_path / "l.json"
    _observe(path, 0, 50.0)
    _observe(path, 60, 45.0)
    assert _learned(path)["hold_hours"] == 0.0


def test_a_reading_that_only_jumps_gives_no_value(tmp_path):
    path = tmp_path / "l.json"
    for minute in range(30 * 60):
        _observe(path, minute, 50.0 if minute < 900 else 45.0)
    result = _learned(path)
    assert result["hold_hours"] > 24
    assert result["drain_kw"] is None and result["coarse_reading"] is True


def test_one_jump_does_not_count_as_drain(tmp_path):
    path = tmp_path / "l.json"
    soc = 90.0
    for minute in range(48 * 60):
        _observe(path, minute, math.floor(soc) - (8 if minute > 1500 else 0))
        soc -= 0.1 / 60.0 / CAPACITY_KWH * 100.0
    assert _learned(path)["drain_kw"] == pytest.approx(0.1, abs=0.006)


def test_a_recalibration_upwards_keeps_the_value(tmp_path):
    path = tmp_path / "l.json"
    for minute in range(48 * 60):
        _observe(path, minute, 60.0 if minute < 600 else 65.0)
    assert _learned(path)["drain_kw"] == 0.0
    assert _learned(path)["coarse_reading"] is False


def test_few_recalibrations_of_a_battery_with_little_drain_keep_the_value(tmp_path):
    path = tmp_path / "l.json"
    for minute in range(48 * 60):
        _observe(path, minute, {0: 60.0, 1: 59.0, 2: 60.0, 3: 59.0, 4: 55.0}[minute // 600])
    assert _learned(path)["coarse_reading"] is False
    assert _learned(path)["drain_kw"] == pytest.approx(0.15 / 48, abs=0.0002)


def test_a_flickering_reading_is_no_drain(tmp_path):
    path = tmp_path / "l.json"
    for minute in range(30 * 60):
        _observe(path, minute, 60.0 - minute // 20 % 2)
    assert _learned(path)["drain_kw"] == pytest.approx(0.0, abs=0.006)


def test_state_with_the_old_episodes_starts_over(tmp_path):
    path = tmp_path / "l.json"
    episode = {"start": "2026-12-01T00:00:00", "drain_kw": 0.16, "hours": 0.9, "floor_pct": 5.0}
    path.write_text(
        json.dumps({"schema_version": 1, "battery_id": "haus", "capacity_kwh": 15.0, "episodes": [episode] * 5}),
        encoding="utf-8",
    )
    assert _learned(path)["drain_kw"] is None
    _observe(path, 0, 50.0)
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["schema_version"] == 2 and "episodes" not in on_disk


def test_only_the_newest_days_are_kept(tmp_path):
    path = tmp_path / "l.json"
    for day in range(learner.MAX_DAYS + 5):
        for minute in range(0, 31, 5):
            _observe(path, day * 1440 + minute, 50.0)
    days = learner.load_state(str(path))["days"]
    assert len(days) == learner.MAX_DAYS
    assert days[-1]["date"] == (T0 + timedelta(days=learner.MAX_DAYS + 4)).date().isoformat()
