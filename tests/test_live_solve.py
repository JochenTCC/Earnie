"""The Live cycle's one-run solve: stop rules, device scaling, time budget."""
from __future__ import annotations

import random
import time
from types import SimpleNamespace

import pulp
import pytest

from optimizer import cbc_solver, live_solve
from optimizer.live_solve import (
    ACCEPT_AFTER_SEC,
    HARD_LIMIT_SEC,
    QUALITY_AFTER_SEC,
    LiveSolveLimits,
    limits_for_device,
    live_solve_limits,
)
from runtime_store.recorder_replay import solve_hit_time_limit


@pytest.fixture(autouse=True)
def _clear_env():
    cbc_solver.clear_cbc_solver_env()
    yield
    cbc_solver.clear_cbc_solver_env()


def _limits(quality: float, accept: float, hard: float) -> LiveSolveLimits:
    return LiveSolveLimits(quality, accept, hard, solver_index=1.0)


def _easy() -> pulp.LpProblem:
    prob = pulp.LpProblem("easy", pulp.LpMinimize)
    x = pulp.LpVariable("x", lowBound=0, cat="Integer")
    prob += 2 * x
    prob += x >= 1
    return prob


def _hard() -> pulp.LpProblem:
    """Not solvable to the optimum within seconds; a solution within a few % comes early."""
    rng = random.Random(1)
    items = range(400)
    choice = [pulp.LpVariable(f"x{i}", cat="Binary") for i in items]
    prob = pulp.LpProblem("hard", pulp.LpMaximize)
    prob += pulp.lpSum(rng.randint(100, 999) * choice[i] for i in items)
    for _ in range(30):
        weights = [rng.randint(100, 999) for _ in items]
        prob += pulp.lpSum(weights[i] * choice[i] for i in items) <= sum(weights) // 2
    return prob


def _solve(prob: pulp.LpProblem, limits: LiveSolveLimits) -> tuple[str, dict]:
    cbc_solver.begin_solve_log()
    with live_solve_limits(limits):
        status = cbc_solver.solve_with_strict_fallback(prob)
    (record,) = cbc_solver.take_solve_log()
    return status, record


def test_building_the_model_does_not_count_as_solving_time(monkeypatch):
    """PuLP builds the model in Python first; on a slow device that takes a second or more."""
    real = pulp.HiGHS.buildSolverModel

    def slow_build(self, lp):
        real(self, lp)
        time.sleep(1.0)

    monkeypatch.setattr(pulp.HiGHS, "buildSolverModel", slow_build)
    monkeypatch.setattr(live_solve, "QUALITY_GAP", 0.5)
    seen = []
    real_rule = live_solve._StopRule.reason_for
    monkeypatch.setattr(
        live_solve._StopRule, "reason_for",
        lambda self, elapsed, gap: seen.append(elapsed) or real_rule(self, elapsed, gap),
    )
    _solve(_hard(), _limits(0.3, 60.0, 60.0))
    assert min(seen) < 0.9


def test_stricter_gap_setting_wins_over_one_percent():
    rule = live_solve._StopRule(_limits(1.0, 5.0, 20.0), 0.001)
    assert rule.reason_for(10.0, 0.005) is None
    assert rule.reason_for(10.0, 0.0005) == "quality"


def test_run_without_result_is_no_time_limit(caplog):
    status, record = _solve(_easy(), limits_for_device(1.0))
    assert status == "Optimal"
    live_solve._log_stop({**record, "stop": "no_result", "final_status": "Not Solved"})
    assert "ohne Ergebnis" in caplog.text and "Zeitgrenze" not in caplog.text


def test_easy_model_is_solved_to_the_optimum():
    status, record = _solve(_easy(), limits_for_device(1.0))
    assert status == "Optimal"
    assert (record["stage"], record["stop"]) == ("single_run", "optimal")
    assert record["objective"] == pytest.approx(2.0)
    assert solve_hit_time_limit(record) is False


def test_run_ends_on_the_accepted_gap_and_keeps_its_solution():
    token = cbc_solver.set_cbc_gap_rel_override(0.5)
    try:
        status, record = _solve(_hard(), _limits(60.0, 0.3, 60.0))
    finally:
        cbc_solver.reset_cbc_gap_rel_override(token)
    assert status == "Optimal"
    assert record["stop"] == "accept"
    assert 0.0 < record["gap"] <= 0.5
    assert record["elapsed_sec"] < 30.0
    assert record["objective"] > 0
    assert solve_hit_time_limit(record) is True


def test_run_ends_on_the_quality_gap(monkeypatch):
    monkeypatch.setattr(live_solve, "QUALITY_GAP", 0.5)
    status, record = _solve(_hard(), _limits(0.3, 60.0, 60.0))
    assert (status, record["stop"]) == ("Optimal", "quality")


