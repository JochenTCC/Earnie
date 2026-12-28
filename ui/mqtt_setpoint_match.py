"""Match status of the Signalliste with the MQTT backend: received, confirmed by the broker, reported back."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from ehal.push_signals import HEARTBEAT_WRITE_ID
from ehal.qualified_ids import field_kind
from ehal.signal_list import MatchKind, SignalRow
from integrations.mqtt_contract import format_setpoint
from integrations.mqtt_signal_contract import MIN_SOC_KIND
from integrations.openems_setpoint_hold import MAX_HOLD_SEC
from runtime_store.signal_thread import FAST_INTERVAL_SEC
from ui.mqtt_read_match import NOT_CONNECTED, Records, inactive_match, read_match


def _clock(iso: object) -> str:
    return datetime.fromisoformat(str(iso)).astimezone().strftime("%d.%m. %H:%M:%S")


def _tolerance(ehal_id: str) -> float:
    # [W], else [A], [%], [K], [°C] and states
    return 1.0 if field_kind(ehal_id).endswith(("_power", "_power_limit")) else 0.05


def _acknowledged(ehal_id: str, sent: dict[str, Any], ack: dict[str, Any] | None) -> tuple[MatchKind, str]:
    if ack is None:
        return "published", ", ohne Rückmeldung des Smarthomes"
    text = format_setpoint(float(ack["value"]))
    if abs(float(ack["value"]) - float(sent["value"])) <= _tolerance(ehal_id):
        return "acknowledged", f", vom Smarthome bestätigt ({text})"
    if str(ack["at"]) < str(sent["value_at"]):
        return "published", ", Rückmeldung zum neuen Wert steht aus"
    return "stale", f", Smarthome meldet {text}"


def setpoint_match(ehal_id: str, published: Records, state: dict[str, Records]) -> tuple[MatchKind, str]:
    """``(kind, text)`` of one setpoint."""
    record = published.get(ehal_id)
    if record is None:
        return "never", "nie gesendet"
    sent = state["setpoints"].get(ehal_id)
    if sent is None or sent["published_at"] != record["published_at"]:
        return "awaiting_fetch", f"{format_setpoint(float(record['value']))}, vom Broker noch nicht bestätigt"
    kind, reply = _acknowledged(ehal_id, sent, state["acks"].get(ehal_id))
    value = format_setpoint(float(sent["value"]))
    return kind, f"{value}, vom Broker bestätigt {_clock(sent['confirmed_at'])}{reply}"


def _is_expired(record: dict[str, Any], now: datetime) -> bool:
    return (now - datetime.fromisoformat(str(record["published_at"]))).total_seconds() > MAX_HOLD_SEC


def _write_match(
    ehal_id: str,
    published: Records,
    state: dict[str, Records],
    unreadable: dict[str, str],
    pause: str | None,
    now: datetime,
) -> tuple[MatchKind, str]:
    kind, text = setpoint_match(ehal_id, published, state)
    is_confirmed = kind not in ("never", "awaiting_fetch")
    if pause is not None:
        return "paused", f"{text}, wird derzeit nicht gesendet ({pause})"
    if f"ack/{ehal_id}" in unreadable:
        kind, text = "stale", f"{text}, letzte Rückmeldung nicht lesbar"
    record = published.get(ehal_id)
    if record is None or not _is_expired(record, now):
        return kind, text
    if field_kind(ehal_id) == MIN_SOC_KIND and is_confirmed:
        return kind, f"{text}, wird nicht mehr wiederholt und bleibt im Gerät"
    return "stale", f"{text}, nicht erneuert und deshalb nicht mehr gesendet"


def _heartbeat_match(connected: bool) -> tuple[MatchKind, str]:
    if connected:
        return "published", f"alle {FAST_INTERVAL_SEC:g} s"
    return "never", "nicht verbunden"


def _without_connection(kind: MatchKind, text: str) -> tuple[MatchKind, str]:
    return "stale" if kind in ("published", "acknowledged") else kind, f"{text}, {NOT_CONNECTED}"


def with_broker_state(
    rows: list[SignalRow],
    published: Records,
    state: dict[str, Records],
    *,
    inbox: Records,
    status: dict[str, Any],
    connected: bool,
    pause: str | None,
    now: datetime | None = None,
) -> list[SignalRow]:
    """The rows with the state at the broker; ``pause`` is the reason why no setpoint is sent."""
    ref = now if now is not None else datetime.now(timezone.utc)
    unreadable = status.get("unreadable") or {}

    def match(row: SignalRow) -> tuple[MatchKind, str]:
        if row.direction == "read":
            if not row.is_activated:
                return inactive_match(row.ehal_id, status)
            return read_match(row.ehal_id, inbox, status, connected=connected, now=ref)
        if not row.is_activated:
            return row.match_kind, row.match_text
        if row.ehal_id == HEARTBEAT_WRITE_ID:
            return _heartbeat_match(connected)
        kind, text = _write_match(row.ehal_id, published, state, unreadable, pause, ref)
        return (kind, text) if connected else _without_connection(kind, text)

    matches = [match(row) for row in rows]
    return [replace(row, match_kind=kind, match_text=text) for row, (kind, text) in zip(rows, matches)]
