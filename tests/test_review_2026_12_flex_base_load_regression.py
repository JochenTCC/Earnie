"""STORE-1 and STORE-4 (review December 2026): a controlled consumer's power is not base load."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from data import live_consumption
from integrations import ehal_live, ehal_live_ops
from integrations import ha_flex_power as hfp
from live_cycle import inputs as live_inputs
from live_cycle import writes as live_writes
from runtime_store import ehal_push_inbox as inbox
from runtime_store import optimization_history

EV = {
    "id": "car",
    "type": "ev",
    "nominal_power_kw": 11.0,
    "ehal_bindings": {"evcs.box.sens_evcs_active_power": ""},
}
DISHWASHER = {"id": "spueler", "type": "generic", "nominal_power_kw": 2.0, "ehal_bindings": {}}
POWER = {"house": 11.4, "pv": 0.0, "grid": 11.4, "battery": 0.0}


def _setup(consumer: dict) -> SimpleNamespace:
    return SimpleNamespace(measured_consumers=[consumer], live_consumers=[consumer])


def _prepared() -> SimpleNamespace:
    slot = datetime(2026, 10, 15, 20, 0, tzinfo=timezone.utc)
    return SimpleNamespace(optimization_matrix=[{"slot_datetime": slot}], filter_contexts=None)


@pytest.fixture
def ha_with_charging_car(monkeypatch):
    values = {"evcs.box.sens_evcs_active_power": (11000.0, inbox.STATE_OK)}
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: True)
    monkeypatch.setattr(
        hfp,
        "_live_readers",
        lambda: (lambda qid: values.get(qid, (None, inbox.STATE_READ_ERROR)), lambda kw, _key: kw),
    )
    monkeypatch.setattr(ehal_live, "read_live_power_kw", lambda: dict(POWER))
    monkeypatch.setattr(ehal_live, "fetch_network_flex_live_kw", ehal_live_ops.fetch_network_flex_live_kw)
    monkeypatch.setattr(live_inputs.config, "get_flexible_consumers", lambda: [EV])
    return values


def test_store1_the_charging_car_leaves_the_base_load_of_the_plan(ha_with_charging_car, monkeypatch):
    monkeypatch.setattr(live_consumption.config, "get_flexible_consumers", lambda: [EV])
    matrix = [{"hour": 20, "expected_p_act": 0.5, "expected_flex_kw": {"car": 0.0}, "expected_p_pv": 0.0}]
    _power, flex, out = live_inputs._apply_live_snapshot(matrix)
    assert flex == {"car": 11.0}
    assert out[0]["expected_p_act"] == pytest.approx(0.4)


def test_store1_cons_data_gets_the_car_in_its_own_column(ha_with_charging_car):
    solved = SimpleNamespace(consumer_powers={"car": 0.0})
    measured = live_writes.measure_live_flex(dict(POWER), _setup(EV), solved, _prepared())
    assert measured.flex_kw == {"car": 11.0}
    assert measured.measured_ids == {"car"}
    # The booking stays as it was: the plan's power, not once more the quarter hour just ended.
    assert measured.booking_kw == {"car": 0.0}


def test_store1_a_silent_sensor_is_named(ha_with_charging_car, caplog):
    ha_with_charging_car.clear()
    assert ehal_live_ops.fetch_network_flex_live_kw([EV, DISHWASHER]) == {}
    assert "'car'" in caplog.text and "spueler" not in caplog.text


# --- STORE-4: Loxone consumer without a meter ---


def _loxone(monkeypatch, *, last_kw: float | None, age: timedelta = timedelta(minutes=15), silent=False):
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: False)
    monkeypatch.setattr(live_writes.config, "is_loxone_silent_mode", lambda: silent)
    row = {
        "_instant": datetime.now(timezone.utc) - age,
        "_raw": {"consumer_powers_kw": {"spueler": last_kw}},
    }
    rows = [] if last_kw is None else [row]
    monkeypatch.setattr(optimization_history, "recent_history_rows", lambda limit=1: rows)


@pytest.mark.parametrize(
    ("last_kw", "new_kw", "expected"), [(0.0, 2.0, 0.0), (2.0, 2.0, 2.0), (2.0, 0.0, 2.0)]
)
def test_store4_house_power_is_split_with_the_power_it_was_measured_with(
    monkeypatch, last_kw, new_kw, expected
):
    _loxone(monkeypatch, last_kw=last_kw)
    solved = SimpleNamespace(consumer_powers={"spueler": new_kw})
    measured = live_writes.measure_live_flex(dict(POWER), _setup(DISHWASHER), solved, _prepared())
    assert measured.flex_kw == {"spueler": expected}
    assert measured.booking_kw == {"spueler": new_kw}, "the booking is about the new power"
    assert measured.flex_chart_kw.get("spueler", 0.0) == 0.0, "still not a measured value"


@pytest.mark.parametrize(
    "case", [{"last_kw": None}, {"last_kw": 2.0, "age": timedelta(hours=1)}, {"last_kw": 2.0, "silent": True}]
)
def test_store4_unknown_last_power_stays_in_the_base_load(monkeypatch, case):
    _loxone(monkeypatch, **case)
    solved = SimpleNamespace(consumer_powers={"spueler": 2.0})
    measured = live_writes.measure_live_flex(dict(POWER), _setup(DISHWASHER), solved, _prepared())
    assert measured.flex_kw == {"spueler": 0.0}
