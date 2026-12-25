"""Regression tests for the plan solver findings of the December 2026 review (MILP-1 and MILP-4)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from house_config.wallboxes import VIEW_DYNAMIC_KEY, VIEW_POOL_KEY
from optimizer.milp import _solve_milp_to_model, milp_horizon_schedule

DT_H = 0.25


def _battery(control: str = "full", *, wear: bool = True) -> dict:
    return {
        "id": "bat",
        "battery_capacity_kwh": 5.0,
        "min_soc": 10.0,
        "max_soc": 100.0,
        "max_power_kw": 2.5,
        "efficiency": 0.95,
        "control": control,
        "battery_wear": {"enabled": wear, "replacement_cost_euro": 1000.0, "expected_cycles": 6000, "cycle_cost_fraction": 0.5},
    }


def _matrix(start: datetime, slots: int, *, pv=0.0, price=30.0, push=5.0) -> list[dict]:
    value = lambda source, t: source(t) if callable(source) else source  # noqa: E731
    return [
        {
            "hour": (start + timedelta(minutes=15 * t)).hour,
            "slot_datetime": start + timedelta(minutes=15 * t),
            "date": (start + timedelta(minutes=15 * t)).date(),
            "expected_p_pv": value(pv, t),
            "expected_p_act": 0.5,
            "k_act": value(price, t),
            "k_push_act": value(push, t),
            "expected_flex_kw": {},
        }
        for t in range(slots)
    ]


def _solve(matrix: list[dict], battery: dict, soc: float, **kwargs):
    solved = _solve_milp_to_model(matrix, soc, battery, 5.0, False, [], {}, *[None] * 8, **kwargs)
    assert solved is not None, "no plan"
    return solved[0]


def _values(variables) -> list[float]:
    return [float(v.varValue or 0.0) for v in variables]


# --- MILP-1: a battery that Earnie does not control, and an export cap ---


@pytest.mark.parametrize("push", [5.0, -3.0])
def test_milp1_a_full_uncontrolled_battery_leaves_a_plan(push):
    matrix = _matrix(datetime(2026, 6, 10, 10), 16, pv=8.0, push=push)
    model = _solve(matrix, _battery("read_only"), 95.0, hk_max_export_kw=5.0)
    limit = 5.0 if push > 0 else 0.0
    assert max(_values(model.p_grid_sell)) <= limit + 1e-6
    surplus = 8.0 * 0.97 - 0.5  # default inverter efficiency, house load
    assert _values(model.p_pv_curtail) == pytest.approx([surplus - limit] * 16, abs=0.01)


# --- MILP-4: two cars, one free wallbox ---

EV_START = datetime(2026, 11, 10, 19)


def _pool_car(cid: str) -> dict:
    wallbox = {"id": "wb", "voltage_v": 230.0, "phases": 1, "min_current_a": 6.0, "max_current_a": 16.0}
    return {
        "id": cid,
        "name": cid,
        "type": "ev",
        "nominal_power_kw": 3.5,
        "min_power_kw": None,
        "min_on_quarterhours": 1,
        "charging_schedule": {
            "enabled": True,
            "milp": {
                "live_modus_a_min_remaining_kwh": 2.8,
                "tie_break_on_epsilon": 0.001,
                "tie_break_time_epsilon": 0.0001,
            },
        },
        VIEW_DYNAMIC_KEY: [{**wallbox, "unknown_vehicle": "off"}],
        VIEW_POOL_KEY: ["wb"],
    }


def _ev_plan(cars: list[dict], target: float, *, price=30.0) -> dict[str, list[float]]:
    """Cars arrive after 2 h and have 3 h."""
    context = {
        "active": True,
        "plugged_in": False,
        "anticipated": True,
        "available_from": EV_START + timedelta(hours=2),
        "deadline": EV_START + timedelta(hours=5),
        "target_kwh": target,
        "use_time_window": False,
    }
    schedule = milp_horizon_schedule(
        _matrix(EV_START, 32, price=price),
        current_soc=10.0,
        battery_params=_battery(),
        k_push=0.0,
        consumers=cars,
        consumer_remaining_kwh={car["id"]: target for car in cars},
        charging_contexts={car["id"]: dict(context) for car in cars},
    )
    assert len(schedule) > 1, "no plan"  # one slot: fallback of an infeasible model
    return {c["id"]: [slot["consumer_powers"].get(c["id"], 0.0) for slot in schedule] for c in cars}


def test_milp4_two_cars_that_do_not_fit_on_one_wallbox_keep_the_plan():
    plan = _ev_plan([_pool_car("a"), _pool_car("b")], 9.0)
    a, b = plan["a"], plan["b"]
    assert not any(x > 0 and y > 0 for x, y in zip(a, b))
    assert sum(a + b) * DT_H == pytest.approx(3 * 3.5), "the wallbox is used for all of the 3 h"


def test_milp4_two_cars_that_fit_reach_their_targets():
    plan = _ev_plan([_pool_car("a"), _pool_car("b")], 5.0)
    assert all(sum(powers) * DT_H >= 5.0 - 1e-6 for powers in plan.values())
