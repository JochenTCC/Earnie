"""MQTT in the UI: the form persists, the pages show the connection and when setpoints are sent."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

import config
from integrations.ehal_write import PUBLISH_FILENAME
from integrations.mqtt_status import status_path
from runtime_store.persist_paths import runtime_path

_SCRIPTS = Path(__file__).parent / "scripts"
_TIMEOUT_S = 30
_VALUES = {
    "host": "192.168.1.20",
    "base_topic": "earnie/house2",
    "username": "earnie",
    "password": 'pa"ss #1',
}


@pytest.fixture(autouse=True)
def _no_login(monkeypatch):
    for name in ("EARNIE_MQTT_USER", "EARNIE_MQTT_PASSWORD"):
        monkeypatch.setenv(name, "")


@pytest.fixture
def running(monkeypatch):
    daemon = SimpleNamespace(state="running", pid=1, lock_path="")
    monkeypatch.setattr("ui.mqtt_connection.daemon_status", lambda: daemon)


def _run(script: str) -> AppTest:
    at = AppTest.from_file(str(_SCRIPTS / script)).run(timeout=_TIMEOUT_S)
    assert not at.exception
    return at


def _config_path() -> Path:
    return Path(os.environ["EARNIE_CONFIG_PATH"])


def _fill(at: AppTest, values: dict[str, str]) -> None:
    for name, value in values.items():
        at.text_input(key=f"t_mqtt_{name}").set_value(value)
    at.number_input(key="t_mqtt_port").set_value(1884)


def _submit(at: AppTest) -> AppTest:
    at.button(key="t_mqtt_submit").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    return at


def _use_mqtt() -> None:
    at = _run("run_form_mqtt.py")
    _fill(at, _VALUES)
    _submit(at)


def _texts(elements) -> str:
    return " | ".join(element.value for element in elements)


def test_t1_form_persists_address_and_login_and_survives_a_new_session():
    at = _run("run_form_mqtt.py")
    _fill(at, _VALUES)
    assert "MQTT gespeichert" in _texts(_submit(at).success)

    text = _config_path().read_text(encoding="utf-8")
    ehal = json.loads(text)["ehal"]
    assert ehal["backend"] == "mqtt" and ehal["adapter_id"] == "mqtt-home"
    assert ehal["mqtt"] == {
        "host": "192.168.1.20", "port": 1884, "tls": False, "base_topic": "earnie/house2",
    }
    assert "pa" not in json.dumps(ehal["mqtt"]) and "username" not in text
    fresh = _run("run_form_mqtt.py")
    for name, value in _VALUES.items():
        assert fresh.text_input(key=f"t_mqtt_{name}").value == value, name
    assert fresh.number_input(key="t_mqtt_port").value == 1884


@pytest.mark.parametrize(
    ("field", "value", "text"),
    [("host", "", "host fehlt"), ("base_topic", "a/#", "base_topic"), ("username", "", "USER fehlt")],
)
def test_t3_refused_input_shows_the_reason_and_changes_nothing(field, value, text):
    before = _config_path().read_bytes()
    at = _run("run_form_mqtt.py")
    _fill(at, {**_VALUES, field: value})
    assert text in _texts(_submit(at).error)
    assert _config_path().read_bytes() == before
    assert not Path(os.environ["EARNIE_DOTENV_PATH"]).exists()


def test_t4_changes_without_submit_are_not_persisted():
    before = _config_path().read_bytes()
    at = _run("run_form_mqtt.py")
    _fill(at, _VALUES)
    at.run(timeout=_TIMEOUT_S)
    assert _config_path().read_bytes() == before


def test_status_shows_error_reason_and_findings(running):
    _use_mqtt()
    report = {
        "state": "error", "reason": "Benutzer oder Passwort falsch", "since": "2026-12-27T12:00:00+00:00",
        "broker": "192.168.1.20:1884", "base_topic": "earnie/house2",
        "retained_ignored": {"ess.house.sens_ess_soc": "x"}, "not_activated": {"ess.b.sens_ess_soc": "x"},
        "invalid_topics": {"earnie/telemetry/lamp": "x"}, "unreadable": {"grid.meter.a": "b'3 kW'"},
    }
    Path(status_path()).write_text(json.dumps(report), encoding="utf-8")
    at = _run("run_form_mqtt.py")
    assert "Benutzer oder Passwort falsch" in _texts(at.error)
    assert "retain" in _texts(at.warning) and "3 kW" in _texts(at.warning)
    assert "ess.b.sens_ess_soc" in _texts(at.info) and "earnie/telemetry/lamp" in _texts(at.info)


def test_open_broker_shows_a_permanent_warning(running):
    at = _run("run_form_mqtt.py")
    _fill(at, {**_VALUES, "username": "", "password": ""})
    _submit(at)
    assert "ohne Anmeldung" in _texts(_run("run_form_mqtt.py").warning)


def _settings(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _stored_loud(path: Path) -> None:
    path.write_text(json.dumps({**_settings(path), "silent_mode": False}), encoding="utf-8")


def test_stored_loud_mode_does_not_control_over_mqtt_before_the_confirmation(fake_daemon, local_settings):
    _stored_loud(local_settings)
    _use_mqtt()
    assert config.is_silent_mode()
    at = _run("run_page_daemon.py")
    assert at.button(key="daemon_mqtt_confirm").disabled
    at.checkbox(key="daemon_mqtt_fallback_ready").check().run(timeout=_TIMEOUT_S)
    assert config.is_silent_mode(), "the tick alone allows nothing"
    at.button(key="daemon_mqtt_confirm").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    stored = _settings(local_settings)
    assert stored["mqtt_setpoints_confirmed"] is True and stored["silent_mode"] is False
    assert not config.is_silent_mode()
    toggle = at.toggle(key="daemon_silent_mode")
    assert not toggle.disabled and toggle.value is False
    toggle.set_value(True).run(timeout=_TIMEOUT_S)
    assert config.is_silent_mode() and not config.awaits_mqtt_confirmation()


def test_a_change_to_mqtt_asks_again_and_saving_the_broker_does_not(fake_daemon, local_settings):
    confirmed = {**_settings(local_settings), "mqtt_setpoints_confirmed": True, "silent_mode": False}
    local_settings.write_text(json.dumps(confirmed), encoding="utf-8")
    path = Path(runtime_path(PUBLISH_FILENAME))
    old = {"value": -5000.0, "published_at": "2026-12-27T10:00:00+00:00", "backend": "mqtt"}
    path.write_text(json.dumps({"ess.house.set_ess_active_power": old}), encoding="utf-8")
    _use_mqtt()
    assert config.awaits_mqtt_confirmation()
    assert "set_ess_active_power" not in path.read_text(encoding="utf-8"), "values of the time before"
    local_settings.write_text(json.dumps(confirmed), encoding="utf-8")
    _use_mqtt()
    assert not config.awaits_mqtt_confirmation()


def test_pages_say_that_setpoints_are_not_allowed_yet(fake_daemon, local_settings):
    _use_mqtt()
    backend_page = _run("run_page_smarthome_backend.py")
    assert "gewählt: **MQTT**" in _texts(backend_page.success)
    assert "**nicht** gesteuert" in _texts(backend_page.info)

    toggle = _run("run_page_daemon.py").toggle(key="daemon_silent_mode")
    assert toggle.disabled and toggle.value is True

    ehal_com = _run("run_page_loxone_debug.py")
    assert "**nicht** gesteuert" in _texts(ehal_com.info)
    assert "earnie/house2/telemetry/" in _texts(ehal_com.caption)
    assert "Schreibtest nicht möglich" in _texts(ehal_com.warning)


def test_mqtt_can_be_chosen_by_hand(monkeypatch):
    monkeypatch.setattr("ui.pages.page_smarthome_backend.scan_for_backends", lambda *a, **k: [])
    at = _run("run_page_smarthome_backend.py")
    at.selectbox(key="sb_manual_backend_select").set_value("MQTT")
    at.button(key="sb_manual_backend_confirm").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert at.text_input(key="sb_mqtt_form_host").value == ""
