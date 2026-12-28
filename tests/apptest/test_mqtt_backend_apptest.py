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


@pytest.mark.parametrize(
    ("given_up", "shown"),
    [
        ([], ()),
        ([{"kind": "state", "base_topic": "earnie/house2", "sending": True, "left": ["earnie/house2/plan"]}],
         ("nicht mehr gesendet", "earnie/house2/state/#", "gespeichert: earnie/house2/plan", "neu starten")),
        ([{"base_topic": "earnie/house2", "sending": True, "left": []}],
         ("Zustand und Plan werden dort nicht mehr gesendet", "earnie/house2/plan")),
        ([{"kind": "state", "base_topic": "old", "sending": False, "left": ["old/plan"]}],
         ("Löschen", "gespeichert: old/plan", "neu starten")),
        ([{"kind": "prices", "base_topic": "earnie/house2", "sending": True, "left": []}],
         ("Preise werden dort nicht mehr gesendet", "earnie/house2/price/#", "neu starten")),
    ],
)
def test_a_broker_that_refuses_the_state_is_shown(running, given_up, shown):
    _use_mqtt()
    report = {
        "state": "connected", "reason": "", "since": "2026-12-28T12:00:00+00:00",
        "broker": "192.168.1.20:1884", "base_topic": "earnie/house2", "state_given_up": given_up,
    }
    Path(status_path()).write_text(json.dumps(report), encoding="utf-8")
    text = _texts(_run("run_form_mqtt.py").warning)
    assert all(part in text for part in shown)
    assert ("abgebrochen" in text) is bool(given_up)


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


_SOC, _GRID = "ess.test_battery.sens_ess_soc", "grid.meter.sens_grid_power_active"
_LIMIT, _POWER = (f"ess.test_battery.set_ess_{name}" for name in ("charge_power_limit", "active_power"))


def _write_runtime(name: str, content: dict) -> None:
    Path(runtime_path(name)).write_text(json.dumps(content), encoding="utf-8")


def _connected_plant(monkeypatch, *, sending: bool = True) -> None:
    from datetime import datetime, timezone

    monkeypatch.setattr(
        "runtime_store.main_daemon.status", lambda: SimpleNamespace(state="running", pid=1, lock_path="")
    )
    now = datetime.now(timezone.utc).isoformat()
    good = {"parse_ok": True, "last_ts": now}
    _write_runtime("ehal_push_inbox.json", {"signals": {
        "heartbeat_smarthome": {"raw": "1", "value": 1.0, **good},
        _SOC: {"raw": "62.5", "value": 62.5, **good},
        _GRID: {"raw": "3.2 kW", "value": None, "parse_ok": False, "last_ts": now},
    }})
    records = {_LIMIT: 5000.0, _POWER: 0.0}
    _write_runtime(PUBLISH_FILENAME, {
        qid: {"value": value, "published_at": now, "backend": "mqtt"} for qid, value in records.items()
    })
    _write_runtime("mqtt_setpoints.json", {
        "setpoints": {
            qid: {"value": value, "published_at": now, "confirmed_at": now, "value_at": now}
            for qid, value in records.items()
        },
        "acks": {_LIMIT: {"value": 5000.0, "at": now}},
    })
    Path(status_path()).write_text(json.dumps({
        "state": "connected", "since": now, "broker": "b:1", "base_topic": "earnie/house2", "sending": sending,
        "not_activated": {"ess.test_battery.get_ess_soc_max": now},
    }), encoding="utf-8")


def _signal_table(at: AppTest) -> dict[str, dict]:
    frame = next(d.value for d in at.dataframe if "Match" in d.value.columns)
    return {row["EHAL-ID"]: row for row in frame.to_dict("records")}


def test_signal_list_shows_the_state_of_every_signal(local_settings, monkeypatch):
    _use_mqtt()
    confirmed = {**_settings(local_settings), "mqtt_setpoints_confirmed": True, "silent_mode": False}
    local_settings.write_text(json.dumps(confirmed), encoding="utf-8")
    config.reinit_config(require_loxone_credentials=False)
    _connected_plant(monkeypatch)
    at = _run("run_page_loxone_debug.py")
    match = {qid: row["Match"] for qid, row in _signal_table(at).items()}
    assert match[_SOC].startswith("✅ empfangen: 62.5 %, vor ")
    assert match[_GRID].startswith("❌ nicht lesbar: „3.2 kW“")
    assert match["ess.test_battery.get_ess_soc_max"] == "⚠️ empfangen, aber nicht aktiviert"
    assert match[_LIMIT].startswith("✅ 5000, vom Broker bestätigt") and "Smarthome bestätigt" in match[_LIMIT]
    assert match[_POWER].startswith("📤 0, vom Broker bestätigt") and "ohne Rückmeldung" in match[_POWER]
    assert match["heartbeat_earnie"] == "📤 alle 10 s"
    assert match["hub_write_failed"] == "✅ keine Störung gemeldet"


