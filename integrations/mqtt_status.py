"""State of the broker connection for log and UI (``runtime/mqtt_status.json``)."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from runtime_store.persist_paths import runtime_path
from settings.json_io import write_json_atomic
from settings.mqtt_settings import USER_ENV, MqttSettings

logger = logging.getLogger(__name__)

STATUS_FILENAME = "mqtt_status.json"
STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_ERROR = "error"
STATE_IN_USE = "in_use"
STATE_CONFIG_ERROR = "config_error"
STATE_STOPPED = "stopped"

MAX_LISTED = 50
WRITE_INTERVAL_S = 5.0
_GIVEN_UP_DOCUMENTS = {
    "state": ("Zustand und Plan", "{base}/plan und {base}/state/#"),
    "prices": ("Preise", "{base}/price/#"),
}


def status_path() -> str:
    return runtime_path(STATUS_FILENAME)


def load_mqtt_status() -> dict[str, Any]:
    """Last reported state; ``{}`` when the service never ran with MQTT."""
    try:
        with open(status_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("%s nicht lesbar: %s", STATUS_FILENAME, exc)
        return {}
    return data if isinstance(data, dict) else {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def given_up_text(broker: str, place: dict[str, Any]) -> str:
    """Message for one place of ``LinkReport.state_given_up``."""
    base, left = place["base_topic"], ", ".join(place["left"])
    label, topics = _GIVEN_UP_DOCUMENTS[place.get("kind", "state")]
    topics = topics.format(base=base)
    if place["sending"]:
        head = (
            f"{broker} hat {label} zweimal hintereinander nicht angenommen (Verbindung dabei "
            f"abgebrochen). {label} werden dort nicht mehr gesendet, alles andere läuft "
            f"weiter. Am Broker die Schreibrechte für {topics} und die erlaubte Nachrichtengröße "
            "prüfen, dann den Optimierer-Dienst neu starten."
        )
        return f"{head} Noch am Broker gespeichert: {left}" if left else head
    return (
        f"{broker} hat das Löschen von {label} unter {base}/ zweimal hintereinander nicht angenommen "
        "(Verbindung dabei abgebrochen). Earnie löscht dort nichts mehr. Eventuell "
        f"noch am Broker gespeichert: {left}. Dort von Hand löschen, oder die Schreibrechte ergänzen "
        "und den Optimierer-Dienst neu starten."
    )


class LinkReport:
    """Collects what the link sees; logs each finding once and keeps the status file current."""

    def __init__(self, settings: MqttSettings | None) -> None:
        self._lock = threading.Lock()
        self._dirty = False
        self._acks_refused = False
        self._written_at = 0.0
        self._lists: dict[str, dict[str, str]] = {
            "not_activated": {},
            "invalid_topics": {},
            "retained_ignored": {},
            "unreadable": {},
        }
        self._head: dict[str, Any] = {
            "state": STATE_CONNECTING,
            "reason": "",
            "since": _now(),
            "broker": settings.broker if settings else "",
            "base_topic": settings.base_topic if settings else "",
            "tls": bool(settings and settings.tls),
            "login": bool(settings and settings.username),
        }
        if settings is not None and not settings.username:
            logger.warning(
                "MQTT: Anmeldung am Broker %s ohne Benutzer. Jedes Gerät im Netz kann Earnie "
                "Messwerte und dem Smarthome falsche Sollwerte vorgeben. Empfohlen: Benutzer am Broker anlegen (%s in config/.env).",
                settings.broker,
                USER_ENV,
            )

    # -- state

    def state(self, state: str, reason: str = "") -> None:
        with self._lock:
            before = (self._head["state"], self._head["reason"])
            if state == STATE_CONNECTING and before[0] in (STATE_ERROR, STATE_IN_USE):
                return
            if (state, reason) != before:
                self._head.update(state=state, reason=reason, since=_now())
                self._log_state(state, reason)
        self._write()

    def sending(self, allowed: bool) -> None:
        """Whether the service sends setpoints at the moment."""
        if self._head.get("sending") != allowed:
            with self._lock:
                self._head["sending"] = allowed
            self._write()

    def state_given_up(self, places: list[dict[str, Any]]) -> None:
        """Places where a group of documents is not sent or removed any more."""
        before = self._head.get("state_given_up") or []
        if places == before:
            return
        with self._lock:
            self._head["state_given_up"] = places
        for place in places:
            if place not in before:
                logger.error("MQTT: %s", given_up_text(self._head["broker"], place))
        self._write()

    def _log_state(self, state: str, reason: str) -> None:
        broker = self._head["broker"]
        if state == STATE_CONNECTED:
            logger.info(
                "MQTT: verbunden mit %s, Topics unter %s/.", broker, self._head["base_topic"]
            )
        elif state in (STATE_ERROR, STATE_IN_USE, STATE_CONFIG_ERROR):
            logger.error("MQTT: keine Verbindung zum Broker %s: %s", broker or "?", reason)

    def reason(self) -> str:
        with self._lock:
            return str(self._head["reason"])

    # -- findings

    def acks_refused(self, topic: str) -> None:
        if not self._acks_refused:
            self._acks_refused = True
            logger.warning(
                "MQTT: keine Leserechte für %s — Rückmeldungen zu Sollwerten kommen nicht an.", topic
            )

    def not_activated(self, ehal_id: str) -> None:
        if self._note("not_activated", ehal_id):
            logger.warning("MQTT: %s empfangen, aber in Earnie nicht aktiviert — ignoriert.", ehal_id)

    def invalid_topic(self, topic: str) -> None:
        if self._note("invalid_topics", topic):
            logger.warning("MQTT: Topic %s ist keine gültige EHAL-ID — ignoriert.", topic)

    def retained_ignored(self, ehal_id: str) -> None:
        if self._note("retained_ignored", ehal_id):
            logger.warning(
                "MQTT: %s kam als gespeicherter (retained) Wert — ignoriert. Beim Sender "
                "„retain“ ausschalten.",
                ehal_id,
            )

    def unreadable(self, ehal_id: str, payload: str) -> None:
        if self._note("unreadable", ehal_id, payload):
            logger.warning(
                "MQTT: %s ist nicht lesbar: %s. Erwartet wird nur die Zahl, ohne Einheit, mit "
                "Dezimalpunkt.",
                ehal_id,
                payload,
            )

    def readable(self, ehal_id: str) -> None:
        with self._lock:
            for kind in ("unreadable", "not_activated"):
                if self._lists[kind].pop(ehal_id, None) is not None:
                    self._dirty = True

    def _note(self, kind: str, key: str, detail: str | None = None) -> bool:
        with self._lock:
            known = self._lists[kind]
            if key in known or len(known) >= MAX_LISTED:
                return False
            known[key] = detail if detail is not None else _now()
            self._dirty = True
            return True

    # -- file

    def flush(self) -> None:
        """Write new findings, at most every ``WRITE_INTERVAL_S`` seconds."""
        if self._dirty and time.monotonic() - self._written_at >= WRITE_INTERVAL_S:
            self._write()

    def _write(self) -> None:
        with self._lock:
            payload = {**self._head, **{k: dict(v) for k, v in self._lists.items()}}
            self._dirty = False
            self._written_at = time.monotonic()
        try:
            write_json_atomic(status_path(), payload)
        except OSError as exc:
            logger.warning("%s nicht geschrieben: %s", STATUS_FILENAME, exc)
