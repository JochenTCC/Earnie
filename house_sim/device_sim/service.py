"""Real-time service: ``python -m house_sim --mode device --config <file>``."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .sim_config import load_config
from .modbus_tcp import ModbusTcpServer
from .simulator import EventError, Simulator
from .web import WebServer

MQTT_PASSWORD_ENV = "HOUSE_SIM_MQTT_PASSWORD"


def load_schedule(path: Path) -> list[tuple[float, dict]]:
    """``(after_s, event)`` pairs sorted by time, from a JSON list of ``{after_s, event}``."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("schedule: list expected")
    entries = []
    for number, item in enumerate(raw):
        if not isinstance(item, dict) or set(item) != {"after_s", "event"}:
            raise ValueError(f"schedule[{number}]: after_s and event expected")
        entries.append((float(item["after_s"]), item["event"]))
    return sorted(entries, key=lambda entry: entry[0])


def run_due(simulator: Simulator, schedule: list[tuple[float, dict]], elapsed_s: float) -> None:
    while schedule and schedule[0][0] <= elapsed_s:
        _after, event = schedule.pop(0)
        try:
            simulator.trigger(event)
        except EventError as exc:
            raise ValueError(f"schedule event {event}: {exc}") from exc


def _mqtt_client(simulator: Simulator) -> Any:
    from .mqtt_client import HouseMqttClient

    password = os.environ.get(MQTT_PASSWORD_ENV, "")
    if simulator.config.mqtt.username and not password:
        raise ValueError(f"mqtt.username is set, {MQTT_PASSWORD_ENV} is missing")
    return HouseMqttClient(simulator.config.mqtt, password, simulator.smarthome)


def _start_interfaces(simulator: Simulator) -> dict[str, Any]:
    listen, mqtt = simulator.config.listen, simulator.config.mqtt
    interfaces: dict[str, Any] = {}
    if listen.modbus_port is not None:
        interfaces[f"Modbus TCP {listen.modbus_host}:{listen.modbus_port}"] = ModbusTcpServer(
            (listen.modbus_host, listen.modbus_port),
            simulator.device.units(),
            is_online=simulator.is_online,
            response_delay_s=simulator.response_delay_s,
        )
    if mqtt is not None:
        interfaces[f"MQTT {mqtt.host}:{mqtt.port}"] = _mqtt_client(simulator)
    for interface in interfaces.values():
        interface.start()
    return interfaces


def run_service(config_path: Path, schedule_path: Path | None) -> int:
    config = load_config(config_path)
    schedule = load_schedule(schedule_path) if schedule_path else []
    simulator = Simulator(config, datetime.now().astimezone())
    listen = config.listen
    interfaces = _start_interfaces(simulator)
    web = WebServer((listen.web_host, listen.web_port), simulator)
    web.start()
    names = ", ".join(interfaces)
    print(f"{config.name}: {names}, Web http://{listen.web_host}:{web.port}/ (Ctrl+C to stop)", flush=True)
    start = last = time.monotonic()
    try:
        while True:
            time.sleep(config.tick_s)
            current = time.monotonic()
            run_due(simulator, schedule, current - start)
            simulator.step(datetime.now().astimezone(), current - last)
            last = current
    except KeyboardInterrupt:
        return 0
    finally:
        for interface in interfaces.values():
            interface.stop()
        web.stop()
