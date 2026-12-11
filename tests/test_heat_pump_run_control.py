"""Run control of a Live heat pump with a store (HeatControl § 8.7, decided 2026-12-11).

Bug of 2026-11-16 / 2026-12-11 (reference plant): Earnie took the store target back after the
planned slot, so a run the controller had started ended at the slot clock, not at the target;
the pulse limit ignored the day's starts. These tests fail on the code before § 8.7.
"""
from __future__ import annotations

from dataclasses import replace

import pulp
import pytest

from optimizer.heat_pump_runs import PlanRunInputs
from runtime_store import heat_pump_run_store
from tests.test_thermal_store_model import _C, _CID, _WP_KW, _matrix, _plan, _source

TARGET_KEY = f"heatpump.{_CID}.set_temperature_heat_storage_target"
_FULL_KW = _WP_KW


def _consumer(*, target: bool = True, min_on: int | None = None) -> dict:
    from house_config.planning_flex_bridge import planning_thermal_to_milp

    source = _source()
    if target:
        source["ehal_bindings"] = {TARGET_KEY: ""}
    consumer = planning_thermal_to_milp(source)
    if min_on is not None:
        consumer["min_on_quarterhours"] = min_on
    return consumer


def _solve(
    plan,
    consumer: dict,
    monkeypatch,
    *,
    run_inputs: PlanRunInputs | None = None,
    matrix: list[dict] | None = None,
    forced: list[int] | None = None,
):
    from optimizer.cbc_solver import solve_with_strict_fallback
    from optimizer.milp import _add_milp_objective
    from optimizer.milp_consumers import filter_feasible_consumers
    from optimizer.milp_horizon import _build_milp_model
    from optimizer.thermal_flex_context import LIVE_STORE_PLAN_KEY, add_thermal_flex_constraints

    inputs = run_inputs or PlanRunInputs(0, False, None, 0.0)
    monkeypatch.setattr(heat_pump_run_store, "plan_run_inputs", lambda cid, now, **kw: inputs)
    plan = replace(plan, target_mapped=bool(consumer.get("ehal_bindings")))
    matrix = _matrix() if matrix is None else matrix
    n = len(matrix)
    contexts = {_CID: {"forced_indices": list(forced or []), LIVE_STORE_PLAN_KEY: plan}}
    remaining = {_CID: max(plan.charge_room_electric_kwh, 1e-3)}
    battery = {
        "min_soc": 10.0,
        "max_soc": 10.0001,
        "max_power_kw": 0.001,
        "battery_capacity_kwh": 0.01,
        "efficiency": 0.95,
    }
    continue_on = {_CID: inputs.running_now}
    planned = filter_feasible_consumers([consumer], remaining, matrix, list(range(n)), False, {}, {})
    model = _build_milp_model(
        matrix, n, battery, 10.0, planned, 0.0, remaining, {}, consumer_continue_on=continue_on
    )
    _add_milp_objective(model, matrix, 0.0, {}, wear_cent_per_kwh=0.0)
    add_thermal_flex_constraints(
        model, matrix, list(range(n)), contexts, consumer_continue_on=continue_on
    )
    model.live_store_plans = {_CID: plan}
    assert solve_with_strict_fallback(model.prob, msg=False) == "Optimal"
    return model, matrix


def _powers(model, n: int) -> list[float]:
    from optimizer.milp_consumer_vars import _consumer_power_at

    return [float(_consumer_power_at(model, model.planned_consumers[0], t)) for t in range(n)]


def _runs(powers: list[float]) -> list[list[float]]:
    out: list[list[float]] = []
    for t, kw in enumerate(powers):
        if kw > 1e-3:
            if t == 0 or powers[t - 1] <= 1e-3:
                out.append([])
            out[-1].append(kw)
    return out


def test_a_started_run_is_held_until_the_store_reaches_the_sent_target(monkeypatch):
    """The bug: a run the controller started was dropped after its slot (target 0)."""
    from optimizer.heat_storage_target import heat_storage_targets

    # 42.5 °C at 00:00, expensive now, cheap from 02:00: on its own the plan waits. The last
    # cycle sent 42.3 °C, so the controller (tolerance 5 K) charges until 47.3 °C.
    held = PlanRunInputs(starts_today=1, running_now=True, held_target_c=42.3, held_minutes=15.0)
    model, matrix = _solve(_plan(42.5), _consumer(), monkeypatch, run_inputs=held)
    powers = _powers(model, len(matrix))
    assert powers[0] > 1e-3
    first_run = _runs(powers)[0]
    _store, levels = model.live_store_levels[_CID]
    end_level = levels.level_kwh(len(first_run) - 1)
    assert end_level >= (47.3 - 42.0) * _C - 1e-6
    assert heat_storage_targets(model)[_CID] >= 42.3


def test_without_a_held_run_the_plan_waits_for_the_cheap_hours(monkeypatch):
    model, matrix = _solve(_plan(42.5), _consumer(), monkeypatch)
    assert _powers(model, len(matrix))[0] <= 1e-3


def test_the_hold_ends_at_its_time_limit(monkeypatch, caplog):
    expired = PlanRunInputs(1, True, 47.0, held_minutes=125.0)
    model, matrix = _solve(_plan(42.5), _consumer(), monkeypatch, run_inputs=expired)
    free = PlanRunInputs(1, True, None, 0.0)
    reference, _rows = _solve(_plan(42.5), _consumer(), monkeypatch, run_inputs=free)
    # Past the limit the plan is the one of a running heat pump without a held target.
    assert _powers(model, len(matrix)) == pytest.approx(_powers(reference, len(matrix)), abs=1e-6)
    assert "Plan hält ihn nicht länger" in caplog.text


