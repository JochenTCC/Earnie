"""Heating plan: delivered heat, store temperature, time window, hot water and cold house."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pulp
import pytest

import optimizer
from optimizer import thermal_live_carry as carry
from optimizer import thermal_live_store as tls
from optimizer.live_cycle_scope import live_cycle_scope
from optimizer.thermal_flex_base import (
    _max_on_slots_with_limits,
    add_max_on_duration_constraints,
    add_max_pulses_per_day_constraints,
)
from optimizer.thermal_parameters import SOURCE_OVERRIDE, ThermalParameters

_START = datetime(2026, 1, 15)
_H = 0.166
_KW = 1.9
_PROFILE = {"latitude": 47.4, "longitude": 9.7}
_STORAGE = {
    "volume_liters": 800.0, "heat_loss_kw_per_k": 0.003, "setpoint_c": 47.0, "tolerance_c": 5.0,
}


def _source(**thermal) -> dict:
    block = {
        "living_area_m2": 140.0,
        "building_class": 3,
        "heat_source": {"type": "heat_pump", "heat_pump_type": "luft"},
        "heating_surface_w_per_m2": 70.0,
        "persons": 3,
        "target_temp_c": 21.5,
        "heating_limit_c": 15.0,
        "building_mass": "mittel",
        "nominal_power_kw": _KW,
    }
    return {
        "id": "wp",
        "type": "thermal_annual",
        "daily_target_source": "thermal_annual",
        "nominal_power_kw": _KW,
        "thermal": {**block, **thermal},
    }


@pytest.fixture
def house(monkeypatch, tmp_path):
    """Real plan, booking and state file; weather 0 °C, no gains, no sensor values."""
    monkeypatch.setattr(optimizer, "CONSUMER_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(
        "runtime_store.persist_paths.consumer_state_file", lambda: str(tmp_path / "state.json")
    )
    monkeypatch.setattr(
        "optimizer.thermal_parameters.house_thermal_parameters",
        lambda *_a, **_k: ThermalParameters(2025, 3000.0, _H, SOURCE_OVERRIDE, heat_pump_cop_scale=1.0),
    )
    monkeypatch.setattr(tls, "_live_ambient_forecast", lambda hours, **_k: [0.0] * hours)
    monkeypatch.setattr(
        "optimizer.thermal_live_gains.live_gain_kw_by_hour", lambda *_a, horizon, **_k: ([0.0] * horizon, "x")
    )
    readings: dict = {"room": None, "eq": 45.0, "now": _START}
    monkeypatch.setattr(
        "integrations.ehal_live.fetch_heat_feedback",
        lambda *_a, **_k: {} if readings["room"] is None else {"sens_temperature_room": readings["room"]},
    )
    monkeypatch.setattr(
        "integrations.ehal_live.fetch_heat_storage_temps",
        lambda *_a, **_k: {"temp_eq_c": readings["eq"], "temp_low_c": None},
    )
    monkeypatch.setattr(
        optimizer,
        "planning_now",
        lambda tz=None: readings["now"] if tz is None else readings["now"].replace(tzinfo=tz),
    )
    return readings


def _matrix(start: datetime, slots: int = 96) -> list[dict]:
    return [
        {
            "hour": (start + timedelta(minutes=15 * t)).hour,
            "date": (start + timedelta(minutes=15 * t)).date(),
            "slot_datetime": start + timedelta(minutes=15 * t),
            "consumption_mode": "live_snapshot",
            "expected_p_act": 0.4,
        }
        for t in range(slots)
    ]


def _cycle(house, source: dict, at: datetime, decide, *, live_kw=None) -> float:
    house["now"] = at
    matrix = _matrix(at)
    with live_cycle_scope():
        plan = tls.live_house_plan_for_matrix(source, _PROFILE, matrix)
        slots = tls.hourly_electric_to_slot_energy_kwh(matrix, plan.electric_by_hour)
        today = sum(kwh for row, kwh in zip(matrix, slots) if row["date"] == at.date())
        left = sum(row["date"] == at.date() for row in matrix)
        power = _KW if decide(today, left) else 0.0
        optimizer.register_consumer_delivery(
            {"wp": power}, consumers=[source], live_flex_kw=None if live_kw is None else {"wp": live_kw}
        )
    return power


# --- the house remembers what it got


@pytest.mark.parametrize(
    "decide",
    [
        pytest.param(lambda need, left: need > (left - 1) * _KW / 4, id="as-late-as-possible"),
        pytest.param(lambda need, _left: need > 1.0, id="as-early-as-possible"),
    ],
)
def test_therm1_the_days_heat_arrives_whenever_it_is_cheap(house, decide):
    kwh_day = 24.0 * _H * 21.5 / 2.6
    delivered = [
        _cycle(house, _source(), _START + timedelta(minutes=15 * slot), decide) / 4
        for slot in range(2 * 96)
    ]
    assert 0.75 * kwh_day < sum(delivered[96:]) < 1.3 * kwh_day


def _state(tmp_state: str) -> dict:
    with open(tmp_state, encoding="utf-8") as handle:
        return json.load(handle)["house_states"]["wp"]


def test_therm1_state_of_the_same_slot_missed_cycles_and_long_gaps(house):
    source = _source()
    _cycle(house, source, _START, lambda *_: False)
    entry = _state(optimizer.CONSUMER_STATE_FILE)
    assert entry["start_temp_c"] == 21.5 and entry["end_temp_c"] < 21.5

    def start(at: datetime) -> carry.HouseState:
        return carry.start_state(source, slot_start=at, target_temp_c=21.5, room_temp_c=None)

    assert start(_START).temp_c == 21.5
    assert start(_START + timedelta(minutes=15)).temp_c == entry["end_temp_c"]
    assert start(_START + timedelta(minutes=45)).source == carry.SOURCE_CARRIED
    assert start(_START + timedelta(hours=5)) == carry.HouseState(21.5)


def test_therm1_a_second_run_in_the_slot_books_the_whole_slot(house):
    """A second run in the same slot keeps the start temperature and the slot's end temperature."""
    source = _source()
    _cycle(house, source, _START, lambda *_: True)
    first = _state(optimizer.CONSUMER_STATE_FILE)
    _cycle(house, source, _START + timedelta(minutes=5), lambda *_: True)
    second = _state(optimizer.CONSUMER_STATE_FILE)
    assert second["start_temp_c"] == first["start_temp_c"]
    assert second["end_temp_c"] == pytest.approx(first["end_temp_c"], abs=0.02)


