"""Which ways in the service opens per backend, and when setpoints may go to the broker."""
from __future__ import annotations

import socket
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

import config
from integrations import ehal_live, ehal_request_http, ehal_transport, ehal_write_test
from integrations.ha_adapter import HaConfig, HaHttpError
from integrations.mqtt_adapter import MqttAdapter
from integrations.mqtt_status import load_mqtt_status
from runtime_store import optimize_request
from runtime_store.ehal_push_inbox import memory_snapshot, reset_memory_for_tests


class _Link:
    def __init__(self, settings) -> None:
        self.settings, self.running = settings, False

    def start(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False


@pytest.fixture
def plant(monkeypatch, tmp_path):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(tmp_path / ".env"))
    for name in ("EARNIE_PUSH_TOKEN", "EARNIE_PILOT_PUSH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = tmp_path / "local_settings.json"
    monkeypatch.setattr(config, "LOCAL_SETTINGS_JSON_PATH", str(settings))
    values = {"EHAL_BACKEND": "mqtt", "EHAL_MQTT": {"host": "broker", "port": 1883}, "SILENT_MODE": False}
    monkeypatch.setattr(
        config.CONFIG.__class__, "get",
        lambda self, name, default=None, cast=None: values.get(name, getattr(self, name, default)),
    )
    monkeypatch.setattr(config, "get_ehal_http_port", lambda: port)
    monkeypatch.setattr(
        "runtime_store.ehal_setup.saved_ehal_backend", lambda: values.get("saved", values["EHAL_BACKEND"])
    )
    links: list[_Link] = []

    def new_link(settings):
        links.append(_Link(settings))
        return links[-1]

    monkeypatch.setattr(ehal_transport, "_new_link", new_link)
    monkeypatch.setattr(ehal_transport, "_config_error", "")
    monkeypatch.setattr(ehal_transport, "_publisher", None)
    monkeypatch.setattr(ehal_transport, "_state_publisher", None)
    monkeypatch.setattr(ehal_transport, "_price_publisher", None)
    monkeypatch.setattr(
        "runtime_store.ehal_setup.mqtt_switched_off", lambda key: values.get(f"{key}_off", False)
    )
    monkeypatch.setattr(ehal_transport, "_ledger_at_start", None)
    monkeypatch.setattr(
        "runtime_store.main_daemon.status", lambda: SimpleNamespace(state="stopped", pid=None)
    )
    reset_memory_for_tests()
    ehal_request_http.stop_ehal_request_http()
    ehal_request_http.clear_optimize_request()
    ehal_request_http.clear_cockpit_change()
    yield values, links, port
    ehal_transport.stop_ehal_transport()
    ehal_request_http.stop_ehal_request_http()
    ehal_request_http.clear_optimize_request()
    ehal_request_http.clear_cockpit_change()
    reset_memory_for_tests()


def _get(port: int, path: str) -> int:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_mqtt_opens_the_link_and_a_listener_for_run_requests_only(plant):
    _values, links, port = plant
    ehal_transport.sync_ehal_transport()
    assert [link.running for link in links] == [True]
    assert ehal_request_http._server.server_address[0] == "127.0.0.1"
    assert _get(port, "/ehal/telemetry/heartbeat_smarthome/1") == 409
    assert _get(port, "/t/some-token/ehal/telemetry/heartbeat_smarthome/1") == 409
    assert _get(port, "/ehal/status.json") == 409
    assert memory_snapshot() == {}
    optimize_request.request_optimize()
    assert ehal_request_http.consume_optimize_request()
    optimize_request._post(ehal_request_http.COCKPIT_CHANGED_PATH, None)
    assert ehal_request_http._cockpit_changed_at is not None


def test_a_backend_change_closes_the_other_way(plant):
    values, links, port = plant
    ehal_transport.sync_ehal_transport()
    values["EHAL_BACKEND"] = "ha"
    ehal_transport.sync_ehal_transport()
    assert links[0].running is False
    assert _get(port, "/ehal/telemetry/heartbeat_smarthome/1") == 204
    values["EHAL_BACKEND"] = "mqtt"
    ehal_transport.sync_ehal_transport()
    assert links[1].running and _get(port, "/ehal/telemetry/heartbeat_smarthome/1") == 409


def test_changed_settings_or_login_reconnect_and_unchanged_ones_do_not(plant):
    from runtime_store.dotenv_io import write_mqtt_dotenv

    values, links, _port = plant
    ehal_transport.sync_ehal_transport()
    ehal_transport.sync_ehal_transport()
    assert len(links) == 1
    write_mqtt_dotenv("earnie", "secret")
    ehal_transport.sync_ehal_transport()
    values["EHAL_MQTT"] = {"host": "other", "port": 1883}
    ehal_transport.sync_ehal_transport()
    assert [(link.settings.host, link.settings.username, link.running) for link in links] == [
        ("broker", "", False), ("broker", "earnie", False), ("other", "earnie", True),
    ]


def test_wrong_settings_are_reported_and_open_no_connection(plant):
    values, links, _port = plant
    values["EHAL_MQTT"] = {"host": "broker"}
    ehal_transport.sync_ehal_transport()
    assert links == []
    status = load_mqtt_status()
    assert status["state"] == "config_error" and "ehal.mqtt.port" in status["reason"]


def test_shadow_mode_opens_no_connection(plant, monkeypatch):
    _values, links, _port = plant
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: True)
    ehal_transport.sync_ehal_transport()
    assert links == [] and ehal_request_http._server is None


