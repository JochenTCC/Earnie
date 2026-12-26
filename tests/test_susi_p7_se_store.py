"""SUSI P7 stage 3 — the SE heat pump store prices each slot with the year model's COP.

Design: internal doc susi-p7-cop § 6.3.
"""
from __future__ import annotations

from datetime import date, datetime, time
from types import SimpleNamespace

import pulp
import pytest

from house_config.planning_flex_bridge import planning_thermal_to_milp
from optimizer.heat_pump_default_cop import (
    HourlyCop,
    default_cop_curve,
    hourly_cop_profile,
    space_heat_weights,
)
from optimizer.hp_store import HP_STORE_CONTEXT_KEY, HpStoreBalance, hp_store_balance
from optimizer.thermal_flex_context import resolve_thermal_flex_contexts

_DAY = date(2024, 1, 15)


def _pump(**extra) -> dict:
    return {
        "id": "wp_heating",
        "label": "Wärmepumpe",
        "type": "thermal_annual",
        "nominal_power_kw": 1.6,
        "living_area_m2": 157.0,
        "building_class": 2,
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "heating_surface_w_per_m2": 70.0,
        "persons": 2,
        "target_temp_c": 21.5,
        "heating_limit_c": 15.0,
        **extra,
    }


def _profile(pump: dict) -> dict:
    return {
        "id": "example_efh",
        "latitude": 47.4,
        "longitude": 9.7,
        "annual_kwh": 11000.0,
        "consumers": [pump],
    }


def _matrix(prices: list[float] | None = None) -> list[dict]:
    prices = prices or [20.0] * 24
    return [
        {
            "hour": hour,
            "date": _DAY,
            "slot_datetime": datetime.combine(_DAY, time(hour, 0)),
            "k_act": price,
            "price_buy": price / 100.0,
            "expected_p_act": 0.5,
            "expected_p_pv": 0.0,
            "consumption_mode": "profile_spec",
        }
        for hour, price in enumerate(prices)
    ]


# --- COP per hour of the year model ---------------------------------------------------------


def _year(heat_pump_cop):
    from optimizer.thermal_house import house_year_result

    temps = [-8.0] * 60 + [8.0] * 60 + [18.0] * 245
    return house_year_result(
        living_area_m2=140.0,
        building_class=3,
        heat_efficiency=3.5,
        persons=3,
        latitude=47.4,
        longitude=9.7,
        target_temp_c=21.0,
        heating_limit_c=15.0,
        hp_electric_kw=3.0,
        daily_temps=temps,
        daily_radiation_mj=[0.0] * len(temps),
        heat_pump_cop=heat_pump_cop,
    )


def test_year_model_carries_a_cop_for_every_hour_of_a_heat_pump():
    result = _year({"heat_pump_type": "luft", "heating_surface_w_per_m2": 70.0})

    assert len(result.hourly_cop) == 365 * 24
    cold = sum(result.hourly_cop[: 60 * 24]) / (60 * 24)
    mild = sum(result.hourly_cop[60 * 24 : 120 * 24]) / (60 * 24)
    assert cold < mild
    # Above the heating limit the pump only makes hot water: one COP for every such hour.
    summer = result.hourly_cop[200 * 24 : 201 * 24]
    assert max(summer) == pytest.approx(min(summer))


def test_year_model_of_other_sources_has_no_hourly_cop():
    assert _year(None).hourly_cop == []


def test_hour_cop_mixes_space_heat_and_hot_water_by_their_heat():
    cop = HourlyCop(curve=default_cop_curve("luft"), fixed_source_c=None, space_sink_c=40.0)

    profile = hourly_cop_profile(
        cop, [5.0, 5.0, 5.0], space_heat_kwh=[0.0, 1.0, 9.0], hot_water_kwh_per_hour=1.0
    )

    assert profile[0] == pytest.approx(cop.hot_water(5.0))
    assert profile[1] == pytest.approx(2.0 / (1.0 / cop.space(5.0) + 1.0 / cop.hot_water(5.0)))
    # More space heat: the mix moves toward the (better) space-heat COP.
    assert cop.hot_water(5.0) < profile[1] < profile[2] < cop.space(5.0)


