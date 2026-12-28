"""Broker connection of the service against a local test broker: reading, refusals, outages."""
from __future__ import annotations

import builtins
import json
import socket
import ssl
import time

import pytest

from integrations import mqtt_link
from integrations.mqtt_link import LinkHandlers, MqttLink
from integrations.mqtt_setpoints import SetpointPublisher, load_setpoint_state, setpoints_path
from integrations.mqtt_state import StateBoard, StatePublisher
from integrations.mqtt_status import LinkReport, load_mqtt_status
from settings import json_io
from settings.json_io import write_json_atomic
from settings.mqtt_settings import MqttSettings
from tests.mqtt_test_broker import TestBroker

SOC = "ess.house.sens_ess_soc"
ACTIVATED = {SOC, "heartbeat_smarthome", "grid.meter.sens_grid_power_active"}


def _until(condition, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)


class Install:
    """One Earnie on the broker with the values it accepted."""

    def __init__(self, port: int, instance: str = "aaaa", **settings) -> None:
        self.values: list[tuple[str, str, float | None]] = []
        self.requests = 0
        self.settings = MqttSettings(host="127.0.0.1", port=port, **settings)
        self.report = LinkReport(self.settings)
        self.link = MqttLink(
            self.settings,
            instance,
            "2.9.0",
            LinkHandlers(
                is_activated=ACTIVATED.__contains__,
                record=lambda *row: self.values.append(row),
                request_optimize=self._request,
            ),
            self.report,
            SetpointPublisher({}),
            StatePublisher(StateBoard()),
        )

    def _request(self) -> None:
        self.requests += 1

    @property
    def state(self) -> tuple[str, str]:
        return self.report._head["state"], self.report._head["reason"]

    def found(self, kind: str) -> dict[str, str]:
        return self.report._lists[kind]


@pytest.fixture
def broker():
    server = TestBroker().start()
    yield server
    server.stop()