@pytest.mark.parametrize("backend", ["loxone", "ha", "mqtt"])
def test_shadow_mode_reports_the_closed_listener_once(plant, monkeypatch, caplog, backend):
    plant[0]["EHAL_BACKEND"] = backend
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: True)
    monkeypatch.setattr(ehal_request_http, "_shadow_reported", False, raising=False)
    with caplog.at_level("INFO", logger=ehal_request_http.__name__):
        for _ in range(3):
            ehal_transport.sync_ehal_transport()
    assert sum("listener not started" in record.message for record in caplog.records) == 1


def test_instance_id_is_created_once(plant):
    first = ehal_transport.instance_id()
    assert len(first) == 16 and ehal_transport.instance_id() == first


def test_mqtt_is_silent_until_confirmed_and_the_schreibtest_says_why(plant):
    values, _links, _port = plant
    assert config.is_silent_mode() and config.awaits_mqtt_confirmation()
    with pytest.raises(ehal_write_test.WriteTestSilentError, match="Backend MQTT"):
        ehal_write_test.assert_writes_allowed()
    values["MQTT_SETPOINTS_CONFIRMED"] = True
    assert not config.is_silent_mode()
    ehal_write_test.assert_writes_allowed()
    values["SILENT_MODE"] = True
    assert config.is_silent_mode()
    values.update(EHAL_BACKEND="ha", SILENT_MODE=False, MQTT_SETPOINTS_CONFIRMED=False)
    assert not config.is_silent_mode()


@pytest.mark.parametrize("key", ["set_ess_mode", "ess.house.set_ess_mode"])
def test_mqtt_adapter_reports_undelivered_setpoints_as_an_error(plant, key):
    adapter = MqttAdapter(
        HaConfig(base_url="", token="", adapter_id="mqtt-home", entities={key: ""},
                 setpoint_qids={key: "ess.house.set_ess_mode"})
    )
    error = adapter.write_mapped_fields({key: 1.0})
    assert error is not None and error["failed_fields"] == [key]
    assert "Optimierer-Dienst läuft nicht" in error["message"]


def test_status_json_is_not_built_for_mqtt(plant):
    from integrations.loxone_status_json import build_loxone_status_payload

    with pytest.raises(ehal_live.UnknownBackendError):
        build_loxone_status_payload(now_ts=1.0)


def test_implausible_battery_power_is_refused(plant, monkeypatch):
    field = "ess.house.sens_ess_power"
    adapter = MqttAdapter(
        HaConfig(base_url="", token="", adapter_id="mqtt-home", entities={field: ""},
                 push_read_qids={field: field}, live_battery_id="house")
    )
    monkeypatch.setattr("integrations.ha_push_read.read_push_ehal_value", lambda *a, **k: 2_500_000.0)
    battery = {"id": "house", "battery_max_charge_power_kw": 5, "battery_max_discharge_power_kw": 5}
    with pytest.raises(HaHttpError, match="Implausible value"):
        adapter._read_ess_power_w_for_battery(battery, eligible_count=1)


def test_every_activated_read_signal_of_the_signal_list_is_accepted(plant, monkeypatch):
    import json
    from pathlib import Path

    from ehal import loxone_push_source
    from ehal.signal_list import build_signal_rows

    fixtures = Path(__file__).parent / "fixtures" / "backtesting"
    house, components = (
        json.loads((fixtures / name).read_text(encoding="utf-8"))
        for name in ("house_profiles.json", "components.json")
    )
    index = loxone_push_source.build_ehal_index(house, components)
    monkeypatch.setattr(loxone_push_source, "get_ehal_index", lambda: index)
    rows = build_signal_rows(house, components, inbox={}, published={}, fetched_at=None, backend="mqtt")
    wanted = [
        row.ehal_id
        for row in rows
        if row.direction == "read" and row.is_activated and row.ehal_id != "request_optimize"
    ]
    assert len(wanted) >= 4
    assert [ehal_id for ehal_id in wanted if not ehal_transport._is_activated(ehal_id)] == []
    assert not ehal_transport._is_activated("ess.other.sens_ess_soc")


