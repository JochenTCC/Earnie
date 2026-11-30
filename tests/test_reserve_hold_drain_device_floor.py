"""Hold cost and refill band without idle drain where the device minimum SoC holds the reserve.

Reserve P4 review nit (2026-11-29): when Earnie writes ``set_ess_min_soc`` and the device
minimum covers the reserve floor, the inverter holds the charge and takes its standby power
from outside. The plan already drains nothing there; the hold cost (P2) and the band (P3)
still counted the full drain, so a reserve that pays could be dropped.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from optimizer import battery as bat_mod
from optimizer.ess_min_soc import apply_device_min_soc
from optimizer.reserve_price_floor import (
    BAND_MIN_READING_STEPS,
    BASE_MIN_SOC_KEY,
    FLOOR_SOC_KEY,
    RESERVE_KWH_KEY,
    SOC_READING_RESOLUTION_PCT,
    reserve_floor_band_soc_pct,
    reserve_price_floor,
)

_DT_H = 0.25
_FLOOR = 12.0


def _reserve_battery(drain_kw: float) -> dict:
    return {
        "id": "house",
        "battery_capacity_kwh": 10.0,
        "min_soc": _FLOOR,
        "max_soc": 100.0,
        "efficiency": 1.0,
        bat_mod.IDLE_DRAIN_KEY: drain_kw,
        RESERVE_KWH_KEY: 1.0,
        FLOOR_SOC_KEY: _FLOOR,
        BASE_MIN_SOC_KEY: 2.0,
    }


def _matrix(prices: list[float]) -> list[dict]:
    start = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
    return [
        {"k_act": price, "slot_datetime": start + timedelta(minutes=15 * i)}
        for i, price in enumerate(prices)
    ]


def test_hold_drain_is_zero_at_or_below_the_device_minimum_soc() -> None:
    bat = _reserve_battery(0.4)
    assert bat_mod.idle_drain_hold_kwh(bat, 2.0, held_soc=_FLOOR) == pytest.approx(0.8)
    held = apply_device_min_soc(bat, _FLOOR)
    assert bat_mod.idle_drain_hold_kwh(held, 2.0, held_soc=_FLOOR) == 0.0
    # Above the device floor the battery still drains.
    assert bat_mod.idle_drain_hold_kwh(held, 2.0, held_soc=_FLOOR + 10.0) == pytest.approx(0.8)


def test_a_reserve_the_device_holds_pays_without_the_drain_cost() -> None:
    # Fill at 10 ct, use one slot later at 30 ct. With 10 kW drain the hold costs
    # 10 ct · 2.5 kWh / 1 kWh = 25 ct: 35 > 30, the reserve does not pay.
    bat = _reserve_battery(10.0)
    plain = reserve_price_floor(bat, _matrix([10.0, 30.0]), horizon=2, dt_h=_DT_H)
    assert plain.pays == [False, False]

    held = apply_device_min_soc(bat, _FLOOR)
    covered = reserve_price_floor(held, _matrix([10.0, 30.0]), horizon=2, dt_h=_DT_H)

    assert covered.pays == [False, True]


def test_band_is_the_minimum_when_the_device_holds_the_floor() -> None:
    bat = _reserve_battery(0.6)
    assert reserve_floor_band_soc_pct(bat, dt_h=_DT_H) > BAND_MIN_READING_STEPS
    held = apply_device_min_soc(bat, _FLOOR)
    assert reserve_floor_band_soc_pct(held, dt_h=_DT_H) == pytest.approx(
        BAND_MIN_READING_STEPS * SOC_READING_RESOLUTION_PCT
    )


def test_hold_drain_is_only_the_gap_when_the_device_holds_just_below_the_floor() -> None:
    """Review 2026-11-30: a device value 0.1 % below the reserve floor counted the full
    drain of the hold time again; only the 0.1 % above the device value can drain."""
    bat = _reserve_battery(0.4)
    held = apply_device_min_soc(bat, _FLOOR - 0.1)

    assert bat_mod.idle_drain_hold_kwh(held, 2.0, held_soc=_FLOOR) == pytest.approx(
        0.1 / 100.0 * 10.0
    )