def test_hard_limit_keeps_the_best_solution_found(monkeypatch):
    monkeypatch.setattr(live_solve, "QUALITY_GAP", 1e-9)
    token = cbc_solver.set_cbc_gap_rel_override(1e-9)
    try:
        status, record = _solve(_hard(), _limits(0.1, 0.1, 1.5))
    finally:
        cbc_solver.reset_cbc_gap_rel_override(token)
    assert (status, record["stop"]) == ("Optimal", "limit")
    assert record["gap"] > 0
    assert record["objective"] > 0


def test_no_solution_at_the_hard_limit_is_not_optimal():
    status, record = _solve(_hard(), _limits(0.001, 0.001, 0.001))
    assert status == "Not Solved"
    assert record["stop"] == "limit"
    assert record["objective"] is None


def test_infeasible_model_is_no_time_limit():
    prob = pulp.LpProblem("infeasible", pulp.LpMinimize)
    x = pulp.LpVariable("x", lowBound=0, upBound=1, cat="Integer")
    prob += x
    prob += x >= 2
    status, record = _solve(prob, limits_for_device(1.0))
    assert (status, record["stop"]) == ("Infeasible", "optimal")


def test_one_percent_counts_only_after_the_quality_time():
    """1 % from the start would cost money on models that reach the optimum anyway."""
    rule = live_solve._StopRule(_limits(1.0, 5.0, 20.0), 0.10)
    assert rule.reason_for(0.9, 0.005) is None
    assert rule.reason_for(1.0, 0.005) == "quality"
    assert rule.reason_for(1.0, 0.05) is None
    assert rule.reason_for(5.0, 0.05) == "accept"
    assert rule.reason_for(19.0, 0.2) is None
    assert rule.reason_for(19.0, None) is None


@pytest.mark.parametrize("variable", ["EARNIE_CBC_STRICT_TIME_LIMIT_SEC", "EARNIE_CBC_STRICT"])
def test_explicit_solver_settings_win_over_the_live_limits(monkeypatch, variable):
    monkeypatch.setenv(variable, "1")
    _, record = _solve(_easy(), limits_for_device(1.0))
    assert record["stage"].startswith("strict")


def test_cbc_and_solves_outside_the_live_cycle_keep_the_two_stages():
    cbc_solver.begin_solve_log()
    cbc_solver.solve_with_strict_fallback(_easy())
    token = cbc_solver.set_milp_solver_override("cbc")
    try:
        with live_solve_limits(limits_for_device(1.0)):
            cbc_solver.solve_with_strict_fallback(_easy())
    finally:
        cbc_solver.reset_milp_solver_override(token)
    assert [rec["stage"] for rec in cbc_solver.take_solve_log()] == ["strict", "strict"]


def test_limits_scale_with_the_solver_index():
    limits = limits_for_device(2.2, other_phases_sec=5.0)
    assert limits.quality_after_sec == pytest.approx(2.2 * QUALITY_AFTER_SEC)
    assert limits.accept_after_sec == pytest.approx(2.2 * ACCEPT_AFTER_SEC)
    assert limits.hard_sec == pytest.approx(2.2 * HARD_LIMIT_SEC)
    assert limits.capped_by_budget is False


def test_faster_device_keeps_the_reference_times():
    assert limits_for_device(0.7).accept_after_sec == ACCEPT_AFTER_SEC


def test_hard_limit_is_capped_by_the_time_before_the_tick():
    limits = limits_for_device(4.0, other_phases_sec=40.0)
    assert limits.hard_sec == pytest.approx(50.0)
    assert limits.capped_by_budget is True
    # Unmeasured device: 30 s are reserved for the other phases.
    assert limits_for_device(10.0).hard_sec == pytest.approx(60.0)
    # Reads that eat the whole lead still leave the solver its accept time.
    crowded = limits_for_device(1.0, other_phases_sec=200.0)
    assert crowded.hard_sec == ACCEPT_AFTER_SEC


@pytest.mark.parametrize("index", [0.0, -1.0, float("nan"), float("inf")])
def test_invalid_index_is_refused(index):
    with pytest.raises(ValueError, match="solver_index"):
        limits_for_device(index)


def test_second_solve_of_a_cycle_gets_the_remaining_time(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(live_solve.time, "perf_counter", lambda: clock.now)
    records = []
    with live_solve_limits(_limits(1.0, 5.0, 20.0)):
        for used in (12.0, 10.0):
            records.append(live_solve.solve_single_run(_easy(), live_solve.active_limits(), gap_rel=0.1)[1])
            clock.now += used
        records.append(live_solve.solve_single_run(_easy(), live_solve.active_limits(), gap_rel=0.1)[1])
    assert [rec["hard_limit_sec"] for rec in records] == [20.0, 8.0, 5.0]
    # The gap rules apply before the time limit, also in a short solve.
    assert [rec["accept_after_sec"] for rec in records] == [5.0, 4.0, 2.5]