def test_only_the_last_slot_of_a_run_is_partial(monkeypatch):
    model, matrix = _solve(_plan(42.5), _consumer(), monkeypatch)
    runs = _runs(_powers(model, len(matrix)))
    assert runs
    for run in runs:
        assert all(kw == pytest.approx(_FULL_KW, abs=1e-6) for kw in run[:-1])
    # The store needs no multiple of a slot's heat: some run ends with a partial slot.
    assert any(run[-1] < _FULL_KW - 1e-3 for run in runs)


def test_minimum_run_slots_are_full(monkeypatch):
    model, matrix = _solve(_plan(42.5), _consumer(min_on=2), monkeypatch)
    runs = _runs(_powers(model, len(matrix)))
    assert runs
    for run in runs:
        assert len(run) >= 2
        assert run[0] == pytest.approx(_FULL_KW, abs=1e-6)
        assert run[1] == pytest.approx(_FULL_KW, abs=1e-6)


def test_levels_zero_and_one_keep_full_slots(monkeypatch):
    model, matrix = _solve(_plan(42.5), _consumer(target=False), monkeypatch)
    assert _CID not in model.consumer_p
    for kw in _powers(model, len(matrix)):
        assert kw == pytest.approx(0.0, abs=1e-6) or kw == pytest.approx(_FULL_KW, abs=1e-6)


def test_the_pulse_limit_counts_todays_starts(monkeypatch):
    """The bug: each cycle allowed four new pulses for the rest of the day."""
    spent = PlanRunInputs(starts_today=4, running_now=False, held_target_c=None, held_minutes=0.0)
    model, matrix = _solve(_plan(42.5), _consumer(), monkeypatch, run_inputs=spent)
    assert all(kw <= 1e-3 for kw in _powers(model, len(matrix)))


def test_a_running_heat_pump_continues_its_counted_run(monkeypatch):
    # Four starts today, the fourth still running: it may go on, but start no fifth.
    running = PlanRunInputs(starts_today=4, running_now=True, held_target_c=None, held_minutes=0.0)
    model, matrix = _solve(_plan(42.5), _consumer(), monkeypatch, run_inputs=running)
    powers = _powers(model, len(matrix))
    # 42.5 °C runs out of the band before the cheap hours: the plan keeps the counted run
    # going from slot 0 and starts no other.
    assert powers[0] > 1e-3
    assert len(_runs(powers)) == 1


def test_a_pulse_budget_of_zero_allows_no_start():
    from optimizer.thermal_flex_base import add_max_pulses_per_day_constraints

    prob = pulp.LpProblem("p", pulp.LpMaximize)
    on = [pulp.LpVariable(f"on_{t}", cat=pulp.LpBinary) for t in range(4)]
    prob += pulp.lpSum(on)
    add_max_pulses_per_day_constraints(prob, on, list(range(4)), max_pulses=0, prefix="hp")
    prob.solve(pulp.PULP_CBC_CMD(msg=False))
    assert sum(v.varValue for v in on) == pytest.approx(0.0)


def test_every_planned_start_charges_at_least_the_controller_hysteresis(monkeypatch):
    """Ten planned runs never started on the reference plant: the controller starts only when
    the store is a full hysteresis (2 × tolerance) below the end of the charge."""
    from tests.test_thermal_store_model import _BAND, _JAZ

    model, matrix = _solve(_plan(42.5), _consumer(), monkeypatch)
    minimum_kwh = 2.0 * _BAND.tolerance_c * _C / _JAZ
    runs = _runs(_powers(model, len(matrix)))
    assert runs
    for run in runs:
        assert sum(run) * 0.25 >= minimum_kwh - 1e-6


def test_start_heat_takes_the_lowest_cop_of_the_store():
    from types import SimpleNamespace

    from optimizer.heat_pump_run_control import start_heat_electric_kwh

    plain = SimpleNamespace(segments=(), efficiency=4.0)
    assert start_heat_electric_kwh(plain, 2.0, 1.03) == pytest.approx(4.12 / 4.0)
    segmented = SimpleNamespace(
        segments=(SimpleNamespace(cop=[4.4]), SimpleNamespace(cop=[2.5])), efficiency=4.0
    )
    assert start_heat_electric_kwh(segmented, 2.0, 1.03) == pytest.approx(4.12 / 2.5)
    assert start_heat_electric_kwh(plain, 0.0, 1.03) == 0.0


def test_a_forced_slot_still_starts_when_the_days_starts_are_spent(monkeypatch, caplog):
    """Review finding: a forced slot (bottom sensor below the band) with a spent budget made the
    MILP infeasible."""
    spent = PlanRunInputs(starts_today=4, running_now=False, held_target_c=None, held_minutes=0.0)
    model, matrix = _solve(
        _plan(42.5), _consumer(), monkeypatch, run_inputs=spent, forced=[0, 1, 2, 3]
    )
    powers = _powers(model, len(matrix))
    assert powers[0] > 1e-3
    assert len(_runs(powers)) == 1
    assert "Starts heute schon verbraucht" in caplog.text
