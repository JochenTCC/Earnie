"""What reaches the broker: units, repeats, and that no old setpoint is ever sent."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import config
from integrations import ehal_live, ehal_live_release, ehal_transport, ehal_write, mqtt_link, mqtt_setpoints
from integrations.ehal_live_release import RELEASE_FILENAME, SetpointRelease
from integrations.ehal_write import clear_published_for_tests, load_published, write_field
from integrations.mqtt_contract import format_setpoint
from integrations.mqtt_link import LinkHandlers, MqttLink
from integrations.mqtt_setpoints import SetpointPublisher, load_setpoint_state
from integrations.mqtt_state import StateBoard, StatePublisher
from integrations.mqtt_status import LinkReport, load_mqtt_status
from settings.mqtt_settings import MqttSettings
from tests.mqtt_test_broker import TestBroker

LIMIT = "ess.house.set_ess_charge_power_limit"
DISCHARGE = "ess.house.set_ess_discharge_power_limit"
POWER = "ess.house.set_ess_active_power"
MODE = "ess.house.set_ess_mode"
EV = "evcs.garage.set_evcs_max_current"
ENABLE = "heatpump.wp.set_enable"
SET = "earnie/set/"


def _until(condition, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)


class Service:
    """The service side of one install; ``restart`` is a new process with the same runtime folder."""

    def __init__(self, broker: TestBroker, release: SetpointRelease) -> None:
        self.broker, self.release = broker, release
        self.offset = 0.0
        self.link: MqttLink | None = None
        self.publisher: SetpointPublisher | None = None

    def start(self) -> None:
        found = {q: r["published_at"] for q, r in ehal_write.load_published_records().items()}
        self.publisher = SetpointPublisher(
            found,
            allowed=self.release.sends_to_broker,
            clock=lambda: time.monotonic() + self.offset,
        )
        settings = MqttSettings(host="127.0.0.1", port=self.broker.port)
        self.link = MqttLink(
            settings, "aaaa", "2.9.0",
            LinkHandlers(lambda _id: False, lambda *_row: None, lambda: None),
            LinkReport(settings), self.publisher, StatePublisher(StateBoard()),
        )
        self.link.start()
        _until(lambda: self.link.setpoint_error() is None)

    def stop(self) -> None:
        if self.link is not None:
            self.link.stop()

    def got(self) -> list[tuple[str, str]]:
        return [(qid, payload) for qid, payload, _retain in self.broker.received(SET)]

    def settled(self) -> None:
        _until(
            lambda: self.publisher.all_confirmed()
            and all(ehal_write.setpoint_delivered(qid) for qid in self.publisher.current())
        )


@pytest.fixture
def plant(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    for name, value in (("RETRY_MIN_S", 0.05), ("RETRY_MAX_S", 0.2), ("RETAINED_WAIT_S", 0.2),
                        ("POLL_S", 0.05), ("CONFIRM_POLL_S", 0.02)):
        monkeypatch.setattr(mqtt_link, name, value)
    monkeypatch.setattr(mqtt_setpoints, "ACK_WRITE_INTERVAL_S", 0.0)
    clear_published_for_tests()
    state = {"backend": "mqtt", "saved": None, "silent": False, "confirmed": True}
    real_get = config.get
    monkeypatch.setattr(
        config, "get",
        lambda key, *a, **kw: state["backend"] if key == "EHAL_BACKEND" else real_get(key, *a, **kw),
    )
    monkeypatch.setattr(
        "runtime_store.ehal_setup.saved_ehal_backend", lambda: state["saved"] or state["backend"]
    )
    monkeypatch.setattr(ehal_live_release, "silent_now", lambda: state["silent"])
    monkeypatch.setattr(
        ehal_live_release, "mqtt_unconfirmed",
        lambda: state["backend"] == "mqtt" and not state["confirmed"],
    )
    monkeypatch.setattr(ehal_live, "_startup_ess_limit_telemetry", lambda _params: None)

    def safe_limits(*_args, **_kw):
        write_field(DISCHARGE, 5000.0)
        return None, []

    monkeypatch.setattr(ehal_live, "write_ess_setpoints_from_control", safe_limits)
    yield state
    clear_published_for_tests()


@pytest.fixture
def broker():
    server = TestBroker().start()
    yield server
    server.stop()


@pytest.fixture
def service(plant, broker):
    running = Service(broker, SetpointRelease())
    yield running
    running.stop()


@pytest.mark.parametrize(
    ("value", "text"),
    [(5000.0, "5000"), (-2500.0, "-2500"), (0.0, "0"), (-0.0001, "0"), (12.4, "12.4"),
     (0.1 + 0.2, "0.3"), (1e7, "10000000"), (100.0, "100")],
)
def test_payload_is_a_plain_number(value, text):
    assert format_setpoint(value) == text


def test_setpoints_arrive_in_watts_with_sign_and_are_not_retained(service, broker):
    service.start()
    for qid, value in ((LIMIT, 5000.0), (POWER, -2500.0), (EV, 16.0), (ENABLE, 1.0)):
        write_field(qid, value)
    service.settled()
    assert sorted(service.got()) == sorted(
        [(LIMIT, "5000"), (POWER, "-2500"), (EV, "16"), (ENABLE, "1")]
    )
    assert not any(retain for _qid, _payload, retain in broker.received(SET))
    assert not any(topic.startswith(SET) for topic in broker.retained)


def test_a_change_is_sent_at_once_and_everything_every_30_s(service):
    service.start()
    write_field(LIMIT, 5000.0)
    write_field(EV, 16.0)
    service.settled()
    time.sleep(0.2)
    assert len(service.got()) == 2, "no repeat before 30 s"
    write_field(EV, 10.0)
    _until(lambda: service.got()[2:] == [(EV, "10")])
    service.offset = 31.0
    _until(lambda: len(service.got()) == 5)
    assert sorted(service.got()[3:]) == [(LIMIT, "5000"), (EV, "10")]


def test_a_restart_sends_nothing_from_before(service):
    service.start()
    write_field(POWER, -5000.0)
    write_field(ENABLE, 1.0)
    service.settled()
    service.stop()
    before = len(service.got())
    service.start()
    write_field(POWER, 0.0)
    service.settled()
    service.offset = 31.0
    _until(lambda: len(service.got()) >= before + 2)
    assert set(service.got()[before:]) == {(POWER, "0")}


def test_values_of_another_backend_never_reach_the_broker(plant, service):
    plant["backend"] = "loxone"
    write_field(LIMIT, 5.0)
    plant["backend"] = "mqtt"
    assert load_published() == {}
    service.start()
    write_field(EV, 16.0)
    service.settled()
    assert service.got() == [(EV, "16")]


@pytest.mark.parametrize(("old", "new"), [("mqtt", "loxone"), ("ha", "loxone"), ("loxone", "ha")])
def test_every_backend_change_drops_the_old_setpoints(plant, tmp_path, old, new):
    plant["backend"] = old
    write_field(LIMIT, 5000.0)
    plant["backend"] = new
    assert load_published() == {}
    ehal_write.drop_setpoints_of_other_backends()
    assert LIMIT not in json.loads((tmp_path / ehal_write.PUBLISH_FILENAME).read_text(encoding="utf-8"))
    plant["backend"] = old
    assert load_published() == {}


@pytest.mark.parametrize("backend", ["loxone", "ha"])
def test_a_ledger_of_an_older_version_stays_valid_except_for_mqtt(plant, tmp_path, backend):
    row = {LIMIT: {"value": 5.0, "published_at": "2026-12-27T10:00:00+00:00"}}
    (tmp_path / ehal_write.PUBLISH_FILENAME).write_text(json.dumps(row), encoding="utf-8")
    assert load_published() == {}
    plant["backend"] = backend
    assert load_published() == {LIMIT: 5.0}


def test_after_an_outage_only_the_current_value_is_sent(service, broker):
    service.start()
    write_field(POWER, -5000.0)
    service.settled()
    before = len(service.got())
    port = broker.port
    broker.stop()
    _until(lambda: service.link.setpoint_error() is not None)
    write_field(POWER, -4000.0)
    write_field(POWER, 0.0)
    broker.start(port)
    service.settled()
    assert service.got()[before:] == [(POWER, "0")]


def test_an_unconfirmed_setpoint_drops_the_connection_and_is_not_sent_later(service, broker, monkeypatch):
    monkeypatch.setattr(mqtt_setpoints, "CONFIRM_TIMEOUT_S", 0.3)
    service.start()
    errors: list[str] = []
    real_abort = mqtt_link._Session.abort

    def abort_and_leave_the_broker(session):
        real_abort(session)
        errors.append(service.link.setpoint_error())
        broker.stop()

    monkeypatch.setattr(mqtt_link._Session, "abort", abort_and_leave_the_broker)
    port = broker.port
    broker.confirms = False
    write_field(POWER, -5000.0)
    _until(lambda: errors)
    assert service.got() == [(POWER, "-5000")]
    assert "bestätigt Sollwerte nicht" in errors[0], "the reason is known as soon as the link is down"
    assert not ehal_write.setpoint_delivered(POWER)
    _until(lambda: broker._listener is None and not broker.client_ids())
    write_field(POWER, 0.0)
    broker.confirms = True
    broker.start(port)
    service.settled()
    assert set(service.got()[1:]) == {(POWER, "0")}
    assert ehal_write.setpoint_delivered(POWER)


def test_a_setpoint_not_renewed_for_20_minutes_is_no_longer_sent(service):
    service.start()
    write_field(EV, 16.0)
    write_field(LIMIT, 5000.0)
    service.settled()
    service.offset = 19 * 60.0
    _until(lambda: len(service.got()) == 4)
    write_field(LIMIT, 4000.0)
    _until(lambda: len(service.got()) == 5)
    service.offset = 21 * 60.0
    _until(lambda: len(service.got()) == 6)
    assert service.got()[4:] == [(LIMIT, "4000"), (LIMIT, "4000")]


def test_silent_mode_sends_the_safe_values_until_confirmed_and_then_nothing(plant, service, tmp_path):
    service.start()
    for qid, value in ((MODE, 1.0), (POWER, -5000.0), (DISCHARGE, 0.0)):
        write_field(qid, value)
    service.settled()
    before = len(service.got())
    plant["silent"] = True
    service.offset = 31.0
    time.sleep(0.2)
    assert len(service.got()) == before, "no forced value is repeated in Silent mode"
    service.release.tick()
    service.settled()
    assert sorted(service.got()[before:]) == [(POWER, "0"), (DISCHARGE, "5000"), (MODE, "0")]
    marker = tmp_path / RELEASE_FILENAME
    doc = json.loads(marker.read_text(encoding="utf-8"))
    assert doc["delivered"] is False
    now = datetime.now(timezone.utc)
    ehal_live_release._utc_now, real = (lambda: now + timedelta(seconds=61)), ehal_live_release._utc_now
    try:
        _until(lambda: ehal_live_release._load_marker().get("delivered"))
    finally:
        ehal_live_release._utc_now = real
    done = len(service.got())
    service.offset = 120.0
    time.sleep(0.2)
    assert len(service.got()) == done


def test_silent_from_the_start_sends_nothing(plant, service):
    write_field(POWER, -5000.0)
    plant["silent"] = True
    service.start()
    time.sleep(0.2)
    assert service.got() == []


def test_no_cycle_for_20_minutes_releases_the_battery(plant, service):
    clock = {"now": 0.0}
    service.release = SetpointRelease(clock=lambda: clock["now"])
    service.start()
    with service.release.dispatching():
        write_field(POWER, -5000.0)
        write_field(MODE, 2.0)
    service.settled()
    before = len(service.got())
    clock["now"] = 20 * 60.0 + 1
    service.release.tick()
    service.settled()
    assert {(POWER, "0"), (MODE, "0")} <= set(service.got()[before:])


def test_the_end_of_the_service_releases_then_signs_off(service, broker, monkeypatch):
    service.start()
    write_field(POWER, -5000.0)
    write_field(MODE, 2.0)
    service.settled()
    before = len(service.got())
    monkeypatch.setattr(ehal_transport, "_link", service.link)
    monkeypatch.setattr(ehal_transport, "_shut_down", False)
    monkeypatch.setattr(ehal_live_release, "RELEASE", service.release)
    ehal_transport.shut_down_ehal_transport()
    assert {(POWER, "0"), (MODE, "0")} <= set(service.got()[before:])
    assert broker.published[-1][:2] == ("earnie/status", b"offline")
    ehal_transport.sync_ehal_transport()
    assert ehal_transport._link is None, "the service does not connect again while it ends"


def test_a_stop_during_the_connect_sends_no_setpoint(service, broker, monkeypatch):
    real_open = mqtt_link._Session.open

    def open_then_stop(self, topics, on_message, **kwargs):
        real_open(self, topics, on_message, **kwargs)
        if kwargs.get("optional"):
            service.link._stop.set()

    monkeypatch.setattr(mqtt_link._Session, "open", open_then_stop)
    monkeypatch.setattr(MqttLink, "setpoint_error", lambda self: None)
    service.start()
    write_field(POWER, -5000.0)
    service.link._thread.join(10)
    assert service.got() == []
    assert b"online" not in [payload for _t, payload, _r, _s in broker.published]


def test_heartbeat_is_the_unix_time_and_stops_with_the_connection(service, broker):
    service.start()
    service.link.send_heartbeat()
    _until(lambda: broker.received("earnie/heartbeat"))
    _topic, payload, retain = broker.received("earnie/heartbeat")[0]
    assert abs(int(payload) - time.time()) < 5 and retain is False
    service.stop()
    service.link.send_heartbeat()
    assert len(broker.received("earnie/heartbeat")) == 1


def test_acknowledgement_is_stored_and_changes_no_setpoint(service, broker):
    service.start()
    write_field(LIMIT, 5000.0)
    service.settled()
    broker.send(f"earnie/ack/{LIMIT}", "4980", retain=True)
    broker.send("earnie/ack/ess.other.set_ess_mode", "1")
    broker.send("earnie/ack/ess/house/set_ess_charge_power_limit", "4900")
    _until(lambda: load_setpoint_state()["acks"])
    assert {q: a["value"] for q, a in load_setpoint_state()["acks"].items()} == {LIMIT: 4900.0}
    assert load_published() == {LIMIT: 5000.0}
    assert "ack/ess.other.set_ess_mode" in service.link._report._lists["not_activated"]


def test_missing_read_right_for_acks_does_not_stop_the_connection(plant, caplog):
    server = TestBroker(denied=("earnie/ack/#",)).start()
    running = Service(server, SetpointRelease())
    try:
        running.start()
        write_field(EV, 16.0)
        running.settled()
        assert running.got() == [(EV, "16")]
        assert "Leserechte für earnie/ack/#" in caplog.text
    finally:
        running.stop()
        server.stop()


def test_a_removed_battery_is_dropped_after_the_broker_confirmed_the_release(plant, service, monkeypatch):
    monkeypatch.setattr("optimizer.powerstation_writes._physical_powerstation_ids", lambda: [])
    monkeypatch.setattr(ehal_live_release, "_batteries_by_id", lambda: {})
    service.start()
    write_field("ess.gone.set_ess_mode", 1.0)
    service.settled()
    mark = datetime.now(timezone.utc).isoformat()
    ehal_live_release.release_not_renewed(mark)
    assert load_published() == {"ess.gone.set_ess_mode": 0.0}
    service.settled()
    ehal_live_release.release_not_renewed(datetime.now(timezone.utc).isoformat())
    assert load_published() == {}
    assert service.got() == [("ess.gone.set_ess_mode", "1"), ("ess.gone.set_ess_mode", "0")]


def test_after_a_change_to_another_backend_nothing_reaches_the_broker(plant, service, broker, monkeypatch):
    service.start()
    monkeypatch.setattr(ehal_transport, "_link", service.link)
    monkeypatch.setattr(ehal_transport, "_publisher", service.publisher)
    write_field(DISCHARGE, 5000.0)
    service.settled()
    ehal_transport.send_mqtt_heartbeat()
    _until(lambda: len(broker.received("earnie/heartbeat")) == 1)
    plant["backend"] = "loxone"
    write_field(DISCHARGE, 5.0)
    write_field(POWER, -2.5)
    service.offset = 31.0
    ehal_transport.send_mqtt_heartbeat()
    time.sleep(0.5)
    assert service.got() == [(DISCHARGE, "5000")]
    assert len(broker.received("earnie/heartbeat")) == 1
    monkeypatch.setattr(ehal_transport, "_shut_down", False)
    ehal_transport.shut_down_ehal_transport()
    assert load_published() == {DISCHARGE: 5.0, POWER: -2.5}, "Loxone keeps its values on a stop"


def test_the_20_minutes_count_during_an_outage(plant, service, monkeypatch):
    service.start()
    monkeypatch.setattr(ehal_transport, "_publisher", service.publisher)
    port = service.broker.port
    service.broker.stop()
    _until(lambda: service.link.setpoint_error() is not None)
    write_field(EV, 16.0)
    ehal_transport.send_mqtt_heartbeat()
    service.offset = 19 * 60.0
    write_field(LIMIT, 5000.0)
    ehal_transport.send_mqtt_heartbeat()
    service.offset = 21 * 60.0
    service.broker.start(port)
    service.settled()
    assert service.got() == [(LIMIT, "5000")], "a value of the last 20 minutes is still sent"


def test_unconfirmed_mqtt_sends_nothing_and_releases_nothing(plant, service, monkeypatch, tmp_path):
    service.start()
    write_field(POWER, -5000.0)
    write_field(EV, 16.0)
    service.settled()
    before = service.got()
    _until(lambda: load_mqtt_status().get("sending") is True)
    plant.update(confirmed=False, silent=True)
    service.offset = 31.0
    _until(lambda: load_mqtt_status().get("sending") is False)
    service.release.tick()
    assert service.release.release_before_stop() is False
    plant["silent"] = False
    time.sleep(0.3)
    assert service.got() == before
    assert not (tmp_path / RELEASE_FILENAME).exists()


def test_after_another_backend_was_saved_nothing_is_sent_before_the_service_loads_it(
    plant, service, broker, monkeypatch
):
    monkeypatch.setattr(
        ehal_live_release, "mqtt_unconfirmed", lambda: plant["saved"] not in (None, "mqtt")
    )
    service.start()
    monkeypatch.setattr(ehal_transport, "_link", service.link)
    write_field(POWER, -5000.0)
    service.settled()
    plant["saved"] = "ha"
    time.sleep(0.2)
    before = len(broker.received("earnie/"))
    service.offset = 31.0
    ehal_transport.send_mqtt_heartbeat()
    time.sleep(0.4)
    assert len(broker.received("earnie/")) == before


def test_a_setpoint_from_before_the_start_stays_out_when_the_file_is_locked_for_a_moment(plant, monkeypatch):
    import builtins

    _transport(monkeypatch)
    write_field(POWER, -5000.0)
    monkeypatch.setattr(ehal_write, "_published", {})
    monkeypatch.setattr(ehal_write, "_disk_mtime_ns", None)
    real_open, refused = builtins.open, []

    def locked(path, *args, **kwargs):
        if str(path).endswith(ehal_write.PUBLISH_FILENAME) and len(refused) < 2:
            refused.append(path)
            raise PermissionError(13, "locked")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", locked)
    ehal_transport.sync_ehal_transport()
    assert len(refused) == 2 and POWER in ehal_transport._ledger_at_start


def test_no_link_and_no_snapshot_while_the_ledger_of_before_cannot_be_read(plant, monkeypatch):
    _transport(monkeypatch)
    opened = []
    monkeypatch.setattr(ehal_transport, "_sync_link", lambda: opened.append(1))
    write_field(POWER, -5000.0)
    monkeypatch.setattr(ehal_write, "_published", {})
    monkeypatch.setattr(ehal_write, "_disk_mtime_ns", None)
    monkeypatch.setattr(ehal_write, "READ_RETRY_S", 0.0)
    with monkeypatch.context() as locked:
        locked.setattr("runtime_store.main_daemon.status", lambda: SimpleNamespace(state="running", pid=1))
        LinkReport(None).state("connected")
        locked.setattr(ehal_write, "_read_ledger_file", lambda _path: None)
        ehal_transport.sync_ehal_transport()
        assert opened == [] and ehal_transport._ledger_at_start is None
        assert not ehal_transport.broker_connected()
        assert "ehal_published.json ist gesperrt" in ehal_transport.setpoint_link_error()
    ehal_transport.sync_ehal_transport()
    assert opened == [1] and POWER in ehal_transport._ledger_at_start
    assert ehal_transport._publisher.current() == {}


@pytest.mark.parametrize("content", ["", '{"ess.house.set_ess', "[]"])
def test_a_corrupt_ledger_is_replaced_also_when_nothing_is_written(plant, tmp_path, monkeypatch, content):
    _transport(monkeypatch)
    opened = []
    monkeypatch.setattr(ehal_transport, "_sync_link", lambda: opened.append(1))
    monkeypatch.setattr(ehal_write, "READ_RETRY_S", 0.0)
    plant["silent"] = True
    path = tmp_path / ehal_write.PUBLISH_FILENAME
    path.write_text(content, encoding="utf-8")
    ehal_transport.sync_ehal_transport()
    assert opened == [1] and ehal_transport._ledger_at_start == {}
    assert isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
    write_field(LIMIT, 100.0)
    assert set(ehal_transport._publisher.current()) == {LIMIT}


def test_an_unreadable_configuration_drops_no_setpoint(plant, monkeypatch):
    write_field(LIMIT, 4200.0)
    plant["backend"] = "ha"
    monkeypatch.setattr("runtime_store.ehal_setup.saved_ehal_backend", lambda: None)
    ehal_write.drop_setpoints_of_other_backends()
    plant["backend"] = "mqtt"
    assert load_published() == {LIMIT: 4200.0}


def _transport(monkeypatch):
    for name, value in (("_publisher", None), ("_ledger_at_start", None), ("_link", None),
                        ("_shut_down", False)):
        monkeypatch.setattr(ehal_transport, name, value)
    monkeypatch.setattr(ehal_transport, "_sync_link", lambda: None)
    monkeypatch.setattr("integrations.ehal_request_http.start_ehal_request_http", lambda *_a, **_k: None)


def test_values_from_before_a_withdrawn_confirmation_are_dropped(plant, monkeypatch):
    _transport(monkeypatch)
    write_field(EV, 16.0)
    ehal_transport.sync_ehal_transport()
    assert load_published() == {EV: 16.0}
    plant["confirmed"] = False
    ehal_transport.sync_ehal_transport()
    plant["confirmed"] = True
    assert load_published() == {}


@pytest.mark.parametrize(("stale", "saved"), [("ha", "mqtt"), ("mqtt", "loxone")])
def test_a_service_with_the_old_backend_keeps_the_write_test_of_the_new_one(plant, monkeypatch, stale, saved):
    _transport(monkeypatch)
    plant["backend"] = saved
    write_field(LIMIT, 4200.0)
    plant.update(backend=stale, saved=saved)
    ehal_transport.sync_ehal_transport()
    write_field(EV, 16.0)
    plant["backend"] = saved
    assert load_published() == {LIMIT: 4200.0}


@pytest.mark.parametrize(("first", "second", "unit_value"), [("ha", "loxone", 5000.0), ("loxone", "ha", 5.0)])
def test_unmarked_setpoints_belong_to_the_backend_of_the_first_start(
    plant, tmp_path, monkeypatch, first, second, unit_value
):
    _transport(monkeypatch)
    row = {LIMIT: {"value": unit_value, "published_at": "2026-12-27T10:00:00+00:00"}}
    (tmp_path / ehal_write.PUBLISH_FILENAME).write_text(json.dumps(row), encoding="utf-8")
    plant["backend"] = first
    ehal_transport.sync_ehal_transport()
    assert load_published() == {LIMIT: unit_value}, "an update keeps the setpoints"
    plant["backend"] = second
    assert load_published() == {}


def test_unmarked_setpoints_are_dropped_when_the_first_start_is_with_mqtt(plant, tmp_path, monkeypatch):
    _transport(monkeypatch)
    row = {LIMIT: {"value": 5.0, "published_at": "2026-12-27T10:00:00+00:00"}}
    (tmp_path / ehal_write.PUBLISH_FILENAME).write_text(json.dumps(row), encoding="utf-8")
    ehal_transport.sync_ehal_transport()
    plant["backend"] = "loxone"
    assert load_published() == {}


class OtherProcess:
    """The memory of a second process (the UI) on the same ledger file."""

    NAMES = ("_published", "_disk_mtime_ns", "_generation", "_loaded")

    def __init__(self) -> None:
        self.memory = {"_published": {}, "_disk_mtime_ns": None, "_generation": 0, "_loaded": False}

    def run(self, action):
        ours = {name: getattr(ehal_write, name) for name in self.NAMES}
        for name, value in self.memory.items():
            setattr(ehal_write, name, value)
        try:
            return action()
        finally:
            self.memory = {name: getattr(ehal_write, name) for name in self.NAMES}
            for name, value in ours.items():
                setattr(ehal_write, name, value)


def test_another_process_does_not_bring_dropped_setpoints_back(plant):
    ui = OtherProcess()
    write_field(POWER, -5000.0)
    assert ui.run(load_published) == {POWER: -5000.0}
    plant["backend"] = "ha"
    ehal_write.drop_setpoints_of_other_backends()
    plant["backend"] = "mqtt"
    ui.run(lambda: write_field(EV, 6.0))
    assert load_published() == {EV: 6.0}
    assert ui.run(load_published) == {EV: 6.0}
    ehal_write.remove_published(EV)
    ui.run(lambda: write_field(LIMIT, 100.0))
    assert load_published() == {LIMIT: 100.0}


def test_two_processes_still_see_each_others_setpoints(plant):
    ui = OtherProcess()
    write_field(POWER, -5000.0)
    ui.run(lambda: write_field(EV, 6.0))
    write_field(LIMIT, 100.0)
    expected = {POWER: -5000.0, EV: 6.0, LIMIT: 100.0}
    assert load_published() == expected and ui.run(load_published) == expected


def test_silent_mode_just_before_the_end_still_releases(plant, service, broker, monkeypatch):
    service.start()
    write_field(POWER, -5000.0)
    write_field(MODE, 2.0)
    service.settled()
    before = len(service.got())
    monkeypatch.setattr(ehal_transport, "_link", service.link)
    monkeypatch.setattr(ehal_transport, "_shut_down", False)
    monkeypatch.setattr(ehal_live_release, "RELEASE", service.release)
    plant["silent"] = True
    ehal_transport.shut_down_ehal_transport()
    assert {(POWER, "0"), (MODE, "0"), (DISCHARGE, "5000")} <= set(service.got()[before:])
    assert broker.published[-1][:2] == ("earnie/status", b"offline")
