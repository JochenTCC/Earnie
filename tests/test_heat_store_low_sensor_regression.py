"""Live heat pump: cooling at the bottom sensor and margin above the controller's start (2026-12-26).

The plan expected the bottom sensor to fall by 0.2 K/h where it fell by 2 K/h, and the
controller started the heat pump before the plan did.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from optimizer.heat_storage_target import store_level_report
from optimizer.thermal_coupled import normalize_heat_storage
from optimizer.thermal_live_level import live_store_level_model, start_margin_k
from optimizer.thermal_live_store import plan_live_store_horizon
from optimizer.thermal_model import ThermalBand
from tests.test_thermal_store_model import _CID, _matrix, _plan, _solve_live, _store, _toy

BAND = ThermalBand(setpoint_c=33.0, tolerance_c=2.0)
CAPACITY = 1.0
LOSS_KW_PER_K = 0.1
AMBIENT_C = 5.0
TARGET_C = 21.0


def _live_plan(**changes):
    inputs = dict(
        start_temp_c=46.0,
        temp_low_c=44.0,
        ambient_forecast_c=[AMBIENT_C] * 6,
        band=BAND,
        capacity_kwh_per_k=CAPACITY,
        heat_loss_kw_per_k=0.0,
        wp_electric_kw=1.8,
        jaz=4.5,
        living_area_m2=150.0,
        building_mass="mittel",
        target_temp_c=TARGET_C,
        house_heat_loss_kw_per_k=LOSS_KW_PER_K,
        start_house_temp_c=21.7,
        persons=0,
        used_measured_eq=True,
        used_measured_low=True,
    )
    return plan_live_store_horizon(**{**inputs, **changes})


@pytest.mark.parametrize("room_c", [21.0, 21.7, 22.5])
def test_a_house_at_or_above_its_target_draws_its_loss_from_the_first_hour(room_c):
    plan = _live_plan(start_house_temp_c=room_c)
    steady = LOSS_KW_PER_K * (TARGET_C - AMBIENT_C)
    assert plan.space_kw_by_hour == pytest.approx([steady] * 6, rel=0.02)


def test_gains_and_the_heating_limit_still_end_the_draw():
    assert _live_plan(gain_kw_by_hour=[5.0] * 6).space_kw_by_hour == pytest.approx([0.0] * 6)
    assert _live_plan(ambient_forecast_c=[16.0] * 6).space_kw_by_hour == pytest.approx([0.0] * 6)


def test_the_bottom_sensor_falls_faster_than_the_whole_store():
    whole, part = _live_plan(), _live_plan(low_sensor_share=0.4)
    fall_whole = whole.start_temp_c - whole.store_temp_c[0]
    fall_part = part.start_temp_c - part.store_temp_c[0]
    assert fall_whole == pytest.approx(1.6, rel=0.02)
    assert fall_part == pytest.approx(fall_whole / 0.4)
    assert part.q_sim_kwh[0] == pytest.approx(whole.q_sim_kwh[0])


def test_the_share_applies_only_with_both_sensors():
    for missing in ({"temp_low_c": None}, {"used_measured_eq": False}):
        plan = _live_plan(low_sensor_share=0.4, **missing)
        assert plan.capacity_kwh_per_k == pytest.approx(CAPACITY)
        assert plan.capacity_share == 1.0


def test_store_loss_does_not_grow_with_a_smaller_share():
    whole = _live_plan(heat_loss_kw_per_k=0.01)
    part = _live_plan(heat_loss_kw_per_k=0.01, low_sensor_share=0.4)
    leaks = [live_store_level_model(_matrix(6), plan, 0.25).leak_per_slot for plan in (whole, part)]
    assert leaks[0] == pytest.approx(leaks[1])


@pytest.mark.parametrize("share", [0.0, -0.4, 1.2])
def test_an_impossible_share_fails_loud(share):
    with pytest.raises(ValueError, match="low_sensor_share"):
        normalize_heat_storage({"volume_liters": 800.0, "low_sensor_share": share})
    with pytest.raises(ValueError, match="low_sensor_share"):
        _live_plan(low_sensor_share=share)


@pytest.mark.parametrize(("tolerance", "margin"), [(1.0, 0.5), (2.0, 1.0), (5.0, 2.0)])
def test_the_margin_follows_the_tolerance(tolerance, margin):
    assert start_margin_k(ThermalBand(40.0, tolerance)) == pytest.approx(margin)


def test_live_recharges_before_the_controller_would_start():
    plan = replace(_plan(46.0), draw_kw_by_hour=[1.0] * 24, target_mapped=True)
    prices = [30.0 - 0.01 * slot for slot in range(len(_matrix()))]
    rows = [{**row, "k_act": p, "price_buy": p / 100.0} for row, p in zip(_matrix(), prices)]
    model, _rows = _solve_live(plan, rows)
    planned = store_level_report(model)[_CID]["planned_temp_c"]
    assert min(planned) >= plan.band.min_c + start_margin_k(plan.band) - 0.25


def test_the_reserve_is_given_up_before_the_band():
    drain = [1.0] * 3
    store = _store(
        3, start_kwh=3.0, drain_kwh=drain, reserve_kwh=2.0, reserve_cent_per_kwh=5.0
    )
    _heat, level = _toy([1.0] * 3, store, 0.0)
    assert level.level_kwh(2) == pytest.approx(0.0)
    assert level.slack_kwh() == pytest.approx(0.0)
