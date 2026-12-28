"""Subprocess runner: one ``main.main()`` cycle with every measured value from a local MQTT broker.

Usage: ``python -m tests.mqtt_cycle_runner --runtime DIR --port PORT --out FILE``
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import threading
import time
from pathlib import Path
from typing import Any

FROZEN = "2026-06-15T10:01:00+02:00"
LOGIN = ("earnie", "broker-test-password")


def _use_mqtt(runtime: Path, port: int, confirmed: bool, publish: tuple[str, ...]) -> None:
    from tests import early_start_runner

    early_start_runner._configure_env(runtime)
    config_path = Path(os.environ["EARNIE_CONFIG_PATH"])
    doc = json.loads(config_path.read_text(encoding="utf-8"))
    doc["ehal"] = {"backend": "mqtt", "mqtt": {"host": "127.0.0.1", "port": port}}
    doc["ehal"]["mqtt"].update(dict.fromkeys(publish, True))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        doc["system"]["ehal_http_port"] = probe.getsockname()[1]
    config_path.write_text(json.dumps(doc), encoding="utf-8")
    dotenv = config_path.parent / ".env"
    dotenv.write_text(
        f"EARNIE_MQTT_USER={LOGIN[0]}\nEARNIE_MQTT_PASSWORD={LOGIN[1]}\n", encoding="utf-8"
    )
    os.environ["EARNIE_DOTENV_PATH"] = str(dotenv)
    settings = {"silent_mode": False, **({"mqtt_setpoints_confirmed": True} if confirmed else {})}
    (runtime / "local_settings.json").write_text(json.dumps(settings), encoding="utf-8")
    if confirmed:
        _bind_battery_setpoints(config_path.parent)


def _bind_battery_setpoints(config_dir: Path) -> None:
    source = Path(os.environ["EARNIE_COMPONENTS_PATH"])
    doc = json.loads(source.read_text(encoding="utf-8"))
    for battery in doc["batteries"]:
        if battery["id"] == "test_battery":
            for kind in ("mode", "active_power", "charge_power_limit", "discharge_power_limit"):
                battery["ehal_bindings"][f"ess.test_battery.set_ess_{kind}"] = ""
    target = config_dir / "components.json"
    target.write_text(json.dumps(doc), encoding="utf-8")
    os.environ["EARNIE_COMPONENTS_PATH"] = str(target)


def _state_sent(publisher) -> dict[str, Any]:
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        sent = {name: json.loads(text) for name, text in dict(publisher._sent).items()}
        if sent.get("plan", {}).get("status") == "current" and sent["state/run"]["last_run"]:
            return sent
        time.sleep(0.05)
    return {}


def _prices_sent(publisher) -> dict[str, str]:
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        sent = dict(publisher._sent)
        if sent.get("price/export/active/availability") == "online" and not publisher._batch_is_open():
            return sent
        time.sleep(0.05)
    return {}


def _only_loopback() -> None:
    connect = socket.socket.connect

    def guarded(self, address):
        if address[0] != "127.0.0.1":
            raise OSError("mqtt_cycle_runner: network blocked")
        return connect(self, address)

    socket.socket.connect = guarded  # type: ignore[method-assign]


def run(runtime: Path, port: int, confirmed: bool, publish: tuple[str, ...]) -> dict[str, Any]:
    from datetime import datetime

    import requests
    import time_machine

    from tests import early_start_runner

    _use_mqtt(runtime, port, confirmed, publish)
    _only_loopback()
    requests.get = early_start_runner._fake_requests_get
    capture: dict[str, Any] = {}
    with time_machine.travel(datetime.fromisoformat(FROZEN), tick=True):
        import main as main_module
        from integrations.ehal_transport import shut_down_ehal_transport, sync_ehal_transport
        from integrations import ehal_transport
        from integrations.ehal_write import load_published
        from integrations.mqtt_status import load_mqtt_status
        from scripts.startup_checks import prepare_loxone_push_inbox_for_startup

        real_milp = main_module.optimizer.milp_optimizer

        def milp(matrix, current_hour, current_soc, **kwargs):
            capture["planned_soc"] = float(current_soc)
            capture["planned_slots"] = len(matrix)
            capture["planned_prices"] = [
                [row["slot_datetime"].isoformat(), row["k_act"], row["k_push_act"]] for row in matrix
            ]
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
        capture["cycle_ledger"] = load_published()
        capture["delivered"] = ehal_transport._link.wait_until_delivered(10.0) if confirmed else None
        if "publish_state" in publish:
            capture["state_sent"] = _state_sent(ehal_transport._state_publisher)
        if "publish_prices" in publish:
            capture["prices_sent"] = _prices_sent(ehal_transport._price_publisher)
        capture["stop_handler"] = signal.getsignal(signal.SIGTERM) == main_module._end_service
        capture["blocking_threads"] = [t.name for t in threading.enumerate() if not t.daemon]
        shut_down_ehal_transport()
    capture["ledger_written"] = (runtime / "ehal_published.json").exists()
    return early_start_runner._jsonable(capture)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--confirmed", action="store_true")
    parser.add_argument("--publish", nargs="*", default=[])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.runtime, args.port, args.confirmed, tuple(args.publish))
    args.out.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
