"""Containers of the MQTT lab check: start, stop, read and break them (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, NamedTuple
from zoneinfo import ZoneInfo

import paho.mqtt.client as paho

from scripts.mqtt_lab import ROOT, prepare

COMPOSE_FILE = ROOT / "docker" / "compose" / "mqtt-lab.yml"
NAME_PREFIX = "earnie-mqtt-check"
IMPORT_TARIFF_ID = "user_lab_import"
EXPORT_TARIFF_ID = "user_lab_high_now"
TIME_ZONE = "Europe/Vienna"
# [ct/kWh], gross
IMPORT_CENT = 30.0
HIGH_EXPORT_CENT = 200.0
# per half hour from now
RISING_IMPORT_CENT = (1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
LOW_EXPORT_CENT = 5.0
_WINDOW = timedelta(minutes=30)
_START_SOC_PERCENT = 80
_CAR_READY_IN = timedelta(hours=12)
_GAP_REL = 0.001
_POLL_S = 0.2


class CheckFailed(AssertionError):
    """A step of the check did not reach its result."""


class Message(NamedTuple):
    topic: str
    payload: str
    retained: bool


def docker(*args: str, env: dict[str, str] | None = None, timeout: float = 120.0) -> str:
    """Output of a docker command; ``CheckFailed`` with its message when it fails."""
    done = subprocess.run(
        ["docker", *args], cwd=ROOT, env={**os.environ, **(env or {})}, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )
    if done.returncode:
        raise CheckFailed(f"docker {' '.join(args[:3])}: {done.stderr.strip()[-600:]}")
    return done.stdout


def wait_for(what: str, condition: Callable[[], Any], timeout: float) -> Any:
    """First true result of ``condition``; ``CheckFailed`` after ``timeout`` [s]."""
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise CheckFailed(f"not within {timeout:.0f} s: {what}")
        time.sleep(_POLL_S)


def require(condition: Any, message: str) -> None:
    """``CheckFailed`` with the message unless the condition is true."""
    if not condition:
        raise CheckFailed(message)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _rules_from_now(now: datetime, cents: tuple[float, ...]) -> list[dict[str, Any]]:
    first = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    rules = []
    for index, cent in enumerate(cents):
        start = first + index * _WINDOW
        rules.append({
            "id": f"now_{index}", "label": f"ab jetzt {index}",
            "time": {"from": f"{start:%H:%M}", "to": f"{start + _WINDOW:%H:%M}"},
            "effect": {"mode": "absolute_cent", "value": cent},
        })
    return rules


def lab_tariffs(now: datetime, *, cheap_import: bool = False) -> dict[str, Any]:
    """User tariffs with a high feed-in price for half an hour, or a buying price that rises from now on."""
    buying = {
        "id": IMPORT_TARIFF_ID, "label": "Labor: Bezug", "type": "fixed_cent", "land": "AT",
        "supplier_id": "user_lab", "fix_cent_kwh": IMPORT_CENT, "prices_include_vat": True,
        "vat_percent": 20, "rules": _rules_from_now(now, RISING_IMPORT_CENT) if cheap_import else [],
    }
    feeding = {
        "id": EXPORT_TARIFF_ID, "label": "Labor: Einspeisung", "type": "fixed", "land": "AT",
        "supplier_id": "user_lab", "k_push_cent": LOW_EXPORT_CENT, "vat_percent": 0,
        "rules": [] if cheap_import else _rules_from_now(now, (HIGH_EXPORT_CENT,)),
    }
    return {"tariff_format": 1, "import_tariffs": [buying], "export_tariffs": [feeding]}


def _use_lab_tariffs(scenarios: dict[str, Any]) -> None:
    scenarios["cbc_gap_rel"] = _GAP_REL
    settings = scenarios["scenarios"][0]["settings"]
    settings.update(import_tariff_id=IMPORT_TARIFF_ID, export_tariff_id=EXPORT_TARIFF_ID)


def _edit_json(path: Path, change: Callable[[dict[str, Any]], None]) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _use_start_values(house: dict[str, Any], now: datetime) -> None:
    house["true_plant"].update(initial_soc_pct=_START_SOC_PERCENT)
    house["wallbox"]["car"].update(ready_by=f"{now + _CAR_READY_IN:%H:%M}")


def _without_pv(folder: Path) -> None:
    _edit_json(folder / "house.json", lambda doc: doc["true_plant"].update(pv_kwp=0.0))
    _edit_json(folder / "config" / "components.json", lambda doc: doc["pv_systems"][0].update(kwp=0.01))


def prepare_check(
    folder: Path, *, tls: bool = False, cheap_import: bool = False, now: datetime | None = None
) -> None:
    """Lab folder whose plan discharges the battery at once, or without PV charges car and store at once."""
    prepare(folder, tls=tls)
    now = now or datetime.now(ZoneInfo(TIME_ZONE))
    tariffs = lab_tariffs(now, cheap_import=cheap_import)
    if cheap_import:
        _without_pv(folder)
    (folder / "config" / "user_tariffs.json").write_text(json.dumps(tariffs), encoding="utf-8")
    _edit_json(folder / "config" / "backtesting_scenarios.json", _use_lab_tariffs)
    _edit_json(folder / "house.json", lambda doc: _use_start_values(doc, now))
    _edit_json(
        folder / "config" / "config.json",
        lambda doc: doc["market_prices"].update(missing_price_strategy="mirror"),
    )
    set_publishing(folder, True)


def set_publishing(folder: Path, active: bool) -> None:
    """Switch state, plan and prices on or off in ``config.json``."""
    _edit_json(
        folder / "config" / "config.json",
        lambda doc: doc["ehal"]["mqtt"].update(publish_state=active, publish_prices=active),
    )


def limit_messages(folder: Path, max_bytes: int) -> None:
    """Mosquitto cuts the connection on a larger message after its next start."""
    with (folder / "broker" / "mosquitto.conf").open("a", encoding="utf-8", newline="\n") as conf:
        conf.write(f"max_packet_size {max_bytes}\n")


class Observer:
    """Second client with the login of the smarthome: everything that passes the broker."""

    def __init__(self, port: int, password: str, *, user: str = "smarthome", topic: str = "earnie/#") -> None:
        self._login = (user, password)
        self._port = port
        self._topic = topic
        self._lock = threading.Lock()
        self._messages: list[Message] = []
        self._client = self._new_client("live")
        self._client.on_message = self._note
        self._client.reconnect_delay_set(1, 2)

    def _new_client(self, name: str) -> paho.Client:
        client = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=f"lab-check-{name}")
        client.username_pw_set(*self._login)
        client.on_connect = lambda c, *_args: c.subscribe(self._topic, qos=1)
        return client

    def _note(self, _client: Any, _userdata: Any, message: Any) -> None:
        with self._lock:
            self._messages.append(Message(message.topic, message.payload.decode("utf-8"), message.retain))

    def start(self) -> None:
        self._client.connect_async("127.0.0.1", self._port, keepalive=30)
        self._client.loop_start()

    def stop(self) -> None:
        self._client.disconnect()
        self._client.loop_stop()

    def mark(self) -> int:
        """Position for ``since``."""
        with self._lock:
            return len(self._messages)

    def since(self, mark: int, prefix: str = "") -> list[Message]:
        """Live messages after the mark."""
        with self._lock:
            return [m for m in self._messages[mark:] if m.topic.startswith(prefix) and not m.retained]

    def publish(self, topic: str, payload: str) -> None:
        self._client.publish(topic, payload, qos=1)

    def stored(self) -> dict[str, str]:
        """What the broker holds now: retained messages a new subscriber gets."""
        found: dict[str, str] = {}
        ready = threading.Event()
        client = self._new_client("stored")

        def note(_client: Any, _userdata: Any, message: Any) -> None:
            if message.retain:
                found[message.topic] = message.payload.decode("utf-8")

        client.on_message = note
        client.on_subscribe = lambda *_args: ready.set()
        client.connect("127.0.0.1", self._port, keepalive=30)
        client.loop_start()
        try:
            require(ready.wait(10.0), "the broker does not answer the observer")
            time.sleep(0.5)
        finally:
            client.disconnect()
            client.loop_stop()
        return found


class Stack:
    """One broker, one simulated house and one Earnie from the lab compose file."""

    def __init__(self, scenario: str, folder: Path, *, tls: bool = False, cheap_import: bool = False) -> None:
        self.name = f"{NAME_PREFIX}-{scenario}"
        self.folder = folder
        self._pack = {"tls": tls, "cheap_import": cheap_import}
        ports = [free_port() for _ in range(3)]
        self._house_url = f"http://127.0.0.1:{ports[1]}"
        self._env = {
            "MQTT_LAB_NAME": self.name,
            "MQTT_LAB_DIR": folder.as_posix(),
            "MQTT_LAB_BIND": "127.0.0.1",
            "MQTT_LAB_BROKER_PORT": str(ports[0]),
            "MQTT_LAB_HOUSE_PORT": str(ports[1]),
            "MQTT_LAB_EARNIE_PORT": str(ports[2]),
        }
        self._broker_port = ports[0]
        self.observer: Observer | None = None

    def compose(self, *args: str, timeout: float = 300.0) -> str:
        return docker(
            "compose", "-p", self.name, "--project-directory", str(ROOT), "-f", str(COMPOSE_FILE),
            *args, env=self._env, timeout=timeout,
        )

    def __enter__(self) -> "Stack":
        prepare_check(self.folder, **self._pack)
        password = (self.folder / "house.env").read_text(encoding="utf-8").split("=", 1)[1].strip()
        self.observer = Observer(self._broker_port, password)
        self.compose("down", "-v", "--remove-orphans")
        try:
            self.compose("up", "-d", "--no-build")
        except BaseException:
            self.compose("down", "-v", "--remove-orphans")
            raise
        self.observer.start()
        return self

    def __exit__(self, kind: Any, *_exc: object) -> None:
        self.observer.stop()
        if kind is not None:
            self._save_logs()
        self.compose("down", "-v", "--remove-orphans", "-t", "3")

    def _save_logs(self) -> None:
        for service in ("broker", "house", "earnie"):
            try:
                text = docker("logs", f"{self.name}-{service}")
            except CheckFailed as exc:
                text = str(exc)
            (self.folder / f"{service}.log").write_text(text, encoding="utf-8")

    def container(self, action: str, service: str) -> None:
        """``kill``, ``start``, ``restart``, ``pause`` or ``unpause`` one container."""
        docker(action, f"{self.name}-{service}")

    def end_service(self) -> None:
        """Orderly end of the optimizer service (SIGTERM), the UI stays."""
        code = (
            "import os, signal; from runtime_store.main_daemon import status; "
            "os.kill(status().pid, signal.SIGTERM)"
        )
        docker("exec", f"{self.name}-earnie", "python", "-c", code)

    def house(self) -> dict[str, Any]:
        """Snapshot of the simulated house; empty while it does not answer."""
        try:
            with urllib.request.urlopen(f"{self._house_url}/api/state", timeout=5) as answer:
                return json.load(answer)
        except OSError:
            return {}

    def trigger(self, event: dict[str, Any]) -> None:
        """Send one event to the simulated house."""
        request = urllib.request.Request(
            f"{self._house_url}/api/events", json.dumps(event).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5):
            return

    def is_controlled(self) -> bool:
        """True while the house applies the setpoints of Earnie."""
        return (self.house().get("mqtt") or {}).get("fallback") is False

    def link_status(self) -> dict[str, Any]:
        """``runtime/mqtt_status.json`` of the lab Earnie."""
        return self._runtime_file("mqtt_status.json")

    def last_run(self) -> dict[str, Any]:
        """``runtime/optimizer_run_state.json`` of the lab Earnie."""
        return self._runtime_file("optimizer_run_state.json")

    def _runtime_file(self, name: str) -> dict[str, Any]:
        try:
            return json.loads((self.folder / "runtime" / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
