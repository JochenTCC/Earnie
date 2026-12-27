"""Which ways in the service opens per backend, and that MQTT never sends setpoints."""
from __future__ import annotations

import socket
import urllib.error
import urllib.request

import pytest

import config
from integrations import ehal_live, ehal_request_http, ehal_transport, ehal_write_test
from integrations.ha_adapter import HaConfig, HaHttpError
from integrations.mqtt_adapter import SETPOINTS_NOT_SENT, MqttAdapter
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
    values = {"EHAL_BACKEND": "mqtt", "EHAL_MQTT": {"host": "broker", "port": 1883}, "SILENT_MODE": False}
    monkeypatch.setattr(
        config.CONFIG.__class__, "get",
        lambda self, name, default=None, cast=None: values.get(name, getattr(self, name, default)),
    )
    monkeypatch.setattr(config, "get_ehal_http_port", lambda: port)
    links: list[_Link] = []

    def new_link(settings):
        links.append(_Link(settings))
        return links[-1]

    monkeypatch.setattr(ehal_transport, "_new_link", new_link)
    monkeypatch.setattr(ehal_transport, "_config_error", "")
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


def test_mqtt_is_always_silent_and_the_schreibtest_says_why(plant):
    values, _links, _port = plant
    assert config.is_silent_mode() and config.is_read_only_backend()
    with pytest.raises(ehal_write_test.WriteTestSilentError, match="Backend MQTT"):
        ehal_write_test.assert_writes_allowed()
    values["EHAL_BACKEND"] = "ha"
    assert not config.is_silent_mode()


def test_mqtt_adapter_reports_unsent_setpoints_as_an_error(plant):
    adapter = MqttAdapter(
        HaConfig(base_url="", token="", adapter_id="mqtt-home", entities={"set_ess_mode": ""},
                 setpoint_qids={"set_ess_mode": "ess.house.set_ess_mode"})
    )
    error = adapter.write_mapped_fields({"set_ess_mode": 1.0})
    assert error is not None and SETPOINTS_NOT_SENT in error["message"]
    from integrations.ehal_write import load_published

    assert "ess.house.set_ess_mode" not in load_published()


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
