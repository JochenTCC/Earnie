"""Regression: plant powers that all read 0 during a backend outage counted as measured 0 kW."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from data import cons_data_store
from live_cycle import persist
from runtime_store.slot_ist_powers import (
    IST_SOURCE_DECISION,
    IST_SOURCE_EMPTY,
    closed_interval_usable,
    index_closed_intervals_by_start,
    resolve_ist_snapshot,
)

SLOT = datetime(2026, 9, 19, 10, 0)
OUTAGE_MEAN = {
    "interval_start": "2026-09-19T10:00:00",
    "sample_count": 30,
    "pv_kw": 0.0,
    "grid_kw": 0.0,
    "battery_kw": 0.0,
    "house_kw": 0.0,
    "baseload_kw": 0.0,
    "flex_sum_kw": 2.924,
    "flex_kw": {"pool": 2.924},
}


def _resolve(plan_entry):
    return resolve_ist_snapshot(
        SLOT, plan_entry, index_closed_intervals_by_start([{"closed_interval": OUTAGE_MEAN}])
    )


def test_outage_mean_is_no_measured_slot():
    assert not closed_interval_usable(OUTAGE_MEAN)
    assert _resolve({}) == ({}, IST_SOURCE_EMPTY)


def test_outage_mean_gives_way_to_a_valid_decision_snapshot():
    snapshot = {"pv_kw": 1.0, "grid_kw": 0.2, "battery_kw": 0.0, "house_kw": 1.2}
    assert _resolve({"consumption_snapshot": snapshot}) == (snapshot, IST_SOURCE_DECISION)


@pytest.mark.parametrize("key", ["pv_kw", "grid_kw", "battery_kw", "house_kw"])
def test_mean_with_one_measured_power_stays_usable(key):
    assert closed_interval_usable({**OUTAGE_MEAN, key: 0.05})


def test_mean_without_all_plant_powers_is_no_outage():
    assert closed_interval_usable({"sample_count": 10, "battery_kw": 0.0})


def _measured(house_kw):
    return SimpleNamespace(
        live_power={"house": house_kw, "pv": 0.0, "grid": house_kw, "battery": 0.0},
        total_kw=house_kw,
        flex_kw={},
        flex_chart_kw={},
    )


@pytest.fixture
def pending(tmp_path, monkeypatch):
    monkeypatch.setattr(cons_data_store, "PENDING_STATE_FILE", str(tmp_path / "pending.json"))
    monkeypatch.setattr(cons_data_store, "get_output_path", lambda: str(tmp_path / "cons.csv"))
    monkeypatch.setattr(cons_data_store, "get_write_mode", lambda: "hourly")
    monkeypatch.setattr(cons_data_store, "_consumer_column_ids", lambda: [])
    return lambda: [s["total_kw"] for s in cons_data_store._load_pending_state()["samples"]]


def _persist(monkeypatch, house_kw, pv_delta=0.0):
    monkeypatch.setattr(persist, "_save_cycle_outputs", lambda *_: None)
    monkeypatch.setattr(persist, "save_import_cap_report", lambda *_: None)
    monkeypatch.setattr(persist, "_finish_recording", lambda *_: None)
    persist.persist_cycle(
        SimpleNamespace(out_of_band=False),
        None,
        None,
        None,
        SimpleNamespace(milp_plan=None),
        None,
        None,
        _measured(house_kw),
        None,
        SimpleNamespace(pv_delta=pv_delta, recorder_token=None),
    )


def test_outage_cycle_adds_no_measured_hour_sample(pending, monkeypatch):
    _persist(monkeypatch, 0.0)
    assert pending() == []


def test_normal_cycle_still_adds_an_hour_sample(pending, monkeypatch):
    _persist(monkeypatch, 1.2)
    assert pending() == [1.2]


def test_outage_cycle_still_writes_the_finished_hour(pending, monkeypatch, tmp_path):
    cons_data_store.record_live_sample(
        total_kw=2.0, pv_kwh_interval=0.0, sample_time=datetime(2026, 9, 19, 9, 30)
    )
    _persist(monkeypatch, 0.0)
    assert pending() == []
    assert list(cons_data_store.load_cons_data(str(tmp_path / "cons.csv"))["total_kw"]) == [2.0]


def test_pv_energy_up_to_the_outage_stays_in_the_finished_hour(pending, monkeypatch, tmp_path):
    cons_data_store.record_live_sample(
        total_kw=2.0, pv_kwh_interval=2.0, sample_time=datetime(2026, 9, 19, 9, 45)
    )
    _persist(monkeypatch, 0.0, pv_delta=1.0)
    hours = cons_data_store.load_cons_data(str(tmp_path / "cons.csv"))
    assert list(hours["pv_kw"]) == [3.0]
    assert list(hours["total_kw"]) == [2.0]


def test_pv_energy_without_a_pending_sample_is_reported(pending, monkeypatch, caplog):
    _persist(monkeypatch, 0.0, pv_delta=1.0)
    assert pending() == []
    assert "1.000 kWh" in caplog.text
