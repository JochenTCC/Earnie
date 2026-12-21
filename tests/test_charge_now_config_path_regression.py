"""Regression: „Jetzt laden“ did nothing for a car from the house profile (found 2026-12-21).

Cars from the house profile take their target from the config path, which never read
``get_evcs_soc_min_immediate``: the car waited for the first cheap slot. Without a ready-by
time from the smarthome the charging window (here from 18:00) must not block the immediate
charge either, or its energy does not count towards the target and is planned twice.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from optimizer import charging_context as cc
from optimizer.charging_schedule import consumer_charging_eligible_indices
from optimizer.milp import milp_horizon_schedule

NOW = datetime(2026, 12, 21, 14, 0)  # Monday afternoon, before the window opens at 18:00
READY_BY_SMARTHOME = datetime(2026, 12, 22, 7, 0)
MAX_KW = 11.0
CAPACITY_KWH = 60.0
DAY = {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0}


def _ev() -> dict:
    return {
        "id": "ev",
        "type": "ev",
        "name": "EV",
        "daily_target_source": "config",
        "nominal_power_kw": MAX_KW,
        "min_power_kw": 1.4,
        "min_on_quarterhours": 1,
        "battery_capacity_kwh": CAPACITY_KWH,
        "ehal_bindings": {"sens_evcs_connected": "plug_io", "set_evcs_max_current": "amp_io"},
        "charging_schedule": {
            "enabled": True,
            "target_soc_percent": 80.0,
            "charging_efficiency": 1.0,
            "weekday": DAY,
            "weekend": DAY,
            "milp": {
                "live_modus_a_min_remaining_kwh": 2.8,
                "tie_break_on_epsilon": 0.001,
                "tie_break_time_epsilon": 0.0001,
            },
        },
    }


def _matrix(hours: int = 24) -> list[dict]:
    """Expensive until midnight, cheap afterwards: only the immediate charge starts now."""
    slots = [NOW + timedelta(minutes=15 * i) for i in range(hours * 4)]
    return [
        {
            "slot_datetime": s,
            "date": s.date(),
            "hour": s.hour,
            "expected_p_pv": 0.0,
            "expected_p_act": 0.5,
            "k_act": 40.0 if s.date() == NOW.date() else 5.0,
        }
        for s in slots
    ]


@pytest.fixture
def live(monkeypatch):
    """Live values of the car; tests change the entries."""
    values = {"plugged": 1.0, "soc": 50.0, "floor": None, "ready": None}
    monkeypatch.setattr(cc.ehal_live, "read_generic_value", lambda _io: values["plugged"])
    monkeypatch.setattr(
        cc.ehal_live, "resolve_consumer_battery_capacity_kwh", lambda _c: CAPACITY_KWH
    )
    monkeypatch.setattr(cc, "fetch_loxone_actual_soc_percent", lambda _c: values["soc"])
    monkeypatch.setattr(cc, "loxone_reports_charge_complete", lambda _c: False)
    monkeypatch.setattr(cc, "resolve_get_evcs_limit_soc", lambda _c: 80.0)
    monkeypatch.setattr(
        cc, "resolve_get_evcs_soc_min_immediate", lambda _c: values["floor"]
    )
    monkeypatch.setattr(cc, "_loxone_ready_raw", lambda _c: values["ready"])
    return values


def _context(matrix: list[dict]) -> dict:
    return cc.resolve_charging_context(_ev(), matrix, None, False)


def _planned_kw(matrix: list[dict], ctx: dict) -> list[float]:
    schedule = milp_horizon_schedule(
        matrix,
        current_soc=50.0,
        battery_params={
            "battery_capacity_kwh": 10.0,
            "min_soc": 10.0,
            "max_soc": 100.0,
            "max_power_kw": 5.0,
            "efficiency": 0.95,
        },
        k_push=3.5,
        verbose=False,
        consumers=[_ev()],
        consumer_remaining_kwh={"ev": ctx["target_kwh"]},
        charging_contexts={"ev": ctx},
        flex_indices=list(range(len(matrix))),
    )
    return [float(row["consumer_powers"].get("ev", 0.0)) for row in schedule]


@pytest.mark.parametrize("ready", [None, READY_BY_SMARTHOME.strftime("%d.%m.%Y %H:%M")])
def test_charge_now_charges_from_the_first_slot(live, ready):
    live.update(floor=80.0, ready=ready)
    matrix = _matrix()
    ctx = _context(matrix)
    assert ctx["use_time_window"] is (ready is None)
    assert ctx["soc_min_immediate"] == 80.0
    assert ctx["urgent_min_kwh"] == pytest.approx(18.0)
    planned = _planned_kw(matrix, ctx)
    assert planned[0] > 1.0
    assert sum(planned[:8]) * 0.25 == pytest.approx(18.0, abs=0.2)


@pytest.mark.parametrize("ready", [None, READY_BY_SMARTHOME.strftime("%d.%m.%Y %H:%M")])
def test_smarthome_minimum_charges_at_once_and_the_rest_waits_for_cheap_slots(live, ready):
    live.update(soc=10.0, floor=15.0, ready=ready)
    matrix = _matrix()
    ctx = _context(matrix)
    assert ctx["urgent_min_kwh"] == pytest.approx(3.0)
    assert ctx["target_kwh"] == pytest.approx(42.0)
    planned = _planned_kw(matrix, ctx)
    before_midnight = [i for i, row in enumerate(matrix) if row["date"] == NOW.date()]
    assert sum(planned[:2]) * 0.25 == pytest.approx(3.0, abs=0.2)
    assert sum(planned[i] for i in before_midnight) * 0.25 == pytest.approx(3.0, abs=0.2)
    assert sum(planned) * 0.25 == pytest.approx(42.0, abs=0.3)


def test_immediate_charge_opens_only_its_own_slots_outside_the_window(live):
    live.update(soc=10.0, floor=15.0)
    matrix = _matrix()
    eligible = consumer_charging_eligible_indices(
        matrix, _ev(), list(range(len(matrix))), _context(matrix)
    )
    afternoon = [t for t in eligible if matrix[t]["slot_datetime"].hour in range(14, 18)]
    assert afternoon == [0, 1]


@pytest.mark.parametrize("change", [{"floor": None}, {"floor": 45.0}, {"floor": 80.0, "plugged": 0.0}])
def test_nothing_is_urgent_without_floor_above_it_or_unplugged(live, change):
    live.update(change)
    matrix = _matrix()
    ctx = _context(matrix)
    assert not ctx.get("urgent_min_kwh")
    assert 0 not in consumer_charging_eligible_indices(
        matrix, _ev(), list(range(len(matrix))), ctx
    )
