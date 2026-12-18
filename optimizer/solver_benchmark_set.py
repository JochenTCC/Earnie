"""Synthetic MILPs of the solver benchmark (``optimizer.solver_index``).

The set is frozen: the reference times belong to exactly these models. A change here needs a new ``SET_VERSION`` and new reference times. The models do not use
the planner's model builder on purpose, a planner change must not move the index.

Each model is a made-up day in quarter-hour slots: a battery with separate charge and discharge
states, a car with a minimum charging power and shiftable appliances under a limited grid
connection. All numbers come from ``random.Random(seed)`` and are rounded, so every platform gets
the same model.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

import pulp

SET_VERSION = 1


@dataclass(frozen=True)
class BenchmarkCase:
    seed: int
    slots: int
    grid_limit_kw: float
    # Solve time on the reference device (index 1.0): PC with Intel Core Ultra 9 275HX, Windows,
    # HiGHS 1.15.1, one thread; median of 7 runs on 2026-12-18.
    reference_sec: float


APPLIANCES = 3
CASES = (
    BenchmarkCase(seed=1, slots=96, grid_limit_kw=4.0, reference_sec=0.647),
    BenchmarkCase(seed=2, slots=96, grid_limit_kw=4.0, reference_sec=0.741),
    BenchmarkCase(seed=5, slots=96, grid_limit_kw=4.0, reference_sec=1.015),
    BenchmarkCase(seed=6, slots=96, grid_limit_kw=4.0, reference_sec=0.587),
    BenchmarkCase(seed=2, slots=144, grid_limit_kw=4.0, reference_sec=0.475),
    BenchmarkCase(seed=2, slots=96, grid_limit_kw=6.0, reference_sec=1.564),
    BenchmarkCase(seed=5, slots=96, grid_limit_kw=6.0, reference_sec=0.725),
    BenchmarkCase(seed=6, slots=96, grid_limit_kw=6.0, reference_sec=0.472),
)


def _bell(position: float) -> float:
    """PV shape over the day (0..1) without ``sin``: same result on every platform."""
    distance = abs(position - 0.5) / 0.22
    return max(0.0, 1.0 - distance * distance)


def build_case(case: BenchmarkCase) -> pulp.LpProblem:
    """The cost minimisation of one synthetic day."""
    rng = random.Random(case.seed)
    slots = range(case.slots)
    dt_h = 0.25
    price = [round(18.0 + 16.0 * rng.random(), 2) for _ in slots]
    feed_in = [round(0.4 * value - 3.0, 2) for value in price]
    pv = [round(8.0 * _bell(t / case.slots) * (0.6 + 0.4 * rng.random()), 3) for t in slots]
    load = [round(0.25 + 0.9 * rng.random(), 3) for _ in slots]

    prob = pulp.LpProblem(f"bench_{case.seed}", pulp.LpMinimize)
    buy = [pulp.LpVariable(f"buy_{t}", 0, case.grid_limit_kw) for t in slots]
    sell = [pulp.LpVariable(f"sell_{t}", 0, 10) for t in slots]
    importing = [pulp.LpVariable(f"imp_{t}", cat="Binary") for t in slots]
    charge = [pulp.LpVariable(f"ch_{t}", 0, 5) for t in slots]
    discharge = [pulp.LpVariable(f"dis_{t}", 0, 5) for t in slots]
    charging = [pulp.LpVariable(f"chg_{t}", cat="Binary") for t in slots]
    soc = [pulp.LpVariable(f"soc_{t}", 1.0, 10.0) for t in slots]
    car = [pulp.LpVariable(f"car_{t}", 0, 7.4) for t in slots]
    car_on = [pulp.LpVariable(f"caron_{t}", cat="Binary") for t in slots]
    appliance_kw = _add_appliances(prob, case, rng)

    prob += pulp.lpSum(
        dt_h * (price[t] * buy[t] - feed_in[t] * sell[t] + 1.5 * discharge[t]) for t in slots
    )
    for t in slots:
        prob += (
            buy[t] - sell[t] + pv[t] + discharge[t]
            == load[t] + charge[t] + car[t] + appliance_kw[t]
        )
        prob += buy[t] <= case.grid_limit_kw * importing[t]
        prob += sell[t] <= 10 * (1 - importing[t])
        prob += charge[t] <= 5 * charging[t]
        prob += discharge[t] <= 5 * (1 - charging[t])
        before = soc[t - 1] if t else 4.0
        prob += soc[t] == before + dt_h * (0.95 * charge[t] - discharge[t] / 0.95)
        prob += car[t] <= 7.4 * car_on[t]
        prob += car[t] >= 1.4 * car_on[t]
    prob += soc[-1] >= 4.0
    prob += dt_h * pulp.lpSum(car[: case.slots * 2 // 3]) == 14.0
    return prob


def _add_appliances(prob: pulp.LpProblem, case: BenchmarkCase, rng: random.Random) -> list:
    """Appliances that run once, uninterrupted; their power per slot as expressions."""
    power = [pulp.LpAffineExpression() for _ in range(case.slots)]
    for number in range(APPLIANCES):
        duration = rng.randint(4, 10)
        kw = round(0.8 + 1.6 * rng.random(), 2)
        starts = range(case.slots - duration + 1)
        start = [pulp.LpVariable(f"app{number}_{t}", cat="Binary") for t in starts]
        prob += pulp.lpSum(start) == 1
        for t in range(case.slots):
            running = [start[s] for s in range(max(0, t - duration + 1), t + 1) if s in starts]
            power[t] += kw * pulp.lpSum(running)
    return power