@pytest.fixture
def install(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setattr(mqtt_link, "RETRY_MIN_S", 0.05)
    monkeypatch.setattr(mqtt_link, "RETRY_MAX_S", 0.2)
    monkeypatch.setattr(mqtt_link, "RETAINED_WAIT_S", 0.3)
    monkeypatch.setattr(mqtt_link, "POLL_S", 0.05)
    monkeypatch.setattr("integrations.mqtt_status.WRITE_INTERVAL_S", 0.0)
    running: list[Install] = []

    def start(*args, **kwargs) -> Install:
        created = Install(*args, **kwargs)
        running.append(created)
        created.link.start()
        return created

    yield start
    for item in running:
        item.link.stop()


def _connected(item: Install) -> None:
    _until(lambda: item.state[0] == "connected")


def test_reads_signals_in_both_topic_forms(broker, install):
    earnie = install(broker.port)
    _connected(earnie)
    broker.send(f"earnie/telemetry/{SOC}", "62.5")
    broker.send("earnie/telemetry/ess/house/sens_ess_soc", "63")
    _until(lambda: len(earnie.values) == 2)
    assert earnie.values == [(SOC, "62.5", 62.5), (SOC, "63", 63.0)]


def test_announces_itself_and_signs_off(broker, install):
    earnie = install(broker.port)
    _connected(earnie)
    _until(lambda: broker.retained.get("earnie/status") == b"online")
    info = json.loads(broker.retained["earnie/info"])
    assert info == {"instance": "aaaa", "version": "2.9.0", "contract": 1, "setpoints": True}
    earnie.link.stop()
    assert broker.retained["earnie/status"] == b"offline"
    assert set(broker.topics_from("earnie-aaaa")) == {"earnie/info", "earnie/status"}


def test_last_will_says_offline_when_the_connection_breaks(broker, install, monkeypatch):
    earnie = install(broker.port)
    _connected(earnie)
    _until(lambda: broker.retained.get("earnie/status") == b"online")
    monkeypatch.setattr(mqtt_link.MqttLink, "_connect_and_read", lambda self: self._stop.wait(5))
    broker.drop_client("earnie-aaaa")
    _until(lambda: broker.retained["earnie/status"] == b"offline")


def test_retained_values_are_ignored(broker, install, caplog):
    broker.retained[f"earnie/telemetry/{SOC}"] = b"20"
    broker.retained["earnie/cmd/request_optimize"] = b"1"
    earnie = install(broker.port)
    _until(lambda: set(earnie.found("retained_ignored")) == {SOC, "request_optimize"})
    broker.send(f"earnie/telemetry/{SOC}", "62.5", retain=True)
    _until(lambda: earnie.values)
    assert earnie.values == [(SOC, "62.5", 62.5)]
    assert earnie.requests == 0
    assert "retained" in caplog.text


def test_value_with_a_unit_is_stored_as_unreadable(broker, install, caplog):
    earnie = install(broker.port)
    _connected(earnie)
    topic = "earnie/telemetry/grid.meter.sens_grid_power_active"
    broker.send(topic, "3.2 kW")
    broker.send(topic, "3.3 kW")
    broker.send(topic, b"\xff\xfe")
    _until(lambda: len(earnie.values) == 3)
    assert [value for _id, _raw, value in earnie.values] == [None, None, None]
    assert sum("nicht lesbar" in record.message for record in caplog.records) == 1
    assert set(earnie.found("unreadable").values()) == {"„3.2 kW“"}
    broker.send(topic, "3200")
    _until(lambda: not earnie.found("unreadable"))


def test_unknown_topics_are_listed_and_never_stored(broker, install, caplog):
    earnie = install(broker.port)
    _connected(earnie)
    for _ in range(3):
        broker.send("earnie/telemetry/ess.garage.sens_ess_soc", "50")
        broker.send("earnie/telemetry/kitchen_lamp", "1")
    broker.send(f"earnie/telemetry/{SOC}", "62.5")
    _until(lambda: earnie.values)
    assert earnie.values == [(SOC, "62.5", 62.5)]
    assert list(earnie.found("not_activated")) == ["ess.garage.sens_ess_soc"]
    assert list(earnie.found("invalid_topics")) == ["earnie/telemetry/kitchen_lamp"]
    assert sum("nicht aktiviert" in record.message for record in caplog.records) == 1
    _until(lambda: load_mqtt_status().get("not_activated"))


def test_a_signal_leaves_the_not_activated_list_once_it_is_activated(broker, install, monkeypatch):
    name = "pv.roof.sens_pv_production_active"
    earnie = install(broker.port)
    _connected(earnie)
    broker.send(f"earnie/telemetry/{name}", "5")
    _until(lambda: name in earnie.found("not_activated"))
    activated = ACTIVATED | {name}
    monkeypatch.setattr(
        earnie.link,
        "_handlers",
        LinkHandlers(activated.__contains__, lambda *row: earnie.values.append(row), lambda: None),
    )
    broker.send(f"earnie/telemetry/{name}", "5")
    _until(lambda: earnie.values)
    assert earnie.found("not_activated") == {}


def test_a_link_stopped_while_it_checks_the_topic_does_not_connect(broker, install, monkeypatch):
    checked = []

    def stopped_meanwhile(link):
        checked.append(True)
        link._stop.set()

    monkeypatch.setattr(MqttLink, "_refuse_base_topic_in_use", stopped_meanwhile)
    earnie = install(broker.port)
    _until(lambda: earnie.state[0] == "stopped")
    assert checked and "earnie/status" not in broker.retained


def test_run_request_over_the_broker(broker, install):
    earnie = install(broker.port)
    _connected(earnie)
    broker.send("earnie/cmd/request_optimize", "0")
    broker.send("earnie/cmd/request_optimize", "1")
    _until(lambda: earnie.requests)
    assert earnie.requests == 1


def test_wrong_login_is_reported_in_plain_words(install):
    broker = TestBroker(login=("earnie", "right")).start()
    try:
        earnie = install(broker.port, username="earnie", password="wrong")
        _until(lambda: earnie.state[0] == "error")
        assert "Benutzer oder Passwort falsch" in earnie.state[1]
        time.sleep(0.3)
        assert "Benutzer oder Passwort falsch" in earnie.state[1], "a retry must not hide the reason"
        assert earnie.values == []
    finally:
        broker.stop()


def test_right_login_connects(install):
    broker = TestBroker(login=("earnie", "right")).start()
    try:
        _connected(install(broker.port, username="earnie", password="right"))
    finally:
        broker.stop()


def test_missing_read_rights_are_reported(install):
    broker = TestBroker(denied=("earnie/telemetry/#",)).start()
    try:
        earnie = install(broker.port)
        _until(lambda: earnie.state[0] == "error")
        assert "Keine Leserechte" in earnie.state[1]
    finally:
        broker.stop()


def test_broker_missing_at_start_then_there(install):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    earnie = install(port)
    _until(lambda: earnie.state[0] == "error")
    assert f"127.0.0.1:{port}" in earnie.state[1]
    broker = TestBroker().start(port)
    try:
        _connected(earnie)
    finally:
        broker.stop()


def test_broker_gone_is_reported_and_comes_back(broker, install):
    earnie = install(broker.port)
    _connected(earnie)
    broker.stop()
    _until(lambda: earnie.state[0] == "error")
    broker.start(broker.port)
    _connected(earnie)
    broker.send(f"earnie/telemetry/{SOC}", "61")
    _until(lambda: earnie.values)
    assert earnie.values == [(SOC, "61", 61.0)]


def test_second_install_on_the_same_base_topic_is_refused(broker, install):
    first = install(broker.port, "aaaa")
    _connected(first)
    _until(lambda: broker.retained.get("earnie/status") == b"online")
    second = install(broker.port, "bbbb")
    _until(lambda: second.state[0] == "in_use")
    assert "eigenes base_topic" in second.state[1]
    broker.send(f"earnie/telemetry/{SOC}", "60")
    _until(lambda: first.values)
    assert second.values == []
    assert broker.topics_from("earnie-bbbb") == []
    assert broker.retained["earnie/status"] == b"online"
    assert first.state[0] == "connected"


def test_second_install_with_its_own_base_topic_runs(broker, install):
    _connected(install(broker.port, "aaaa"))
    _connected(install(broker.port, "bbbb", base_topic="earnie/house2"))


def test_two_installs_starting_together_leave_one_online(broker, install, monkeypatch):
    monkeypatch.setattr(mqtt_link.MqttLink, "_refuse_base_topic_in_use", lambda self: None)
    first = install(broker.port, "aaaa")
    _connected(first)
    second = install(broker.port, "bbbb")
    _until(lambda: second.state[0] == "in_use")
    monkeypatch.undo()
    _until(lambda: json.loads(broker.retained["earnie/info"])["instance"] == "aaaa")
    assert first.state[0] == "connected"
    assert broker.retained["earnie/status"] == b"online"


def test_own_entry_from_before_a_crash_does_not_block(broker, install):
    broker.retained["earnie/info"] = json.dumps({"instance": "aaaa"}).encode()
    broker.retained["earnie/status"] = b"online"
    _connected(install(broker.port, "aaaa"))


def test_open_broker_gives_a_warning(broker, install, caplog):
    _connected(install(broker.port))
    assert "ohne Benutzer" in caplog.text
    assert load_mqtt_status()["login"] is False


@pytest.mark.parametrize(
    ("write", "read"),
    [
        (lambda: LinkReport(None).state("error", "x"), lambda: load_mqtt_status().get("reason")),
        (
            lambda: write_json_atomic(setpoints_path(), {"setpoints": {SOC: {"value": "x"}}}),
            lambda: load_setpoint_state()["setpoints"].get(SOC, {}).get("value"),
        ),
    ],
    ids=["status", "setpoints"],
)
def test_a_file_that_is_being_replaced_is_read_again(tmp_path, monkeypatch, write, read):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setattr(json_io, "READ_RETRY_SEC", 0.0, raising=False)
    write()
    refusals = [PermissionError(13, "in use")] * 3
    real_open = builtins.open

    def locked_open(file, *args, **kwargs):
        if refusals and str(file).startswith(str(tmp_path)):
            raise refusals.pop()
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", locked_open)
    assert read() == "x" and not refusals


def _certificate(folder, name: str):
    from datetime import datetime, timedelta, timezone
    from ipaddress import ip_address

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, True, True, False, False), True
        )
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = folder / f"{name}.crt", folder / f"{name}.key"
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(cert_file), str(key_file)