def test_hour_cop_profile_fails_loud_on_unequal_lengths():
    cop = HourlyCop(curve=default_cop_curve("luft"), fixed_source_c=None, space_sink_c=40.0)
    with pytest.raises(ValueError, match="gleich viele Stunden"):
        hourly_cop_profile(cop, [5.0, 6.0], space_heat_kwh=[1.0], hot_water_kwh_per_hour=0.1)


def test_space_heat_weights_follow_the_degree_hours_below_the_heating_limit():
    weights = space_heat_weights(
        [-5.0, 10.0, 16.0], heating_limit_c=15.0, target_temp_c=20.0, annual_space_heat_kwh=35.0
    )
    assert weights == [pytest.approx(25.0), pytest.approx(10.0), 0.0]
    assert space_heat_weights(
        [16.0], heating_limit_c=15.0, target_temp_c=20.0, annual_space_heat_kwh=35.0
    ) == [0.0]


# --- SE context -----------------------------------------------------------------------------


def test_se_context_prices_each_slot_with_the_year_models_cop():
    from data.consumption_profiles import modeled_heat_pump_cop_for_slots

    pump = _pump()
    consumer = planning_thermal_to_milp(_pump())
    matrix = _matrix()

    ctx = resolve_thermal_flex_contexts(matrix, [consumer], _profile(pump))["wp_heating"]

    balance = ctx[HP_STORE_CONTEXT_KEY]
    expected = modeled_heat_pump_cop_for_slots(
        pump, [row["slot_datetime"] for row in matrix]
    )
    assert expected is not None
    assert balance.cop == pytest.approx(expected)
    assert balance.drain_kwh == pytest.approx(
        [kwh * cop for kwh, cop in zip(ctx["slot_energy_kwh"], balance.cop)]
    )


def test_direct_electric_heating_keeps_its_constant_efficiency_in_every_slot():
    pump = _pump(heat_source={"type": "electric_direct"}, nominal_power_kw=6.0)
    pump.pop("heating_surface_w_per_m2")
    consumer = planning_thermal_to_milp(dict(pump))

    ctx = resolve_thermal_flex_contexts(_matrix(), [consumer], _profile(pump))["wp_heating"]

    assert ctx[HP_STORE_CONTEXT_KEY].cop == [pytest.approx(0.99)] * 24


def test_modeled_cop_is_none_where_the_electricity_has_no_hourly_cop():
    from data.consumption_profiles import modeled_heat_pump_cop_for_slots

    slots = [datetime(2024, 1, 15, 12)]
    gas = _pump(heat_source={"type": "gas"})
    assert modeled_heat_pump_cop_for_slots(gas, slots) is None
    assert modeled_heat_pump_cop_for_slots({**_pump(), "type": "thermal_rc"}, slots) is None


def test_balance_fails_loud_without_a_cop_for_every_slot():
    with pytest.raises(ValueError, match="COP-Werte"):
        hp_store_balance("wp_heating", _pump(), [0.5] * 4, [4.0] * 3, start_levels_kwh=None)
    with pytest.raises(ValueError, match="COP je Slot"):
        HpStoreBalance(capacity_kwh=1.0, start_kwh=0.5, cop=[4.0, 0.0], drain_kwh=[0.1, 0.1])


def test_day_target_becomes_heat_with_the_days_cop():
    from optimizer.thermal_flex_store import _hp_drain_scaled_to_days, hp_day_cops

    matrix = _matrix()[:2]
    # Model: 1 kWh electricity in each slot, at COP 2 and 4 → 6 kWh heat, day COP 3.
    balance = HpStoreBalance(capacity_kwh=10.0, start_kwh=5.0, cop=[2.0, 4.0], drain_kwh=[2.0, 4.0])

    assert hp_day_cops(matrix, range(2), balance) == {_DAY: pytest.approx(3.0)}
    drain = _hp_drain_scaled_to_days(matrix, range(2), balance, {_DAY: 1.0})
    assert drain == {0: pytest.approx(1.0), 1: pytest.approx(2.0)}


# --- MILP -----------------------------------------------------------------------------------


