"""The standby powerstation plan is found quickly when many slots have the same price."""
from __future__ import annotations

import logging
import time

import pulp
import pytest

from optimizer import powerstation_standby
from optimizer.powerstation_standby import (
    SOURCE_BATTERY,
    SOURCE_GRID,
    STANDBY_TIME_LIMIT_SEC,
    plan_standby_horizon,
)

_PS_ID = "ps"
_DT_H = 0.25
_LOAD_KW = 0.1
_CAPACITY_KWH = 1.0
_EFFICIENCY = 0.85
_MIN_SOC = 15.0
_START_SOC = 93.8


def _pack() -> dict:
    return {
        "powerstation_id": _PS_ID,
        "load_kw": _LOAD_KW,
        "capacity_kwh": _CAPACITY_KWH,
        "max_charge_power_kw": 0.5,
        "min_soc": _MIN_SOC,
        "max_soc": 95.0,
        "efficiency": _EFFICIENCY,
    }


def _plan(prices: list[float], start_soc: float = _START_SOC) -> dict:
    matrix = [{"k_act": price} for price in prices]
    return plan_standby_horizon(
        matrix, [_pack()], current_soc_by_id={_PS_ID: start_soc}, dt_h=_DT_H
    )[_PS_ID]


def _slots_from_stored_energy() -> int:
    stored_kwh = (_START_SOC - _MIN_SOC) / 100.0 * _CAPACITY_KWH
    return int(stored_kwh * _EFFICIENCY / (_LOAD_KW * _DT_H))


@pytest.fixture
def solver_calls(monkeypatch: pytest.MonkeyPatch) -> list[pulp.LpSolver]:
    calls: list[pulp.LpSolver] = []
    original = pulp.LpProblem.solve

    def solve(self, solver=None, **kwargs):
        calls.append(solver)
        solver.timeLimit = min(solver.timeLimit or 20.0, 20.0)
        return original(self, solver, **kwargs)

    monkeypatch.setattr(pulp.LpProblem, "solve", solve)
    return calls


@pytest.mark.parametrize(
    "prices",
    [
        [19.2] * 100,
        [19.2] * 190,
        [24.0 if 24 <= slot % 96 < 88 else 17.0 for slot in range(190)],
    ],
    ids=["flat", "flat_long", "day_night"],
)
def test_plan_with_equal_prices_ends_before_the_time_limit(
    prices: list[float], solver_calls: list[pulp.LpSolver], caplog: pytest.LogCaptureFixture
) -> None:
    started = time.perf_counter()
    with caplog.at_level(logging.WARNING, logger=powerstation_standby.__name__):
        plan = _plan(prices)
    assert time.perf_counter() - started < STANDBY_TIME_LIMIT_SEC
    assert len(solver_calls) == 1
    assert not caplog.records
    assert plan["source_select"].count(SOURCE_BATTERY) >= _slots_from_stored_energy()


@pytest.mark.parametrize("start_soc", [22.0, 25.0, 60.0])
def test_plan_ends_before_the_time_limit_with_little_stored_energy(
    start_soc: float, solver_calls: list[pulp.LpSolver], caplog: pytest.LogCaptureFixture
) -> None:
    started = time.perf_counter()
    with caplog.at_level(logging.WARNING, logger=powerstation_standby.__name__):
        plan = _plan([19.2] * 190, start_soc)
    assert time.perf_counter() - started < STANDBY_TIME_LIMIT_SEC
    assert len(solver_calls) == 1
    assert not caplog.records
    assert plan["source_select"].count(SOURCE_BATTERY) >= 1


def test_solver_has_a_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    limits: list[float | None] = []
    original = pulp.LpProblem.solve

    def solve(self, solver=None, **kwargs):
        limits.append(solver.timeLimit)
        return original(self, solver, **kwargs)

    monkeypatch.setattr(pulp.LpProblem, "solve", solve)
    _plan([10.0, 30.0, 30.0, 10.0])
    assert limits == [STANDBY_TIME_LIMIT_SEC]


def test_no_solution_within_the_limit_is_reported(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def solve(self, solver=None, **kwargs):
        self.assignStatus(pulp.LpStatusNotSolved, pulp.LpSolutionNoSolutionFound)
        return self.status

    monkeypatch.setattr(pulp.LpProblem, "solve", solve)
    with caplog.at_level(logging.WARNING, logger=powerstation_standby.__name__):
        plan = _plan([10.0, 30.0])
    assert plan["source_select"] == [SOURCE_GRID, SOURCE_GRID]
    assert _PS_ID in caplog.text
