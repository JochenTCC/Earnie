"""Immediate charging is planned for its whole remaining time, in 15-minute slots."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from optimizer import charge_immediate as ci
from optimizer import charging_resolve
from optimizer.slot_duration import DEFAULT_DT_H

HOUSE_KW = 0.4
CAR = {
    "id": "car", "name": "Auto", "type": "ev", "nominal_power_kw": 11.0, "min_power_kw": 1.4,
    "daily_target_source": "loxone", "charging_schedule": {"enabled": True},
    "ehal_bindings": {"charge_immediate_name": "Auto_Sofort"},
}


def _planned_car_kw(*, energy_kwh: float, live_kw: float, slots: int = 40) -> list[float]:
    start = datetime(2026, 12, 28, 10, 0)
    matrix = [
        {
            "slot_datetime": start + timedelta(minutes=15 * i),
            "expected_p_act": HOUSE_KW, "expected_flex_kw": {},
        }
        for i in range(slots)
    ]
    base = {"active": True, "plugged_in": True, "target_kwh": energy_kwh}
    with (
        patch.object(ci, "fetch_charge_immediate_switch", return_value=True),
        patch.object(ci.ehal_live, "resolve_consumer_battery_capacity_kwh", return_value=60.0),
        patch.object(ci, "fetch_loxone_actual_soc_percent", return_value=None),
    ):
        context = ci.enrich_context_with_immediate_charge(CAR, base, live_kw=live_kw, horizon=slots)
    rows = ci.apply_immediate_charge_to_matrix(matrix, {"car": context}, [CAR])
    return [row["expected_p_act"] - HOUSE_KW for row in rows]


def test_two_hours_of_immediate_charging_are_planned_as_two_hours():
    planned = _planned_car_kw(energy_kwh=22.0, live_kw=11.0)
    assert sum(kw > 0 for kw in planned) == 8
    assert sum(planned) * DEFAULT_DT_H == pytest.approx(22.0)


@pytest.mark.parametrize("live_kw", [3.5, 7.0, 11.0, 0.0])
def test_the_planned_energy_is_the_energy_up_to_the_limit(live_kw):
    planned = _planned_car_kw(energy_kwh=14.0, live_kw=live_kw)
    power_kw = live_kw or 11.0
    assert max(planned) == pytest.approx(power_kw)
    assert 14.0 <= sum(planned) * DEFAULT_DT_H + 1e-6 < 14.0 + power_kw * DEFAULT_DT_H


@pytest.mark.parametrize("live_kw", [0.1, 0.9])
def test_a_car_that_only_starts_or_pauses_is_planned_with_full_power(live_kw):
    planned = _planned_car_kw(energy_kwh=22.0, live_kw=live_kw)
    assert planned[0] == pytest.approx(live_kw)
    assert planned[1:8] == pytest.approx([11.0] * 7)
    assert not any(kw > 1e-9 for kw in planned[8:])


@pytest.mark.parametrize("mode, immediate", [("live_snapshot", True), ("logged_day", False), ("profile_spec", False)])
def test_only_the_live_plan_reads_the_switch(mode, immediate, monkeypatch):
    start = datetime(2026, 12, 28, 10, 0)
    matrix = [
        {"slot_datetime": start + timedelta(minutes=15 * i), "consumption_mode": mode} for i in range(8)
    ]
    context = {"active": True, "plugged_in": True, "target_kwh": 22.0}
    monkeypatch.setattr(charging_resolve, "resolve_charging_context", lambda *a, **kw: dict(context))
    monkeypatch.setattr(charging_resolve, "charging_schedule_enabled", lambda _c: True)
    monkeypatch.setattr(ci, "fetch_charge_immediate_switch", lambda _c: True)
    monkeypatch.setattr(ci, "compute_immediate_remaining_seconds", lambda *a, **kw: 3600.0)
    contexts = charging_resolve.resolve_charging_contexts(
        matrix, live_flex_kw={"car": 11.0}, consumers=[CAR], plug_cycle_fulfilled={}, open_charging_deadlines={},
    )
    assert bool(contexts["car"].get("immediate_charge")) is immediate