@pytest.fixture
def tls_broker(tmp_path):
    cert_file, key_file = _certificate(tmp_path, "broker")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    server = TestBroker(tls=context).start()
    yield server, cert_file
    server.stop()


def test_tls_with_the_ca_file_of_the_broker(tls_broker, install):
    broker, ca_file = tls_broker
    earnie = install(broker.port, tls=True, ca_file=ca_file)
    _connected(earnie)
    broker.send(f"earnie/telemetry/{SOC}", "62.5")
    _until(lambda: earnie.values)


def test_tls_refuses_a_broker_with_another_certificate(tls_broker, install, tmp_path):
    broker, _ca_file = tls_broker
    other_ca, _key = _certificate(tmp_path, "other")
    earnie = install(broker.port, tls=True, ca_file=other_ca)
    _until(lambda: earnie.state[0] == "error")
    assert "Zertifikat des Brokers nicht gültig" in earnie.state[1]
    assert broker.client_ids() == []


def test_unreadable_ca_file_is_named(broker, install, tmp_path):
    ca_file = tmp_path / "ca.crt"
    ca_file.write_text("no certificate", encoding="utf-8")
    earnie = install(broker.port, tls=True, ca_file=str(ca_file))
    _until(lambda: earnie.state[0] == "error")
    assert "ca.crt nicht lesbar" in earnie.state[1]


def test_tls_against_a_plain_port_says_so(broker, install):
    earnie = install(broker.port, tls=True)
    _until(lambda: earnie.state[0] == "error", timeout=30)
    assert earnie.state[1]
