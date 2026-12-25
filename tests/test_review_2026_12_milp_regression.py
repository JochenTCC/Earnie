"""Regression tests for the plan solver findings of the December 2026 review (MILP-1 to 6 and 9)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from house_config.wallboxes import VIEW_DYNAMIC_KEY, VIEW_POOL_KEY
from optimizer import filter_context
from optimizer.inv_ac_power_limit import allocate_inv_ac_limits_kw, planned_charge_kw_by_inverter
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


# --- MILP-2: no wear, cap reached: the battery is no resistor for PV ---


def _losses(model) -> tuple[list[int], list[int]]:
    charge, discharge = _values(model.p_charge), _values(model.p_discharge)
    curtail = _values(model.p_pv_curtail)
    both = [t for t, (c, d) in enumerate(zip(charge, discharge)) if min(c, d) > 1e-3]
    burnt = [t for t, (d, x) in enumerate(zip(discharge, curtail)) if min(d, x) > 1e-3]
    return both, burnt


def test_milp2_no_flow_through_the_battery_to_burn_pv():
    matrix = _matrix(datetime(2026, 6, 10, 9), 24, pv=9.0)
    model = _solve(matrix, _battery(wear=False), 60.0, hk_max_export_kw=5.0)
    assert _losses(model) == ([], [])
    stored = _values(model.e_batt)
    assert stored == sorted(stored), "charged, not burnt"


def test_milp2_only_where_the_cap_can_bind():
    from optimizer.milp_model import _export_cap_can_bind

    matrix = _matrix(datetime(2026, 6, 10, 9), 4, pv=5.4)
    assert not _export_cap_can_bind(matrix, [5.0] * 4)
    assert not _export_cap_can_bind(matrix, [None] * 4) and not _export_cap_can_bind(matrix, None)
    assert _export_cap_can_bind(matrix, [5.0, 5.0, 5.0, 4.8])


# --- MILP-3: pool filter right before its own time program ---


def _filter_plan(first_minutes: int, native_from: int) -> list[float]:
    start = datetime(2026, 6, 9, 21, 45) - timedelta(minutes=first_minutes)
    pool = {"id": "f", "name": "Filter", "type": "generic", "nominal_power_kw": 0.2}
    pool |= {"min_on_quarterhours": 2, "filter_schedule": {"enabled": True}}
    matrix = _matrix(start, 88)
    schedule = milp_horizon_schedule(
        matrix,
        current_soc=50.0,
        battery_params=_battery(),
        k_push=5.0,
        consumers=[pool],
        consumer_remaining_kwh={"f": 1.0},
        filter_contexts={"f": {"blocked_indices": list(range(native_from, native_from + 16))}},
    )
    assert len(schedule) > 1, "no plan"  # one slot: fallback of an infeasible model
    return [slot["consumer_powers"].get("f", 0.0) for slot in schedule]


def test_milp3_one_free_slot_before_the_program_does_not_lose_the_plan():
    assert sum(_filter_plan(0, native_from=1)[:17]) == 0.0


def test_milp3_two_free_slots_are_used():
    assert _filter_plan(15, native_from=2)[:3] == pytest.approx([0.2, 0.2, 0.0])


# --- MILP-4, 5: cars that are away ---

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


def test_milp5_an_absent_car_takes_no_paid_energy():
    car = _pool_car("a")
    del car[VIEW_POOL_KEY], car[VIEW_DYNAMIC_KEY]
    powers = _ev_plan([car], 3.5, price=-20.0)["a"]
    assert {t for t, kw in enumerate(powers) if kw > 0} <= set(range(8, 20))
    assert sum(powers) * DT_H >= 3.5


# --- MILP-6: a hybrid charges its battery before the AC side ---


@pytest.mark.parametrize(("kind", "limit"), [("hybrid", 0.7), ("pv_string", 4.7)])
def test_milp6_the_ac_limit_leaves_out_the_planned_charge(kind, limit):
    battery = {"id": "bat", "inverter_id": "wr"}
    plan = {"ess": {"bat": {"p_charge": 4.0, "p_discharge": 0.0}}}
    limits = allocate_inv_ac_limits_kw(
        inverters=[{"id": "wr", "type": kind, "max_ac_power_kw": 10.0, "efficiency": 1.0}],
        writable_ids={"wr"},
        plant_curtail_kw=1.8,
        matrix_row={"expected_p_pv_by_system": {"pv": 6.5}},
        pv_systems=[{"id": "pv", "inverter_id": "wr"}],
        pv_kwp_by_inverter={"wr": 8.0},
        force_discharge_kw_by_inverter={},
        planned_discharge_by_inverter={},
        planned_charge_by_inverter=planned_charge_kw_by_inverter(plan, battery_params=[battery]),
    )
    assert limits["wr"] == pytest.approx(limit)


# --- MILP-9: length of the filter's own time program ---


@pytest.mark.parametrize(("hours", "slots"), [(1.5, 6), (0.25, 1), (4.0, 16)])
def test_milp9_the_program_has_its_real_length(hours, slots):
    matrix = _matrix(datetime(2026, 6, 9, 8), 48)
    blocked = filter_context.native_blocked_indices(matrix, list(range(48)), 10, hours)
    assert blocked == list(range(8, 8 + slots))
