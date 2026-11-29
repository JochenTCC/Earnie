"""Idle drain in the MILP where the battery is surely held above its floor.

When a slot's lower energy bound lies above the configured ``min_soc`` (virtual reserve floor,
device minimum SoC ``set_ess_min_soc``), the battery is held above the floor of the idle drain
for that whole slot, so the drain is certain and the plan takes it from the stored energy. A held
bound sinks with the drain (no planned top-up); at the device's minimum SoC (``set_ess_min_soc``)
the inverter holds the charge itself, so there is neither drain nor charge. No new variables
(decision 2026-11-24 against a binary per slot); where the bound is the drain floor the plan
leaves the drain out.
"""
from __future__ import annotations

import pytest

from optimizer import battery as bat
from optimizer.ess_min_soc import DEVICE_MIN_SOC_KEY
from optimizer.milp import milp_horizon_schedule
from optimizer.powerstation_reserve import VIRTUAL_RESERVE_BASE_MIN_SOC_KEY
from tests.test_idle_drain_lp import CAPACITY, DRAIN_KW, DT_H, _matrix

HELD = {
    "id": "haus",
    "battery_capacity_kwh": CAPACITY,
    "max_power_kw": 5.0,
    "min_soc": 20.0,
    VIRTUAL_RESERVE_BASE_MIN_SOC_KEY: 5.0,
    "max_soc": 100.0,
    "efficiency": 0.95,
    "threshold_power": 0.02,
    bat.IDLE_DRAIN_KEY: DRAIN_KW,
}
STEP_PCT = DRAIN_KW * DT_H / CAPACITY * 100.0


def _schedule(soc: float, battery: dict) -> list[dict]:
    return milp_horizon_schedule(
        _matrix([30.0] * 8), soc, battery_params=battery, k_push=0.0, verbose=False, consumers=[]
    )


def test_a_battery_above_a_raised_floor_drains_in_the_plan():
    schedule = _schedule(40.0, HELD)
    socs = [slot["planned_soc_percent"] for slot in schedule]
    assert socs == pytest.approx([40.0 - STEP_PCT * (t + 1) for t in range(8)], abs=0.06)


def test_a_held_reserve_floor_sinks_with_the_drain_without_charging():
    schedule = _schedule(20.0, HELD)
    socs = [slot["planned_soc_percent"] for slot in schedule]
    assert socs == pytest.approx([20.0 - STEP_PCT * (t + 1) for t in range(8)], abs=0.06)
    assert all(slot["milp_plan"]["p_charge"] <= 1e-6 for slot in schedule)


def test_at_the_device_minimum_the_inverter_holds_without_drain_or_charge():
    device = {**HELD, DEVICE_MIN_SOC_KEY: 20.0}
    schedule = _schedule(20.0, device)
    assert [slot["planned_soc_percent"] for slot in schedule] == pytest.approx([20.0] * 8, abs=0.05)
    assert all(slot["milp_plan"]["p_charge"] <= 1e-6 for slot in schedule)
    soc, _ = bat.apply_soc_change(20.0, 0.0, CAPACITY, 0.95, 20.0, 100.0, dt_h=DT_H, **bat.idle_drain_kwargs(device))
    assert soc == pytest.approx(20.0)


def test_free_energy_above_the_device_minimum_keeps_the_drain_out_of_the_plan():
    """Bound at the drain floor: whether the battery stays above it is the plan's choice."""
    device = {**HELD, "min_soc": 12.0, DEVICE_MIN_SOC_KEY: 12.0}
    schedule = _schedule(12.4, device)
    assert [slot["planned_soc_percent"] for slot in schedule] == pytest.approx([12.4] * 8, abs=0.06)
    assert all(slot["milp_plan"]["p_charge"] <= 1e-6 for slot in schedule)


