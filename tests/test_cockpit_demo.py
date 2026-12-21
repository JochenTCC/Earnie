"""Cockpit demo mode (P7, P7b): switch, clock of the time lapse, example house and its plans."""
from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from ui import cockpit_cards as cards
from ui import cockpit_demo as demo
from ui import cockpit_demo_house as house
from ui.cockpit_status import cockpit_status

TZ = ZoneInfo("Europe/Vienna")
THURSDAY = date(2027, 1, 14)
HOME = house.ARRIVAL_INDEX
END = house.LAST_INDEX


@pytest.mark.parametrize("raw, expected", [(None, False), ("", False), ("0", False), ("1", True)])
def test_switch(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv(demo.ENV, raising=False)
    else:
        monkeypatch.setenv(demo.ENV, raw)
    assert demo.active() is expected


def test_switch_rejects_other_values(monkeypatch):
    monkeypatch.setenv(demo.ENV, "ja")
    with pytest.raises(ValueError, match="EARNIE_COCKPIT_DEMO"):
        demo.active()


# --- clock ----------------------------------------------------------------------------------


def test_a_halted_clock_does_not_move():
    assert demo.advanced(demo.Clock(5), 1000.0, stops=True) == demo.Clock(5)


def test_the_clock_moves_in_whole_slots_and_keeps_the_rest():
    moved = demo.advanced(demo.Clock(0, since=100.0), 105.0, stops=True)
    assert moved == demo.Clock(2, since=104.0)
    assert demo.advanced(moved, 106.0, stops=True).index == 3


def test_the_clock_halts_at_every_scene():
    clock, visited = demo.Clock(0), []
    while clock.index < END:
        clock = demo.advanced(demo.Clock(clock.index, since=0.0), 10_000.0, stops=True)
        assert not clock.playing
        visited.append(clock.index)
    assert visited == [index for index, _title in demo.SCENES[1:]]


def test_without_stops_the_clock_runs_to_the_end():
    assert demo.advanced(demo.Clock(0, since=0.0), 10_000.0, stops=False) == demo.Clock(END)


@pytest.mark.parametrize("index, title", demo.SCENES)
def test_scene_titles_name_their_clock_time(index, title):
    _day, clock = house.slot_clock(index)
    assert title.startswith(f"{clock.hour}:{clock.minute:02d} ")


@pytest.mark.parametrize(
    "today, expected",
    [
        (THURSDAY, THURSDAY),
        (date(2027, 1, 15), THURSDAY),  # Friday: the next morning would be a Saturday
        (date(2027, 1, 17), THURSDAY),
        (date(2027, 3, 28), date(2027, 3, 25)),  # spring clock change
        (date(2027, 10, 31), date(2027, 10, 28)),  # autumn clock change
    ],
)
def test_story_starts_on_a_plain_working_day(today, expected):
    assert demo.story_date(today, TZ) == expected


def test_slot_index_is_the_inverse_of_slot_clock():
    for index in range(house.SLOT_COUNT):
        assert house.slot_index(*house.slot_clock(index)) == index


# --- the planned day ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def base() -> tuple[house.HouseSlot, ...]:
    return house.plan((), house.DEFAULT_WISH)


def _charging(slots) -> list[int]:
    return [i for i, slot in enumerate(slots) if slot.ev_kw > 0]


def test_every_scene_shows_its_situation(base):
    rules = {
        index: cockpit_status(demo.build_day(base, index, THURSDAY, TZ).facts(absent=False)).rule
        for index, _title in demo.SCENES
    }
    assert rules == {
        0: "battery_supplies",
        8: "battery_pv",
        20: "heat_pump",
        HOME: "battery_supplies",
        72: "ev_charging",
        80: "battery_grid",
        END: "battery_supplies",
    }


def test_the_heat_pump_uses_the_sun_at_noon(base):
    facts = demo.build_day(base, 20, THURSDAY, TZ).facts(absent=False)
    assert "mit Sonnenstrom" in cockpit_status(facts).sentence


def test_the_car_waits_for_the_cheap_night(base):
    charging = _charging(base)
    assert charging[0] > HOME and charging[-1] < END
    assert max(base[i].price_ct for i in charging) < base[HOME].price_ct / 2
    assert base[END].ev_soc == pytest.approx(80.0, abs=0.2)
    steps = cards.next_steps(demo.build_day(base, HOME, THURSDAY, TZ).facts(absent=False))
    assert any("🚗 lädt" in step.text for step in steps)


def test_battery_and_car_follow_the_booked_energy(base):
    for slot, after in zip(base, base[1:]):
        assert 10.0 - 1e-6 <= slot.battery_soc <= 100.0 + 1e-6
        if slot.battery_kw > 0.05:
            assert after.battery_soc > slot.battery_soc
        elif slot.battery_kw < -0.05:
            assert after.battery_soc < slot.battery_soc
        gained = (after.ev_soc - slot.ev_soc) / 100.0 * house.EV_CAPACITY_KWH
        assert gained == pytest.approx(slot.ev_kw * 0.25 * house.EV_EFFICIENCY)


def test_heat_is_delivered_in_each_part_of_the_day(base):
    for start, end, kwh in house._HEAT_BLOCKS:
        assert sum(s.heat_kw for s in base[start:end]) * 0.25 >= kwh - 0.01


def test_live_readings_balance(base):
    for index in (0, 20, HOME, 80):
        power = demo.build_day(base, index, THURSDAY, TZ).power
        assert power["pv"] + power["battery"] + power["grid"] == pytest.approx(
            power["house"], abs=0.02
        )


def test_the_day_is_cheaper_than_without_earnie(base):
    other = house.without_earnie(base, 80.0)
    assert other[END].ev_soc == pytest.approx(80.0, abs=0.2)
    heat = [sum(s.heat_kw for s in slots[:92]) for slots in (base, other)]
    assert heat[0] >= heat[1] - 0.1  # the comparison heats no more than Earnie does
    assert base[END].battery_soc >= other[END].battery_soc  # nor does Earnie leave it emptier
    assert house.cost_euro(base, END) < house.cost_euro(other, END) - 3.0


# --- planning again -------------------------------------------------------------------------


def test_earlier_and_fuller_is_ready_in_time_and_keeps_the_past(base):
    wish = house.CarWish(house.slot_index(1, time(6, 30)), 90.0)
    slots = house.plan(base[:HOME], wish)
    assert slots[:HOME] == base[:HOME]
    assert slots[wish.ready_index].ev_soc == pytest.approx(90.0, abs=0.2)
    assert all(i < wish.ready_index for i in _charging(slots))


def test_charge_now_starts_at_once_and_costs_more(base):
    slots = house.plan(base[:HOME], house.CarWish(END, 80.0, charge_now=True))
    charging = _charging(slots)
    assert charging == list(range(HOME, HOME + len(charging)))
    assert house.cost_euro(slots, END) > house.cost_euro(base, END) + 2.0


def test_charge_now_before_the_car_is_home_starts_at_its_arrival(base):
    slots = house.plan(base[:8], house.CarWish(END, 80.0, charge_now=True))
    assert _charging(slots)[0] == HOME


def test_a_half_hour_deadline_is_kept_exactly(base):
    """The optimizer reads clock times in full hours; the windows name the slots instead."""
    slots = house.plan(base[:HOME], house.CarWish(HOME + 2, 80.0))
    assert _charging(slots) == [HOME, HOME + 1]


def test_without_a_ready_time_the_car_stays_as_it_is(base):
    slots = house.plan(base[:HOME], house.CarWish(None, 80.0))
    assert _charging(slots) == []


def test_a_failed_solve_is_an_error(base, monkeypatch):
    monkeypatch.setattr(house, "milp_horizon_schedule", lambda *_a, **_k: [{}])
    with pytest.raises(ValueError, match="nicht planen"):
        house.plan(base[:3], house.CarWish(END, 55.0))


def test_the_plan_takes_nothing_from_the_installation(base, monkeypatch):
    """House, tariff and battery of the installation must not reach the example house."""
    import config

    def _refuse(*_args, **_kwargs):
        raise AssertionError("Beispielhaus darf die Installation nicht lesen")

    for name in (
        "get_flexible_consumers",
        "get_battery_params",
        "get_battery_params_list",
        "get_battery_wear_cent_per_kwh",
        "get_push_price_cent",
        "get_resolved_runtime_settings",
        "get_appliances",
        "get_threshold_power",
        "get",
    ):
        monkeypatch.setattr(config, name, _refuse)
    house.plan.cache_clear()
    again = house.plan((), house.DEFAULT_WISH)
    assert house.cost_euro(again, END) == pytest.approx(house.cost_euro(base, END), abs=0.05)


def test_now_is_the_first_plan_slot(base):
    day = demo.build_day(base, HOME, THURSDAY, TZ)
    assert day.now == datetime(2027, 1, 14, 17, 30, tzinfo=TZ) == day.slots[0].start
    assert day.slots[-1].start == datetime(2027, 1, 15, 23, 45, tzinfo=TZ)
    assert day.ev_live[house.EV_ID].plugged
    assert not demo.build_day(base, HOME - 1, THURSDAY, TZ).ev_live[house.EV_ID].plugged


def test_the_weekly_plan_assumes_the_charge_the_car_comes_home_with():
    """The weekly plan shows this value; it said 60 % while the car arrived with 35 %."""
    weekday = demo._EV["charging_schedule"]["weekday"]
    assert weekday["daily_rest_soc"] == house.EV_SOC_ARRIVAL
