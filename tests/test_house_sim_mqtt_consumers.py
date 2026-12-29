"""Wallbox with a car and heat pump with a store of the simulated MQTT house: setpoints, enables, fallback."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from house_sim.device_sim.events import EventError
from house_sim.device_sim.sim_config import parse_config
from house_sim.device_sim.simulator import Simulator
from integrations import mqtt_contract as contract
from tests.test_house_sim_mqtt import NIGHT, NOON, POWER, READY_BY, House, _raw

EVCS, CAR, WP = "evcs.garage.", "ev.auto.", "heatpump.wp."
EV_MODE, CURRENT = EVCS + "set_evcs_mode", EVCS + "set_evcs_max_current"
ENABLE, SG_READY = WP + "set_enable", WP + "set_sg_ready_state"
TARGET = WP + "set_temperature_heat_storage_target"
CHARGE_NOW = {EV_MODE: 2, CURRENT: 10}
HEAT = {ENABLE: 1, SG_READY: 3, TARGET: 50}
STOPPED = {EV_MODE: 0, CURRENT: 0, ENABLE: 0, SG_READY: 2, TARGET: 0}
SAFE = {EV_MODE: 1, CURRENT: 16, ENABLE: 1, SG_READY: 2, TARGET: 0}


def _house(start: datetime = NIGHT, *, store_c: float | None = None, **changes: dict) -> House:
    house = House(start)
    if changes:
        raw = _raw()
        for part, values in changes.items():
            raw[part].update(values)
        house.sim = Simulator(parse_config(raw), start)
        house.home = house.sim.smarthome
        house.home.report_connection(True)
    if store_c is not None:
        house.trigger("set_store_temperature", temp_c=store_c)
    return house


def _car(house: House) -> dict:
    return house.sim.snapshot()["wallbox"]


def _wp(house: House) -> dict:
    return house.sim.snapshot()["heat_pump"]


def _applied(house: House) -> dict[str, float]:
    return {name: value for name, value in house.applied().items() if name in SAFE}


# --- telemetry


def test_telemetry_of_both_devices_in_ehal_units():
    house = _house()
    house.online({**CHARGE_NOW, **HEAT})
    values = house.measured()
    assert values[EVCS + "sens_evcs_active_power"] == pytest.approx(2300)
    assert values[EVCS + "sens_evcs_connected"] == 1
    assert (values[CAR + "sens_evcs_bat_capacity"], values[CAR + "get_evcs_limit_soc"]) == (40, 80)
    assert values[CAR + "sens_evcs_soc_act"] == pytest.approx(40, abs=0.1)
    assert values[WP + "sens_power_act"] == pytest.approx(1500)
    assert values[WP + "sens_heat_power"] == pytest.approx(6000)
    assert values[WP + "sens_consumer_active"] == 1
    assert (values[WP + "sens_operating_mode"], values[WP + "sens_sg_ready_state"]) == (1, 3)
    assert values[WP + "sens_temperature_heat_storage"] == pytest.approx(46, abs=0.1)
    band = [values[WP + f"get_temperature_heat_storage_{name}"] for name in ("setpoint", "tolerance", "max")]
    assert band == [45, 3, 60]


def test_digital_signals_follow_the_devices():
    house = _house()
    house.trigger("connect_car", active=False)
    house.online({**CHARGE_NOW, **STOPPED})
    values = house.measured()
    assert values[EVCS + "sens_evcs_connected"] == 0
    assert values[WP + "sens_consumer_active"] == 0
    assert (values[WP + "sens_operating_mode"], values[WP + "sens_sg_ready_state"]) == (4, 1)


@pytest.mark.parametrize(
    "ready_by, clock, text",
    [("07:00", (6, 59), "Heute, 07:00"), ("07:00", (7, 0), "Morgen, 07:00"), ("", (6, 0), "-")],
)
def test_ready_by_time_is_understood_by_earnie(ready_by, clock, text):
    from runtime_store.ehal_push_inbox import READY_BY_KIND

    house = _house(datetime(2026, 12, 18, *clock, tzinfo=timezone.utc) - timedelta(seconds=1))
    house.trigger("set_ready_by", time=ready_by)
    sent = house.telemetry()[READY_BY]
    assert sent == text
    assert READY_BY.endswith(READY_BY_KIND) and contract.parse_signal(READY_BY, sent)[1]


@pytest.mark.parametrize("style", ["unit", "comma"])
def test_wrong_formats_are_refused_by_earnie_for_every_signal(style):
    house = _house()
    house.trigger("mqtt_format", signal="all", format=style)
    sent = {name: text for name, text in house.telemetry().items() if name.startswith(("ev", "heatpump"))}
    assert len(sent) == 15
    accepted = {name: text for name, text in sent.items() if contract.parse_signal(name, text)[1]}
    assert not accepted


# --- wallbox


@pytest.mark.parametrize(
    "setpoints, power_w",
    [
        ({EV_MODE: 2, CURRENT: 10}, 2300),
        ({EV_MODE: 2, CURRENT: 40}, 3680),
        ({EV_MODE: 2, CURRENT: 5.9}, 0),
        ({EV_MODE: 2, CURRENT: 0}, 0),
        ({EV_MODE: 0, CURRENT: 16}, 0),
        ({EV_MODE: 1, CURRENT: 16}, 0),
    ],
)
def test_wallbox_follows_mode_and_current_at_night(setpoints, power_w):
    house = _house()
    house.online(setpoints)
    assert _car(house)["power_w"] == pytest.approx(power_w)


def test_pv_mode_charges_with_the_surplus_up_to_the_current():
    house = _house(NOON)
    house.online({EV_MODE: 1, CURRENT: 16, ENABLE: 0})
    assert _car(house)["power_w"] == pytest.approx(3680)
    house.send({CURRENT: 8})
    house.run(2)
    assert _car(house)["power_w"] == pytest.approx(1840)
    house.send({CURRENT: 16})
    pv_ac_w = house.state.pv_available_w * 0.97
    base_w = house.state.load_w - _car(house)["power_w"]
    house.trigger("extra_load", power_w=pv_ac_w - base_w - 2000, minutes=5)
    house.run(2)
    assert _car(house)["power_w"] == pytest.approx(2000, abs=20)
    house.trigger("extra_load", power_w=pv_ac_w - base_w - 1000, minutes=5)
    house.run(2)
    assert _car(house)["power_w"] == 0, "below the smallest current"


def test_the_car_charges_and_stops_at_its_limit_or_when_unplugged():
    house = _house()
    house.online(CHARGE_NOW)
    house.run(3600, heartbeat=True, setpoints=CHARGE_NOW)
    assert _car(house)["soc_pct"] == pytest.approx(40 + 100 * 2.3 / 40, abs=0.1)
    house.trigger("set_car_limit", soc_pct=45)
    house.run(2)
    assert _car(house)["power_w"] == 0
    house.trigger("set_car_limit", soc_pct=80)
    house.run(2)
    assert _car(house)["power_w"] == pytest.approx(2300)
    house.trigger("connect_car", active=False)
    house.run(2)
    assert _car(house)["power_w"] == 0


def test_the_house_covers_the_new_loads():
    house = _house()
    house.online({**CHARGE_NOW, **HEAT})
    state = house.state
    assert state.load_w == pytest.approx(230 + 2300 + 1500)
    assert state.grid_w == pytest.approx(state.load_w - state.ac_w)
    assert house.measured()[POWER] == pytest.approx(state.load_w / 0.97, abs=5)


# --- heat pump


@pytest.mark.parametrize("target", [0, 50])
def test_sg_ready_one_locks_the_heat_pump_also_with_a_target(target):
    house = _house(store_c=35)
    house.online({ENABLE: 1, SG_READY: 1, TARGET: target})
    wp = _wp(house)
    assert (wp["power_w"], wp["operating_mode"], wp["sg_ready_state"]) == (0, 4, 1)
    assert wp["charge_end_c"] is None
    house.send({SG_READY: 3})
    house.run(2)
    assert _wp(house)["power_w"] == pytest.approx(1500)


def test_enable_zero_locks_the_heat_pump_even_with_a_cold_store():
    house = _house(store_c=35)
    house.online({ENABLE: 0, SG_READY: 3, TARGET: 50})
    assert (_wp(house)["power_w"], _wp(house)["operating_mode"]) == (0, 4)
    house.send({ENABLE: 1})
    house.run(2)
    assert _wp(house)["power_w"] == pytest.approx(1500)
    house.send({ENABLE: 0})
    house.run(2)
    assert _wp(house)["power_w"] == 0


@pytest.mark.parametrize(
    "setpoints, start_c, end_c",
    [
        ({ENABLE: 1, SG_READY: 2, TARGET: 0}, 41, 45),
        ({ENABLE: 1, SG_READY: 3, TARGET: 0}, 46, 55),
        ({ENABLE: 1, SG_READY: 3, TARGET: 49}, 45, 52),
        ({ENABLE: 1, TARGET: 49}, 45, 52),
        ({ENABLE: 1, SG_READY: 4, TARGET: 49}, 58, 60),
    ],
    ids=["own-setpoint", "boost", "target", "target-only", "forced"],
)
def test_store_is_charged_to_the_end_of_the_request(setpoints, start_c, end_c):
    house = _house(store_c=start_c, heat_pump={"heat_demand_kw": 0, "heat_loss_kw_per_k": 0, "capacity_kwh_per_k": 0.2})
    house.online(setpoints)
    assert _wp(house)["power_w"] == pytest.approx(1500)
    house.run(1500, heartbeat=True, setpoints=setpoints)
    assert _wp(house)["store_c"] == pytest.approx(end_c, abs=0.01)
    assert _wp(house)["power_w"] == 0


@pytest.mark.parametrize("start_c, runs", [(45.9, True), (46.1, False)])
def test_a_target_starts_the_heat_pump_below_target_minus_tolerance(start_c, runs):
    house = _house(store_c=start_c)
    house.online({ENABLE: 1, SG_READY: 3, TARGET: 49})
    assert (_wp(house)["power_w"] > 0) is runs


def test_a_locked_store_cools_down_to_the_surroundings_only():
    house = _house(store_c=15.5)
    house.online(STOPPED)
    house.run(3600, heartbeat=True, setpoints=STOPPED)
    assert _wp(house)["store_c"] == pytest.approx(15, abs=0.1)


# --- fallback


def _go_offline(house: House) -> None:
    house.home.receive("earnie/status", b"offline", False)
    house.run(1)


def _lose_the_heartbeat(house: House) -> None:
    house.run(61)


@pytest.mark.parametrize("start_fallback", [_go_offline, _lose_the_heartbeat])
def test_fallback_charges_with_pv_and_returns_the_heat_pump_to_its_controller(start_fallback):
    house = _house()
    house.online({**CHARGE_NOW, **HEAT})
    assert _car(house)["power_w"] > 0 and _wp(house)["power_w"] > 0
    start_fallback(house)
    assert _applied(house) == SAFE
    assert (_car(house)["power_w"], _wp(house)["power_w"]) == (0, 0)
    house.trigger("set_store_temperature", temp_c=41)
    house.run(2)
    assert _wp(house)["power_w"] == pytest.approx(1500), "the heat pump keeps the house warm by itself"


def test_fallback_releases_a_locked_heat_pump_and_a_switched_off_wallbox():
    house = _house(NOON, store_c=41)
    house.online(STOPPED)
    assert (_car(house)["power_w"], _wp(house)["power_w"]) == (0, 0)
    _go_offline(house)
    assert _car(house)["power_w"] == pytest.approx(3680)
    assert _wp(house)["power_w"] == pytest.approx(1500)


def test_old_setpoints_of_both_do_not_come_back_with_online():
    house = _house()
    house.online({**CHARGE_NOW, **HEAT})
    _go_offline(house)
    house.online()
    assert _applied(house) == SAFE
    house.online({**CHARGE_NOW, **HEAT})
    assert _applied(house) == {**CHARGE_NOW, **HEAT}


def test_setpoints_that_are_not_repeated_end_after_ninety_seconds():
    house = _house()
    house.online({**CHARGE_NOW, **HEAT})
    house.run(80, heartbeat=True, setpoints={EV_MODE: 2})
    assert _applied(house) == {**CHARGE_NOW, **HEAT}
    house.run(20, heartbeat=True, setpoints={EV_MODE: 2})
    assert _applied(house) == {**SAFE, EV_MODE: 2}


def test_the_safe_values_belong_to_the_plant():
    house = _house(
        wallbox={"fallback_mode": 0, "fallback_current_a": 6}, heat_pump={"fallback_enable": 0}
    )
    house.run(2)
    assert _applied(house) == {EV_MODE: 0, CURRENT: 6, ENABLE: 0, SG_READY: 2, TARGET: 0}


# --- acknowledgement and faults


def test_ack_reports_what_the_devices_use():
    house = _house()
    house.sent()
    house.online({EV_MODE: 2, CURRENT: 40, ENABLE: 1, SG_READY: 3, TARGET: 80})
    house.send({CURRENT: 4})
    house.run(1)
    acks = [(t.removeprefix("ack/"), p) for t, p, _r in house.sent() if t.startswith("ack/")]
    first = {EV_MODE: "2", CURRENT: "16", ENABLE: "1", SG_READY: "3", TARGET: "57"}
    assert dict(acks[:5]) == first
    assert acks[5:] == [(CURRENT, "0")]


@pytest.mark.parametrize(
    "name, payload",
    [(EV_MODE, "3"), (EV_MODE, "1.5"), (CURRENT, "-1"), (CURRENT, "16 A"), (ENABLE, "2"), (ENABLE, "ON"),
     (SG_READY, "0"), (SG_READY, "5"), (TARGET, "-5"), (TARGET, "")],
)
def test_values_outside_the_contract_are_not_used(name, payload):
    house = _house()
    house.online({name: payload})
    assert _applied(house) == SAFE


def test_ignored_setpoints_leave_both_devices_on_their_own():
    house = _house()
    house.trigger("mqtt_ignore_setpoints", active=True)
    house.online({**CHARGE_NOW, **HEAT})
    assert _applied(house) == SAFE


def test_an_outage_of_the_inverter_does_not_stop_the_other_devices():
    house = _house()
    house.trigger("network_outage", minutes=5)
    house.online({**CHARGE_NOW, **HEAT})
    assert _car(house)["power_w"] > 0 and _wp(house)["power_w"] > 0


# --- events and configuration


@pytest.mark.parametrize(
    "event",
    [
        {"type": "connect_car", "active": "ja"},
        {"type": "set_car_soc", "soc_pct": 101},
        {"type": "set_car_limit"},
        {"type": "set_ready_by", "time": "25:00"},
        {"type": "set_ready_by", "time": 7},
        {"type": "set_store_temperature", "temp_c": 61},
    ],
)
def test_invalid_events_are_refused(event):
    with pytest.raises(EventError):
        _house().sim.trigger(event)


def test_a_house_without_the_devices_has_neither_signals_nor_events():
    raw = _raw()
    del raw["wallbox"], raw["heat_pump"]
    sim = Simulator(parse_config(raw), NIGHT)
    state = sim.snapshot()
    assert (state["wallbox"], state["heat_pump"]) == (None, None)
    assert not [name for name in state["mqtt"]["signals"] if name.startswith(("ev", "heatpump"))]
    for kind in ("connect_car", "set_store_temperature"):
        with pytest.raises(EventError, match="type"):
            sim.trigger({"type": kind})


def test_battery_inverter_and_meter_do_not_change_with_idle_devices():
    """The house without the devices and the house with both switched off give the same numbers."""
    raw = _raw()
    bare = copy.deepcopy(raw)
    del bare["wallbox"], bare["heat_pump"]
    raw["wallbox"]["fallback_mode"] = raw["heat_pump"]["fallback_enable"] = 0
    houses = [Simulator(parse_config(config), NOON) for config in (raw, bare)]
    for sim in houses:
        for second in range(600):
            sim.step(NOON + timedelta(seconds=second), 1.0)
    plants = [sim.snapshot()["plant"] for sim in houses]
    assert plants[0] == plants[1]


@pytest.mark.parametrize(
    "part, change, message",
    [
        ("wallbox", {"fallback_mode": 3}, "fallback_mode"),
        ("wallbox", {"fallback_current_a": 32}, "fallback_current_a"),
        ("wallbox", {"min_current_a": 17}, "min_current_a"),
        ("wallbox", {"id": "Garage 1"}, "id"),
        ("heat_pump", {"fallback_enable": 2}, "fallback_enable"),
        ("heat_pump", {"max_c": 50}, "max_c"),
        ("heat_pump", {"cop": 0}, "cop"),
        ("heat_pump", {"heat_power_kw": 60}, "powers do not fit"),
    ],
)
def test_wrong_settings_are_named(part, change, message):
    raw = _raw()
    raw[part].update(change)
    with pytest.raises(ValueError, match=message):
        parse_config(raw)


def test_the_devices_need_mqtt():
    raw = json.loads(Path("house_sim/device_sim/example.json").read_text(encoding="utf-8"))
    raw["wallbox"] = _raw()["wallbox"]
    with pytest.raises(ValueError, match="need mqtt"):
        parse_config(raw)


# --- lab check


@pytest.mark.parametrize("cheap_import", [False, True])
@pytest.mark.parametrize("clock", [(0, 5), (2, 45), (5, 0), (6, 50), (12, 0), (18, 55), (23, 50)])
def test_lab_check_leaves_the_car_time_to_wait_at_any_hour(tmp_path, clock, cheap_import):
    from optimizer.cockpit_inputs_resolve import normalize_ready_by
    from scripts.mqtt_lab_stack import RISING_IMPORT_CENT, prepare_check

    now = datetime(2026, 12, 29, *clock, tzinfo=ZoneInfo("Europe/Vienna"))
    prepare_check(tmp_path / "lab", cheap_import=cheap_import, now=now)
    raw = json.loads((tmp_path / "lab/house.json").read_text(encoding="utf-8"))
    house = Simulator(parse_config(raw), now)
    car = raw["wallbox"]["car"]
    missing_kwh = car["capacity_kwh"] * (car["limit_soc_pct"] - car["initial_soc_pct"]) / 100
    charging = timedelta(hours=1000 * missing_kwh / house.config.wallbox.max_power_w)
    deadline = normalize_ready_by(house.snapshot()["wallbox"]["ready_by"], now)
    special_price = timedelta(minutes=30 * len(RISING_IMPORT_CENT))
    assert deadline - now >= charging + special_price + timedelta(hours=1)
