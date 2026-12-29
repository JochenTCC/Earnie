"""The smarthome switch „Sofort laden“ counts for a car from the house profile."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import optimizer
from house_config.planning_flex_converters import planning_ev_to_milp
from integrations import ehal_live
from integrations.loxone_flex_outputs import _skip_flexible_consumer_output
from optimizer import charging_resolve
from optimizer.slot_duration import DEFAULT_DT_H
from runtime_store import persist_paths
from runtime_store.planning_clock import planning_freeze

START = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
HOUSE_KW = 0.4
DAY = {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 60}
PROFILE_CAR = {
    "id": "car", "label": "Auto", "type": "ev", "nominal_power_kw": 11.0, "min_power_kw": 1.4,
    "battery_capacity_kwh": 55.0,
    "charging_schedule": {
        "target_soc_percent": 80, "charging_efficiency": 1.0, "weekday": DAY, "weekend": DAY,
    },
    "ehal_bindings": {
        "sens_evcs_connected": "Plug", "charge_immediate_name": "Sofort", "sens_evcs_soc_act": "Soc",
    },
}
TARGET_KWH = 11.0


@pytest.fixture
def house(tmp_path, monkeypatch):
    """Live values of the car and a consumer state of its own."""
    values = {"Plug": 1.0, "Sofort": 1.0, "Soc": None}
    state = str(tmp_path / "state.json")
    monkeypatch.setattr(ehal_live, "read_generic_value", values.get)
    monkeypatch.setattr(optimizer, "CONSUMER_STATE_FILE", state)
    monkeypatch.setattr(persist_paths, "consumer_state_file", lambda: state)
    return values


def _cycle(
    minute: float, live_kw: float, car: dict | None = None, *, mode: str = "live_snapshot"
) -> tuple[dict, float]:
    car = car or planning_ev_to_milp(PROFILE_CAR)
    now = START + timedelta(minutes=minute)
    matrix = [
        {
            "slot_datetime": now + timedelta(minutes=15 * i), "consumption_mode": mode,
            "expected_p_act": HOUSE_KW, "expected_flex_kw": {},
        }
        for i in range(48)
    ]
    with planning_freeze(now):
        contexts = charging_resolve.resolve_charging_contexts(
            matrix, live_flex_kw={"car": live_kw} if mode == "live_snapshot" else None, consumers=[car]
        )
        rows = optimizer.apply_immediate_charge_to_matrix(matrix, contexts, [car])
        optimizer.register_consumer_delivery({"car": 0.0}, contexts, [car], live_flex_kw={"car": 0.0})
    planned = sum(row["expected_p_act"] - HOUSE_KW for row in rows) * DEFAULT_DT_H
    return contexts["car"], planned


@pytest.mark.parametrize("soc, rest_kwh", [(60.0, 11.0), (70.0, 5.5), (None, TARGET_KWH)])
def test_the_plan_takes_over_the_car_and_leaves_the_wallbox_alone(house, soc, rest_kwh):
    house["Soc"] = soc
    context, planned = _cycle(0, 11.0)
    assert planned == pytest.approx(rest_kwh)
    assert context["active"] is False
    assert _skip_flexible_consumer_output({"id": "car"}, {"car": context})


@pytest.mark.parametrize("switch, plug", [(0.0, 1.0), (1.0, 0.0), (None, 1.0)])
def test_without_switch_or_car_nothing_changes(house, switch, plug):
    house.update(Sofort=switch, Plug=plug)
    context, planned = _cycle(0, 0.0)
    assert planned == pytest.approx(0.0)
    assert "immediate_charge" not in context


def test_without_a_state_of_charge_the_rest_shrinks_with_the_charged_energy(house):
    planned = [_cycle(minute, 11.0)[1] for minute in (0, 15, 30, 45)]
    assert planned == pytest.approx([11.0, 8.25, 5.5, 2.75])


def test_a_full_car_is_no_longer_planned_and_the_wallbox_stays_untouched(house):
    for minute in (0, 15, 30, 45):
        _cycle(minute, 11.0)
    context, planned = _cycle(60, 0.0)
    assert planned == pytest.approx(0.0)
    assert context["skip_loxone_output"] is True
    assert _cycle(75, 11.0)[1] == pytest.approx(11.0 * DEFAULT_DT_H)


def test_a_paused_car_books_nothing(house):
    _cycle(0, 11.0)
    _cycle(15, 0.0)
    assert _cycle(30, 11.0)[1] == pytest.approx(8.25)


def test_the_charged_energy_survives_the_ready_by_time(house):
    for minute in (0, 15):
        _cycle(minute, 11.0)
    past_deadline = 60 * 24
    assert _cycle(past_deadline, 0.0)[1] == pytest.approx(5.5)
    assert _cycle(past_deadline + 15, 0.0)[1] == pytest.approx(5.5)


def test_a_state_of_charge_that_stops_arriving_keeps_the_known_rest(house):
    house["Soc"] = 50.0
    assert _cycle(0, 11.0)[1] == pytest.approx(16.5)
    house["Soc"] = 55.0
    assert _cycle(15, 11.0)[1] == pytest.approx(13.75)
    house["Soc"] = None
    assert _cycle(30, 11.0)[1] == pytest.approx(11.0)


def test_after_switching_off_the_normal_plan_counts_the_charged_energy(house):
    car = planning_ev_to_milp(PROFILE_CAR)
    for minute in (0, 15):
        _cycle(minute, 11.0, car)
    house["Sofort"] = 0.0
    context, _ = _cycle(30, 0.0, car)
    assert context["active"] is True
    with planning_freeze(START + timedelta(minutes=30)):
        rest = optimizer.get_consumer_remaining_kwh([car], charging_contexts={"car": context})
    assert rest["car"] == pytest.approx(5.5)


def test_a_car_that_left_and_came_back_is_charged_again(house):
    for minute in (0, 15, 30, 45):
        _cycle(minute, 11.0)
    house["Plug"] = 0.0
    _cycle(60, 0.0)
    house["Plug"] = 1.0
    assert _cycle(75, 11.0)[1] == pytest.approx(TARGET_KWH)


def test_a_plug_signal_without_a_value_keeps_the_charged_energy(house):
    _cycle(0, 11.0)
    house["Plug"] = None
    _cycle(15, 0.0)
    house["Plug"] = 1.0
    assert _cycle(30, 11.0)[1] == pytest.approx(8.25)


def test_the_car_is_measured_when_the_live_snapshot_is_missing(house, monkeypatch):
    monkeypatch.setattr(ehal_live, "resolve_consumer_live_power_kw", lambda _car: 5.5)
    context, _ = _cycle(0, 0.0, mode="forecast")
    assert context["immediate_measured_kw"] == pytest.approx(5.5)
    assert _cycle(15, 0.0, mode="forecast")[1] == pytest.approx(TARGET_KWH - 5.5 * DEFAULT_DT_H)


@pytest.mark.parametrize("pushed_w, measured_kw", [(5500.0, 5.5), (None, 0.0)])
def test_a_smarthome_that_sends_watts_is_read_in_watts(house, monkeypatch, pushed_w, measured_kw):
    from integrations import ha_flex_power

    car = planning_ev_to_milp(PROFILE_CAR)
    car["ehal_bindings"]["sens_evcs_active_power"] = "Power"
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "is_ehal_push_backend", lambda: True)
    monkeypatch.setattr(ha_flex_power, "_live_readers", lambda: (lambda _qid: (pushed_w, ha_flex_power.STATE_OK), lambda value, _key: value))
    context, _ = _cycle(0, 0.0, car, mode="forecast")
    assert context["immediate_measured_kw"] == pytest.approx(measured_kw)
    assert context["immediate_charge_kw"] == pytest.approx(measured_kw or 11.0)


def test_at_the_charge_limit_earnie_keeps_the_limit(house):
    house["Soc"] = 80.0
    context, planned = _cycle(0, 11.0)
    assert planned == pytest.approx(0.0)
    assert "skip_loxone_output" not in context


def test_an_unknown_rest_is_named_and_only_the_running_slot_is_planned(house, caplog):
    profile = {
        **PROFILE_CAR,
        "charging_schedule": {
            **PROFILE_CAR["charging_schedule"],
            "weekday": {key: DAY[key] for key in ("car_available_from_hour", "ready_by_hour")},
        },
    }
    context, planned = _cycle(0, 11.0, planning_ev_to_milp(profile))
    assert planned == pytest.approx(11.0 * DEFAULT_DT_H)
    assert context["skip_loxone_output"] is True
    assert "Restladezeit nicht berechenbar" in caplog.text
    labels = optimizer.charge_immediate.immediate_charging_labels({"car": context})
    assert labels == ["car: 11.0 kW fix (Restzeit unbekannt)"]