def test_therm1_state_survives_midnight(house):
    _cycle(house, _source(), _START.replace(hour=23, minute=45), lambda *_: False)
    before = _state(optimizer.CONSUMER_STATE_FILE)
    house["now"] = _START + timedelta(days=1)
    assert optimizer._load_consumer_state(None, [_source()])["house_states"]["wp"] == before


@pytest.mark.parametrize(("sensor", "start"), [(19.0, 19.0), (None, 21.5), (-127.0, 21.5)])
def test_therm1_the_room_sensor_goes_first(house, caplog, sensor, start):
    house["room"] = sensor
    _cycle(house, _source(), _START, lambda *_: False)
    assert _state(optimizer.CONSUMER_STATE_FILE)["start_temp_c"] == start
    assert ("unplausibel" in caplog.text) == (sensor == -127.0)


@pytest.mark.parametrize(
    ("planned", "live", "last_on", "expected"),
    [
        (1.9, None, True, 1.9),
        (1.9, 0.0, False, 1.9),
        (1.9, 0.0, True, 0.0),
        (0.0, 1.7, True, 0.0),
        (0.0, 1.7, False, 1.7),
    ],
)
def test_therm1_measured_power_counts_except_when_the_release_changes(planned, live, last_on, expected):
    assert carry._slot_power_kw(planned, live, last_on) == expected


def test_therm1_hot_water_is_neither_forgotten_nor_made_twice():
    owed = carry.hot_water_by_hour_kwh(1.0, 0.25, 4, 4.0)
    assert owed == [1.25, 0.25, 0.25, 0.25]
    ahead = carry.hot_water_by_hour_kwh(-0.6, 0.25, 4, 4.0)
    assert ahead == pytest.approx([0.0, 0.0, 0.15, 0.25])


