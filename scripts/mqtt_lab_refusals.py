"""What Earnie reports when a real Mosquitto refuses login, certificate or rights."""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from integrations.mqtt_link import LinkHandlers, MqttLink
from integrations.mqtt_retained import RetainedGroups
from integrations.mqtt_setpoints import SetpointPublisher
from integrations.mqtt_status import LinkReport
from scripts.mqtt_lab import (
    TLS_PORT,
    mosquitto_password_line,
    prepare,
    self_signed_certificate,
)
from scripts.mqtt_lab_stack import NAME_PREFIX, CheckFailed, Observer, docker, require, wait_for
from settings.mqtt_settings import MqttSettings

IMAGE = "eclipse-mosquitto:2.1.4-alpine"
SOC = "ess.haus.sens_ess_soc"
PLAIN_PORT = 1883
_DYNSEC_CONF = """listener 1883
allow_anonymous false
plugin /usr/lib/mosquitto_dynamic_security.so
plugin_opt_config_file /mosquitto/data/dynsec.json
persistence false
"""


class Broker:
    """One Mosquitto container without a house; ``ports``: container port -> host port."""

    def __init__(self, name: str, config: Path, *, command: tuple[str, ...] = ()) -> None:
        self.name = f"{NAME_PREFIX}-{name}"
        self._config = config
        self._command = command
        self.ports: dict[int, int] = {}

    def __enter__(self) -> "Broker":
        self._remove()
        docker(
            "run", "-d", "--name", self.name, "-v", f"{self._config.as_posix()}:/mosquitto/config:ro",
            "-p", f"127.0.0.1::{PLAIN_PORT}", "-p", f"127.0.0.1::{TLS_PORT}", IMAGE, *self._command,
        )
        try:
            for port in (PLAIN_PORT, TLS_PORT):
                self.ports[port] = int(docker("port", self.name, str(port)).split(":")[-1])
            wait_for("Mosquitto is running", self._is_running, 15.0)
        except BaseException:
            self._remove()
            raise
        return self

    def __exit__(self, *_exc: object) -> None:
        self._remove()

    def _is_running(self) -> bool:
        done = docker("logs", self.name)
        return "running" in done or docker("inspect", "-f", "{{.State.Running}}", self.name).strip() == "true"

    def _remove(self) -> None:
        docker("rm", "-f", "-v", self.name)


class Client:
    """Earnie's own broker connection with the settings of one case."""

    def __init__(self, port: int, user: str, password: str, **settings: Any) -> None:
        self.values: list[str] = []
        used = MqttSettings(host="127.0.0.1", port=port, username=user, password=password, **settings)
        self.report = LinkReport(used)
        handlers = LinkHandlers(lambda _i: True, lambda *row: self.values.append(row[1]), lambda: None)
        setpoints = SetpointPublisher(
            {}, load=dict, allowed=lambda _confirmed: True, stays_valid=lambda _id, _value: False
        )
        self.link = MqttLink(
            used, secrets.token_hex(4), "lab-check", handlers, self.report, setpoints, RetainedGroups()
        )

    def __enter__(self) -> "Client":
        self.link.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.link.stop()

    def reaches(self, state: str, text: str = "") -> None:
        """Wait for the state with ``text`` in its reason."""

        def reached() -> bool:
            head = self.report._head
            return head["state"] == state and text in head["reason"]

        try:
            wait_for(f"{state} {text!r}", reached, 20.0)
        except CheckFailed as exc:
            raise CheckFailed(f"{exc}; reported: {self.report._head['state']} {self.report.reason()!r}") from exc


def _acl_without(acl: str, line: str) -> str:
    require(f"{line}\n" in acl, f"{line!r} is not in the access rights of the lab")
    return acl.replace(f"{line}\n", "", 1)


def _logins(folder: Path) -> dict[str, str]:
    env = (folder / "config" / ".env").read_text(encoding="utf-8")
    house = (folder / "house.env").read_text(encoding="utf-8")
    return {
        "earnie": env.split("EARNIE_MQTT_PASSWORD=")[1].strip(),
        "smarthome": house.split("=", 1)[1].strip(),
    }