def _solve(cop: list[float]):
    from optimizer.cbc_solver import solve_with_strict_fallback
    from optimizer.milp import _add_milp_objective
    from optimizer.milp_consumers import _add_consumer_delivery_constraints, filter_feasible_consumers
    from optimizer.milp_horizon import _build_milp_model
    from optimizer.thermal_flex_context import add_thermal_flex_constraints

    pump = _pump(heat_storage={"volume_liters": 5000.0, "tolerance_c": 20.0})
    consumer = planning_thermal_to_milp(_pump())
    matrix = _matrix()
    contexts = resolve_thermal_flex_contexts(matrix, [consumer], _profile(pump))
    ctx = contexts["wp_heating"]
    model_balance = ctx[HP_STORE_CONTEXT_KEY]
    electric = ctx["slot_energy_kwh"]
    ctx[HP_STORE_CONTEXT_KEY] = hp_store_balance(
        "wp_heating", pump, electric, cop, start_levels_kwh=None
    )
    assert model_balance.capacity_kwh == ctx[HP_STORE_CONTEXT_KEY].capacity_kwh
    target_kwh = next(iter(ctx["daily_targets"].values()))
    remaining = {consumer["id"]: target_kwh}
    battery = {
        "min_soc": 10.0,
        "max_soc": 100.0,
        "max_power_kw": 0.1,
        "battery_capacity_kwh": 0.1,
        "efficiency": 0.95,
    }
    planned = filter_feasible_consumers([consumer], remaining, matrix, list(range(24)), False, {}, {})
    model = _build_milp_model(matrix, 24, battery, 50.0, planned, 0.0, remaining, {})
    _add_milp_objective(model, matrix, 3.5, {}, wear_cent_per_kwh=0.0)
    _add_consumer_delivery_constraints(model, matrix, remaining, list(range(24)), {}, False)
    add_thermal_flex_constraints(model, matrix, list(range(24)), contexts)
    assert solve_with_strict_fallback(model.prob, msg=False) == "Optimal"
    from optimizer.milp_consumers import _delivery_energy_expr

    energy = [
        float(pulp.value(_delivery_energy_expr(model, consumer, [slot])) or 0.0)
        for slot in range(24)
    ]
    return energy, target_kwh, ctx[HP_STORE_CONTEXT_KEY]


def test_at_equal_prices_the_pump_heats_in_the_warm_slots_with_less_electricity():
    cop = [2.5] * 12 + [5.0] * 12
    energy, target_kwh, balance = _solve(cop)

    cold, warm = sum(energy[:12]), sum(energy[12:])
    assert warm > cold
    # Same heat as the year model's day, made at the better COP: less electricity than the target.
    heat = sum(kwh * c for kwh, c in zip(energy, cop))
    assert heat >= sum(balance.drain_kwh) - 1e-6
    assert sum(energy) < target_kwh - 1e-6


def test_at_one_cop_the_day_still_needs_its_whole_electricity():
    energy, target_kwh, _balance = _solve([3.5] * 24)

    assert sum(energy) == pytest.approx(target_kwh, abs=1e-6)


# --- carried level --------------------------------------------------------------------------


def test_levels_after_window_book_the_pump_heat_with_the_slots_cop(monkeypatch) -> None:
    from optimizer.targets import consumer_column_name
    from simulation import anchor_step

    consumer = planning_thermal_to_milp(_pump())
    balance = HpStoreBalance(capacity_kwh=10.0, start_kwh=5.0, cop=[2.0, 5.0], drain_kwh=[1.0, 1.0])
    monkeypatch.setattr(
        anchor_step,
        "_resolve_thermal_flex_contexts",
        lambda *_args: {"wp_heating": {HP_STORE_CONTEXT_KEY: balance}},
    )
    column = consumer_column_name(consumer)
    rows = [{column: 2.0}, {column: 2.0}]  # 0.5 kWh per slot: 1.0 and 2.5 kWh heat

    after = anchor_step.hp_store_levels_after_window(
        [SimpleNamespace()] * 2, rows, [consumer], {}, {"wp_heating": 5.0}
    )

    assert after == {"wp_heating": pytest.approx(5.0 + 1.0 + 2.5 - 1.0 - 1.0)}
