"""``ehal.mqtt`` and the broker login: valid settings, refused ones, what the hub setup reports."""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from ehal.required_signals import required_kinds_for_battery
from runtime_store import ehal_setup
from settings.config_loaders import load_ehal_params
from settings.mqtt_settings import MqttSettingsError, load_mqtt_settings, parse_mqtt_block

BLOCK = {"host": "192.168.1.20", "port": 1883}
SCHEMA = Path(__file__).resolve().parents[1] / "share" / "config" / "config.schema.json"


def _schema_errors(block: dict) -> list[str]:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    part = {**schema["definitions"]["ehal"], "definitions": schema["definitions"]}
    validator = jsonschema.Draft7Validator(part)
    return [error.message for error in validator.iter_errors({"backend": "mqtt", "mqtt": block})]


def test_minimal_block_has_plain_defaults():
    settings = parse_mqtt_block(BLOCK)
    assert (settings.tls, settings.base_topic, settings.username) == (False, "earnie", "")
    assert _schema_errors(BLOCK) == []


@pytest.mark.parametrize("base", ["earnie", "earnie/house2", "a.b/c_d"])
def test_accepted_base_topics(base):
    assert parse_mqtt_block({**BLOCK, "base_topic": base}).base_topic == base
    assert _schema_errors({**BLOCK, "base_topic": base}) == []


@pytest.mark.parametrize(
    ("block", "text"),
    [
        (None, "ehal.mqtt fehlt"),
        ({"port": 1883}, "host fehlt"),
        ({**BLOCK, "host": "mqtt://broker"}, "ohne mqtt://"),
        ({"host": "broker"}, "port"),
        ({**BLOCK, "port": 0}, "port"),
        ({**BLOCK, "port": True}, "port"),
        ({**BLOCK, "tls": "yes"}, "tls"),
        ({**BLOCK, "ca_file": "ca.crt"}, "tls = true"),
        ({**BLOCK, "tls": True, "ca_file": "missing.crt"}, "nicht gefunden"),
        ({**BLOCK, "base_topic": "earnie/"}, "base_topic"),
        ({**BLOCK, "base_topic": "/earnie"}, "base_topic"),
        ({**BLOCK, "base_topic": "a//b"}, "base_topic"),
        ({**BLOCK, "base_topic": "earnie/#"}, "base_topic"),
        ({**BLOCK, "base_topic": "my earnie"}, "base_topic"),
        ({**BLOCK, "publish_state": "yes"}, "publish_state"),
        ({**BLOCK, "publish_prices": 1}, "publish_prices"),
        ({**BLOCK, "password": "x"}, "config/.env"),
        ({**BLOCK, "username": "x"}, "config/.env"),
        ({**BLOCK, "topic": "x"}, "unbekannter Schlüssel topic"),
    ],
)
def test_refused_blocks_name_the_key(block, text):
    with pytest.raises(MqttSettingsError, match=text):
        parse_mqtt_block(block)


def test_password_without_user_is_refused():
    with pytest.raises(MqttSettingsError, match="EARNIE_MQTT_USER fehlt"):
        parse_mqtt_block(BLOCK, password="x")


def test_password_is_not_in_the_text_of_the_settings():
    assert "geheim" not in repr(parse_mqtt_block(BLOCK, username="u", password="geheim"))


def test_login_is_read_from_the_dotenv_of_the_config(tmp_path, monkeypatch):
    dotenv = tmp_path / ".env"
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(dotenv))
    monkeypatch.setenv("EARNIE_MQTT_USER", "from-environment")
    monkeypatch.setenv("EARNIE_MQTT_PASSWORD", "p1")
    assert load_mqtt_settings(BLOCK).username == "from-environment"
    from runtime_store.dotenv_io import write_mqtt_dotenv

    write_mqtt_dotenv("earnie", 'a "b" $c #d')
    settings = load_mqtt_settings(BLOCK)
    assert (settings.username, settings.password) == ("earnie", 'a "b" $c #d')


def test_hub_setup_knows_mqtt(monkeypatch, tmp_path):
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(tmp_path / ".env"))
    config = {"ehal": {"backend": "mqtt", "mqtt": BLOCK}}
    assert ehal_setup.active_ehal_backend(config) == "mqtt"
    assert ehal_setup.backend_label("mqtt") == "MQTT"
    assert ehal_setup.is_network_backend("mqtt")
    assert ehal_setup.hub_credentials_configured(raw_config=config)
    assert not ehal_setup.hub_credentials_configured(raw_config={"ehal": {"backend": "mqtt"}})
    params = load_ehal_params(config["ehal"] and config)
    assert (params["EHAL_BACKEND"], params["EHAL_MQTT"]) == ("mqtt", BLOCK)
    assert params["EHAL_ADAPTER_ID"] == "mqtt-home"
    assert "sens_ess_soc" in required_kinds_for_battery("full", backend="mqtt")


@pytest.mark.parametrize("switch", ["publish_state", "publish_prices"])
def test_publishing_is_off_by_default_and_no_reason_to_reconnect(switch):
    off, on = parse_mqtt_block(BLOCK), parse_mqtt_block({**BLOCK, switch: True})
    assert (getattr(off, switch), getattr(on, switch)) == (False, True)
    assert on.publish_state != on.publish_prices
    assert _schema_errors({**BLOCK, switch: True}) == []
    assert _schema_errors({**BLOCK, switch: "yes"})
    assert off == on


@pytest.mark.parametrize(
    ("document", "off"),
    [
        ({}, False),
        ({"ehal": {"mqtt": {**BLOCK, "publish_state": True}}}, False),
        ({"ehal": {"mqtt": BLOCK}}, True),
        ({"ehal": {}}, True),
    ],
)
def test_switch_on_disk_counts_before_the_service_loads_it(monkeypatch, document, off):
    monkeypatch.setattr(ehal_setup, "_read_config_json", lambda: document)
    assert ehal_setup.mqtt_switched_off("publish_state") is off
    assert ehal_setup.mqtt_switched_off("publish_prices") is (document != {})