@pytest.mark.parametrize(("confirmed", "reason"), [(True, "Silent-Modus"), (False, "noch nicht freigegeben")])
def test_signal_list_says_why_no_setpoint_is_sent(local_settings, monkeypatch, confirmed, reason):
    _use_mqtt()
    stored = {**_settings(local_settings), "mqtt_setpoints_confirmed": confirmed, "silent_mode": True}
    local_settings.write_text(json.dumps(stored), encoding="utf-8")
    config.reinit_config(require_loxone_credentials=False)
    _connected_plant(monkeypatch, sending=False)
    row = _signal_table(_run("run_form_signal_list.py"))[_LIMIT]
    assert row["Match"].startswith("⏸️") and f"({reason})" in row["Match"]


def test_topic_contract_can_be_downloaded_and_names_a_missing_signal():
    _use_mqtt()
    at = _run("run_form_signal_list.py")
    assert [button.proto.label for button in at.get("download_button")] == ["Topic-Vertrag herunterladen (ZIP)"]
    assert not at.radio and not at.error, "no Loxone export with MQTT"
    path = Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])
    house = json.loads(path.read_text(encoding="utf-8"))
    del house["plant"]["ehal_bindings"]["sens_grid_power_active"]
    path.write_text(json.dumps(house), encoding="utf-8")
    at = _run("run_form_signal_list.py")
    assert _GRID in _texts(at.error) and not at.get("download_button")


@pytest.mark.parametrize("backend", ["loxone", "ha", "openems"])
def test_other_backends_keep_their_signal_list(backend):
    from ehal.signal_list import build_signal_rows
    from ui.ehal_signal_list import _table_records

    table = _table_records(build_signal_rows({}, {}, backend=backend), backend=backend)
    assert "hub_write_failed" not in [row["EHAL-ID"] for row in table]
    assert {row["EHAL-Einheit"] for row in table if row["EHAL-ID"] == "heartbeat_earnie"} == {"—"}


def _saved_mqtt() -> dict:
    return json.loads(_config_path().read_text(encoding="utf-8"))["ehal"]["mqtt"]


def test_state_and_plan_are_off_until_switched_on_and_the_page_names_the_privacy_risk():
    _use_mqtt()
    assert "publish_state" not in _saved_mqtt()
    at = _run("run_form_mqtt.py")
    switch = at.checkbox(key="t_mqtt_publish_state")
    assert switch.value is False
    assert "niemand zu Hause" in _texts(at.caption)
    switch.check().run(timeout=_TIMEOUT_S)
    assert "publish_state" not in _saved_mqtt(), "the tick alone changes nothing"
    at.checkbox(key="t_mqtt_publish_state").check()
    _submit(at)
    assert _saved_mqtt()["publish_state"] is True
    fresh = _run("run_form_mqtt.py")
    assert fresh.checkbox(key="t_mqtt_publish_state").value is True
    fresh.checkbox(key="t_mqtt_publish_state").uncheck()
    _submit(fresh)
    assert "publish_state" not in _saved_mqtt()
    assert _run("run_form_mqtt.py").checkbox(key="t_mqtt_publish_state").value is False


@pytest.mark.parametrize("publish_state", [False, True])
def test_ehal_com_names_the_price_topics_only_with_the_switch(local_settings, monkeypatch, publish_state):
    _use_mqtt()
    if publish_state:
        form = _run("run_form_mqtt.py")
        assert form.checkbox(key="t_mqtt_publish_prices").value is False
        form.checkbox(key="t_mqtt_publish_prices").check()
        _submit(form)
        assert _saved_mqtt()["publish_prices"] is True and "publish_state" not in _saved_mqtt()
    _connected_plant(monkeypatch)
    captions = _texts(_run("run_page_loxone_debug.py").caption)
    assert ("`earnie/house2/price/import/active/`" in captions) is publish_state


@pytest.mark.parametrize("publish_state", [False, True])
def test_ehal_com_names_the_state_topics_only_with_the_switch(local_settings, monkeypatch, publish_state):
    _use_mqtt()
    if publish_state:
        form = _run("run_form_mqtt.py")
        form.checkbox(key="t_mqtt_publish_state").check()
        _submit(form)
    _connected_plant(monkeypatch)
    captions = _texts(_run("run_page_loxone_debug.py").caption)
    assert ("`earnie/house2/plan`" in captions) is publish_state
