"""Subprocess runner: one ``main.main()`` cycle with every measured value from a local MQTT broker.

Usage: ``python -m tests.mqtt_cycle_runner --runtime DIR --port PORT --out FILE``
"""
from __future__ import annotations

import argparse
import json
import os
import socket
from pathlib import Path
from typing import Any

FROZEN = "2026-06-15T10:01:00+02:00"
LOGIN = ("earnie", "broker-test-password")


def _use_mqtt(runtime: Path, port: int) -> None:
    from tests import early_start_runner

    early_start_runner._configure_env(runtime)
    config_path = Path(os.environ["EARNIE_CONFIG_PATH"])
    doc = json.loads(config_path.read_text(encoding="utf-8"))
    doc["ehal"] = {"backend": "mqtt", "mqtt": {"host": "127.0.0.1", "port": port}}
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        doc["system"]["ehal_http_port"] = probe.getsockname()[1]
    config_path.write_text(json.dumps(doc), encoding="utf-8")
    dotenv = config_path.parent / ".env"
    dotenv.write_text(
        f"EARNIE_MQTT_USER={LOGIN[0]}\nEARNIE_MQTT_PASSWORD={LOGIN[1]}\n", encoding="utf-8"
    )
    os.environ["EARNIE_DOTENV_PATH"] = str(dotenv)
    (runtime / "local_settings.json").write_text('{"silent_mode": false}', encoding="utf-8")


def _only_loopback() -> None:
    connect = socket.socket.connect

    def guarded(self, address):
        if address[0] != "127.0.0.1":
            raise OSError("mqtt_cycle_runner: network blocked")
        return connect(self, address)

    socket.socket.connect = guarded  # type: ignore[method-assign]


def run(runtime: Path, port: int) -> dict[str, Any]:
    from datetime import datetime

    import requests
    import time_machine

    from tests import early_start_runner

    _use_mqtt(runtime, port)
    _only_loopback()
    requests.get = early_start_runner._fake_requests_get
    capture: dict[str, Any] = {}
    with time_machine.travel(datetime.fromisoformat(FROZEN), tick=True):
        import main as main_module
        from integrations.ehal_transport import stop_ehal_transport, sync_ehal_transport
        from integrations.mqtt_status import load_mqtt_status
        from scripts.startup_checks import prepare_loxone_push_inbox_for_startup

        real_milp = main_module.optimizer.milp_optimizer

        def milp(matrix, current_hour, current_soc, **kwargs):
            capture["planned_soc"] = float(current_soc)
            capture["planned_slots"] = len(matrix)
            return real_milp(matrix, current_hour, current_soc, **kwargs)

        main_module.optimizer.milp_optimizer = milp
        save = main_module.run_state.save_run_state

        def save_run_state(payload):
            capture["run_state"] = payload
            save(payload)

        main_module.run_state.save_run_state = save_run_state
        main_module.config.reinit_config()
        prepare_loxone_push_inbox_for_startup(start_http_fn=sync_ehal_transport)
        main_module.ehal_live.push_safe_setpoints_on_startup()
        capture["live_power"] = main_module.ehal_live.read_live_power_kw_strict()
        capture["completed"] = main_module.main(run_trigger=main_module.TRIGGER_QUARTER_HOUR)
        capture["mqtt"] = load_mqtt_status()
        stop_ehal_transport()
    capture["ledger_written"] = (runtime / "ehal_published.json").exists()
    return early_start_runner._jsonable(capture)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.runtime, args.port)
    args.out.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