# --- the need already holds the delivered heat


@pytest.mark.parametrize(
    ("consumer", "thermal", "measured"),
    [
        ({"id": "wp", "daily_target_source": "thermal_annual"}, {"heat_storage": _STORAGE}, True),
        ({"id": "wp", "daily_target_source": "thermal_annual"}, {}, True),
        ({"id": "wp", "daily_target_source": "thermal_annual"}, {"living_area_m2": 0.0}, False),
        ({"id": "rod", "daily_target_source": "heating_rod"}, {}, True),
        ({"id": "wp", "daily_target_source": "generic"}, {}, False),
    ],
)
def test_therm2_booked_energy_is_not_taken_off_twice(monkeypatch, consumer, thermal, measured):
    from optimizer.targets import is_measured_thermal_target

    monkeypatch.setattr(
        "house_config.planning_flex_bridge._house_thermal_consumers", lambda _p: [_source(**thermal)]
    )
    monkeypatch.setattr(
        "optimizer.scenario_planning_scope.planning_runtime_settings", lambda: {"_house_profile": {"id": "h"}}
    )
    assert is_measured_thermal_target(consumer, _matrix(_START, 4)) is measured


# --- an impossible store temperature


@pytest.mark.parametrize("value", [-127.0, 200.0])
def test_therm3_an_impossible_store_temperature_counts_as_missing(house, caplog, value):
    house["eq"] = value
    readings = tls.resolve_heat_storage_readings(_source(heat_storage=_STORAGE))
    assert (readings.temp_eq_c, readings.used_measured_eq) == (47.0, False)
    assert "unplausibel" in caplog.text


# --- fuel and rod use the same house and days as the heat pump


def test_therm4_fuel_of_the_current_year_and_after_the_archive_end(monkeypatch):
    from data.modeled_climate import ModeledClimateContext
    from optimizer.thermal_flex_context import thermal_daily_fuel_kwh_for_date
    from tests.test_modeled_climate import _climate_with_full_and_truncated_year, _heat_pump_consumer

    monkeypatch.setattr(ModeledClimateContext, "_reference_house_heat_loss", lambda *_a: 0.25)
    monkeypatch.setattr(
        "data.open_meteo_solar_archive.archive_latest_complete_date", lambda: date(2026, 10, 18)
    )
    climate = _climate_with_full_and_truncated_year()
    gas = {**_heat_pump_consumer(), "heat_source": {"type": "gas"}}

    def fuel(day: date) -> float:
        return thermal_daily_fuel_kwh_for_date(gas, _PROFILE, day, climate=climate)

    january = [sum(fuel(date(year, 1, day)) for day in range(1, 32)) for year in (2025, 2026)]
    assert january[1] == pytest.approx(january[0], rel=0.02)
    assert fuel(date(2026, 12, 1)) == fuel(date(2025, 12, 1)) > 0.0


# --- the heat pump stays in its time window


@pytest.mark.parametrize("running", [False, True])
def test_therm5_no_new_run_outside_the_window(monkeypatch, running):
    from optimizer.heat_pump_runs import PlanRunInputs
    from tests.test_heat_pump_run_control import _consumer, _plan, _powers, _solve
    from tests.test_thermal_store_model import _matrix as store_matrix

    consumer = {**_consumer(), "thermal_flex_window": {"start_hour": 10, "duration_h": 5}}
    matrix = store_matrix()
    for row in matrix:
        row["k_act"] = -10.0 if row["hour"] < 6 else 30.0
    model, matrix = _solve(
        _plan(44.0), consumer, monkeypatch, matrix=matrix, run_inputs=PlanRunInputs(int(running), running, None, 0.0)
    )
    on = [t for t, kw in enumerate(_powers(model, len(matrix))) if kw > 1e-3]
    before = [t for t in on if t < 40]
    assert before == (list(range(len(before))) if running else [])
    assert bool(before) == running
    assert not [t for t in on if t >= 60]


