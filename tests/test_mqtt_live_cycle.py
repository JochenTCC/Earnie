"""A plant with ``ehal.backend = mqtt`` completes a Live cycle from broker values only."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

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


def test_live_cycle_over_mqtt_only(tmp_path) -> None:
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
             "--port", str(broker.port), "--out", str(out)],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=240, check=False,
        )
    finally:
        done.set()
        sender.join()
        broker.stop()
    assert process.returncode == 0, process.stderr[-4000:]
    result = json.loads(out.read_text(encoding="utf-8"))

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
    assert state["silent_mode"] is True, "the run must not look as if setpoints had been sent"
    assert not state["ehal_writes"] and not state["loxone_writes"]
    assert result["ledger_written"] is False
    earnie_topics = {topic for topic, _payload, _retain, sender in broker.published if sender != "smarthome"}
    assert earnie_topics == {"earnie/info", "earnie/status"}
    assert broker.retained["earnie/status"] == b"offline"