def _stored(tmp_path, **values) -> None:
    import json

    (tmp_path / "local_settings.json").write_text(json.dumps(values), encoding="utf-8")


def _is_stored(tmp_path) -> bool:
    return "mqtt_setpoints_confirmed" in (tmp_path / "local_settings.json").read_text(encoding="utf-8")


def test_a_fresh_confirmation_survives_a_service_that_still_has_the_old_backend(plant, tmp_path):
    values, _links, _port = plant
    _stored(tmp_path, mqtt_setpoints_confirmed=True)
    values.update(EHAL_BACKEND="ha", saved="mqtt")
    ehal_transport.sync_ehal_transport()
    assert _is_stored(tmp_path)
    values["saved"] = None
    ehal_transport.sync_ehal_transport()
    assert _is_stored(tmp_path), "an unreadable config.json is no backend change"


@pytest.mark.parametrize("loaded", ["mqtt", "ha"])
def test_every_saved_change_away_from_mqtt_ends_the_confirmation(plant, tmp_path, loaded):
    values, _links, _port = plant
    _stored(tmp_path, mqtt_setpoints_confirmed=True)
    values.update(EHAL_BACKEND=loaded, saved="ha")
    ehal_transport.sync_ehal_transport()
    assert not _is_stored(tmp_path)


def test_the_broker_gets_setpoints_only_with_a_loaded_and_stored_confirmation(plant, tmp_path):
    from integrations.ehal_live_release import RELEASE, mqtt_unconfirmed

    values, _links, _port = plant

    def sends() -> bool:
        return RELEASE.sends_to_broker(lambda: True)

    _stored(tmp_path, silent_mode=False)
    assert mqtt_unconfirmed() and not sends()
    values["MQTT_SETPOINTS_CONFIRMED"] = True
    assert not sends(), "withdrawn in the UI after the last cycle"
    _stored(tmp_path, silent_mode=False, mqtt_setpoints_confirmed=True)
    assert not mqtt_unconfirmed() and sends()
    values["saved"] = "ha"
    assert not sends(), "another backend is saved, the cycle has not loaded it yet"
    del values["saved"]
    values["MQTT_SETPOINTS_CONFIRMED"] = False
    assert not sends(), "the cycle has not loaded the confirmation yet"


@pytest.mark.parametrize(("text", "backend"), [
    ('{"ehal": {"backend": "mqtt"}}', "mqtt"), ('{"system": {}}', "loxone"), ("{", None),
    ('{"ehal": {"backend": "other"}}', None),
])
def test_the_saved_backend_is_read_from_disk(tmp_path, monkeypatch, text, backend):
    from runtime_store import ehal_setup

    path = tmp_path / "config.json"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(ehal_setup, "resolve_config_json_path", lambda: str(path))
    assert ehal_setup.saved_ehal_backend() == backend


@pytest.mark.parametrize(("daemon", "shadow", "kind"), [
    ("running", False, "published"), ("stopped", False, "never"), ("running", True, "never"),
])
def test_the_signal_list_shows_the_heartbeat_only_while_it_is_sent(plant, monkeypatch, daemon, shadow, kind):
    from ehal.push_signals import HEARTBEAT_WRITE_ID
    from ehal.signal_list import build_signal_rows
    from integrations.mqtt_status import STATE_CONNECTED, LinkReport
    from ui.ehal_signal_list import _with_broker_state

    LinkReport(None).state(STATE_CONNECTED)
    monkeypatch.setattr(
        "runtime_store.main_daemon.status", lambda: SimpleNamespace(state=daemon, pid=None)
    )
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: shadow)
    rows = build_signal_rows({}, {}, inbox={}, published={}, fetched_at=None, backend="mqtt")
    row = next(r for r in _with_broker_state(rows, {}, {}) if r.ehal_id == HEARTBEAT_WRITE_ID)
    assert row.match_kind == kind


def test_a_saved_change_away_from_mqtt_closes_the_link_before_the_service_loads_it(plant, tmp_path):
    values, links, _port = plant
    _stored(tmp_path)
    ehal_transport.sync_ehal_transport()
    values["saved"] = "loxone"
    ehal_transport.sync_ehal_transport()
    assert [link.running for link in links] == [False]


def test_the_write_test_is_no_success_while_the_service_does_not_send_yet(plant, monkeypatch):
    from integrations.mqtt_status import STATE_CONNECTED, LinkReport

    monkeypatch.setattr(
        "runtime_store.main_daemon.status", lambda: SimpleNamespace(state="running", pid=1)
    )
    report = LinkReport(None)
    report.state(STATE_CONNECTED)
    report.sending(False)
    assert "ab dem nächsten Durchlauf" in ehal_transport.setpoint_link_error()
    assert ehal_transport.broker_connected()
    report.sending(True)
    assert ehal_transport.setpoint_link_error() is None