# --- hot water and heating share the heat pump's power


def test_therm6_a_small_heat_pump_never_needs_more_than_it_can_give():
    from data.heating_need import daily_electric_kwh, load_climate_daily, thermal_daily_pwm_hourly_profile

    temps, _radiation = load_climate_daily()
    temps = [-16.0 if 10 <= day < 16 else temp for day, temp in enumerate(temps)]
    daily = daily_electric_kwh(
        living_area_m2=140.0, building_class=3, heat_efficiency=3.5, persons=3, latitude=48.0,
        longitude=10.0, target_temp_c=21.5, heating_limit_c=15.0, hp_electric_kw=0.9,
        daily_temps=temps,
    )
    assert max(daily) == pytest.approx(24 * 0.9)
    thermal_daily_pwm_hourly_profile(daily, nominal_power_kw=0.9)


# --- two full days in a row


def _full_runs(slots: int, *, max_on: int, wanted: int, starts_off: bool) -> list[int]:
    pattern = [0] * starts_off + ([1] * max_on + [0]) * slots
    return [on if sum(pattern[:slot]) < wanted else 0 for slot, on in enumerate(pattern[:slots])]


@pytest.mark.parametrize(("max_on", "pulses"), [(24, 4), (48, 4), (16, 8), (16, 4)])
@pytest.mark.parametrize("first", [96, 60])
def test_therm7_two_days_at_the_limit_fit_together(max_on, pulses, first):
    prob = pulp.LpProblem("x", pulp.LpMinimize)
    on = [pulp.LpVariable(f"on_{i}", cat="Binary") for i in range(first + 96)]
    prob += 0
    add_max_on_duration_constraints(prob, on, max_hours=max_on, prefix="m")
    for number, day in enumerate((range(first), range(first, first + 96))):
        most = _max_on_slots_with_limits(
            len(day), max_hours=max_on, max_pulses=pulses, **({"follows_a_day": True} if number else {})
        )
        prob += pulp.lpSum(on[i] for i in day) >= most
        add_max_pulses_per_day_constraints(prob, on, list(day), max_pulses=pulses, prefix=f"d{number}")
        plan = _full_runs(len(day), max_on=max_on, wanted=most, starts_off=bool(number))
        for slot, value in zip(day, plan, strict=True):
            on[slot].setInitialValue(value)
            on[slot].fixValue()
    assert pulp.LpStatus[prob.solve(pulp.PULP_CBC_CMD(msg=0, timeLimit=30))] == "Optimal"


# --- starts of today


@pytest.mark.parametrize(
    ("starts", "continuing", "must_start", "budget"),
    [(1, False, False, 3), (4, False, False, 0), (6, True, True, 0), (4, False, True, 1)],
)
def test_therm8_starts_of_today_count(monkeypatch, starts, continuing, must_start, budget):
    from optimizer.heat_pump_runs import PlanRunInputs
    from optimizer.thermal_flex_base import live_pulse_budget
    from runtime_store import heat_pump_run_store

    monkeypatch.setattr(
        heat_pump_run_store, "plan_run_inputs", lambda *_a: PlanRunInputs(starts, continuing, None, 0.0)
    )
    assert live_pulse_budget("wp", 4, continuing=continuing, must_start=must_start) == budget


def test_therm8_the_run_state_covers_heating_rods(monkeypatch):
    from live_cycle import heat_pump_runs

    seen: dict = {}
    monkeypatch.setattr(
        heat_pump_runs.heat_pump_run_store, "mark_cycle_start", lambda kw, now: seen.update(kw)
    )
    consumers = [{"id": "rod", "daily_target_source": "heating_rod"}, _source(), {"id": "ev"}]
    heat_pump_runs.mark_cycle_start(consumers, {"rod": 3.0, "wp": 0.0}, _START)
    assert seen == {"rod": 3.0, "wp": 0.0}


# --- the house beside a store


