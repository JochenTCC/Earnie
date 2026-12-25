"""STORE-1 (review December 2026): on Home Assistant a controlled consumer's power is not base load."""
from __future__ import annotations

import pytest

import main as main_module
from data import live_consumption
from integrations import ehal_live, ehal_live_ops
from integrations import ha_flex_power as hfp
from optimizer.run_trigger import TRIGGER_QUARTER_HOUR
from runtime_store import ehal_push_inbox as inbox
from tests.main_run_harness import patch_main_run

EV = {
    "id": "car",
    "type": "ev",
    "nominal_power_kw": 11.0,
    "ehal_bindings": {"evcs.box.sens_evcs_active_power": ""},
}
DISHWASHER = {"id": "spueler", "type": "generic", "nominal_power_kw": 2.0, "ehal_bindings": {}}
POWER = {"house": 11.4, "pv": 0.0, "grid": 11.4, "battery": 0.0}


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
    monkeypatch.setattr(live_consumption.config, "get_flexible_consumers", lambda **_kw: [EV])
    return values


def test_store1_the_charging_car_leaves_the_base_load_of_the_plan(ha_with_charging_car):
    flex = ehal_live_ops.fetch_network_flex_live_kw([EV])
    assert flex == {"car": 11.0}
    snapshot = live_consumption.build_consumption_snapshot(dict(POWER), flex)
    matrix = [{"hour": 20, "expected_p_act": 0.5, "expected_flex_kw": {"car": 0.0}, "expected_p_pv": 0.0}]
    out = live_consumption.apply_live_snapshot_to_matrix(matrix, snapshot, hour_index=0)
    assert out[0]["expected_p_act"] == pytest.approx(0.4)


def test_store1_the_session_is_booked_from_the_plan_not_from_the_last_quarter_hour(
    ha_with_charging_car, monkeypatch
):
    """The measured power belongs to the quarter hour that just ended; ``cons_data`` gets it."""
    patch_main_run(monkeypatch, silent=True)
    monkeypatch.setattr(ehal_live, "consumers_with_live_nominal_power", lambda **_kw: [EV])
    monkeypatch.setattr(ehal_live, "read_live_power_kw", lambda: dict(POWER))
    booked: list[dict] = []
    recorded: list = []
    monkeypatch.setattr(
        main_module.optimizer,
        "register_consumer_delivery",
        lambda *_a, **kw: booked.append(kw["live_flex_kw"]) or {},
    )
    monkeypatch.setattr(
        main_module.cons_data_store, "record_and_maybe_flush", lambda *a, **k: recorded.append((a, k)) or 0
    )
    monkeypatch.setattr(main_module.run_state, "save_run_state", lambda _payload: None)

    main_module.main(run_trigger=TRIGGER_QUARTER_HOUR)

    assert booked == [{"car": 0.0}]
    assert "'car': 11.0" in repr(recorded)


def test_store1_a_silent_sensor_is_named(ha_with_charging_car, caplog):
    ha_with_charging_car.clear()
    assert ehal_live_ops.fetch_network_flex_live_kw([EV, DISHWASHER]) == {}
    assert "'car'" in caplog.text and "spueler" not in caplog.text
