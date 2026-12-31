"""Coming raises of the store setpoint in the Live plan."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from optimizer import heat_setpoint_profile as profile
from live_cycle.inputs import resolve_consumers
from optimizer.heat_hot_charge import _normal_max_c, hot_charge_caps_c
from optimizer.heat_setpoint_outlook import SetpointRaise, setpoint_outlook
from optimizer.heat_storage_target import (
    heat_storage_targets,
    store_charge_target_c,
    store_level_report,
)
from optimizer.live_cycle_scope import live_cycle_scope
from optimizer.targets import resolve_thermal_annual_horizon_kwh
from optimizer.thermal_live_cop import EFFICIENCY_JAZ_NO_SOURCE_VALUE, LiveEfficiency
from optimizer.thermal_live_level import (
    RAISE_CENT_PER_K_AND_HOUR,
    live_store_level_model,
    start_margin_k,
)
from optimizer.thermal_live_store import (
    build_heat_storage_observability,
    live_store_plan_for_matrix,
    plan_live_store_for_thermal_consumer,
)
from optimizer.thermal_model import ThermalBand
from optimizer.thermal_store_model import STORE_SLACK_PENALTY_CENT_PER_KWH
from runtime_store.heat_setpoint_learner import publish_cycle_forecasts
from tests.test_thermal_store_model import _CID, _matrix, _plan, _power, _solve_live, _store

VIENNA = ZoneInfo("Europe/Vienna")
MONDAY = date(2026, 11, 2)
LOW, HIGH = 33.0, 45.0
LOW_BAND, HIGH_BAND = ThermalBand(LOW, 2.0), ThermalBand(HIGH, 2.0)
EVENING = range(76, 84)  # 19:00 to 21:00


def _forecast(raised=EVENING, *, unknown=(), today=date(2026, 11, 9), high=HIGH) -> dict:
    values = [None if s in unknown else high if s in raised else LOW for s in range(96)]
    record = {"setpoint_c": values, "tolerance_c": 2.0, "absent": False}
    days = {(MONDAY + timedelta(days=n)).isoformat(): record for n in range(7)}
    now = datetime(today.year, today.month, today.day, tzinfo=VIENNA)
    return profile.build_forecast(days, now, lambda _d: profile.CLASS_WORKDAY, absent=False)


def _outlook(clock: str, band=LOW_BAND, forecast=None, *, known=True, hours=24):
    start = datetime.fromisoformat(f"2026-11-09T{clock}").replace(tzinfo=VIENNA)
    return setpoint_outlook(
        band, _forecast() if forecast is None else forecast,
        reading_known=known, start=start, hours=hours, zone=VIENNA,
    )


def _local(raises) -> list[tuple[str, str, float]]:
    return [
        (r.start.astimezone(VIENNA).strftime("%H:%M"), r.end.astimezone(VIENNA).strftime("%H:%M"), r.setpoint_c)
        for r in raises
    ]


def test_a_raise_ahead_keeps_the_present_band():
    out = _outlook("12:00")
    assert (out.band, out.setpoint_now_c) == (LOW_BAND, LOW)
    assert _local(out.raises) == [("19:00", "21:00", HIGH)]


def test_a_running_raise_ends_at_its_usual_end_with_the_reported_value():
    out = _outlook("19:45", ThermalBand(47.0, 2.0), hours=12)
    assert (out.band, out.setpoint_now_c) == (LOW_BAND, 47.0)
    assert _local(out.raises) == [("19:45", "21:00", 47.0)]


@pytest.mark.parametrize(
    ("clock", "end"), [("18:30", "21:00"), ("21:00", "21:15"), ("21:30", "21:45")]
)
def test_a_raise_may_come_early_or_end_late_by_half_an_hour(clock, end):
    out = _outlook(clock, HIGH_BAND, hours=12)
    assert _local(out.raises) == [(clock, end, HIGH)]


@pytest.mark.parametrize("clock", ["12:00", "18:15", "22:00"])
def test_a_raise_at_another_time_is_held(clock):
    out = _outlook(clock, HIGH_BAND)
    assert (out.band, out.setpoint_now_c, out.raises) == (HIGH_BAND, HIGH, ())


@pytest.mark.parametrize(
    ("clock", "known", "expected"),
    [
        ("19:30", True, [("19:00", "21:00", HIGH)]),
        ("19:45", True, []),
        ("19:45", False, [("19:00", "21:00", HIGH)]),
    ],
)
def test_a_raise_that_does_not_come_is_dropped_unless_hot_water_hides_it(clock, known, expected):
    assert _local(_outlook(clock, known=known, hours=12).raises) == expected


@pytest.mark.parametrize("status", ["learning", "not_better", "absent", "error", "unsupported"])
def test_without_a_valid_forecast_the_reported_band_is_held(status):
    for forecast in (None, {"status": status}):
        out = setpoint_outlook(
            HIGH_BAND, forecast, reading_known=True, start=datetime(2026, 11, 9, tzinfo=VIENNA),
            hours=24, zone=VIENNA,
        )
        assert (out.band, out.raises) == (HIGH_BAND, ())


def test_a_quarter_hour_that_is_never_known_does_not_split_a_raise():
    out = _outlook("12:00", forecast=_forecast(unknown=(78, 79, 90)))
    assert _local(out.raises) == [("19:00", "21:00", HIGH)]


def test_the_skipped_hour_of_the_clock_change_is_not_raised():
    forecast = _forecast(range(4, 16), today=date(2027, 3, 28))
    records_free = {**forecast, "status": "active", "base_c": LOW}
    records_free["profiles"] = {
        name: {"raised": [4 <= s < 16 for s in range(96)], "level_c": [HIGH if 4 <= s < 16 else None for s in range(96)]}
        for name in profile.DAY_CLASSES
    }
    out = setpoint_outlook(
        LOW_BAND, records_free, reading_known=True, start=datetime(2027, 3, 28, tzinfo=VIENNA),
        hours=12, zone=VIENNA,
    )
    assert _local(out.raises) == [("01:00", "04:00", HIGH)]
    assert sum((r.end - r.start for r in out.raises), timedelta()) == timedelta(hours=2)


# --- recent days weigh more


def _records(pattern: list[range]) -> dict:
    return {
        (MONDAY + timedelta(days=n)).isoformat(): {
            "setpoint_c": [HIGH if s in raised else LOW for s in range(96)],
            "tolerance_c": 2.0,
            "absent": False,
        }
        for n, raised in enumerate(pattern)
    }


@pytest.mark.parametrize(("new_days", "slots"), [(5, range(76, 84)), (8, range(84, 92))])
def test_a_changed_time_is_used_after_about_a_week(new_days, slots):
    records = _records([range(76, 84)] * 20 + [range(84, 92)] * new_days)
    today = MONDAY + timedelta(days=20 + new_days)
    forecast = profile.build_forecast(
        records, datetime(today.year, today.month, today.day, tzinfo=VIENNA),
        lambda _d: profile.CLASS_WORKDAY, absent=False,
    )
    raised = forecast["profiles"][profile.CLASS_WORKDAY]["raised"]
    assert [s for s, flag in enumerate(raised) if flag] == list(slots)


# --- level model and plan


def _raise(matrix, first: int, last: int, setpoint: float) -> SetpointRaise:
    at = [row["slot_datetime"].astimezone(timezone.utc) for row in matrix]
    return SetpointRaise(at[first], at[last], setpoint)


def test_the_level_is_needed_from_the_slot_before_the_raise_to_its_last_slot():
    matrix, plan = _matrix(), _plan(46.0)
    raised = plan.band.setpoint_c + 4.0
    plan = replace(plan, raises=(_raise(matrix, 40, 48, raised),), target_mapped=True)
    store = live_store_level_model(matrix, plan, 0.25)
    need = 4.0 * plan.capacity_kwh_per_k
    assert [i for i, v in enumerate(store.need_kwh) if v > 0] == list(range(39, 48))
    assert store.need_kwh[40] == pytest.approx(need)
    assert store.capacity_kwh >= need + store.reserve_kwh


def test_the_band_top_allows_the_raise_and_keeps_the_boost_of_now():
    plan = replace(_plan(46.0), band=LOW_BAND, boost_k=3.0)
    ahead = replace(plan, raises=(SetpointRaise(datetime.now(timezone.utc), datetime.now(timezone.utc), HIGH),))
    assert (plan.band_max_c, ahead.band_max_c) == (36.0, 47.0)
    assert replace(ahead, boost_k=20.0).band_max_c == 53.0
    assert replace(ahead, store_max_c=46.0).band_max_c == 46.0
    assert replace(ahead, charge_cap_c=36.0).charge_max_c == 47.0


def test_only_the_hours_before_and_in_a_raise_may_charge_to_its_level():
    matrix = _matrix()
    plan = replace(_plan(46.0), band=LOW_BAND, boost_k=3.0, raises=(_raise(matrix, 40, 48, HIGH),))
    caps = live_store_level_model(matrix, plan, 0.25).charge_caps_kwh
    tops = [round(LOW_BAND.min_c + cap / plan.capacity_kwh_per_k, 3) for cap in caps]
    assert tops == [47.0 if 32 <= slot < 50 else 36.0 for slot in range(96)]
    running = replace(plan.raises[0], running=True)
    now = live_store_level_model(matrix, replace(plan, raises=(running,), boost_k=6.0), 0.25)
    assert now.charge_caps_kwh[44] == pytest.approx((HIGH + 6.0 - 31.0) * plan.capacity_kwh_per_k)


def test_a_released_band_is_capped_by_slot_only_in_the_comparison(monkeypatch):
    matrix = _matrix()
    released = property(lambda _plan: True)
    monkeypatch.setattr("optimizer.thermal_live_store.LiveStorePlan.band_released", released)
    plan = replace(
        _plan(46.0), band=LOW_BAND, boost_k=3.0, store_max_c=60.0,
        raises=(_raise(matrix, 40, 48, HIGH),),
    )
    assert live_store_level_model(matrix, plan, 0.25).charge_caps_kwh == []
    capped = live_store_level_model(matrix, replace(plan, charge_cap_c=36.0), 0.25)
    assert len(set(capped.charge_caps_kwh)) == 2
    assert _normal_max_c(plan, matrix, 10) == 36.0
    assert _normal_max_c(plan, matrix, 41) == 47.0


def test_a_run_in_a_raise_is_not_sent_less_than_the_setpoint_of_now():
    running = replace(_raise(_matrix(), 0, 4, HIGH), running=True)
    plan = replace(
        _plan(40.0), band=LOW_BAND, setpoint_now_c=HIGH, raises=(running,), boost_k=5.0,
        start_at=running.start,
    )
    assert store_charge_target_c(plan, 2, 0.0) == HIGH
    assert store_charge_target_c(plan, 12, 0.0) == HIGH


def test_a_run_from_the_last_quarter_hour_of_a_raise_may_finish():
    matrix = _matrix()
    now = replace(_raise(matrix, 0, 1, HIGH), running=True)
    plan = replace(
        _plan(42.0), band=LOW_BAND, setpoint_now_c=HIGH, raises=(now,), boost_k=5.0,
        start_at=now.start,
    )
    assert [plan.charge_max_at_c(slot) for slot in range(4)] == [50.0, 50.0, 50.0, 38.0]


def test_the_plan_charges_before_the_raise():
    matrix = _matrix()
    flat = [{**row, "k_act": 20.0, "price_buy": 0.2} for row in matrix]
    plan = replace(_plan(46.0), target_mapped=True, boost_k=12.0)
    top = plan.band.setpoint_c + 6.0
    raised = replace(plan, raises=(_raise(matrix, 40, 48, top),))
    model, _rows = _solve_live(raised, flat)
    temps = store_level_report(model)[_CID]["planned_temp_c"]
    start = top - plan.band.tolerance_c
    assert min(temps[39:48]) >= start + start_margin_k(plan.band) - 0.25
    without, _rows = _solve_live(plan, flat)
    assert min(store_level_report(without)[_CID]["planned_temp_c"][39:48]) < start


def test_a_raise_out_of_reach_costs_but_stays_solvable():
    matrix = [{**row, "k_act": 5.0, "price_buy": 0.05} for row in _matrix()]
    plan = replace(_plan(43.0), target_mapped=True, boost_k=30.0)
    top = plan.band.setpoint_c + 28.0
    model, _rows = _solve_live(replace(plan, raises=(_raise(matrix, 0, 4, top),)), matrix)
    assert _power(model, 0) > 0.0


def test_need_without_a_price_above_the_reserve_fails_loud():
    with pytest.raises(ValueError, match="Anhebung"):
        _store(1, start_kwh=1.0, drain_kwh=[0.0], need_kwh=[1.0], need_cent_per_kwh=[4.0],
               reserve_cent_per_kwh=5.0)


def test_a_running_raise_is_held_like_the_band():
    matrix, plan = _matrix(), _plan(46.0)
    now = replace(_raise(matrix, 0, 4, 50.0), running=True)
    plan = replace(plan, raises=(now, _raise(matrix, 40, 48, 50.0)), target_mapped=True)
    store = live_store_level_model(matrix, plan, 0.25)
    ahead = RAISE_CENT_PER_K_AND_HOUR * 0.25 / plan.capacity_kwh_per_k
    assert store.need_cent_per_kwh[3] == STORE_SLACK_PENALTY_CENT_PER_KWH
    assert store.need_cent_per_kwh[40] == pytest.approx(ahead)
    assert [r.running for r in _outlook("19:45", HIGH_BAND).raises] == [True, False]


# --- Live reads


def _consumer(*, target: bool = True) -> dict:
    bindings = {
        "sens_temperature_heat_storage": "Eq",
        "sens_temperature_heat_storage_low": "Low",
        "get_temperature_heat_storage_setpoint": "Soll",
        "get_temperature_heat_storage_tolerance": "Tol",
        "sens_operating_mode": "Mode",
    }
    if target:
        bindings["set_temperature_heat_storage_target"] = "Ziel"
    return {
        "id": "wp",
        "type": "thermal_annual",
        "nominal_power_kw": 2.0,
        "ehal_bindings": bindings,
        "thermal": {
            "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"},
            "heat_storage": {"volume_liters": 800.0, "setpoint_c": LOW, "tolerance_c": 2.0},
        },
    }


def _live(clock: str, *, consumer=None, build=plan_live_store_for_thermal_consumer, **values):
    consumer = _consumer() if consumer is None else consumer
    given = {"Eq": 44.0, "Low": 40.0, "Soll": LOW, "Tol": 2.0, "Mode": 0.0, **values}
    start = datetime.fromisoformat(f"2026-11-09T{clock}").replace(tzinfo=VIENNA)
    with live_cycle_scope(), patch(
        "integrations.loxone_client.fetch_loxone_generic_value", side_effect=given.get
    ), patch("runtime_store.planning_clock.planning_now", return_value=start):
        publish_cycle_forecasts({"wp": _forecast()})
        return build(
            consumer,
            house_profile={"land": "AT", "consumers": [consumer]},
            ambient_forecast_c=[5.0] * 24,
            solar_forecast_kw=[0.0] * 24,
        )


def test_live_plan_takes_the_raise_from_the_forecast_of_the_cycle():
    plan = _live("12:00")
    assert (plan.band, _local(plan.raises)) == (LOW_BAND, [("19:00", "21:00", HIGH)])


def test_live_plan_in_a_raise_uses_the_band_outside_and_still_forces_the_start_of_now():
    plan = _live("19:45", Soll=HIGH)
    assert (plan.band, plan.controller_start_c) == (LOW_BAND, HIGH - 2.0)
    assert plan.used_measured_low and plan.forced_hour_flags[0]


def test_without_a_target_only_the_running_raise_counts():
    consumer = _consumer(target=False)
    assert _live("12:00", consumer=consumer).raises == ()
    running = _live("19:45", consumer=consumer, Soll=HIGH)
    assert _local(running.raises) == [("19:45", "21:00", HIGH)]


def test_without_an_operating_mode_the_reported_band_is_held():
    plan = _live("19:45", Soll=HIGH, Mode=None)
    assert (plan.band, plan.raises) == (HIGH_BAND, ())


def test_the_report_shows_the_setpoint_of_now_and_the_raises():
    item = _live("19:45", Soll=HIGH, build=build_heat_storage_observability)
    assert (item["readings_c"]["setpoint"], item["readings_c"]["band_min"]) == (HIGH, HIGH - 2.0)
    assert item["setpoint_raises"]["setpoint_outside_c"] == LOW
    assert [r["setpoint_c"] for r in item["setpoint_raises"]["ahead"]] == [HIGH, HIGH]


# --- regressions


def test_the_live_cycle_sets_the_forecast_before_the_targets_build_the_store_plan(monkeypatch):
    consumer = _consumer()
    profile_doc = {"land": "AT", "consumers": [consumer]}
    matrix = _matrix()
    given = {"Eq": 44.0, "Low": 40.0, "Soll": LOW, "Tol": 2.0, "Mode": 0.0}
    source = {"id": "wp", "daily_target_source": "thermal_annual"}
    absent = {"effective": False, "cockpit_error": None, "ehal_state": "off", "source": None}
    plans = []

    def _targets(*, matrix):
        return {"wp": resolve_thermal_annual_horizon_kwh(source, matrix)}

    def _state(rows, _consumers, _targets, house):
        plans.append(live_store_plan_for_matrix(consumer, house, rows))
        return []

    settings = {"_house_profile": profile_doc}
    today = matrix[0]["slot_datetime"].date()
    for target, value in {
        "integrations.loxone_client.fetch_loxone_generic_value": given.get,
        "optimizer.thermal_live_store._live_ambient_forecast": lambda _h, **_k: [5.0] * 24,
        "optimizer.scenario_planning_scope.planning_runtime_settings": lambda *_a, **_k: settings,
        "optimizer.absent_mode.resolve_absent_status": lambda _p: absent,
        "live_cycle.inputs.config.get_resolved_runtime_settings": lambda: settings,
        "live_cycle.inputs.config.get_flexible_consumers": lambda: [source],
        "live_cycle.inputs.ehal_live.is_ehal_network_backend": lambda: True,
        "live_cycle.inputs.ev_assignment_live.tick": lambda: None,
        "live_cycle.inputs.consumer_targets.resolve_consumer_daily_targets": _targets,
        "live_cycle.inputs._collect_thermal_state": _state,
        "live_cycle.heat_setpoint._observe": lambda *_a: _forecast(today=today),
    }.items():
        monkeypatch.setattr(target, value)
    with live_cycle_scope():
        setup = resolve_consumers(SimpleNamespace(optimization_matrix=matrix))
    assert setup.targets["wp"] > 0.0
    assert "19:00" in [first for first, _end, _c in _local(plans[0].raises)]


def test_the_comparison_reports_the_highest_end_it_allows(monkeypatch):
    model = SimpleNamespace(live_store_plans={}, live_store_levels={"wp": None}, prob=None)
    matrix = _matrix()
    plan = replace(
        _plan(46.0), band=LOW_BAND, boost_k=3.0, store_max_c=60.0,
        raises=(_raise(matrix, 40, 48, HIGH),),
    )
    model.live_store_plans["wp"] = plan
    for name, value in {
        "optimizer.thermal_live_store.LiveStorePlan.band_released": property(lambda _p: True),
        "optimizer.milp_result._extract_milp_plan": lambda _m: {"p_pv_curtail": 0.0},
        "optimizer.heat_storage_target.forced_charge_ids": lambda *_a: [],
        "optimizer.heat_hot_charge._held_end_c": lambda *_a: None,
        "optimizer.heat_hot_charge._charges": lambda *_a: [(10, 1.0, 4.0)],
        "optimizer.heat_hot_charge._end_c": lambda *_a: 40.0,
    }.items():
        monkeypatch.setattr(name, value)
    assert hot_charge_caps_c(model, matrix) == {"wp": 47.0}


def _plan_from(matrix, first: int, **changes):
    plan = replace(
        _plan(34.0), band=LOW_BAND, boost_k=3.0, raises=(_raise(matrix, 40, 48, HIGH),),
        start_at=matrix[first]["slot_datetime"].astimezone(timezone.utc),
    )
    return replace(plan, **changes)


def test_a_charge_long_before_a_raise_is_sent_the_normal_end():
    matrix = _matrix()
    far, near = _plan_from(matrix, 0), _plan_from(matrix, 34)
    assert (far.charge_max_at_c(1), near.charge_max_at_c(1)) == (36.0, 47.0)
    over = 100.0 * far.capacity_kwh_per_k
    assert (store_charge_target_c(far, 2, over), store_charge_target_c(near, 2, over)) == (36.0, 47.0)


def test_a_forced_charge_long_before_a_raise_ends_at_the_normal_end(monkeypatch):
    plan = _plan_from(_matrix(), 0)
    level = SimpleNamespace(levels={0: 1.0, 1: 1.0}, level_kwh=lambda _slot: 1.0)
    model = SimpleNamespace(
        live_store_plans={"wp": plan}, live_store_levels={"wp": (None, level)},
        planned_consumers=[{"id": "wp"}],
    )
    monkeypatch.setattr("optimizer.heat_storage_target.planned_run_kw", lambda *_a: [2.0, 2.0])
    assert heat_storage_targets(model, ("wp",)) == {"wp": 34.0}


def test_without_a_source_value_no_charge_goes_above_the_setpoint_outside_a_raise():
    plan = _plan_from(
        _matrix(), 0, efficiency=LiveEfficiency(source=EFFICIENCY_JAZ_NO_SOURCE_VALUE)
    )
    assert (plan.charge_max_at_c(0), plan.charge_max_at_c(41)) == (LOW, HIGH)


@pytest.mark.parametrize("configured", [LOW, HIGH])
def test_a_missing_setpoint_reading_does_not_move_the_raises(configured):
    consumer = _consumer()
    consumer["thermal"]["heat_storage"]["setpoint_c"] = configured
    plan = _live("19:45", consumer=consumer, Soll=None)
    assert (plan.band.setpoint_c, plan.raises) == (configured, ())


def test_without_a_target_a_raise_not_yet_reported_does_not_count():
    assert _live("19:15", consumer=_consumer(target=False)).raises == ()