def test_therm9_the_store_plan_sees_the_heat_drawn_in_the_first_hours(house):
    source = _source(heat_storage=_STORAGE)
    for slot in range(24):
        at = _START + timedelta(minutes=15 * slot)
        house["now"] = at
        with live_cycle_scope():
            plan = tls.live_store_plan_for_matrix(source, _PROFILE, _matrix(at))
            optimizer.register_consumer_delivery({"wp": 0.0}, consumers=[source])
    steady = _H * 21.0
    assert sum(plan.space_kw_by_hour[:3]) >= 0.8 * 3 * steady


# --- A house far below its comfort band is heated now


def _solve_house(consumer: dict, *, below_band_k: float, prices: list[float], running: bool = False):
    from optimizer.cbc_solver import solve_with_strict_fallback
    from optimizer.milp import _add_milp_objective
    from optimizer.milp_horizon import _build_milp_model
    from optimizer.thermal_flex_context import add_thermal_flex_constraints

    matrix = [
        {**row, "k_act": price, "k_push": 5.0, "expected_p_pv": 0.0}
        for row, price in zip(_matrix(_START), prices)
    ]
    battery = {
        "min_soc": 10.0, "max_soc": 10.0001, "max_power_kw": 0.001,
        "battery_capacity_kwh": 0.01, "efficiency": 0.95,
    }
    want = [8.0 / 96] * 96
    context = {
        "daily_targets": {_START.date(): 8.0},
        "slot_energy_kwh": want,
        "targets_slot_aligned": True,
        "live_house_below_band_k": below_band_k,
    }
    continue_on = {"wp": running}
    model = _build_milp_model(
        matrix, 96, battery, 10.0, [consumer], 0.0, {"wp": 8.0}, {}, consumer_continue_on=continue_on
    )
    _add_milp_objective(model, matrix, 0.0, {}, wear_cent_per_kwh=0.0)
    add_thermal_flex_constraints(
        model, matrix, list(range(96)), {"wp": context}, consumer_continue_on=continue_on
    )
    assert solve_with_strict_fallback(model.prob, msg=False) == "Optimal"
    return [slot for slot, var in enumerate(model.consumer_on["wp"]) if (pulp.value(var) or 0) > 0.5]


def _milp_house(**extra) -> dict:
    from house_config.planning_flex_bridge import planning_thermal_to_milp

    return {**planning_thermal_to_milp(_source()), **extra}


@pytest.mark.parametrize(
    ("below_band_k", "running", "too_cold"),
    [(0.0, False, False), (0.9, False, False), (1.1, False, True), (0.6, True, True), (0.4, True, False)],
)
def test_a_far_too_cold_house_does_not_wait_for_the_cheapest_hours(below_band_k, running, too_cold, caplog):
    """Only a house far below its comfort band is heated in the first slot at falling prices, with a log."""
    falling = [24.0 - 0.15 * slot for slot in range(96)]
    on = _solve_house(_milp_house(), below_band_k=below_band_k, prices=falling, running=running)
    assert (0 in on) == too_cold
    assert ("unabhängig vom Strompreis" in caplog.text) == too_cold


def test_a_far_too_cold_house_keeps_the_limits_of_the_heat_pump():
    """Outside its time window the heat pump stays off, and there is still a plan."""
    consumer = _milp_house(thermal_flex_window={"start_hour": 10, "duration_h": 8})
    on = _solve_house(consumer, below_band_k=2.0, prices=[24.0] * 96)
    assert on
    assert min(on) >= 40


@pytest.mark.parametrize(
    ("room", "comfort_below", "below_band_k"),
    [(21.5, 0.0, 0.0), (21.0, 0.0, 0.0), (19.9, 0.0, 1.1), (19.9, 1.5, 0.1), (18.9, 1.5, 1.1)],
)
def test_the_accepted_comfort_band_counts_as_band(house, room, comfort_below, below_band_k):
    from optimizer.thermal_flex_context import _live_house_slot_energy_kwh

    house["room"] = room
    source = _source(house_tolerance_c=0.5, comfort_below_k=comfort_below)
    with live_cycle_scope():
        _slots, plan = _live_house_slot_energy_kwh(_matrix(_START), source, _PROFILE)
    assert plan.starts_below_band_k == pytest.approx(below_band_k)

