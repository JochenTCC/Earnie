"""Live heat pump: charge above setpoint + boost only when it pays (HeatControl P5, § 8.2).

Finding of 2026-12-26: the COP segments let the plan keep heat in the hot part of the store
while the efficient part is recharged. The real store cools from the top, so the hot plan
booked a saving that the physical order does not give. A plan with such a charge now competes
with one that ends at setpoint + boost.
"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from optimizer.heat_hot_charge import (
    CHOSEN_CAPPED,
    CHOSEN_FREE,
    _charges,
    _end_c,
    _extra_energy_cost_ct,
    physical_charge_kwh,
)
from optimizer import live_thermal_binaries, thermal_live_level
from optimizer.heat_pump_cop import cop_curve_from_points
from optimizer.heat_pump_runs import PlanRunInputs
from optimizer.live_solve import LiveSolveLimits, live_solve_limits
from optimizer.milp import HEAT_STORAGE_LEVELS_KEY, HEAT_STORAGE_TARGETS_KEY, milp_optimizer
from optimizer.thermal_flex_base import LIVE_STORE_PLAN_KEY
from optimizer.thermal_live_cop import EFFICIENCY_SOURCE_SIGNAL, LiveEfficiency
from optimizer.thermal_model import ThermalBand
from runtime_store import heat_pump_run_store
from tests.test_heat_pump_run_control import _consumer
from tests.test_thermal_store_model import _CID, _matrix, _plan

SETPOINT_C, BOOST_K, MAX_C = 33.0, 5.0, 49.0
CAP_C = SETPOINT_C + BOOST_K
HOURS = 8
CURVE = cop_curve_from_points(
    [
        {"source_c": 0, "sink_c": 30, "cop": 5.0},
        {"source_c": 0, "sink_c": 50, "cop": 2.8},
    ],
    label="test",
)
_ONE_PERCENT = LiveSolveLimits(
    quality_after_sec=1.0, accept_after_sec=120.0, hard_sec=240.0, solver_index=1.0
)
_BATTERY = {
    "min_soc": 10.0,
    "max_soc": 10.0001,
    "max_power_kw": 0.001,
    "battery_capacity_kwh": 0.01,
    "efficiency": 0.95,
}


def _store_plan(start_c: float = SETPOINT_C, **changes):
    base = replace(
        _plan(start_c, HOURS),
        band=ThermalBand(SETPOINT_C, 2.0),
        boost_k=BOOST_K,
        store_max_c=MAX_C,
        target_mapped=True,
        capacity_kwh_per_k=1.0,
        heat_loss_kw_per_k=0.002,
        ambient_c=[18.0] * HOURS,
        draw_kw_by_hour=[1.5] * HOURS,
        store_temp_c=[SETPOINT_C] * HOURS,
        efficiency=LiveEfficiency(
            source=EFFICIENCY_SOURCE_SIGNAL, curve=CURVE, source_temp_c=0.0
        ),
    )
    return replace(base, **changes)


def _rows(prices_by_hour: list[float]) -> list[dict]:
    return [
        {**row, "k_act": prices_by_hour[i // 4], "price_buy": prices_by_hour[i // 4] / 100.0,
         "k_push_act": 5.0}
        for i, row in enumerate(_matrix(HOURS))
    ]


def _optimize(monkeypatch, prices: list[float], plan=None, *, starts: int = 24, held=None) -> dict:
    inputs = held or PlanRunInputs(0, False, None, 0.0)
    monkeypatch.setattr(heat_pump_run_store, "plan_run_inputs", lambda cid, now, **kw: inputs)
    plan = plan or _store_plan()
    consumer = {**_consumer(), "max_pulses_per_day": starts}
    return milp_optimizer(
        _rows(prices),
        0,
        10.0,
        _BATTERY,
        k_push=5.0,
        verbose=False,
        consumers=[consumer],
        consumer_remaining_kwh={_CID: plan.charge_room_electric_kwh},
        thermal_flex_contexts={_CID: {"forced_indices": [], LIVE_STORE_PLAN_KEY: plan}},
        consumer_continue_on={_CID: inputs.running_now},
        inverter_params={},
        pv_systems=[],
    )[5]


def _level(milp_plan: dict) -> dict:
    return milp_plan[HEAT_STORAGE_LEVELS_KEY][_CID]


@pytest.fixture
def switching_everywhere(monkeypatch):
    """Every slot of the horizon switches on or off, none runs for a share."""
    monkeypatch.setattr(live_thermal_binaries, "LIVE_THERMAL_BINARY_HOURS", float(HOURS))
    with live_solve_limits(_ONE_PERCENT):
        yield


def test_a_hot_charge_that_does_not_pay_is_not_planned_live(monkeypatch):
    prices = [28, 27, 27, 28, 30, 32, 32, 31]
    level = _level(_optimize(monkeypatch, prices, _store_plan(draw_kw_by_hour=[2.5] * HOURS)))
    assert max(level["planned_temp_c"]) <= CAP_C + 0.1
    assert level["band_slack_kwh"] == pytest.approx(0.0, abs=1e-3)


def test_the_cheaper_of_a_hot_and_a_capped_plan_is_executed(monkeypatch, switching_everywhere):
    """Both plans cost the same within the solver's gap here, so either may win."""
    prices = [28, 27, 27, 28, 30, 32, 32, 31]
    level = _level(_optimize(monkeypatch, prices, _store_plan(draw_kw_by_hour=[2.5] * HOURS)))
    assert level["band_slack_kwh"] == pytest.approx(0.0, abs=1e-3)
    check = level["hot_charge_check"]
    assert check["cap_c"] == pytest.approx(CAP_C)
    capped_wins = check["capped_cost_ct"] < check["free_cost_ct"]
    assert check["chosen"] == (CHOSEN_CAPPED if capped_wins else CHOSEN_FREE)
    assert (max(level["planned_temp_c"]) <= CAP_C + 0.1) == capped_wins


