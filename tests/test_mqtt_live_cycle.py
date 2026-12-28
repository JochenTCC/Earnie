"""A plant with ``ehal.backend = mqtt`` runs a Live cycle, reading and writing over the broker only."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import pytest

from ehal.validate import validate_mqtt_state
from integrations.mqtt_contract import PRICE_DOCUMENTS, STATE_DOCUMENTS
from tests.mqtt_cycle_runner import LOGIN
from tests.mqtt_test_broker import TestBroker

pytest.importorskip("time_machine", reason="time-machine is not installed or blocked on this PC")

ROOT = Path(__file__).resolve().parents[1]
PLANT = {
    "heartbeat_smarthome": "1",
    "grid.meter.sens_grid_power_active": "-300",
    "inv.wr_main.sens_inv_power_pv": "2400.0",
    "ess.test_battery.sens_ess_power": "-500",
    "ess/test_battery/sens_ess_soc": "62.5",
}


def _send_until(broker: TestBroker, done: threading.Event) -> None:
    while not done.is_set():
        for ehal_id, payload in PLANT.items():
            broker.send(f"earnie/telemetry/{ehal_id}", payload)
        done.wait(1.0)


def _run_cycle(tmp_path, *, confirmed: bool, publish: tuple[str, ...] = ()) -> tuple[dict, TestBroker]:
    broker = TestBroker(login=LOGIN).start()
    done = threading.Event()
    sender = threading.Thread(target=_send_until, args=(broker, done), daemon=True)
    sender.start()
    out = tmp_path / "out.json"
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    try:
        process = subprocess.run(
            [sys.executable, "-m", "tests.mqtt_cycle_runner", "--runtime", str(runtime),
             "--port", str(broker.port), "--out", str(out), *(["--confirmed"] if confirmed else []),
             *(["--publish", *publish] if publish else [])],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=240, check=False,
        )
    finally:
        done.set()
        sender.join()
        broker.stop()
    assert process.returncode == 0, process.stderr[-4000:]
    return json.loads(out.read_text(encoding="utf-8")), broker


def _assert_read_and_planned(result: dict) -> None:
    assert result["completed"] is True
    pv_ac_kw = 2.4 * 0.97
    assert result["live_power"] == pytest.approx(
        {"pv": pv_ac_kw, "house": pv_ac_kw - 0.8, "battery": -0.5, "grid": -0.3}
    )
    assert result["planned_soc"] == pytest.approx(62.5)
    assert result["planned_slots"] > 24
    assert result["mqtt"]["state"] == "connected"
    state = result["run_state"]
    assert state["success"] is True
    assert state["soc_percent"] == pytest.approx(62.5)


def test_unconfirmed_cycle_reads_and_sends_no_setpoint(tmp_path) -> None:
    result, broker = _run_cycle(tmp_path, confirmed=False)
    _assert_read_and_planned(result)
    state = result["run_state"]
    assert state["silent_mode"] is True, "the run must not look as if setpoints had been sent"
    assert not state["ehal_writes"] and not state["loxone_writes"]
    assert result["ledger_written"] is False
    earnie_topics = {topic for topic, _payload, _retain, sender in broker.published if sender != "smarthome"}
    assert earnie_topics == {"earnie/info", "earnie/status"}
    assert broker.retained["earnie/status"] == b"offline"


def test_live_cycle_reads_and_writes_over_mqtt_only(tmp_path) -> None:
    result, broker = _run_cycle(tmp_path, confirmed=True)
    _assert_read_and_planned(result)
    state = result["run_state"]
    assert state["silent_mode"] is False
    assert result["stop_handler"], "a stop right after the first cycle with MQTT has to release"
    assert result["blocking_threads"] == ["MainThread"], "another one would delay the release at the end"
    assert state["ehal_writes"] and all(row["success"] for row in state["ehal_writes"])
    sent = broker.received("earnie/set/")
    assert sent and not any(retain for _qid, _payload, retain in sent)
    planned = {row["field"]: float(row["value"]) for row in state["ehal_writes"]}
    last = {qid: float(payload) for qid, payload, _retain in sent}
    limits = ("set_ess_charge_power_limit", "set_ess_discharge_power_limit")
    in_cycle = {qid: float(value) for qid, value in result["cycle_ledger"].items()}
    for kind in limits:
        assert in_cycle[f"ess.test_battery.{kind}"] == pytest.approx(planned[kind])
        assert last[f"ess.test_battery.{kind}"] >= 1000.0, "released at the end, in W"
    limit = "inv.wr_main.set_inv_ac_power_limit"
    assert in_cycle[limit] == pytest.approx(planned[limit])
    for qid, value in in_cycle.items():
        assert value in [pytest.approx(float(p)) for q, p, _r in sent if q == qid], qid
    assert last["ess.test_battery.set_ess_mode"] == 0.0
    assert broker.retained["earnie/status"] == b"offline"


def _assert_prices_are_those_of_the_plan(result: dict) -> None:
    sent = result["prices_sent"]
    assert set(sent) == set(PRICE_DOCUMENTS)
    for column, direction in ((1, "import"), (2, "export")):
        attributes = json.loads(sent[f"price/{direction}/active/attributes"])
        validate_mqtt_state("mqtt_price", attributes)
        found = {
            datetime.fromisoformat(row["start"]): row["value"]
            for name in ("raw_today", "raw_tomorrow", "forecast")
            for row in attributes[name]
        }
        last = max(found)
        assert attributes["forecast"] or last.isoformat() == "2026-06-16T23:45:00+02:00"
        planned_until_then = [p for p in result["planned_prices"] if datetime.fromisoformat(p[0]) <= last]
        assert len(planned_until_then) > 96
        for planned in planned_until_then:
            assert found[datetime.fromisoformat(planned[0])] == pytest.approx(planned[column] / 100, abs=6e-6)
        first = result["planned_prices"][0][column]
        assert attributes["current_cent_kwh"] == pytest.approx(first)
        assert float(sent[f"price/{direction}/active/state"]) == pytest.approx(first / 100, abs=6e-6)


def test_live_cycle_publishes_its_plan_and_decisions(tmp_path) -> None:
    result, broker = _run_cycle(tmp_path, confirmed=True, publish=("publish_state", "publish_prices"))
    _assert_read_and_planned(result)
    sent = result["state_sent"]
    assert set(sent) == set(STATE_DOCUMENTS)
    for name, kind in STATE_DOCUMENTS.items():
        validate_mqtt_state(kind, sent[name])
        payloads = [payload for _t, payload, _r in broker.received(f"earnie/{name}")]
        assert json.dumps(sent[name], separators=(",", ":"), ensure_ascii=False) in payloads
    plan, run = sent["plan"], result["run_state"]
    assert plan["start"] == "2026-06-15T10:00:00+02:00"
    assert plan["battery_w"][0] == round(-1000 * run["battery_plan_kw"])
    assert sent["state/decision"]["battery"]["planned_power_w"] == plan["battery_w"][0]
    assert sent["state/decision"]["sent"] is True
    for slot in range(plan["slot_count"]):
        flex = sum(series[slot] for series in plan["consumers_w"].values())
        balance = plan["base_load_w"][slot] + flex - plan["pv_w"][slot] - plan["battery_w"][slot]
        assert plan["grid_w"][slot] == pytest.approx(balance, abs=60), slot
    assert (sent["state/run"]["health"], sent["state/run"]["mode"]) == ("ok", "controlling")
    _assert_prices_are_those_of_the_plan(result)
    prices = {f"earnie/price/{direction}/active/availability" for direction in ("import", "export")}
    assert set(broker.retained) == {"earnie/info", "earnie/status", *prices}
    assert {broker.retained[topic] for topic in prices} == {b"offline"}
