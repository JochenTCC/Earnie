"""Active value of the Cockpit inputs E1–E3."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from runtime_store import cockpit_inputs as store

logger = logging.getLogger(__name__)

ORIGIN_COCKPIT = "cockpit"
ORIGIN_SMARTHOME = "smarthome"
ORIGIN_HOUSE_PROFILE = "house_profile"


@dataclass(frozen=True)
class Reading:
    """What the daemon read for one signal this tick."""

    bound: bool
    value: Any = None
    no_alarm: bool = False


def normalize_ready_by(raw: Any, now: datetime) -> datetime | None:
    """E1 raw value (Unix, Tna text, legacy number) → absolute deadline after ``now``."""
    from optimizer.charging_schedule import parse_loxone_ready_by_time

    if raw is None:
        return None
    deadline = parse_loxone_ready_by_time(raw, now)
    if deadline is None:
        return None
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=now.tzinfo)
    return deadline.replace(second=0, microsecond=0)


def normalize_percent(raw: Any) -> int | None:
    """E2 / E3 raw value → whole percent (HA unit conversion can return 79.9999)."""
    if raw is None:
        return None
    try:
        return int(round(float(raw)))
    except (TypeError, ValueError):
        return None


def _stored(kind: str, value: Any) -> Any:
    if kind == store.KIND_READY_BY:
        return value.isoformat()
    return value


def _loaded(kind: str, value: Any) -> Any:
    if kind == store.KIND_READY_BY:
        return store.parse_ts(value, what="value")
    return value


ROLL_OVER_GRACE = timedelta(hours=1)


def _is_roll_over(kind: str, old: Any, new: Any, now: datetime, read_at: datetime) -> bool:
    if kind != store.KIND_READY_BY or not old <= now < new:
        return False
    later_day = new.date() > old.astimezone(new.tzinfo).date()
    return later_day and read_at < old + ROLL_OVER_GRACE


def _same(kind: str, old: Any, new: Any) -> bool:
    if kind == store.KIND_READY_BY:
        return old.timestamp() == new.timestamp()
    return old == new


def _drop_expired(signals: dict[str, Any], now: datetime, events: list[str]) -> None:
    for qid, entry in signals.items():
        cockpit = entry["cockpit"]
        if cockpit is not None and now >= store.parse_ts(cockpit["expires_at"], what="expires_at"):
            entry["cockpit"] = None
            events.append(f"{qid}: Cockpit-Wert abgelaufen")


def _smarthome_value(kind: str, smarthome: dict[str, Any] | None) -> Any | None:
    if smarthome is None or "no_alarm_since" in smarthome:
        return None
    return _loaded(kind, smarthome["value"])


def _observe_no_alarm(qid: str, entry: dict[str, Any], now: datetime, events: list[str]) -> None:
    smarthome = entry["smarthome"]
    if smarthome is None:
        smarthome = {"value": None, "read_at": now.isoformat(), "changed_at": None}
    elif "no_alarm_since" in smarthome:
        return
    entry["smarthome"] = {**smarthome, "no_alarm_since": now.isoformat()}
    events.append(f"{qid}: im Smarthome ist kein Wecker gestellt")


def _is_write(kind: str, smarthome: dict[str, Any], new: Any, now: datetime) -> bool:
    if smarthome["value"] is None:
        return True
    old = _loaded(kind, smarthome["value"])
    if _same(kind, old, new):
        return False
    off_since = smarthome.get("no_alarm_since")
    if off_since is not None:
        off_at = store.parse_ts(off_since, what="no_alarm_since")
        if off_at < old or now - off_at > ROLL_OVER_GRACE:
            return True
    read_at = store.parse_ts(smarthome["read_at"], what="read_at")
    return not _is_roll_over(kind, old, new, now, read_at)


def _observe_reading(
    qid: str, entry: dict[str, Any], reading: Reading, now: datetime, events: list[str]
) -> None:
    kind = store.signal_kind(qid)
    if not reading.bound:
        entry["smarthome"] = None
        return
    if reading.no_alarm:
        _observe_no_alarm(qid, entry, now, events)
        return
    if reading.value is None:
        return
    smarthome = entry["smarthome"]
    new_stored = _stored(kind, reading.value)
    if smarthome is None:
        entry["smarthome"] = {"value": new_stored, "read_at": now.isoformat(), "changed_at": None}
        return
    changed_at = smarthome["changed_at"]
    if _is_write(kind, smarthome, reading.value, now):
        changed_at = now.isoformat()
        old_text = "kein Wecker" if smarthome["value"] is None else smarthome["value"]
        events.append(f"{qid}: Smarthome-Wert geändert ({old_text} → {new_stored})")
    entry["smarthome"] = {"value": new_stored, "read_at": now.isoformat(), "changed_at": changed_at}


def observe(
    state: dict[str, Any], readings: dict[str, Reading], now: datetime
) -> tuple[dict[str, Any], list[str]]:
    """One daemon tick."""
    if now.tzinfo is None:
        raise ValueError("observe: now braucht eine Zeitzone.")
    out = store.validate_state(state)
    events: list[str] = []
    _drop_expired(out["signals"], now, events)
    for qid, reading in readings.items():
        if store.signal_kind(qid) == store.ABSENT_QID:
            raise ValueError("observe: Abwesenheit wird nicht abgeglichen.")
        entry = out["signals"].setdefault(qid, {"cockpit": None, "smarthome": None})
        _observe_reading(qid, entry, reading, now, events)
    return out, events


def winning_cockpit_value(state: dict[str, Any], qid: str, now: datetime) -> Any | None:
    """The Cockpit value of ``qid`` if it is active and newer than the last smarthome write."""
    kind = store.signal_kind(qid)
    if kind == store.ABSENT_QID:
        raise ValueError("winning_cockpit_value: Abwesenheit wird nicht abgeglichen.")
    entry = state["signals"].get(qid)
    if entry is None or entry["cockpit"] is None:
        return None
    cockpit = entry["cockpit"]
    if now >= store.parse_ts(cockpit["expires_at"], what="expires_at"):
        return None
    smarthome = entry["smarthome"]
    if smarthome is not None and smarthome["changed_at"] is not None:
        set_at = store.parse_ts(cockpit["set_at"], what="set_at")
        if set_at <= store.parse_ts(smarthome["changed_at"], what="changed_at"):
            return None
    return _loaded(kind, cockpit["value"])


def default_ready_by(consumer: dict, now: datetime) -> datetime | None:
    """Ready-by time of E1 without a binding."""
    from optimizer.charging_schedule import charging_deadline_after

    return charging_deadline_after(now, consumer)


def follow_ready_by(
    state: dict[str, Any], ev_id: str, now: datetime, *, default: datetime | None
) -> tuple[dict[str, Any], list[str]]:
    """``(state, log lines)``: E2 / E3 exceptions of ``ev_id`` expire at the ready-by time in force."""
    out = store.validate_state(state)
    events: list[str] = []
    ready_qid = store.ev_qid(ev_id, store.KIND_READY_BY)
    ready_entry = out["signals"].get(ready_qid) or {"smarthome": None}
    deadline = winning_cockpit_value(out, ready_qid, now)
    if deadline is None:
        deadline = _smarthome_value(store.KIND_READY_BY, ready_entry["smarthome"])
    if deadline is None:
        deadline = default
    if deadline is None or deadline.timestamp() <= now.timestamp():
        return out, events
    for kind in (store.KIND_LIMIT_SOC, store.KIND_SOC_MIN_IMMEDIATE):
        qid = store.ev_qid(ev_id, kind)
        cockpit = (out["signals"].get(qid) or {"cockpit": None})["cockpit"]
        if cockpit is None:
            continue
        end = store.parse_ts(cockpit["expires_at"], what="expires_at")
        if end.timestamp() <= now.timestamp() or end.timestamp() == deadline.timestamp():
            continue
        cockpit["expires_at"] = deadline.isoformat()
        events.append(f"{qid}: Cockpit-Wert gilt jetzt bis {deadline.isoformat()}")
    return out, events


def overrides(state: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Qualified ID → winning Cockpit value, for every E1–E3 signal that has one."""
    out: dict[str, Any] = {}
    for qid in state["signals"]:
        if store.signal_kind(qid) == store.ABSENT_QID:
            continue
        value = winning_cockpit_value(state, qid, now)
        if value is not None:
            out[qid] = value
    return out


