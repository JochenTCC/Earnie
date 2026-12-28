"""First slot of the plan of a run while an EV charges immediately at full power."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

import config
import optimizer
from optimizer.charge_immediate import apply_immediate_charge_to_matrix
from optimizer.milp import HORIZON_SCHEDULE_KEY, milp_optimizer
from optimizer.simulation import simulate_horizon

HOUSE_KW = 0.4
CAR_KW = 11.0
CAR = {
    "id": "car", "name": "Auto", "type": "ev", "nominal_power_kw": CAR_KW, "min_power_kw": 1.4,
    "daily_target_kwh": 0.0,
}
BATTERY = {
    "battery_capacity_kwh": 10.0, "max_power_kw": 5.0, "min_soc": 10.0, "max_soc": 100.0,
    "efficiency": 0.95,
}
LOAD, GRID, BATT, PV = (
    "Verbrauch-Prognose (kW)", "Netzbezug (kW)", "Geplante Batterie-Aktion (kW)", "PV-Prognose (kW)",
)


def _matrix(slots: int = 8) -> list[dict]:
    start = datetime(2026, 12, 28, 10, 0)
    return [
        {
            "hour": (start + timedelta(minutes=15 * i)).hour, "date": start.date(),
            "slot_datetime": start + timedelta(minutes=15 * i),
            "expected_p_pv": 0.0, "expected_p_act": HOUSE_KW, "k_act": 30.0, "k_push_act": 5.0,
        }
        for i in range(slots)
    ]


def _context(**values) -> dict:
    return {
        "car": {
            "active": False, "immediate_charge": True, "immediate_charge_kw": CAR_KW,
            "immediate_charge_current_kw": CAR_KW, "immediate_horizon_hours": 2,
            "target_kwh": 0.0, **values,
        }
    }


@pytest.fixture(autouse=True)
def _one_car(monkeypatch):
    monkeypatch.setattr(config, "get_flexible_consumers", lambda *a, **kw: [CAR])


def _planned_run(contexts: dict) -> tuple[list[dict], dict]:
    matrix = apply_immediate_charge_to_matrix(_matrix(), contexts, [CAR])
    mode, power, _soc, powers, pv_follow, plan, _ = milp_optimizer(
        matrix, current_hour=0, current_soc=50.0, battery_params=BATTERY, k_push=5.0,
        verbose=False, consumers=[CAR], consumer_remaining_kwh={"car": 0.0},
        charging_contexts=contexts,
    )
    rows = simulate_horizon(
        matrix, 50.0, battery_params=BATTERY, verbose=False, flexible_consumers=[CAR],
        consumer_daily_targets_kwh={"car": 0.0}, charging_contexts=contexts, matrix_prepared=True,
        commit_hours=len(matrix), horizon_schedule=plan[HORIZON_SCHEDULE_KEY],
    )
    run = {
        "success": True, "mode": mode, "target_power_kw": power,
        "battery_plan_kw": rows[0][BATT], "consumer_powers_kw": powers,
        "consumer_pv_follow": pv_follow, "charging_contexts": contexts,
    }
    return rows, run


def test_the_car_is_taken_out_of_the_house_load_only_once() -> None:
    rows, run = _planned_run(_context())
    assert run["consumer_powers_kw"].get("car", 0.0) == 0.0
    assert (rows[0][LOAD], rows[0]["Auto (kW)"]) == (HOUSE_KW, CAR_KW)
    first = optimizer.overlay_main_run_on_rows(rows, run)[0]
    assert (first[LOAD], first["Auto (kW)"], first["Auto sofort_laden"]) == (HOUSE_KW, CAR_KW, 1)
    assert first[GRID] == pytest.approx(HOUSE_KW + CAR_KW + first[BATT] - first[PV], abs=0.02)
    assert first[GRID] == pytest.approx(rows[0][GRID], abs=0.02)


def test_a_run_without_immediate_charge_keeps_the_house_load() -> None:
    rows, _run = _planned_run(_context())
    _rows, run = _planned_run({})
    first = optimizer.overlay_main_run_on_rows(rows, run)[0]
    assert (first[LOAD], first["Auto (kW)"]) == (HOUSE_KW, 0.0)
