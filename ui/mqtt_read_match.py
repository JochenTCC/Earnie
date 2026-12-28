"""Match status of the read signals with the MQTT backend: last received value and its age."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ehal.push_signals import HUB_WRITE_FAILED_ID, REQUEST_OPTIMIZE_ID
from ehal.qualified_ids import field_kind
from ehal.signal_list import MatchKind
from integrations.mqtt_contract import format_setpoint, parse_signal
from integrations.mqtt_signal_contract import field_contract
from runtime_store.ehal_push_inbox import (
    HUB_WRITE_FAILURE_HOLD_FACTOR,
    LAST_KNOWN_MAX_S,
    READY_BY_KIND,
    STATE_LAST_KNOWN,
    STATE_OK,
    age_seconds,
    expected_repeat_s,
    link_alive,
    lost_in_outage,
    read_push_ready_by_time,
    resolve_push_read,
)

Records = dict[str, dict[str, Any]]
NOT_CONNECTED = "derzeit nicht verbunden"
NO_READY_BY = "keine Fertig-Zeit"
RETAINED_IGNORED = "gespeicherter Wert ignoriert (beim Sender „retain“ ausschalten)"


def age_text(seconds: float) -> str:
    """``vor 12 s``, ``vor 5 min``, ``vor 3 h`` or ``vor 2 Tagen``."""
    if seconds < 120:
        return f"vor {seconds:.0f} s"
    if seconds < 7200:
        return f"vor {seconds / 60:.0f} min"
    if seconds < 172800:
        return f"vor {seconds / 3600:.0f} h"
    return f"vor {seconds / 86400:.0f} Tagen"


def _has_time(row: dict[str, Any]) -> bool:
    return str(row.get("raw") or "").strip() not in ("", "-")


def _value_text(ehal_id: str, row: dict[str, Any]) -> str:
    if row.get("value") is None:
        return str(row["raw"]).strip() if _has_time(row) else NO_READY_BY
    if field_kind(ehal_id) == READY_BY_KIND and float(row["value"]) <= 0:
        return NO_READY_BY
    unit = field_contract(ehal_id).unit
    return f"{format_setpoint(float(row['value']))} {unit}".strip()


def _write_failure(age: float) -> tuple[MatchKind, str]:
    if age > HUB_WRITE_FAILURE_HOLD_FACTOR * expected_repeat_s():
        return "ok", f"keine Störung, letzte Meldung {age_text(age)}"
    return "error", f"Smarthome meldet: Sollwert nicht übernommen, {age_text(age)}"


def _is_used(ehal_id: str, row: dict[str, Any], inbox: Records, now: datetime) -> tuple[bool, bool]:
    if lost_in_outage(inbox, ehal_id, now=now):
        return False, False
    if field_kind(ehal_id) == READY_BY_KIND:
        no_time = _value_text(ehal_id, row) == NO_READY_BY
        return no_time or read_push_ready_by_time(ehal_id, now=now) is not None, True
    stamp = datetime.fromisoformat(str(row["last_ts"]))
    state, value = resolve_push_read(
        ehal_id,
        row,
        link=link_alive(inbox, now=now),
        now=now,
        last_known=(float(row["value"]), stamp),
        silent_zero=False,
    )
    return value is not None, state != STATE_LAST_KNOWN


def _received(
    ehal_id: str, row: dict[str, Any], inbox: Records, now: datetime, age: float
) -> tuple[MatchKind, str]:
    raw = str(row.get("raw") or "")
    if not parse_signal(ehal_id, raw)[1]:
        return "error", f"nicht lesbar: „{raw}“, {age_text(age)}"
    text = f"empfangen: {_value_text(ehal_id, row)}, {age_text(age)}"
    used, current = _is_used(ehal_id, row, inbox, now)
    if not used:
        return "error", f"{text}, gilt nicht mehr"
    if not current:
        return "stale", f"{text}, gilt höchstens {LAST_KNOWN_MAX_S / 60:.0f} min"
    return "ok", text


def _ignored_after(ehal_id: str, row: dict[str, Any] | None, status: dict[str, Any]) -> bool:
    noted_at = (status.get("retained_ignored") or {}).get(ehal_id)
    if noted_at is None:
        return False
    if row is None or not row.get("last_ts"):
        return True
    return datetime.fromisoformat(str(noted_at)) > datetime.fromisoformat(str(row["last_ts"]))


def read_match(
    ehal_id: str,
    inbox: Records,
    status: dict[str, Any],
    *,
    connected: bool,
    now: datetime | None = None,
) -> tuple[MatchKind, str]:
    """``(kind, text)`` of one activated read signal."""
    ref = now if now is not None else datetime.now(timezone.utc)
    row = inbox.get(ehal_id)
    if _ignored_after(ehal_id, row, status):
        return "error", RETAINED_IGNORED
    age = None if row is None else age_seconds(row, now=ref)
    if row is None or age is None:
        if ehal_id == REQUEST_OPTIMIZE_ID:
            kind, text = "ok", "noch nie angefordert"
        elif ehal_id == HUB_WRITE_FAILED_ID:
            kind, text = "ok", "keine Störung gemeldet"
        else:
            kind, text = "never", "nie empfangen"
    elif ehal_id == REQUEST_OPTIMIZE_ID:
        kind, text = "ok", f"zuletzt angefordert {age_text(age)}"
    elif ehal_id == HUB_WRITE_FAILED_ID:
        kind, text = _write_failure(age)
    else:
        kind, text = _received(ehal_id, row, inbox, ref, age)
    if connected:
        return kind, text
    return ("stale" if kind == "ok" else kind), f"{text}, {NOT_CONNECTED}"


def inactive_match(ehal_id: str, status: dict[str, Any]) -> tuple[MatchKind, str]:
    """``(kind, text)`` of one read signal that is not activated."""
    if ehal_id in (status.get("not_activated") or {}):
        return "stale", "empfangen, aber nicht aktiviert"
    return "inactive", "nicht aktiviert"
