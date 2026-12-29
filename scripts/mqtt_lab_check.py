"""Check Earnie with ``ehal.backend = mqtt`` against a real Mosquitto: ``python -m scripts.mqtt_lab_check``.

Builds the lab images from the working tree and starts them under names, ports and folders of
their own. Needs Docker and internet access (weather); guide: ``docs/entwicklung/mqtt-lab-setup.md``.
Exit code 0 only when every step passed.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import logger_config
from ehal.validate import validate_mqtt_state
from integrations.mqtt_contract import PRICE_DOCUMENTS, STATE_DOCUMENTS
from scripts.mqtt_lab_stack import (
    COMPOSE_FILE,
    ROOT,
    CheckFailed,
    Stack,
    docker,
    limit_messages,
    require,
    set_publishing,
    wait_for,
)

BATTERY = "ess.haus"
MODE = f"{BATTERY}.set_ess_mode"
POWER = f"{BATTERY}.set_ess_active_power"
SAFE_VALUES = {MODE: 0.0, POWER: 0.0}
EV_MODE, EV_CURRENT = "evcs.garage.set_evcs_mode", "evcs.garage.set_evcs_max_current"
ENABLE, SG_READY = "heatpump.wp.set_enable", "heatpump.wp.set_sg_ready_state"
STORE_TARGET = "heatpump.wp.set_temperature_heat_storage_target"
CONSUMERS_WAIT = {EV_MODE: 0.0, EV_CURRENT: 0.0, ENABLE: 0.0, SG_READY: 2.0, STORE_TARGET: 0.0}
CONSUMERS_SAFE = {EV_MODE: 1.0, EV_CURRENT: 16.0, ENABLE: 1.0, SG_READY: 2.0, STORE_TARGET: 0.0}
START_VALUES = {EV_MODE: 0.0, EV_CURRENT: 0.0, SG_READY: 2.0, STORE_TARGET: 0.0}
AVAILABILITY = tuple(f"earnie/{name}" for name in PRICE_DOCUMENTS if name.endswith("/availability"))
DOCUMENTS = {f"earnie/{name}" for name in (*STATE_DOCUMENTS, *PRICE_DOCUMENTS)}
PRICES = {f"earnie/{name}" for name in PRICE_DOCUMENTS}
STANDING = {"earnie/status", "earnie/info"}
FORCED_MIN_W = 3000.0
# [byte], above the plan and below the prices
SMALL_PACKET = 10000
# [s]
FIRST_RUN_S = 300.0
FROZEN_S = 75.0

_print_lock = threading.Lock()


class Steps:
    """Runs the steps of one scenario and prints one line for each."""

    def __init__(self, scenario: str) -> None:
        self._scenario = scenario
        self.failed = False

    def run(self, what: str, step: Callable[[], object]) -> None:
        """Run one step; the exception of a failed one ends the scenario."""
        started = time.monotonic()
        try:
            step()
        except Exception as exc:
            self.failed = True
            self._print("FAIL", f"{what}: {exc or type(exc).__name__}", started)
            raise
        self._print("ok", what, started)

    def _print(self, result: str, text: str, started: float) -> None:
        with _print_lock:
            print(f"{result:4} {self._scenario:9} {text} ({time.monotonic() - started:.0f} s)", flush=True)


def _setpoints(stack: Stack) -> dict[str, dict]:
    rows = (stack.house().get("mqtt") or {}).get("setpoints") or []
    return {row["id"]: row for row in rows}


def _discharges_as_ordered(stack: Stack) -> bool:
    house, rows = stack.house(), _setpoints(stack)
    if not rows or not stack.is_controlled():
        return False
    mode, power = rows[MODE], rows[POWER]
    if mode["value"] != 2.0 or (power["value"] or 0.0) < FORCED_MIN_W:
        return False
    is_applied = all(row["value"] == row["applied"] for row in (mode, power))
    return is_applied and abs(house["plant"]["battery_w"] - power["value"]) <= 0.05 * abs(power["value"])


def _applies(rows: dict[str, dict], values: dict[str, float]) -> bool:
    return bool(rows) and all(rows[name]["applied"] == value for name, value in values.items())


def _regulates_itself(stack: Stack) -> bool:
    house, rows = stack.house(), _setpoints(stack)
    if not _applies(rows, SAFE_VALUES | CONSUMERS_SAFE):
        return False
    return house["plant"]["battery_w"] < FORCED_MIN_W


def setpoints_act(stack: Stack, timeout: float = FIRST_RUN_S) -> None:
    """The plan discharges, the battery follows and the smarthome acknowledges the same values."""
    wait_for("the battery discharges as Earnie ordered", lambda: _discharges_as_ordered(stack), timeout)
    wait_for("car and heat pump wait for a better price", lambda: _consumers_wait(stack), 15.0)
    _acknowledged(stack, (MODE, POWER, *CONSUMERS_WAIT))


def _acknowledged(stack: Stack, names: tuple[str, ...]) -> None:
    def acknowledged() -> bool:
        rows = _setpoints(stack)
        acks = {m.topic: m.payload for m in stack.observer.since(0, "earnie/ack/")}
        return bool(rows) and all(float(acks.get(f"earnie/ack/{n}", "nan")) == rows[n]["value"] for n in names)

    wait_for(f"acknowledgement of {', '.join(names)}", acknowledged, 15.0)


def _consumers_wait(stack: Stack) -> bool:
    house, rows = stack.house(), _setpoints(stack)
    if not _applies(rows, CONSUMERS_WAIT) or any(rows[name]["value"] is None for name in CONSUMERS_WAIT):
        return False
    car, heat_pump = house["wallbox"], house["heat_pump"]
    is_locked = heat_pump["power_w"] == 0 and heat_pump["sg_ready_state"] == 1
    return car["connected"] and car["power_w"] == 0 and is_locked


def _is_current(stored: dict[str, str]) -> bool:
    if not DOCUMENTS <= set(stored) or stored.get("earnie/status") != "online":
        return False
    is_priced = all(stored[topic] == "online" for topic in AVAILABILITY)
    return is_priced and all(
        json.loads(stored[f"earnie/{name}"])["status"] == "current" for name in ("plan", "state/decision")
    )


def documents_valid(stack: Stack, timeout: float = 30.0) -> None:
    """State, plan and prices are on the broker, current, valid against their schemas and consistent."""
    wait_for("current plan, decisions and prices", lambda: _is_current(stack.observer.stored()), timeout)
    stored = stack.observer.stored()
    require(set(stored) == DOCUMENTS | STANDING, f"stored topics: {sorted(set(stored) ^ (DOCUMENTS | STANDING))}")
    for name, kind in STATE_DOCUMENTS.items():
        validate_mqtt_state(kind, json.loads(stored[f"earnie/{name}"]))
    for direction in ("import", "export"):
        _price_valid(stored, direction)
    decision, ordered = json.loads(stored["earnie/state/decision"])["battery"], _setpoints(stack)
    require(decision["mode"] == "discharge", f"decision {decision}")
    require(decision["target_power_w"] == round(ordered[POWER]["value"]), f"decision {decision}")


def _price_valid(stored: dict[str, str], direction: str) -> None:
    attributes = json.loads(stored[f"earnie/price/{direction}/active/attributes"])
    validate_mqtt_state("mqtt_price", attributes)
    state = float(stored[f"earnie/price/{direction}/active/state"])
    now = datetime.now().astimezone()
    current = [
        slot["value"] for slot in attributes["raw_today"]
        if datetime.fromisoformat(slot["start"]) <= now < datetime.fromisoformat(slot["end"])
    ]
    require(current == [state], f"{direction}: state {state}, raw_today {current}")


def nothing_given_up(stack: Stack) -> None:
    status = stack.link_status()
    require(status.get("state") == "connected", f"link: {status.get('state')} {status.get('reason')}")
    require(not status.get("state_given_up"), f"given up: {status.get('state_given_up')}")


def _live_cycle(stack: Stack, steps: Steps) -> None:
    steps.run("live cycle over the broker, setpoints arrive and act", lambda: setpoints_act(stack))
    steps.run("state, plan and prices valid", lambda: documents_valid(stack))


# --- scenario "outage": Earnie is killed, started and ended


def _killed(stack: Stack) -> None:
    stack.container("kill", "earnie")
    wait_for("safe values in the house", lambda: _regulates_itself(stack), 10.0)
    require(stack.observer.stored().get("earnie/status") == "offline", "status is not offline")


def _nothing_old_until_ordered(stack: Stack, mark: int) -> None:
    def ordered() -> bool:
        house, rows = stack.house(), _setpoints(stack)
        sent = stack.observer.since(mark, f"earnie/set/{MODE}")
        if any(float(message.payload) == 2.0 for message in sent):
            return True
        if rows and house:
            applied = {name: rows[name]["applied"] for name in SAFE_VALUES}
            require(applied == SAFE_VALUES, f"applied before the first run: {applied}")
        return False

    wait_for("the first run orders a discharge", ordered, 270.0)
    for name, safe in SAFE_VALUES.items():
        first = stack.observer.since(mark, f"earnie/set/{name}")[0]
        require(float(first.payload) == safe, f"first {name} after the start: {first.payload}")


def _started_again(stack: Stack) -> None:
    mark = stack.observer.mark()
    stack.container("start", "earnie")
    _nothing_old_until_ordered(stack, mark)
    online = wait_for(
        "status online", lambda: [m for m in stack.observer.since(mark, "earnie/status") if m.payload == "online"], 90.0
    )
    before = stack.observer.since(mark)
    before = before[: before.index(online[0])]
    last = {m.topic: m.payload for m in before}
    require(
        json.loads(last.get("earnie/plan") or '{"status": "missing"}')["status"] == "none",
        "the plan of before the restart was still valid at 'online'",
    )
    require(all(last.get(topic) == "offline" for topic in AVAILABILITY), "an old price was still online")
    setpoints_act(stack, 60.0)
    documents_valid(stack)


def _ended(stack: Stack) -> None:
    mark = stack.observer.mark()
    stack.end_service()
    wait_for(
        "status offline", lambda: [m for m in stack.observer.since(mark, "earnie/status") if m.payload == "offline"], 20.0
    )
    sent = {m.topic: float(m.payload) for m in stack.observer.since(mark, "earnie/set/")}
    require(
        all(sent.get(f"earnie/set/{name}") == value for name, value in SAFE_VALUES.items()),
        f"safe setpoints before the end: {sent}",
    )
    stored = stack.observer.stored()
    require(set(stored) == STANDING | set(AVAILABILITY), f"stored after the end: {sorted(stored)}")
    require(all(stored[topic] == "offline" for topic in AVAILABILITY), "a price is still online")
    wait_for("safe values in the house", lambda: _regulates_itself(stack), 10.0)


def outage(stack: Stack, steps: Steps) -> None:
    _live_cycle(stack, steps)
    steps.run("Earnie killed: offline, the smarthome falls back", lambda: _killed(stack))
    steps.run("Earnie started: nothing old is valid, control returns", lambda: _started_again(stack))
    steps.run("Earnie ended: safe values, offline, plan and prices gone", lambda: _ended(stack))


# --- scenario "broker": restart and stall, with TLS


def _is_back(stack: Stack, mark: int) -> bool:
    fresh = {m.topic for m in stack.observer.since(mark, "earnie/set/")}
    has_setpoints = {f"earnie/set/{MODE}", f"earnie/set/{POWER}"} <= fresh
    return has_setpoints and _discharges_as_ordered(stack) and _is_current(stack.observer.stored())


def _broker_restarted(stack: Stack) -> None:
    mark = stack.observer.mark()
    stack.container("restart", "broker")
    wait_for("setpoints, plan and prices are back", lambda: _is_back(stack, mark), 60.0)
    nothing_given_up(stack)


def _broker_frozen(stack: Stack) -> None:
    stack.container("pause", "broker")
    try:
        wait_for("the smarthome falls back without a heartbeat", lambda: _regulates_itself(stack), FROZEN_S)
        time.sleep(FROZEN_S - 60.0)
    finally:
        mark = stack.observer.mark()
        stack.container("unpause", "broker")
    wait_for("setpoints, plan and prices are back", lambda: _is_back(stack, mark), 75.0)
    nothing_given_up(stack)


def broker(stack: Stack, steps: Steps) -> None:
    _live_cycle(stack, steps)
    steps.run("connection of Earnie uses TLS", lambda: require(stack.link_status().get("tls") is True, "no TLS"))
    steps.run("broker restarted: everything current again", lambda: _broker_restarted(stack))
    steps.run("broker frozen for over a minute: fallback, then current again", lambda: _broker_frozen(stack))


# --- scenario "switch": run on request, publishing switched off


def _run_on_request(stack: Stack) -> None:
    before = json.loads(stack.observer.stored()["earnie/plan"])["created_at"]
    require(stack.last_run().get("run_trigger") != "request_optimize", "there was a run on request before")
    stack.observer.publish("earnie/cmd/request_optimize", "1")
    wait_for(
        "a run on request", lambda: stack.last_run().get("run_trigger") == "request_optimize", 120.0
    )

    def is_newer() -> bool:
        return json.loads(stack.observer.stored()["earnie/plan"]).get("created_at") not in (None, before)

    wait_for("a newer plan", is_newer, 30.0)


def _prices_refused(stack: Stack) -> None:
    limit_messages(stack.folder, SMALL_PACKET)
    stack.container("restart", "broker")
    given_up = wait_for("Earnie reports the refusal", lambda: stack.link_status().get("state_given_up"), 90.0)
    require([(p["kind"], p["left"]) for p in given_up] == [("prices", [])], f"given up: {given_up}")
    stored = stack.observer.stored()
    require(set(stored) == DOCUMENTS - PRICES | STANDING | set(AVAILABILITY), f"stored: {sorted(stored)}")
    require(all(stored[topic] == "offline" for topic in AVAILABILITY), "a refused price is still online")
    require(stored["earnie/status"] == "online" and json.loads(stored["earnie/plan"])["status"] == "current",
            "state and plan are not current")
    wait_for("control goes on", lambda: _discharges_as_ordered(stack), 45.0)


def _switched_off(stack: Stack) -> None:
    set_publishing(stack.folder, False)
    wait_for("the topics are gone", lambda: set(stack.observer.stored()) == STANDING, 90.0)
    require(stack.is_controlled(), "the smarthome fell back")
    nothing_given_up(stack)


def switch(stack: Stack, steps: Steps) -> None:
    _live_cycle(stack, steps)
    steps.run("run on request of the smarthome", lambda: _run_on_request(stack))
    steps.run("prices too large for the broker: refused and reported, the rest goes on", lambda: _prices_refused(stack))
    steps.run("publishing switched off: topics gone, control goes on", lambda: _switched_off(stack))


# --- scenario "consumers": car and heat pump run on orders, Earnie is killed


def _consumers_run(stack: Stack) -> bool:
    house, rows = stack.house(), _setpoints(stack)
    if not rows or not stack.is_controlled():
        return False
    if (rows[EV_MODE]["value"], rows[ENABLE]["value"], rows[SG_READY]["value"]) != (2.0, 1.0, 3.0):
        return False
    if not all(rows[name]["applied"] == rows[name]["value"] for name in CONSUMERS_SAFE):
        return False
    car, heat_pump = house["wallbox"], house["heat_pump"]
    ordered_w = 230.0 * rows[EV_CURRENT]["value"]
    return (
        ordered_w > 0 and abs(car["power_w"] - ordered_w) <= 0.01 * ordered_w
        and rows[STORE_TARGET]["value"] > 0 and heat_pump["power_w"] > 0
    )


def consumers_act(stack: Stack, timeout: float = FIRST_RUN_S) -> None:
    """Car and heat pump run as ordered, and the smarthome acknowledges the same values."""
    wait_for("the car charges and the heat pump runs as Earnie ordered", lambda: _consumers_run(stack), timeout)
    _acknowledged(stack, tuple(CONSUMERS_SAFE))


def _consumers_regulate_themselves(stack: Stack) -> bool:
    house, rows = stack.house(), _setpoints(stack)
    if not _applies(rows, CONSUMERS_SAFE):
        return False
    car, heat_pump = house["wallbox"], house["heat_pump"]
    return car["power_w"] == 0 and heat_pump["power_w"] == 0 and heat_pump["sg_ready_state"] == 2


def _killed_while_charging(stack: Stack) -> None:
    stack.container("kill", "earnie")
    wait_for("safe values in wallbox and heat pump", lambda: _consumers_regulate_themselves(stack), 10.0)
    stack.trigger({"type": "set_store_temperature", "temp_c": 41})
    wait_for("the heat pump keeps the store warm by itself", lambda: stack.house()["heat_pump"]["power_w"] > 0, 5.0)
    require(_applies(_setpoints(stack), CONSUMERS_SAFE), "not on the safe values")
    stack.trigger({"type": "set_store_temperature", "temp_c": 46})


def _consumers_started_again(stack: Stack) -> None:
    mark = stack.observer.mark()
    stack.container("start", "earnie")
    wait_for(
        "status online", lambda: [m for m in stack.observer.since(mark, "earnie/status") if m.payload == "online"], 90.0
    )
    time.sleep(1.0)
    sent = {m.topic.removeprefix("earnie/set/"): float(m.payload) for m in stack.observer.since(mark, "earnie/set/")}
    old = {name: sent[name] for name in CONSUMERS_SAFE if name in sent and sent[name] != START_VALUES.get(name)}
    require(not old, f"sent before the first run: {old}")
    consumers_act(stack, 270.0)


def consumers(stack: Stack, steps: Steps) -> None:
    steps.run("car and heat pump follow setpoints and enable", lambda: consumers_act(stack))
    steps.run("Earnie killed: car and heat pump on safe values", lambda: _killed_while_charging(stack))
    steps.run("Earnie started: nothing old is sent, both follow again", lambda: _consumers_started_again(stack))


SCENARIOS: dict[str, tuple[Callable[[Stack, Steps], None], dict[str, bool]]] = {
    "outage": (outage, {}), "broker": (broker, {"tls": True}), "switch": (switch, {}),
    "consumers": (consumers, {"cheap_import": True}),
}


def run_stack(name: str, folder: Path) -> bool:
    """Run one scenario in a stack of its own; True when every step passed."""
    scenario, pack = SCENARIOS[name]
    steps = Steps(name)
    try:
        with Stack(name, folder / name, **pack) as stack:
            scenario(stack, steps)
    except Exception as exc:  # noqa: BLE001 — reported; the other scenarios go on
        if not steps.failed:
            print(f"FAIL {name:9} {type(exc).__name__}: {exc}", flush=True)
        return False
    return True


def run_refusals(folder: Path) -> bool:
    from scripts.mqtt_lab_refusals import refusals

    steps = Steps("refusals")
    try:
        refusals(folder / "refusals", steps)
    except Exception as exc:  # noqa: BLE001 — reported; the other scenarios go on
        if not steps.failed:
            print(f"FAIL refusals  {type(exc).__name__}: {exc}", flush=True)
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    logger_config.configure_utf8_stdio()
    names = [*SCENARIOS, "refusals"]
    parser = argparse.ArgumentParser(prog="python -m scripts.mqtt_lab_check", description=__doc__)
    parser.add_argument("scenarios", nargs="*", metavar="scenario", help=f"of {', '.join(names)} (default: all)")
    parser.add_argument("--no-build", action="store_true", help="use the lab images as they are")
    args = parser.parse_args(argv)
    if unknown := sorted(set(args.scenarios) - set(names)):
        parser.error(f"unknown scenario {', '.join(unknown)}")
    wanted = args.scenarios or names
    try:
        docker("info")
        if not args.no_build:
            docker("compose", "--project-directory", str(ROOT), "-f", str(COMPOSE_FILE), "build", timeout=1800.0)
    except (CheckFailed, FileNotFoundError) as exc:
        print(f"Docker: {exc}", file=sys.stderr)
        return 1
    folder = Path(tempfile.mkdtemp(prefix="earnie-mqtt-check-"))
    runs = [lambda n=name: run_refusals(folder) if n == "refusals" else run_stack(n, folder) for name in wanted]
    with ThreadPoolExecutor(len(runs)) as pool:
        passed = list(pool.map(lambda run: run(), runs))
    return _result(wanted, passed, folder)


def _result(wanted: list[str], passed: list[bool], folder: Path) -> int:
    if all(passed):
        shutil.rmtree(folder, ignore_errors=True)
        print(f"MQTT lab check passed ({', '.join(wanted)})")
        return 0
    failed = [name for name, ok in zip(wanted, passed) if not ok]
    print(f"MQTT lab check FAILED: {', '.join(failed)}. Logs and lab passwords: {folder}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