def test_no_release_before_the_service_has_loaded_the_confirmation(plant, tmp_path, monkeypatch):
    from integrations import ehal_live_release
    from integrations.ehal_write import write_field

    _stored(tmp_path, silent_mode=False, mqtt_setpoints_confirmed=True)
    write_field("ess.house.set_ess_active_power", -500.0)
    released = []
    monkeypatch.setattr(ehal_live_release, "release_setpoints", released.append)
    ehal_live_release.SetpointRelease().tick()
    assert released == []


def test_a_service_without_a_link_ends_the_connected_state_of_a_killed_one(plant, monkeypatch):
    from integrations.mqtt_status import STATE_CONNECTED, LinkReport

    values, _links, _port = plant
    monkeypatch.setattr(
        "runtime_store.main_daemon.status", lambda: SimpleNamespace(state="running", pid=1)
    )
    values["EHAL_BACKEND"] = "loxone"
    ehal_transport.sync_ehal_transport()
    assert load_mqtt_status() == {}, "no file for a plant that never used MQTT"
    LinkReport(None).state(STATE_CONNECTED)
    assert ehal_transport.broker_connected()
    ehal_transport.sync_ehal_transport()
    assert not ehal_transport.broker_connected()
    assert ehal_transport.setpoint_link_error() is not None


def _start_with_fresh_inbox(monkeypatch, errors: list[str | None]) -> list[str | None]:
    from runtime_store.ehal_push_inbox import record_push
    from scripts import startup_checks

    seen: list[str | None] = []

    def error(_link) -> str | None:
        seen.append(errors.pop(0) if len(errors) > 1 else errors[0])
        return seen[-1]

    monkeypatch.setattr(_Link, "setpoint_error", error, raising=False)
    monkeypatch.setattr(ehal_transport, "BROKER_POLL_S", 0.0, raising=False)
    monkeypatch.setattr("runtime_store.ehal_push_inbox.hydrate_memory_from_disk", lambda: None)
    record_push("heartbeat_smarthome", "1")
    startup_checks.prepare_loxone_push_inbox_for_startup(
        start_http_fn=ehal_transport.sync_ehal_transport
    )
    return seen


def test_a_quick_restart_waits_for_the_broker_before_the_safe_setpoints(plant, monkeypatch):
    down = "Verbindung wird aufgebaut"
    assert _start_with_fresh_inbox(monkeypatch, [down, down, None]) == [down, down, None]


def test_the_start_goes_on_without_a_broker(plant, monkeypatch, caplog):
    monkeypatch.setattr(ehal_transport, "BROKER_WAIT_S", 0.05, raising=False)
    seen = _start_with_fresh_inbox(monkeypatch, ["Broker aus"])
    assert seen and set(seen) == {"Broker aus"}
    assert "Broker aus" in caplog.text


@pytest.mark.parametrize("backend", ["loxone", "ha"])
def test_other_backends_do_not_wait_for_a_broker(plant, monkeypatch, backend):
    plant[0]["EHAL_BACKEND"] = backend
    assert _start_with_fresh_inbox(monkeypatch, ["Broker aus"]) == []


@pytest.mark.parametrize(
    ("switch", "name"), [("publish_state", "_state_publisher"), ("publish_prices", "_price_publisher")]
)
def test_each_switch_works_alone_and_without_a_new_connection(plant, monkeypatch, switch, name):
    values, links, _port = plant
    other = {"_state_publisher": "_price_publisher", "_price_publisher": "_state_publisher"}[name]

    def enabled() -> bool:
        ehal_transport.sync_ehal_transport()
        assert getattr(ehal_transport, other)._enabled is False
        return getattr(ehal_transport, name)._enabled

    assert enabled() is False
    values["EHAL_MQTT"] = {**values["EHAL_MQTT"], switch: True}
    assert enabled() is True
    values[f"{switch}_off"] = True
    assert enabled() is False, "switched off in config.json, not loaded by the service yet"
    assert len(links) == 1 and links[0].running
    tries: list[int] = []
    monkeypatch.setattr(getattr(ehal_transport, name), "try_again", lambda: tries.append(1))
    ehal_transport.sync_ehal_transport()
    assert not tries, "the regular sync does not try a refusing broker again"
    values["EHAL_MQTT"] = {**values["EHAL_MQTT"], "base_topic": "earnie/house2"}
    ehal_transport.sync_ehal_transport()
    assert [link.running for link in links] == [False, True]
    assert tries