def test_a_hot_charge_that_pays_stays_in_the_plan(monkeypatch):
    level = _level(_optimize(monkeypatch, [10] * 3 + [45] * 5))
    assert max(level["planned_temp_c"]) > CAP_C + 1.0
    assert level["hot_charge_check"]["chosen"] == CHOSEN_FREE


def test_a_capped_plan_that_leaves_the_band_loses(monkeypatch, switching_everywhere):
    """One start a day: only a hot charge holds the band until the end."""
    level = _level(_optimize(monkeypatch, [30] * HOURS, starts=1))
    assert max(level["planned_temp_c"]) > CAP_C + 1.0
    assert level["band_slack_kwh"] == pytest.approx(0.0, abs=1e-3)
    check = level["hot_charge_check"]
    assert check["chosen"] == CHOSEN_FREE
    assert check["capped_cost_ct"] > check["free_cost_ct"] + 100.0  # slack penalty


def _both_models(monkeypatch, prices: list[float], plan) -> list:
    """The models of the free and the capped solve of one cycle."""
    from optimizer import milp

    solve, models = milp._solve_milp_to_model, []

    def _recording(**kwargs):
        solved = solve(**kwargs)
        models.append(solved[0])
        return solved

    monkeypatch.setattr(milp, "_solve_milp_to_model", _recording)
    _optimize(monkeypatch, prices, plan)
    assert len(models) == 2
    return models


@pytest.mark.parametrize(
    ("start_c", "draw_kw", "prices"),
    [
        (SETPOINT_C, 1.5, [28, 27, 27, 28, 30, 32, 32, 31]),
        (SETPOINT_C, 2.5, [22, 22, 26, 26, 30, 30, 34, 34]),
        (42.0, 3.0, [30, 30, 15, 15, 45, 45, 45, 45]),
    ],
)
def test_the_capped_plan_only_restricts_the_free_one(
    monkeypatch, switching_everywhere, start_c, draw_kw, prices
):
    """REG-O-reserve-floor-peak (2026-12-26): the capped plan had a lower raw objective. It
    used other segments (COP, minimum electricity per start), and with a store that starts
    above the cap it still charged above it."""
    monkeypatch.setattr(thermal_live_level, "START_MARGIN_MAX_K", 0.0)
    _assert_capped_only_restricts(monkeypatch, start_c, draw_kw, prices)


@pytest.mark.parametrize(
    ("start_c", "draw_kw", "prices"),
    [
        (SETPOINT_C, 1.5, [10] * 3 + [45] * 5),
        (SETPOINT_C, 2.5, [22, 22, 26, 26, 30, 30, 34, 34]),
        (42.0, 3.0, [30, 30, 15, 15, 45, 45, 45, 45]),
    ],
)
def test_the_capped_plan_only_restricts_the_free_one_live(monkeypatch, start_c, draw_kw, prices):
    _assert_capped_only_restricts(monkeypatch, start_c, draw_kw, prices)