@dataclass(frozen=True)
class Origin:
    """Where the active value of an input comes from (shown next to it in the Cockpit)."""

    origin: str  # ORIGIN_*
    cockpit_value: Any = None
    set_at: datetime | None = None
    expires_at: datetime | None = None
    smarthome_value: Any = None
    smarthome_changed_at: datetime | None = None
    no_alarm: bool = False


def describe(state: dict[str, Any], qid: str, now: datetime, *, bound: bool) -> Origin:
    """Origin of the active value of an E1–E3 input."""
    kind = store.signal_kind(qid)
    entry = state["signals"].get(qid) or {"cockpit": None, "smarthome": None}
    smarthome = entry["smarthome"]
    sm_value = _smarthome_value(kind, smarthome)
    sm_changed = (
        None
        if smarthome is None or smarthome["changed_at"] is None
        else store.parse_ts(smarthome["changed_at"], what="changed_at")
    )
    value = winning_cockpit_value(state, qid, now)
    if value is not None:
        cockpit = entry["cockpit"]
        return Origin(
            ORIGIN_COCKPIT,
            cockpit_value=value,
            set_at=store.parse_ts(cockpit["set_at"], what="set_at"),
            expires_at=store.parse_ts(cockpit["expires_at"], what="expires_at"),
            smarthome_value=sm_value,
            smarthome_changed_at=sm_changed,
        )
    if bound and smarthome is not None and "no_alarm_since" in smarthome:
        return Origin(ORIGIN_HOUSE_PROFILE, no_alarm=True)
    if bound:
        return Origin(ORIGIN_SMARTHOME, smarthome_value=sm_value, smarthome_changed_at=sm_changed)
    return Origin(ORIGIN_HOUSE_PROFILE)
