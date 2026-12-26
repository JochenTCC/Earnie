"""Regression tests for the EV booking and reserve findings of the December 2026 review.

EVSIM-1, 2, 4, 5, 7, 8, 9, NEW-2 and the "heating was scheduled" display rule.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import optimizer
from optimizer import charging_schedule, charging_session as cs
from optimizer.appliance_recommendation import recommend_start_times
from optimizer.deviation_facts import build_slot_deviation_facts
from optimizer.slot_duration import fixed_offset_local
from runtime_store.planning_clock import planning_freeze
from settings.ehal_marker_resolve import marker_sens_consumer_active

VIENNA = ZoneInfo("Europe/Vienna")
T0 = datetime(2026, 10, 15, 2, 0, tzinfo=timezone.utc)
EV = {
    "id": "car",
    "name": "Car",
    "type": "ev",
    "daily_target_kwh": 0.0,
    "charging_schedule": {
        "enabled": True,
        "weekday": {"car_available_from_hour": 18, "ready_by_hour": 7},
        "weekend": {"car_available_from_hour": 18, "ready_by_hour": 7},
    },
}


def _ctx(target: float, **fields) -> dict:
    deadline = datetime(2026, 10, 15, 7, 0, tzinfo=timezone.utc)
    return {"active": True, "plugged_in": True, "deadline": deadline, "target_kwh": target, **fields}


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    monkeypatch.setattr(optimizer, "CONSUMER_STATE_FILE", str(tmp_path / "state.json"))


def _book(minute: float, ctx: dict, live_kw: float) -> dict:
    with planning_freeze(T0 + timedelta(minutes=minute)):
        optimizer.register_consumer_delivery(
            {"car": live_kw}, {"car": ctx}, [EV], live_flex_kw={"car": live_kw}
        )
        return optimizer._load_consumer_state({"car": ctx}, [EV])


def _remaining(minute: float, ctx: dict) -> float:
    with planning_freeze(T0 + timedelta(minutes=minute)):
        return optimizer.get_consumer_remaining_kwh([EV], charging_contexts={"car": ctx})["car"]


# --- EVSIM-9: a second run in the same quarter hour ---


def test_evsim9_extra_runs_book_only_the_time_since_the_last_one(state_file):
    ctx = _ctx(12.0, actual_soc=60.0)
    _book(0, ctx, 11.0)
    for minute in (3, 6, 15):
        state = _book(minute, ctx, 11.0)
    assert state["charging_sessions"]["car"]["delivered_kwh"] == pytest.approx(5.5, abs=0.01)


def test_evsim9_an_outage_books_one_quarter_hour(state_file):
    ctx = _ctx(12.0, actual_soc=60.0)
    _book(0, ctx, 11.0)
    state = _book(120, ctx, 11.0)
    assert state["charging_sessions"]["car"]["delivered_kwh"] == pytest.approx(5.5, abs=0.01)


# --- EVSIM-1: plug signal, but no SoC of the car ---


def test_evsim1_booked_energy_counts_when_the_soc_is_unknown(state_file):
    ctx = _ctx(12.0, soc_unknown=True)
    assert _remaining(0, ctx) == pytest.approx(12.0)
    _book(0, ctx, 11.0)
    assert _remaining(1, ctx) == pytest.approx(9.25)


def test_evsim1_a_soc_that_stops_arriving_keeps_the_need_of_the_car(state_file):
    """The car came with 20 kWh missing; the configured rest SoC says 12 kWh."""
    _book(0, _ctx(20.0, actual_soc=46.7), 11.0)
    gap = _ctx(12.0, soc_unknown=True)
    assert _remaining(1, gap) == pytest.approx(17.25)
    _book(15, gap, 11.0)
    assert _remaining(16, gap) == pytest.approx(14.5)


def test_evsim1_the_target_is_reached_although_earnie_still_measures_its_own_power(state_file):
    ctx = _ctx(5.5, soc_unknown=True)
    _book(0, ctx, 11.0)
    state = _book(15, ctx, 11.0)
    assert _remaining(15, ctx) == 0.0
    assert state["plug_cycle_fulfilled"] == {"car": True}


def test_evsim1_the_context_says_that_the_soc_is_unknown(monkeypatch):
    from optimizer import charging_resolve

    monkeypatch.setattr(charging_resolve._cc(), "loxone_reports_charge_complete", lambda _c: False)
    monkeypatch.setattr(charging_resolve._cc(), "fetch_loxone_actual_soc_percent", lambda _c: None)
    out = charging_resolve._config_path_apply_live_ist_soc(
        _ctx(12.0), EV, capacity_kwh=60.0, limit_soc=80.0, from_loxone=False
    )
    assert (out["target_kwh"], out["soc_unknown"], out["limit_soc"]) == (12.0, True, 80.0)


# --- EVSIM-2: a car that stays plugged in needs energy again ---

REACHED = {"car": {"limit_soc": 80.0, "actual_soc": 80.0}}


@pytest.mark.parametrize(
    ("fields", "latched"),
    [
        ({"limit_soc": 80.0, "actual_soc": 80.0}, True),
        ({"limit_soc": 80.0, "actual_soc": 76.0}, True),
        ({"limit_soc": 80.0, "actual_soc": 75.0}, False),
        ({"limit_soc": 100.0, "actual_soc": 80.0}, False),
        ({"limit_soc": 60.0, "actual_soc": 80.0}, True),
        ({"limit_soc": 80.0, "actual_soc": 80.0, "urgent_min_kwh": 3.0}, False),
        ({"immediate_charge": True}, False),
        ({}, True),
    ],
)
def test_evsim2_new_demand_clears_the_latch(fields, latched):
    out = cs.drop_latch_on_new_demand({"car": True}, {"car": _ctx(6.0, **fields)}, REACHED)
    assert out == ({"car": True} if latched else {})


def test_evsim2_the_next_night_charges_after_a_drive_without_a_plug_change():
    raw = {
        "date": "2026-10-15",
        "charging_sessions": {},
        "plug_cycle_fulfilled": {"car": True},
        "plug_cycle_reached": REACHED,
    }
    ctx = _ctx(24.0, limit_soc=80.0, actual_soc=40.0)
    state = cs.normalize_consumer_state(raw, "2026-10-15", {"car": ctx}, {"car": EV}, now=T0)
    assert state["plug_cycle_fulfilled"] == {} and state["plug_cycle_reached"] == {}
    assert state["charging_sessions"]["car"]["target_kwh"] == 24.0


def test_evsim2_limit_and_soc_are_kept_from_the_moment_of_the_latch():
    first = cs.sync_plug_cycle_reached({}, {"car": True}, {"car": _ctx(0.0, limit_soc=80.0, actual_soc=79.0)})
    later = cs.sync_plug_cycle_reached(first, {"car": True}, {"car": _ctx(0.0, limit_soc=80.0, actual_soc=76.0)})
    assert later == {"car": {"limit_soc": 80.0, "actual_soc": 79.0}}


# --- EVSIM-4, 5: physical packs as appliance reserve ---

PACK = {
    "id": "ps",
    "type": "powerstation",
    "backing": "physical",
    "role": "single_use",
    "battery_capacity_kwh": 2.0,
    "battery_min_soc": 10.0,
    "battery_max_soc": 100.0,
    "battery_max_charge_power_kw": 1.2,
}


@pytest.fixture
def pack(tmp_path, monkeypatch):
    from integrations import ehal_live
    from optimizer import powerstation_live as live
    from runtime_store import powerstation_reserves as store

    values: dict[str, float | None] = {}
    appliance = {"id": "wm", "mode": "reserve", "powerstation_id": "ps", "default_power_kw": 0.5}
    appliance["default_runtime_h"] = 2.0
    monkeypatch.setattr(store, "_path", lambda: str(tmp_path / "reserves.json"))
    monkeypatch.setattr(live, "_planning_powerstations", lambda report=None: [PACK])
    monkeypatch.setattr(live, "_reserve_appliances", lambda report=None: [appliance])
    monkeypatch.setattr(live, "_consumers_by_id", lambda report=None: {})
    monkeypatch.setattr(live, "_binding_for_ps", lambda _id, kind: kind if kind in values else "")
    monkeypatch.setattr(ehal_live, "read_mapped_ess_soc", lambda _ps: values["sens_ess_soc"])
    monkeypatch.setattr(ehal_live, "read_ess_power_w", lambda _ps: values["sens_ess_power"])

    def cycle(now=T0, telemetry=None):
        reserves = live.load_cycle_reserves(telemetry, absent_active=False)
        charge = live.physical_charge_setpoints_kw(reserves)["ps"]
        live.advance_physical_reserves(reserves, dt_h=0.25, now=now)
        return reserves[0]["state"], charge

    return values, cycle, store


def test_evsim4_a_pack_without_soc_is_full_after_the_energy_was_sent(pack):
    _values, cycle, _store = pack
    seen = [cycle() for _ in range(5)]
    assert seen == [("empty", 1.2), ("charging", 1.2), ("charging", 1.2), ("charging", 1.2), ("standby", 0.0)]


def test_evsim4_the_own_soc_of_the_pack_decides(pack):
    values, cycle, _store = pack
    for soc, expected in ((30.0, 1.2), (30.0, 1.2), (59.0, 1.2), (60.0, 0.0), (58.0, 0.0), (50.0, 1.2)):
        values["sens_ess_soc"] = soc
        assert cycle()[1] == expected, f"SoC {soc}"
    values["sens_ess_soc"] = None
    assert cycle()[1] == 1.2, "no value: starts from the last known energy"


def test_a_mapped_soc_without_a_value_does_not_charge_without_end(pack, caplog):
    """Found in the lab test of 2026-12-26: the level stood still, the pack was never full."""
    values, cycle, _store = pack
    values["sens_ess_soc"] = None
    seen = [cycle() for _ in range(5)]
    assert seen == [("empty", 1.2), ("charging", 1.2), ("charging", 1.2), ("charging", 1.2), ("standby", 0.0)]
    assert "ess.ps.sens_ess_soc) ohne Wert" in caplog.text


def test_a_soc_that_arrives_again_replaces_the_calculated_level(pack):
    values, cycle, _store = pack
    values["sens_ess_soc"] = 40.0
    cycle()
    values["sens_ess_soc"] = None
    assert cycle() == ("charging", 1.2)  # 0.6 kWh + 0.3 kWh sent
    values["sens_ess_soc"] = 40.0
    assert cycle() == ("charging", 1.2)
    values["sens_ess_soc"] = None
    assert [cycle()[1] for _ in range(3)] == [1.2, 1.2, 0.0], "0.6 kWh again, not 0.9"


def test_evsim4_the_run_ends_and_the_pack_is_refilled(pack):
    _values, cycle, store = pack
    store.save_reserve_states({"ps": store.default_state(1.0)})
    store.set_trigger("ps", active=True, now=T0)
    assert cycle(T0 + timedelta(minutes=30)) == ("discharging", 0.0)
    cycle(T0 + timedelta(minutes=91))
    assert cycle(T0 + timedelta(minutes=92)) == ("empty", 1.2)


@pytest.mark.parametrize(("watt", "state"), [(30.0, "empty"), (-400.0, "empty"), (None, "empty"), (400.0, "discharging")])
def test_evsim5_the_output_of_the_pack_releases_the_reserve(pack, watt, state):
    values, cycle, _store = pack
    values["sens_ess_power"] = watt
    assert cycle()[0] == state


def test_evsim5_the_power_comes_from_the_push_inbox_in_watt(monkeypatch):
    from integrations import ehal_live

    seen = []
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: False)
    monkeypatch.setattr(
        ehal_live.loxone_client,
        "fetch_loxone_generic_value",
        lambda address: seen.append(address) or 0.4,
    )
    assert ehal_live.read_ess_power_w({"id": "ps"}) == pytest.approx(400.0)
    assert seen == ["ess.ps.sens_ess_power"]


# --- NEW-2: "device runs" by push ---


@pytest.mark.parametrize("scope", ["consumer", "flex"])
def test_new2_an_empty_binding_means_push(scope):
    consumer = {"id": "wm", "type": "generic", "ehal_bindings": {f"{scope}.wm.sens_consumer_active": ""}}
    assert marker_sens_consumer_active(consumer) == "consumer.wm.sens_consumer_active"


def test_new2_without_a_binding_there_is_no_signal():
    consumer = {"id": "wm", "type": "generic", "ehal_bindings": {"consumer.wm.sens_power_act": ""}}
    assert marker_sens_consumer_active(consumer) == ""


# --- EVSIM-7: stars with free or paid energy ---


def test_evsim7_the_cheapest_start_has_the_most_stars_below_zero():
    start = datetime(2027, 6, 6, 10)
    slots = [
        {
            "slot_datetime": start + timedelta(minutes=15 * i),
            "k_act": abs(i - 14) - 6.0,
            "k_push_act": abs(i - 14) - 6.0,
            "expected_p_pv": 0.0,
            "expected_p_act": 0.0,
        }
        for i in range(48)
    ]
    result = recommend_start_times(slots, 2.0, 2.0)
    by_cost = [option.stars for option in sorted(result.options, key=lambda o: o.cost_eur)]
    assert result.cheapest.cost_eur < 0 and by_cost[0] == 5 and by_cost[-1] == 1
    assert by_cost == sorted(by_cost, reverse=True) and len(set(by_cost)) >= 4


# --- EVSIM-8: ready-by time in the night of a clock change ---


@pytest.mark.parametrize("evening", [datetime(2027, 3, 27, 22, 0), datetime(2027, 10, 30, 22, 0)])
def test_evsim8_ready_by_is_the_local_time_of_the_morning(evening, monkeypatch):
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    reference = fixed_offset_local(evening.replace(tzinfo=VIENNA), VIENNA)
    parse = charging_schedule.parse_loxone_ready_by_time
    moments = [parse(raw, reference) for raw in ("Morgen, 07:00", "Heute, 07:00", 7.0, 700.0)]
    moments.append(charging_schedule.charging_deadline_after(reference, EV))
    local = {moment.astimezone(VIENNA).strftime("%d %H:%M") for moment in moments}
    assert local == {f"{evening.day + 1} 07:00"}
    assert {moment.hour for moment in moments} == {7}, "shown as it is stored"
    arrival = charging_schedule.next_scheduled_availability(reference, EV)
    assert arrival.astimezone(VIENNA).hour == 18


# --- display rule ---


def test_heating_later_in_the_plan_is_not_heating_now():
    def scheduled(hours):
        item = {"consumer_id": "spa", "heating_hours": len(hours), "heating_schedule": hours}
        return build_slot_deviation_facts({"thermal_observability": [item]}).thermal["spa"].heating_scheduled

    assert scheduled([0, 5]) is True
    assert scheduled([5]) is False
