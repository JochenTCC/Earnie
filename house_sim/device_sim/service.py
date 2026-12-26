"""Real-time service: ``python -m house_sim --mode device --config <file>``."""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

from .sim_config import load_config
from .modbus_tcp import ModbusTcpServer
from .simulator import EventError, Simulator
from .web import WebServer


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


def run_service(config_path: Path, schedule_path: Path | None) -> int:
    config = load_config(config_path)
    schedule = load_schedule(schedule_path) if schedule_path else []
    simulator = Simulator(config, datetime.now().astimezone())
    listen = config.listen
    modbus = ModbusTcpServer(
        (listen.modbus_host, listen.modbus_port),
        simulator.device.units(),
        is_online=simulator.is_online,
        response_delay_s=simulator.response_delay_s,
    )
    web = WebServer((listen.web_host, listen.web_port), simulator)
    modbus.start()
    web.start()
    print(f"{config.name}: Modbus TCP {listen.modbus_host}:{modbus.port}, "
          f"Web http://{listen.web_host}:{web.port}/ (Ctrl+C to stop)", flush=True)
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
        modbus.stop()
        web.stop()
