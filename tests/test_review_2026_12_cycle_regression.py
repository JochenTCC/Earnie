"""Regression tests for the findings of the December 2026 review in the daemon's cycle."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import main as main_module
from ehal.models import EHAL_SCHEMA_VERSION
from house_config import ess_bindings
from integrations import ehal_live, ehal_live_release
from integrations.ehal_write import clear_published_for_tests, load_published, write_field
from integrations.ha_adapter import HaAdapter, HaConfig
from live_cycle import inputs
from optimizer.start_scheduler import missed_slot_start, next_regular_start
from runtime_store import single_instance
from runtime_store.planning_clock import anchored_tick, planning_anchor

UTC = timezone.utc
REPO = Path(__file__).resolve().parents[1]
needs_tzset = pytest.mark.skipif(not hasattr(time, "tzset"), reason="time zone per process")


# --- CYCLE-2: the night with 25 hours ---


@pytest.fixture
def vienna(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Vienna")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _run_loop(tmp_path, host_tz: str, start: str, end: str, plan_sec: float, *abort: str) -> list[dict]:
    pytest.importorskip("time_machine", exc_type=ImportError)
    done = subprocess.run(
        [sys.executable, "-m", "tests.main_loop_runner", start, end, str(plan_sec), str(tmp_path), *abort],
        cwd=REPO,
        env={**os.environ, "TZ": host_tz},
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    rows = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    return [{key: datetime.fromisoformat(value) for key, value in row.items()} for row in rows]


def _slot(moment: datetime) -> datetime:
    return moment.replace(minute=moment.minute // 15 * 15, second=0, microsecond=0)


@needs_tzset
@pytest.mark.parametrize("host_tz", ["Europe/Vienna", "UTC"])
@pytest.mark.parametrize("plan_sec", [8, 55], ids=["ready after the start of the slot", "ready before"])
@pytest.mark.parametrize("night", ["2027-10-30T23:50:00+00:00", "2027-03-27T23:50:00+00:00"])
def test_cycle2_every_quarter_hour_gets_its_own_plan(tmp_path, host_tz, plan_sec, night) -> None:
    start = datetime.fromisoformat(night)
    end = start + timedelta(hours=3)
    rows = _run_loop(tmp_path, host_tz, night, end.isoformat(), plan_sec)
    assert [row["planned"] for row in rows] == [_slot(row["written"]) for row in rows]
    slots = {row["planned"] for row in rows}
    assert len(slots) == 13, "one plan for each quarter hour from 23:45 to 02:45 UTC"


@needs_tzset
@pytest.mark.parametrize(
    ("now_utc", "tick_utc"),
    [("2027-10-31T00:46", "2027-10-31T01:00"), ("2027-10-31T01:01", "2027-10-31T01:15")],
)
def test_cycle2_next_start_across_the_change(vienna, now_utc, tick_utc) -> None:
    now = datetime.fromtimestamp(datetime.fromisoformat(now_utc + "+00:00").timestamp())
    tick, start_at = next_regular_start(now, 60)
    assert tick.astimezone(UTC) == datetime.fromisoformat(tick_utc + "+00:00")
    assert tick.astimezone(UTC) - start_at.astimezone(UTC) == timedelta(minutes=1)
    assert missed_slot_start(now, None, tick) == tick
    with planning_anchor(tick):
        assert anchored_tick().astimezone(UTC) == tick.astimezone(UTC)


@needs_tzset
def test_cycle2_the_interval_before_the_change_is_closed(vienna, monkeypatch) -> None:
    closed: list[datetime] = []
    monkeypatch.setattr(main_module.power_interval_sampler, "finalize_closed_interval", closed.append)
    slot = datetime(2027, 10, 31, 2, 0, fold=1)
    monkeypatch.setattr(main_module.optimization_schedule, "quarter_hour_slot_start", lambda: slot)
    main_module._finalize_previous_interval()
    assert closed[0].astimezone(UTC) == datetime(2027, 10, 31, 0, 45, tzinfo=UTC)


# --- CYCLE-8: retry after an aborted cycle ---


@needs_tzset
def test_cycle8_the_retry_plans_for_the_same_slot(tmp_path) -> None:
    start, end = "2027-01-10T09:00:00+00:00", "2027-01-10T09:31:00+00:00"
    rows = _run_loop(tmp_path, "Europe/Vienna", start, end, 8, "10:14:00")
    assert [f"{row['planned']:%H:%M}" for row in rows] == ["09:00", "09:15", "09:30"]
    assert f"{rows[1]['written']:%H:%M:%S}" == "09:15:00"


# --- STORE-7: the measured quarter hour of an aborted cycle ---


def test_store7_the_retry_stores_what_the_aborted_cycle_closed(monkeypatch) -> None:
    import main

    closed = {"interval_start": "2027-01-10T08:45:00", "grid_kw": 1.0}
    samples = [closed]
    booked: list[dict] = []
    slot = [datetime(2027, 1, 10, 9, 0)]
    monkeypatch.setattr(main, "_unsaved_interval", None)
    monkeypatch.setattr(main.optimization_schedule, "quarter_hour_slot_start", lambda: slot[0])
    monkeypatch.setattr(
        main.power_interval_sampler,
        "finalize_closed_interval",
        lambda _start: samples.pop() if samples else None,
    )
    monkeypatch.setattr(main, "_record_month_peak", booked.append)
    monkeypatch.setattr(main.heat_pump_runs, "book_closed_interval", booked.append)

    assert main._finalize_previous_interval() == closed  # this cycle is then aborted
    assert main._finalize_previous_interval() == closed
    assert booked == [closed, closed], "month peak and heat pump run booked once each"
    main._interval_stored()
    assert main._finalize_previous_interval() is None
    samples.append(closed)
    main._finalize_previous_interval()
    slot[0] = datetime(2027, 1, 10, 9, 15)
    assert main._finalize_previous_interval() is None, "another quarter hour"


# --- CYCLE-5: state of charge after an outage ---


@pytest.mark.parametrize(("age_min", "used"), [(14, True), (29, True), (45, False), (72 * 60, False)])
def test_cycle5_an_old_state_of_charge_is_not_compared(monkeypatch, age_min, used) -> None:
    written = datetime.now(UTC) - timedelta(minutes=age_min)
    row = {"_raw": {"written_at_utc": written.isoformat(), "soc_percent": 80.0}}
    monkeypatch.setattr(inputs.optimization_history, "recent_history_rows", lambda: [row])
    assert inputs._load_soc_history() == ((80.0, [row]) if used else (None, []))


# --- CYCLE-9: the UI looks at the lock while the daemon starts ---


def test_cycle9_a_probe_does_not_stop_the_daemon(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    with open(single_instance.lock_path_for("main"), "a+", encoding="utf-8") as probe:
        single_instance.acquire_file_lock(probe)
        threading.Timer(0.2, single_instance.release_file_lock, args=(probe,)).start()
        single_instance.ensure_single_instance("main").release()


# --- LOX-4: a battery that Earnie no longer controls ---

MODE, POWER = "ess.house.set_ess_mode", "ess.house.set_ess_active_power"
DISCHARGE = "ess.house.set_ess_discharge_power_limit"
FORCED = {MODE: 1.0, POWER: -3.0, DISCHARGE: 0.0, "ess.house.set_ess_min_soc": 20.0, "ess.gone.set_ess_mode": 1.0}


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    clear_published_for_tests()
    house = {"id": "house", "type": "house", "max_charge_power_kw": 4.0, "max_discharge_power_kw": 5.0}
    monkeypatch.setattr(ess_bindings, "mappable_batteries", lambda *_a: [house])
    monkeypatch.setattr("optimizer.powerstation_writes._physical_powerstation_ids", lambda: ["ps"])
    fetched = {"at": None}
    monkeypatch.setattr("integrations.ehal_write.published_fetched_at", lambda: fetched["at"])
    yield fetched
    clear_published_for_tests()


def _now() -> str:
    return datetime.now(UTC).isoformat()


@pytest.mark.parametrize(("backend", "max_discharge"), [("ha", 5000.0), ("loxone", 5.0)])
def test_lox4_released_once_and_dropped_after_the_fetch(ledger, monkeypatch, backend, max_discharge) -> None:
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: backend == "ha")
    for qid, value in FORCED.items():
        write_field(qid, value)
    ehal_live_release.release_not_renewed(_now())
    released = {MODE: 0.0, POWER: 0.0, DISCHARGE: max_discharge, "ess.house.set_ess_min_soc": 20.0}
    assert load_published() == {**released, "ess.gone.set_ess_mode": 0.0}
    ehal_live_release.release_not_renewed(_now())
    assert set(load_published()) == set(FORCED), "the hub has not read the release yet"
    ledger["at"] = _now()
    ehal_live_release.release_not_renewed(_now())
    assert load_published() == {"ess.house.set_ess_min_soc": 20.0}


def test_lox4_values_of_this_cycle_and_powerstations_stay(ledger) -> None:
    write_field("ess.ps.set_ess_charge_power_limit", 800.0)
    mark = _now()
    write_field(MODE, 1.0)
    ehal_live_release.release_not_renewed(mark)
    assert load_published() == {"ess.ps.set_ess_charge_power_limit": 800.0, MODE: 1.0}


def test_lox4_the_cycle_releases_after_its_writes(ledger, monkeypatch) -> None:
    from live_cycle import writes

    monkeypatch.setattr("runtime_store.shadow.hooks.should_invoke_setpoint_writes", lambda **_kw: True)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: True)
    monkeypatch.setattr(writes, "_write_network_setpoints", lambda *_a: [])
    write_field(MODE, 1.0)
    writes.dispatch_setpoints(SimpleNamespace(export_cap=None), None, None, None)
    assert load_published() == {MODE: 0.0}


# --- HAOE-5: more batteries in the catalogue than in the plant ---

KINDS = ("set_ess_mode", "set_ess_active_power", "set_ess_charge_power_limit", "set_ess_discharge_power_limit")


def _adapter(entities: list[str], live_id: str) -> HaAdapter:
    return HaAdapter(
        HaConfig(
            base_url="",
            token="",
            adapter_id="test",
            entities=dict.fromkeys(entities, ""),
            setpoint_qids={key: key for key in entities},
            live_battery_id=live_id,
        )
    )


def _setpoint() -> dict:
    values = {"set_ess_mode": 1, "set_ess_active_power": -2000.0}
    values.update(set_ess_charge_power_limit=2000.0, set_ess_discharge_power_limit=0.0)
    return {"schema_version": EHAL_SCHEMA_VERSION, "ts": "2026-12-25T10:00:00Z", "adapter_id": "test", **values}


@pytest.mark.parametrize("other", ["old", "delta"])
def test_haoe5_setpoints_go_to_the_live_battery(ledger, other) -> None:
    entities = [f"ess.{battery}.{kind}" for battery in (other, "live") for kind in KINDS]
    assert _adapter(entities, "live").write_setpoints(_setpoint()) is None
    assert set(load_published()) == {f"ess.live.{kind}" for kind in KINDS}


def test_haoe5_a_signal_only_the_other_battery_has_is_not_written(ledger) -> None:
    entities = [f"ess.delta.{kind}" for kind in KINDS] + [f"ess.live.{kind}" for kind in KINDS[2:]]
    adapter = _adapter(entities, "live")
    assert adapter.write_setpoints(_setpoint()) is None
    assert set(load_published()) == {f"ess.live.{kind}" for kind in KINDS[2:]}


def test_haoe5_the_live_battery_counts_as_the_primary_one(monkeypatch) -> None:
    batteries = [{"id": "old", "type": "house"}, {"id": "live", "type": "house"}]
    monkeypatch.setattr(ess_bindings, "live_battery_id", lambda: "live")
    assert [bat["id"] for bat in ess_bindings.live_battery_first(batteries)] == ["live", "old"]
    monkeypatch.setattr(ess_bindings, "live_battery_id", lambda: "")
    assert ess_bindings.live_battery_first(batteries) == batteries
