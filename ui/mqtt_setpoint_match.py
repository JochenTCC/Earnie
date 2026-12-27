"""Match status of the write signals with the MQTT backend: confirmed by the broker, reported back."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any

from ehal.push_signals import HEARTBEAT_WRITE_ID
from ehal.qualified_ids import field_kind
from ehal.signal_list import MatchKind, SignalRow
from integrations.mqtt_contract import format_setpoint

Records = dict[str, dict[str, Any]]


def _clock(iso: object) -> str:
    return datetime.fromisoformat(str(iso)).astimezone().strftime("%d.%m. %H:%M:%S")


def _tolerance(ehal_id: str) -> float:
    # [W], else [A], [%], [K], [°C] and states
    return 1.0 if field_kind(ehal_id).endswith(("_power", "_power_limit")) else 0.05


def _acknowledged(ehal_id: str, sent: dict[str, Any], ack: dict[str, Any] | None) -> tuple[MatchKind, str]:
    if ack is None:
        return "published", ""
    text = format_setpoint(float(ack["value"]))
    if abs(float(ack["value"]) - float(sent["value"])) <= _tolerance(ehal_id):
        return "published", f", vom Smarthome bestätigt ({text})"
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
        return "awaiting_fetch", "vom Broker noch nicht bestätigt"
    kind, reply = _acknowledged(ehal_id, sent, state["acks"].get(ehal_id))
    value = format_setpoint(float(sent["value"]))
    return kind, f"{value}, vom Broker bestätigt {_clock(sent['confirmed_at'])}{reply}"


def with_broker_state(
    rows: list[SignalRow], published: Records, state: dict[str, Records], *, connected: bool
) -> list[SignalRow]:
    """The rows with the match status of the broker on every activated write signal."""
    out = []
    for row in rows:
        if row.direction != "write" or not row.is_activated:
            out.append(row)
            continue
        if row.ehal_id == HEARTBEAT_WRITE_ID:
            kind, text = ("published", "alle 10 s") if connected else ("never", "nicht verbunden")
        else:
            kind, text = setpoint_match(row.ehal_id, published, state)
            if not connected and kind == "published":
                kind, text = "stale", f"{text}, derzeit nicht verbunden"
        out.append(replace(row, match_kind=kind, match_text=text))
    return out
