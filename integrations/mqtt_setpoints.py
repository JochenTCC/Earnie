"""Setpoints on the MQTT broker: sending, confirmation and acknowledgement (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime, timezone
from queue import Empty, SimpleQueue
from typing import Any, Callable

from integrations import mqtt_contract as contract
from integrations.openems_setpoint_hold import MAX_HOLD_SEC
from runtime_store.persist_paths import runtime_path
from settings.json_io import read_json_with_retry, write_json_atomic

logger = logging.getLogger(__name__)

SETPOINTS_FILENAME = "mqtt_setpoints.json"
# [s]
REPEAT_S = 30.0
CONFIRM_TIMEOUT_S = 10.0
ACK_WRITE_INTERVAL_S = 5.0

Records = dict[str, dict[str, Any]]


class SetpointsNotConfirmedError(RuntimeError):
    """The broker did not confirm a setpoint in time."""


def setpoints_path() -> str:
    return runtime_path(SETPOINTS_FILENAME)


def load_setpoint_state() -> dict[str, Records]:
    """``{"setpoints": {id: row}, "acks": {id: {value, at}}, "lasting": {id: {published_at}}}``."""
    try:
        data = read_json_with_retry(setpoints_path())
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as exc:
        logger.warning("%s nicht lesbar: %s", SETPOINTS_FILENAME, exc)
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        key: data[key] if isinstance(data.get(key), dict) else {}
        for key in ("setpoints", "acks", "lasting")
    }


def is_confirmed(qualified_id: str, published_at: str) -> bool:
    """True when the broker confirmed exactly this publication of the setpoint."""
    row = load_setpoint_state()["setpoints"].get(qualified_id) or {}
    return bool(row.get("confirmed_at")) and row.get("published_at") == published_at


def last_confirmed_at() -> str | None:
    """Time of the newest confirmation by the broker (UTC ISO), or None."""
    rows = load_setpoint_state()["setpoints"].values()
    return max((str(row.get("confirmed_at") or "") for row in rows), default="") or None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_ledger() -> Records:
    from integrations.ehal_live import is_mqtt_backend
    from integrations.ehal_write import load_published_records

    return load_published_records("mqtt") if is_mqtt_backend() else {}


def _sending_allowed(all_confirmed: Callable[[], bool]) -> bool:
    from integrations.ehal_live_release import RELEASE

    return RELEASE.sends_to_broker(all_confirmed)


def _stays_valid(qualified_id: str, value: float) -> bool:
    from integrations.ess_min_soc_repeat import is_decided

    try:
        return is_decided(qualified_id, value)
    except (OSError, ValueError) as exc:
        logger.warning("MQTT: %s nicht verlängert: %s", qualified_id, exc)
        return False


class SetpointPublisher:
    """Sends the setpoints of this run of the service; ``before_start`` are the ones it found."""

    def __init__(
        self,
        before_start: dict[str, str],
        *,
        load: Callable[[], Records] = _load_ledger,
        allowed: Callable[[Callable[[], bool]], bool] = _sending_allowed,
        stays_valid: Callable[[str, float], bool] = _stays_valid,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._stays_valid = stays_valid
        self._before_start = dict(before_start)
        self._load = load
        self._allowed = allowed
        self._clock = clock
        self._lock = threading.RLock()
        self._seen: dict[str, tuple[str, float]] = {}
        self._expired: set[tuple[str, str]] = set()
        self._sent: dict[str, str] = {}
        self._pending: dict[int, tuple[str, dict[str, Any], float]] = {}
        self._repeated_at: float | None = None
        self._state = load_setpoint_state()
        self._dirty = False
        self._written_at = -math.inf
        self._confirmations: SimpleQueue[int] = SimpleQueue()
        self._acks: SimpleQueue[tuple[str, float]] = SimpleQueue()

    # -- called by the network thread

    def confirm(self, mid: int) -> None:
        self._confirmations.put(mid)

    def acknowledge(self, qualified_id: str, value: float) -> None:
        self._acks.put((qualified_id, value))

    def is_known(self, qualified_id: str) -> bool:
        """True when Earnie has a setpoint with this ID."""
        return qualified_id in self._load()

    # -- called by any thread

    def observe(self) -> None:
        """Note new setpoints and renew the lasting ones."""
        lasting = {
            qid: {"published_at": record["published_at"]}
            for qid, record in self._load().items()
            if self._stays_valid(qid, record["value"])
        }
        with self._lock:
            now = self._clock()
            for qid, record in lasting.items():
                self._before_start.pop(qid, None)
                self._seen[qid] = (record["published_at"], now)
            self.current()
            if self._state["lasting"] != lasting:
                self._state["lasting"] = lasting
                self._dirty = True

    # -- called by the connection thread

    def connected(self) -> None:
        """A new connection: nothing of the previous one is pending."""
        with self._lock:
            self._sent.clear()
            self._pending.clear()
            self._repeated_at = None
            while self._take(self._confirmations) is not None:
                pass

    def pump(self, publish: Callable[[str, str], int]) -> bool:
        """Send what is due through ``publish(id, payload) -> message id``; whether sending is allowed."""
        with self._lock:
            self._book_confirmations()
            self._book_acks()
            now = self._clock()
            if any(now - at > CONFIRM_TIMEOUT_S for _qid, _record, at in self._pending.values()):
                raise SetpointsNotConfirmedError(
                    f"Broker bestätigt Sollwerte nicht innerhalb von {CONFIRM_TIMEOUT_S:.0f} s"
                )
            allowed = self._allowed(self.all_confirmed)
            if allowed:
                self._send_due(publish, now)
            self._write_state(now)
        return allowed

    def is_waiting(self) -> bool:
        """True while a sent setpoint is not confirmed."""
        return bool(self._pending)

    def all_confirmed(self) -> bool:
        """True when the broker has every setpoint that is valid now."""
        with self._lock:
            self._book_confirmations()
            rows = self._state["setpoints"]
            return all(
                rows.get(qid, {}).get("published_at") == record["published_at"]
                and bool(rows[qid].get("confirmed_at"))
                for qid, record in self.current().items()
            )

    def current(self) -> Records:
        """Setpoints published by this run of the service and renewed in the last 20 minutes."""
        now = self._clock()
        out: Records = {}
        for qid, record in self._load().items():
            published_at = record["published_at"]
            if self._before_start.get(qid) == published_at:
                continue
            seen = self._seen.get(qid)
            if seen is None or seen[0] != published_at:
                seen = self._seen[qid] = (published_at, now)
            if now - seen[1] > MAX_HOLD_SEC:
                self._note_expired(qid, published_at)
            elif math.isfinite(record["value"]):
                out[qid] = record
        return out

    def _note_expired(self, qid: str, published_at: str) -> None:
        if (qid, published_at) in self._expired:
            return
        self._expired = {(q, at) for q, at in self._expired if q != qid} | {(qid, published_at)}
        logger.info(
            "MQTT: %s seit %.0f Minuten nicht erneuert — wird nicht weiter gesendet.",
            qid,
            MAX_HOLD_SEC / 60.0,
        )

    def _send_due(self, publish: Callable[[str, str], int], now: float) -> None:
        repeat = self._repeated_at is None or now - self._repeated_at >= REPEAT_S
        if repeat:
            self._repeated_at = now
        for qid, record in self.current().items():
            if not repeat and self._sent.get(qid) == record["published_at"]:
                continue
            mid = publish(qid, contract.format_setpoint(record["value"]))
            self._pending[mid] = (qid, record, now)
            self._sent[qid] = record["published_at"]

    # -- state

    @staticmethod
    def _take(queue: SimpleQueue) -> Any:
        try:
            return queue.get_nowait()
        except Empty:
            return None

    def _book_confirmations(self) -> None:
        while (mid := self._take(self._confirmations)) is not None:
            sent = self._pending.pop(mid, None)
            if sent is None:
                continue
            qid, record, _at = sent
            old = self._state["setpoints"].get(qid) or {}
            if old.get("published_at") == record["published_at"]:
                continue
            now = _now_iso()
            unchanged = old.get("value") == record["value"]
            self._state["setpoints"][qid] = {
                "value": record["value"],
                "published_at": record["published_at"],
                "confirmed_at": now,
                "value_at": old.get("value_at", now) if unchanged else record["published_at"],
            }
            self._written_at = -math.inf
            self._dirty = True

    def _book_acks(self) -> None:
        while (ack := self._take(self._acks)) is not None:
            qid, value = ack
            old = self._state["acks"].get(qid) or {}
            sent = self._state["setpoints"].get(qid) or {}
            if old.get("value") == value and old.get("at", "") >= sent.get("value_at", ""):
                continue
            self._state["acks"][qid] = {"value": value, "at": _now_iso()}
            self._dirty = True

    def _write_state(self, now: float) -> None:
        if not self._dirty or now - self._written_at < ACK_WRITE_INTERVAL_S:
            return
        ledger = self._load()
        for rows in self._state.values():
            for qid in [qid for qid in rows if qid not in ledger]:
                del rows[qid]
        self._dirty = False
        self._written_at = now
        try:
            write_json_atomic(setpoints_path(), self._state)
        except OSError as exc:
            logger.warning("%s nicht geschrieben: %s", SETPOINTS_FILENAME, exc)