def _assert_capped_only_restricts(monkeypatch, start_c, draw_kw, prices) -> None:
    plan = _store_plan(start_c, draw_kw_by_hour=[draw_kw] * HOURS)
    with live_solve_limits(_ONE_PERCENT):
        free, capped = _both_models(monkeypatch, prices, plan)
    (free_store, _), (capped_store, _) = (m.live_store_levels[_CID] for m in (free, capped))
    assert capped_store.segments == free_store.segments
    assert capped_store.capacity_kwh == free_store.capacity_kwh
    assert capped_store.start_kwh == free_store.start_kwh
    assert capped_store.terminal_min_kwh == free_store.terminal_min_kwh
    raw_free, raw_capped = (float(m.prob.objective.value()) for m in (free, capped))
    assert raw_capped >= raw_free * (1.0 - 0.01)  # the solver's gap
    ends = [_end_c(capped, _CID, slot) for slot, _e, _q in _charges(capped, _CID)]
    assert ends and max(ends) <= CAP_C + 0.05
    bound = capped.prob.solverModel.getInfo().mip_dual_bound
    assert raw_capped - bound <= 0.0101 * raw_capped


def test_a_held_hot_run_is_not_cut_at_the_cap(monkeypatch):
    """§ 8.7: a started charge goes on to the target it was sent; no comparison for it."""
    held = PlanRunInputs(starts_today=1, running_now=True, held_target_c=42.0, held_minutes=15.0)
    milp_plan = _optimize(
        monkeypatch, [28, 27, 27, 28, 30, 32, 32, 31], _store_plan(41.0), held=held
    )
    assert "hot_charge_check" not in _level(milp_plan)
    assert milp_plan[HEAT_STORAGE_TARGETS_KEY][_CID] >= 42.0


def test_a_forced_charge_goes_to_the_maximum_without_a_comparison(monkeypatch):
    milp_plan = _optimize(monkeypatch, [-20] * 2 + [30] * 6)
    assert "hot_charge_check" not in _level(milp_plan)
    assert milp_plan[HEAT_STORAGE_TARGETS_KEY][_CID] == pytest.approx(MAX_C - 2.0)


def test_the_cap_ends_the_charge_band_but_never_below_the_setpoint():
    plan = _store_plan()
    assert plan.charge_max_c == pytest.approx(MAX_C)
    assert replace(plan, charge_cap_c=CAP_C).charge_max_c == pytest.approx(CAP_C)
    assert replace(plan, charge_cap_c=20.0).charge_max_c == pytest.approx(SETPOINT_C)
    assert replace(plan, charge_cap_c=80.0).charge_max_c == pytest.approx(MAX_C)


def test_a_charge_costs_the_cop_of_the_temperatures_it_passes():
    plan = _store_plan()
    cold = physical_charge_kwh(plan, 0.0, 33.0, 38.0)
    hot = physical_charge_kwh(plan, 0.0, 44.0, 49.0)
    assert cold == pytest.approx(5.0 / CURVE.cop_at(0.0, 35.5), rel=0.01)
    assert hot == pytest.approx(5.0 / CURVE.cop_at(0.0, 46.5), rel=0.01)
    whole = physical_charge_kwh(plan, 0.0, 33.0, 49.0)
    assert whole == pytest.approx(
        cold + physical_charge_kwh(plan, 0.0, 38.0, 44.0) + hot, rel=1e-3
    )
    assert physical_charge_kwh(plan, 0.0, 40.0, 40.0) == 0.0


@pytest.mark.parametrize(
    ("extra_kwh", "expected_ct"),
    [
        (0.5, 0.0),  # curtailed PV first
        (1.5, 0.5 * 8.0),  # then PV that would be fed in
        (3.0, 1.0 * 8.0 + 1.0 * 30.0),  # then the grid
        (-1.0, -1.0 * 30.0),  # less grid import
        (-3.0, -(2.0 * 30.0 + 1.0 * 8.0)),  # the rest is fed in
    ],
)
def test_extra_energy_takes_surplus_before_the_grid(extra_kwh, expected_ct):
    model = SimpleNamespace(p_grid_buy=[8.0], p_grid_sell=[4.0], p_pv_curtail=[4.0], dt_h=0.25)
    row = {"k_act": 30.0, "k_push_act": 8.0}
    assert _extra_energy_cost_ct(model, row, 0, extra_kwh, None) == pytest.approx(expected_ct)
