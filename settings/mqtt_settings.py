"""Broker connection settings of ``ehal.mqtt`` (login: ``EARNIE_MQTT_USER`` / ``EARNIE_MQTT_PASSWORD`` in ``.env``)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

from runtime_store.persist_paths import resolve_config_json_path, resolve_dotenv_path

USER_ENV = "EARNIE_MQTT_USER"
PASSWORD_ENV = "EARNIE_MQTT_PASSWORD"
DEFAULT_BASE_TOPIC = "earnie"
PORT_PLAIN = 1883
PORT_TLS = 8883

_KEYS = frozenset({"host", "port", "tls", "ca_file", "base_topic", "publish_state", "publish_prices"})
_LOGIN_KEYS = frozenset({"user", "username", "password"})
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._:-]*[A-Za-z0-9])?$")
_BASE_TOPIC_RE = re.compile(r"^[^\s+#$/][^\s+#/]*(/[^\s+#/]+)*$")


class MqttSettingsError(ValueError):
    """``ehal.mqtt`` is missing or invalid; the text names the key."""


@dataclass(frozen=True)
class MqttSettings:
    """Broker address, TLS, topic prefix and login."""

    host: str
    port: int
    tls: bool = False
    ca_file: str = ""
    base_topic: str = DEFAULT_BASE_TOPIC
    username: str = ""
    password: str = field(default="", repr=False)
    publish_state: bool = field(default=False, compare=False)
    publish_prices: bool = field(default=False, compare=False)

    @property
    def broker(self) -> str:
        return f"{self.host}:{self.port}"


def _host(block: dict[str, Any]) -> str:
    host = block.get("host")
    if not isinstance(host, str) or not host.strip():
        raise MqttSettingsError("ehal.mqtt.host fehlt (Adresse des MQTT-Brokers).")
    if not _HOST_RE.match(host.strip()):
        raise MqttSettingsError(
            f"ehal.mqtt.host {host!r}: nur Name oder IP-Adresse, ohne mqtt:// und ohne Pfad."
        )
    return host.strip()


def _port(block: dict[str, Any]) -> int:
    port = block.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise MqttSettingsError(
            f"ehal.mqtt.port muss eine ganze Zahl von 1 bis 65535 sein, nicht {port!r}."
        )
    return port


def _tls(block: dict[str, Any]) -> bool:
    tls = block.get("tls", False)
    if not isinstance(tls, bool):
        raise MqttSettingsError(f"ehal.mqtt.tls muss true oder false sein, nicht {tls!r}.")
    return tls


def _switch(block: dict[str, Any], key: str) -> bool:
    publish = block.get(key, False)
    if not isinstance(publish, bool):
        raise MqttSettingsError(
            f"ehal.mqtt.{key} muss true oder false sein, nicht {publish!r}."
        )
    return publish


def _ca_file(block: dict[str, Any], *, tls: bool) -> str:
    raw = block.get("ca_file", "")
    if not isinstance(raw, str):
        raise MqttSettingsError("ehal.mqtt.ca_file muss ein Dateiname sein.")
    name = raw.strip()
    if not name:
        return ""
    if not tls:
        raise MqttSettingsError("ehal.mqtt.ca_file gilt nur zusammen mit tls = true.")
    path = name
    if not os.path.isabs(name):
        path = os.path.join(os.path.dirname(resolve_config_json_path()), name)
    if not os.path.isfile(path):
        raise MqttSettingsError(f"ehal.mqtt.ca_file: Datei {path!r} nicht gefunden.")
    return path


def _base_topic(block: dict[str, Any]) -> str:
    base = block.get("base_topic", DEFAULT_BASE_TOPIC)
    if not isinstance(base, str) or not _BASE_TOPIC_RE.match(base):
        raise MqttSettingsError(
            f"ehal.mqtt.base_topic {base!r}: ohne Leerzeichen, + und #, kein / am Anfang oder Ende."
        )
    return base


def parse_mqtt_block(block: object, *, username: str = "", password: str = "") -> MqttSettings:
    """Settings of one ``ehal.mqtt`` block; ``MqttSettingsError`` names the first wrong key."""
    if not isinstance(block, dict) or not block:
        raise MqttSettingsError("ehal.mqtt fehlt in config.json (host, port).")
    if _LOGIN_KEYS & set(block):
        raise MqttSettingsError(
            f"Benutzer und Passwort des Brokers gehören nicht in config.json, sondern als "
            f"{USER_ENV} und {PASSWORD_ENV} in config/.env."
        )
    unknown = sorted(set(block) - _KEYS)
    if unknown:
        raise MqttSettingsError(f"ehal.mqtt: unbekannter Schlüssel {', '.join(unknown)}.")
    if password and not username:
        raise MqttSettingsError(f"{PASSWORD_ENV} ist gesetzt, {USER_ENV} fehlt.")
    tls = _tls(block)
    return MqttSettings(
        host=_host(block),
        port=_port(block),
        tls=tls,
        ca_file=_ca_file(block, tls=tls),
        base_topic=_base_topic(block),
        username=username,
        password=password,
        publish_state=_switch(block, "publish_state"),
        publish_prices=_switch(block, "publish_prices"),
    )


def read_mqtt_login() -> tuple[str, str]:
    """``(user, password)`` of the broker as currently saved in ``.env``, else from the environment."""
    from runtime_store.dotenv_io import _dotenv_values_safe

    path = resolve_dotenv_path()
    saved = _dotenv_values_safe(path) if os.path.isfile(path) else {}
    user, password = (
        str(saved[key] if saved.get(key) is not None else os.getenv(key) or "")
        for key in (USER_ENV, PASSWORD_ENV)
    )
    return user.strip(), password


def load_mqtt_settings(block: object) -> MqttSettings:
    """``parse_mqtt_block`` with the saved login."""
    username, password = read_mqtt_login()
    return parse_mqtt_block(block, username=username, password=password)