def test_sinking_bounds_keep_a_rising_floor_and_the_band():
    params = {**HELD}
    d = DRAIN_KW * DT_H
    floor = 0.05 * CAPACITY
    # held from slot 0: sinks; a rising floor is built, then sinks from there
    assert bat.sink_bounds_with_idle_drain(params, [3.0, 3.0, 4.0, 4.0], start_kwh=3.0, dt_h=DT_H) == pytest.approx(
        [3.0 - d, 3.0 - 2 * d, 4.0, 4.0 - d]
    )
    # free energy above the bound: the drain takes it, the bound stays until the drain reaches it
    assert bat.sink_bounds_with_idle_drain(params, [3.0] * 3, start_kwh=4.0, dt_h=DT_H) == pytest.approx([3.0] * 3)
    assert bat.sink_bounds_with_idle_drain(params, [3.0] * 3, start_kwh=3.0 + 1.5 * d, dt_h=DT_H) == pytest.approx(
        [3.0, 3.0 - 0.5 * d, 3.0 - 1.5 * d]
    )
    band = [3.0 - d, 3.0 - 2 * d, 3.0 - 3 * d]
    assert bat.sink_bounds_with_idle_drain(params, band, start_kwh=3.0, dt_h=DT_H) == pytest.approx(band)
    assert bat.sink_bounds_with_idle_drain(params, [floor] * 3, start_kwh=3.0, dt_h=DT_H) == pytest.approx([floor] * 3)


def test_without_a_drain_the_held_floor_costs_nothing():
    schedule = _schedule(20.0, {**HELD, bat.IDLE_DRAIN_KEY: 0.0})
    assert all(slot["milp_plan"]["p_charge"] <= 1e-6 for slot in schedule)


# --- review 2026-11-29: production reserve shape (P2/P3 bounds) ------------------------------


def _reserve_battery(drain_kw: float = 0.15) -> dict:
    from datetime import timedelta

    from tests.test_reserve_price_floor import _START, _prepared, _reserve

    return _prepared(_reserve(basis=(20.0, _START - timedelta(hours=1))), idle_drain_kw=drain_kw)


def test_free_energy_above_the_reserve_does_not_lower_the_reserve():
    """The drain of free energy above the floor is no drain of the reserve."""
    from tests.test_reserve_price_floor import _FLOOR_SOC, _matrix

    schedule = milp_horizon_schedule(
        _matrix([35.0] * 24, load_kw=2.0), 16.0, battery_params=_reserve_battery(),
        k_push=5.0, verbose=False, consumers=[],
    )
    # The reserve pays in the first hours; there the plan must not go below the floor.
    assert min(slot["planned_soc_percent"] for slot in schedule[:6]) >= _FLOOR_SOC - 0.06


def test_sunrise_anchor_counts_the_drain_of_an_earlier_held_run():
    from tests.test_reserve_price_floor import _FLOOR_SOC, _matrix

    matrix = _matrix([35.0] * 6 + [10.0] * 4 + [35.0] * 6)
    schedule = milp_horizon_schedule(
        matrix, _FLOOR_SOC + 0.5, battery_params=_reserve_battery(), k_push=5.0,
        verbose=False, consumers=[], sunrise_soc_min_index=15,
    )
    assert len(schedule) == len(matrix)
    assert all(slot["planned_soc_percent"] is not None for slot in schedule)


@pytest.mark.parametrize("control", ["limits_only", "read_only"])
@pytest.mark.parametrize("start", [13.5, 16.0])
def test_a_battery_that_may_not_charge_at_night_holds_the_reserve_feasibly(control, start):
    """Review 2026-11-29: a held floor over free energy must not need a top-up charge."""
    from tests.test_reserve_price_floor import _FLOOR_SOC, _matrix

    matrix = _matrix([35.0] * 48)
    schedule = milp_horizon_schedule(
        matrix, start, battery_params={**_reserve_battery(), "control": control},
        k_push=5.0, verbose=False, consumers=[],
    )
    assert len(schedule) == len(matrix)
    assert all(slot["milp_plan"]["p_charge"] <= 1e-6 for slot in schedule)
    assert schedule[0]["planned_soc_percent"] >= _FLOOR_SOC - 0.06


def test_full_control_plans_no_top_up_for_the_drain():
    from tests.test_reserve_price_floor import _matrix

    schedule = milp_horizon_schedule(
        _matrix([35.0] * 48), 16.0, battery_params=_reserve_battery(), k_push=5.0,
        verbose=False, consumers=[],
    )
    assert all(slot["milp_plan"]["p_charge"] <= 1e-6 for slot in schedule)