def _login_and_tls(folder: Path, steps: Any) -> None:
    lab = folder / "acl"
    prepare(lab, tls=True)
    logins = _logins(lab)
    ca_file = str(lab / "config" / "broker-ca.crt")
    wrong_ca = folder / "wrong-ca.crt"
    wrong_ca.write_bytes(self_signed_certificate()[0])
    with Broker("acl", lab / "broker") as broker:
        plain, tls = broker.ports[PLAIN_PORT], broker.ports[TLS_PORT]

        def case(text: str, port: int, password: str, state: str, reason: str = "", **settings: Any) -> None:
            def check() -> None:
                with Client(port, "earnie", password, **settings) as client:
                    client.reaches(state, reason)

            steps.run(text, check)

        right = logins["earnie"]
        case("wrong password is reported", plain, "wrong", "error", "Benutzer oder Passwort falsch")
        case("TLS with the certificate of the broker", tls, right, "connected", tls=True, ca_file=ca_file)
        case("TLS with another certificate is refused", tls, right, "error", "Zertifikat des Brokers",
             tls=True, ca_file=str(wrong_ca))
        case("TLS on the port without TLS is reported", plain, right, "error", "TLS", tls=True, ca_file=ca_file)


def _publish_for(observer: Observer, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        observer.publish(f"earnie/telemetry/{SOC}", "50")
        time.sleep(0.2)


def _missing_rights_with_acl(folder: Path, steps: Any) -> None:
    lab = folder / "rights"
    prepare(lab)
    logins = _logins(lab)
    path = lab / "broker" / "acl"
    acl = path.read_text(encoding="utf-8")
    acl = _acl_without(acl, "topic read earnie/telemetry/#")
    path.write_text(_acl_without(acl, "topic write earnie/set/#"), encoding="utf-8", newline="\n")

    def silent() -> None:
        with Broker("rights", lab / "broker") as broker:
            port = broker.ports[PLAIN_PORT]
            observer = Observer(port, logins["smarthome"])
            observer.start()
            try:
                with Client(port, "earnie", logins["earnie"]) as client:
                    client.reaches("connected")
                    _publish_for(observer, 3.0)
                    require(observer.since(0, "earnie/telemetry/"), "the observer sees no telemetry")
                    require(not client.values, "Earnie got values without the right to read them")
                    confirmed = threading.Event()
                    session = client.link._online
                    session.client.on_publish = lambda *_args: confirmed.set()
                    session.publish("earnie/set/ess.haus.set_ess_mode", "1", qos=1)
                    require(confirmed.wait(5.0), "the broker does not confirm a setpoint without the right")
                    time.sleep(0.5)
                    require(not observer.since(0, "earnie/set/"), "the setpoint arrived without the right")
            finally:
                observer.stop()

    steps.run("missing rights with an ACL file: connected, but nothing arrives (as documented)", silent)


def _dynsec_document(password: str) -> dict[str, Any]:
    encoded = mosquitto_password_line("earnie", password).strip().split("$")
    rights = [
        {"acltype": kind, "topic": topic, "priority": 0, "allow": True}
        for kind, topic in (
            ("publishClientSend", "earnie/#"),
            ("subscribeLiteral", "earnie/info"), ("subscribeLiteral", "earnie/status"),
            ("publishClientReceive", "earnie/#"),
        )
    ]
    return {
        "defaultACLAccess": {
            "publishClientSend": False, "publishClientReceive": True, "subscribe": False, "unsubscribe": True,
        },
        "clients": [{
            "username": "earnie", "salt": encoded[3], "password": encoded[4], "iterations": int(encoded[2]),
            "roles": [{"rolename": "earnie"}],
        }],
        "roles": [{"rolename": "earnie", "acls": rights}],
    }


def _missing_right_with_plugin(folder: Path, steps: Any) -> None:
    config = folder / "dynsec"
    config.mkdir(parents=True)
    password = secrets.token_urlsafe(18)
    (config / "mosquitto.conf").write_text(_DYNSEC_CONF, encoding="utf-8", newline="\n")
    (config / "dynsec.json").write_text(json.dumps(_dynsec_document(password)), encoding="utf-8")
    command = (
        "sh", "-c",
        "cp /mosquitto/config/dynsec.json /mosquitto/data/dynsec.json && chmod 600 /mosquitto/data/dynsec.json "
        "&& chown mosquitto /mosquitto/data/dynsec.json && exec mosquitto -c /mosquitto/config/mosquitto.conf",
    )

    def refused() -> None:
        with Broker("dynsec", config, command=command) as broker:
            with Client(broker.ports[PLAIN_PORT], "earnie", password) as client:
                client.reaches("error", "Keine Leserechte am Broker")

    steps.run("missing right to read with the plugin of Mosquitto is reported", refused)


def refusals(folder: Path, steps: Any) -> None:
    """Run every case; the reports of Earnie's connection go to ``folder``."""
    (folder / "runtime").mkdir(parents=True)
    os.environ["EARNIE_RUNTIME_PATH"] = str(folder / "runtime")
    _login_and_tls(folder, steps)
    _missing_rights_with_acl(folder, steps)
    _missing_right_with_plugin(folder, steps)
